"""Provider/model metadata registry with a strict explicit cost policy.

Adapters are injected by the application; this module does not guess service model
IDs. Discovery results are the only model catalog entries eligible for selection.
"""
from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol


class CostPolicy(str, Enum):
    FREE_ONLY = "free_only"
    PAID_ALLOWED = "paid_allowed"


class ProviderAdapter(Protocol):
    def list_models(self) -> Iterable[ModelInfo]: ...
    def health_check(self) -> tuple[bool, str]: ...


@dataclass(frozen=True)
class ModelInfo:
    provider_id: str
    model_id: str
    capabilities: frozenset[str] = frozenset({"text"})
    context_window: int | None = None
    is_free: bool | None = None
    local: bool = False
    input_cost_per_million: float | None = None
    output_cost_per_million: float | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.provider_id.strip() or not self.model_id.strip():
            raise ValueError("Provider and model IDs must be non-empty discovery results.")
        if self.context_window is not None and self.context_window < 1:
            raise ValueError("Context window must be positive.")
        for price in (self.input_cost_per_million, self.output_cost_per_million):
            if price is not None and price < 0:
                raise ValueError("Model prices cannot be negative.")
        if self.local and self.is_free is False:
            raise ValueError("Local models cannot be marked as paid cloud inference.")


@dataclass(frozen=True)
class ProviderHealth:
    provider_id: str
    healthy: bool
    checked_at: float
    message: str = ""


class NoEligibleModelError(LookupError):
    pass


class ProviderRegistry:
    """Thread-safe, process-local provider registry and discovered model catalog."""

    def __init__(self) -> None:
        self._adapters: dict[str, ProviderAdapter] = {}
        self._models: dict[tuple[str, str], ModelInfo] = {}
        self._health: dict[str, ProviderHealth] = {}
        self._lock = threading.RLock()

    def register(self, provider_id: str, adapter: ProviderAdapter) -> None:
        key = provider_id.strip().lower()
        if not key:
            raise ValueError("Provider ID must not be empty.")
        with self._lock:
            self._adapters[key] = adapter
            self._health.pop(key, None)
            for model_key in [model_key for model_key in self._models if model_key[0] == key]:
                del self._models[model_key]

    def unregister(self, provider_id: str) -> bool:
        key = provider_id.strip().lower()
        with self._lock:
            removed = self._adapters.pop(key, None) is not None
            self._health.pop(key, None)
            for model_key in [k for k in self._models if k[0] == key]:
                del self._models[model_key]
            return removed

    def providers(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._adapters))

    def refresh_models(self, provider_id: str) -> tuple[ModelInfo, ...]:
        key = provider_id.strip().lower()
        with self._lock:
            adapter = self._adapters.get(key)
        if adapter is None:
            raise KeyError(f"Unknown provider: {provider_id}")
        discovered = list(adapter.list_models())
        staged: dict[tuple[str, str], ModelInfo] = {}
        for model in discovered:
            if not isinstance(model, ModelInfo):
                raise TypeError("Provider adapters must return ModelInfo records.")
            model.validate()
            if model.provider_id.strip().lower() != key:
                raise ValueError("Provider returned a model under a different provider ID.")
            model_key = (key, model.model_id.strip())
            if model_key in staged:
                raise ValueError(f"Provider returned duplicate model ID '{model.model_id}'.")
            staged[model_key] = model
        with self._lock:
            for model_key in [k for k in self._models if k[0] == key]:
                del self._models[model_key]
            self._models.update(staged)
        return tuple(staged.values())

    def models(self, *, provider_id: str | None = None) -> tuple[ModelInfo, ...]:
        key = provider_id.strip().lower() if provider_id else None
        with self._lock:
            return tuple(sorted((m for (p, _), m in self._models.items() if key is None or p == key),
                                key=lambda m: (m.provider_id, m.model_id)))

    def select_model(self, *, capabilities: Iterable[str] = ("text",),
                     provider_id: str | None = None,
                     policy: CostPolicy = CostPolicy.FREE_ONLY,
                     preferred_model: str = "") -> ModelInfo:
        required = frozenset(str(c).strip().lower() for c in capabilities if str(c).strip())
        provider = provider_id.strip().lower() if provider_id else None
        with self._lock:
            candidates = [m for (p, _), m in self._models.items()
                          if (provider is None or p == provider)
                          and required.issubset({c.lower() for c in m.capabilities})
                          and (m.is_free is True or (policy == CostPolicy.PAID_ALLOWED and m.is_free is False))]
        candidates.sort(key=lambda m: (m.model_id != preferred_model, not m.local, m.provider_id, m.model_id))
        if not candidates:
            description = "free" if policy == CostPolicy.FREE_ONLY else "eligible"
            raise NoEligibleModelError(f"No discovered {description} model satisfies the requested capabilities.")
        return candidates[0]

    def check_health(self, provider_id: str) -> ProviderHealth:
        import time

        key = provider_id.strip().lower()
        with self._lock:
            adapter = self._adapters.get(key)
        if adapter is None:
            raise KeyError(f"Unknown provider: {provider_id}")
        try:
            ok, message = adapter.health_check()
            health = ProviderHealth(key, bool(ok), time.time(), str(message)[:500])
        except Exception as exc:  # noqa: BLE001 - adapter errors become an honest unhealthy result
            health = ProviderHealth(key, False, time.time(), f"{type(exc).__name__}: {exc}"[:500])
        with self._lock:
            self._health[key] = health
        return health

    def health(self) -> tuple[ProviderHealth, ...]:
        with self._lock:
            return tuple(self._health[p] for p in sorted(self._health))
