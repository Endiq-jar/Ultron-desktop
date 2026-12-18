from __future__ import annotations

import pytest

from ultron.providers import (
    CostPolicy,
    ModelInfo,
    NoEligibleModelError,
    ProviderRegistry,
)


class StubProvider:
    def __init__(self, models, health=(True, "connected")):
        self._models = models
        self._health = health

    def list_models(self):
        return self._models

    def health_check(self):
        return self._health


def test_registry_uses_only_discovered_models_and_strict_free_policy() -> None:
    registry = ProviderRegistry()
    registry.register("demo", StubProvider([
        ModelInfo("demo", "local-small", frozenset({"text"}), is_free=True, local=True),
        ModelInfo("demo", "cloud-unknown", frozenset({"text", "vision"}), is_free=None),
        ModelInfo("demo", "cloud-paid", frozenset({"text", "vision"}), is_free=False,
                  input_cost_per_million=1.0, output_cost_per_million=2.0),
    ]))
    registry.refresh_models("demo")
    assert registry.select_model().model_id == "local-small"
    with pytest.raises(NoEligibleModelError):
        registry.select_model(capabilities=("vision",), policy=CostPolicy.FREE_ONLY)
    assert registry.select_model(capabilities=("vision",), policy=CostPolicy.PAID_ALLOWED).model_id == "cloud-paid"


def test_registry_refresh_is_atomic_and_checks_provider_identity() -> None:
    registry = ProviderRegistry()
    provider = StubProvider([ModelInfo("demo", "first", is_free=True)])
    registry.register("demo", provider)
    registry.refresh_models("demo")
    provider._models = [ModelInfo("other", "bad", is_free=True)]
    with pytest.raises(ValueError, match="different provider"):
        registry.refresh_models("demo")
    assert [m.model_id for m in registry.models()] == ["first"]


def test_registry_health_reports_failures_without_fabricating_success() -> None:
    registry = ProviderRegistry()
    registry.register("offline", StubProvider([], health=(False, "offline")))
    health = registry.check_health("offline")
    assert health.healthy is False
    assert health.message == "offline"
    assert registry.health() == (health,)
