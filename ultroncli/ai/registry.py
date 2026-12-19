"""ModelCapabilityRegistry - what each model can actually do.

Static knowledge for known defaults + live refresh from each provider's
``/models`` endpoint once a key is configured. The router consults this
before assigning work (e.g. never send vision tasks to a text-only model,
never pick a paid OpenRouter model when free-only is configured).
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from ultroncli.config import read_json, udata_path, write_json

# Known capabilities of default models (verified against provider docs;
# refined at runtime by list_models() results where providers expose none).
_STATIC: Dict[str, Dict[str, set]] = {
    "gemini": {
        "gemini-2.5-flash": {"tools", "vision", "stream"},
        "gemini-2.5-pro": {"tools", "vision", "stream"},
        "gemini-2.0-flash": {"tools", "vision", "stream"},
    },
    "groq": {
        "llama-3.3-70b-versatile": {"tools", "stream"},
        "llama-3.1-8b-instant": {"tools", "stream"},
        "qwen-2.5-32b": {"tools", "stream"},
        "whisper-large-v3": {"transcribe"},
        "whisper-large-v3-turbo": {"transcribe"},
        "distil-whisper-large-v3-en": {"transcribe"},
    },
    "openrouter": {
        "meta-llama/llama-3.3-70b-instruct:free": {"tools", "stream", "free"},
        "google/gemini-2.0-flash-exp:free": {"tools", "vision", "stream", "free"},
        "deepseek/deepseek-chat-v3-0324:free": {"tools", "stream", "free"},
        "openrouter/auto": {"tools", "stream"},
    },
    "nvidia": {
        "nvidia/llama-3.3-nemotron-super-49b-v1": {"tools", "stream"},
        "nvidia/llama-3.1-nemotron-70b-instruct": {"tools", "stream"},
        "meta/llama-3.1-8b-instruct": {"tools", "stream"},
        "qwen/qwen2.5-coder-32b-instruct": {"tools", "stream"},
    },
    "arena": {
        "arena-auto": {"tools", "stream", "coding"},
        "arena-router": {"tools", "stream", "coding"},
    },
    "mock": {"mock-1": {"tools", "stream"}},
}

_FREE_RE = re.compile(r":free$|(^|/)free[-_]", re.I)


class ModelCapabilityRegistry:
    """Capability lookups + live model listings (cached to UData/cache)."""

    def __init__(self):
        self._live: Dict[str, List[Dict[str, Any]]] = {}
        self._live_ts: Dict[str, float] = {}
        self._cache_path = udata_path("cache", "model_registry.json")
        cached = read_json(self._cache_path, None)
        if isinstance(cached, dict):
            self._live = cached.get("live", {})
            self._live_ts = cached.get("ts", {})

    # ------------------------------------------------------------------ save
    def _save(self) -> None:
        try:
            write_json(self._cache_path,
                       {"live": self._live, "ts": self._live_ts})
        except Exception:
            pass

    # ------------------------------------------------------------- live list
    def refresh(self, provider_name: str, models: List[Dict[str, Any]],
                ttl_hours: float = 24.0) -> None:
        if not models:
            return
        self._live[provider_name] = models
        self._live_ts[provider_name] = time.time()
        self._save()

    def models(self, provider_name: str, max_age_hours: float = 24.0
               ) -> List[Dict[str, Any]]:
        ts = self._live_ts.get(provider_name, 0)
        if time.time() - ts > max_age_hours * 3600:
            return self._live.get(provider_name, [])
        return self._live.get(provider_name, [])

    def known_models(self, provider_name: str) -> List[str]:
        out = set(_STATIC.get(provider_name, {}))
        for m in self.models(provider_name):
            if m.get("id"):
                out.add(m["id"])
        return sorted(out)

    # ---------------------------------------------------------- capabilities
    def capabilities(self, provider: str, model: str) -> set:
        caps = set(_STATIC.get(provider, {}).get(model, set()))
        if model.endswith(":free") or _FREE_RE.search(model or ""):
            caps.add("free")
        # unknown live model: optimistically assume stream+tools (the
        # provider will error if unsupported, and failover handles it)
        if not caps and self.models(provider):
            caps = {"stream"}
        return caps

    def supports(self, provider: str, model: str, capability: str) -> bool:
        return capability in self.capabilities(provider, model)

    def is_free_model(self, provider: str, model: str) -> bool:
        if provider == "openrouter":
            return (model or "").endswith(":free")
        return "free" in self.capabilities(provider, model)

    def best_model(self, provider: str, capability: str = "",
                   prefer_free: bool = False) -> Optional[str]:
        """Pick a model for a capability; free models win when asked."""
        candidates = self.known_models(provider) or \
            [_default_for(provider)]
        scored = []
        for m in candidates:
            caps = self.capabilities(provider, m)
            score = 0
            if capability and capability in caps:
                score += 10
            if prefer_free and "free" in caps:
                score += 5
            if not prefer_free and "free" in caps:
                score += 1  # free still fine when no preference
            scored.append((score, m))
        scored.sort(reverse=True)
        return scored[0][1] if scored else None


def _default_for(provider: str) -> str:
    from ultroncli.ai.providers5 import PROVIDER_CLASSES
    cls = PROVIDER_CLASSES.get(provider)
    return cls.default_model if cls else ""
