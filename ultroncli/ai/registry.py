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
    # catalogs verified against provider docs on 2026-12-19; retired
    # ids (gemini-2.5-*, llama-3.3-70b-versatile, qwen2.5-coder, ...)
    # are removed because they 404/410 and waste failover attempts
    "gemini": {
        "gemini-3.8-flash": {"tools", "vision", "stream"},
        "gemini-4-hydrogen": {"tools", "vision", "stream"},
        "gemini-3.5-flash-lite": {"tools", "vision", "stream"},
        "gemini-3.1-flash-lite": {"tools", "vision", "stream"},
        "gemini-3.1-pro-preview": {"tools", "vision", "stream"},
        "gemini-3-flash-preview": {"tools", "vision", "stream"},
    },
    "groq": {
        "openai/gpt-oss-120b": {"tools", "stream"},
        "openai/gpt-oss-20b": {"tools", "stream"},
        "openai/gpt-oss-safeguard-20b": {"tools", "stream"},
        "qwen/qwen3.8-27b": {"tools", "stream"},
        "minimaxai/minimax-m2.7": {"tools", "stream"},
        "whisper-large-v3": {"transcribe"},
        "whisper-large-v3-turbo": {"transcribe"},
    },
    "openrouter": {
        # every free chat model OpenRouter listed on 2026-12-18
        "openrouter/free": {"tools", "stream", "free"},
        "z-ai/glm-5.3:free": {"tools", "stream", "free"},
        "google/gemma-4-31b-it:free": {"tools", "vision", "stream", "free"},
        "google/gemma-4-26b-a4b-it:free": {"tools", "vision", "stream", "free"},
        "nvidia/nemotron-3.5-lightning:free": {"tools", "stream", "free"},
        "nvidia/nemotron-3-ultra-550b-a55b:free": {"tools", "stream", "free"},
        "nvidia/nemotron-3.5-super-vl:free": {"tools", "vision", "stream", "free"},
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free": {"tools", "stream", "free"},
        "recursive/flint-v1.1:free": {"tools", "stream", "free"},
        "scaledown/toolcall:free": {"tools", "stream", "free"},
        "scaledown/toolcall-fast:free": {"tools", "stream", "free"},
        "liquid/lfm-3-1.7b:free": {"tools", "stream", "free"},
        "meta/muse-ember-1.1:free": {"tools", "vision", "stream", "free"},
        "particle-ai/particle-1:free": {"tools", "vision", "stream", "free"},
    },
    "nvidia": {
        # every current chat model on integrate.api.nvidia.com
        # (deepseek-v4* all returned HTTP 410 EOL in live runs)
        "nvidia/nemotron-3-ultra-550b-a55b": {"tools", "stream"},
        "nvidia/nemotron-3.5-lightning-30b-a3b": {"tools", "stream"},
        "nvidia/nemotron-3.5-bolt-e4b": {"tools", "stream"},
        "nvidia/nemotron-3.5-super-vl-120b-a12b": {"tools", "vision", "stream"},
        "nvidia/nemotron-3-nano-30b-a3b": {"tools", "stream"},
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": {"tools", "stream"},
        "nvidia/llama-3.3-nemotron-super-49b-v1.5": {"tools", "stream"},
        "nvidia/llama-3.3-nemotron-super-49b-v1": {"tools", "stream"},
        "nvidia/llama-3.1-nemotron-ultra-253b-v1": {"tools", "stream"},
        "nvidia/llama-3.1-nemotron-70b-instruct": {"tools", "stream"},
        "nvidia/llama-3.1-nemotron-51b-instruct": {"tools", "stream"},
        "nvidia/nemotron-4-340b-instruct": {"tools", "stream"},
        "nvidia/nvidia-nemotron-nano-9b-v2": {"tools", "stream"},
        "nvidia/llama-3.1-nemotron-nano-8b-v1": {"tools", "stream"},
        "nvidia/nemotron-mini-4b-instruct": {"tools", "stream"},
        "z-ai/glm-5.3-flash": {"tools", "stream"},
        "minimaxai/minimax-m3.1-flash": {"tools", "stream"},
        "poolside/laguna-xs-2.1": {"tools", "stream"},
        "stepfun-ai/step-5-preview": {"tools", "stream"},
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
        # per-model test results from "Test models" sweeps
        self._scores: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._score_path = udata_path("cache", "model_scores.json")
        scored = read_json(self._score_path, None)
        if isinstance(scored, dict):
            self._scores = scored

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
        # normalize ids: Google's /models returns "models/gemini-..."
        # which would never match the static catalog or score keys and
        # produced duplicate/dead entries in every walk
        clean: List[Dict[str, Any]] = []
        seen: set = set()
        for m in models:
            mid = str((m or {}).get("id") or "").strip()
            if mid.startswith("models/"):
                m = dict(m)
                mid = mid[len("models/"):]
                m["id"] = mid
            if not mid or mid in seen:
                continue
            seen.add(mid)
            clean.append(m)
        if not clean:
            return
        self._live[provider_name] = clean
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

    # -------------------------------------------------------- test scores
    def dead_models(self, provider: str) -> set:
        """Models marked 'retired' by a permanent error (410, terms
        gated, tool calling unsupported, model id gone) - the failover
        walk skips these instead of repeating the same failure."""
        per = self._scores.get(provider) or {}
        return {m for m, s in per.items()
                if isinstance(s, dict) and not s.get("ok")
                and s.get("error") == "retired"}

    def record_score(self, provider: str, model: str, ok: bool,
                     latency_ms: int, error: str = "") -> None:
        """Store one 'Test models' result (persisted to UData/cache)."""
        per = self._scores.setdefault(provider, {})
        per[model] = {"ok": bool(ok), "latency_ms": int(latency_ms),
                      "error": (error or "")[:200], "ts": time.time()}
        try:
            write_json(self._score_path, self._scores)
        except Exception:
            pass

    def scores(self, provider: str) -> Dict[str, Dict[str, Any]]:
        return dict(self._scores.get(provider, {}))

    # ------------------------------------------------------------- ranking
    def rank_models(self, provider: str, capability: str = "",
                    prefer_free: bool = False) -> List[str]:
        """All known models of a provider, best-first.

        Order: tested-OK models (fastest first), then untested (free
        models first when prefer_free), then models that failed their
        last test. Capability-filtered (e.g. whisper is dropped for
        chat); if the filter would drop everything, the unfiltered list
        is returned instead.
        """
        known = self.known_models(provider)
        usable = []
        for m in known:
            caps = self.capabilities(provider, m)
            if capability and caps:
                if capability == "tools" and caps.isdisjoint(
                        {"tools", "stream"}):
                    continue
                if capability != "tools" and capability not in caps:
                    continue
            usable.append(m)
        if not usable:
            usable = known
        sc = self._scores.get(provider, {})

        def _key(m: str):
            s = sc.get(m)
            if s and s.get("ok"):
                bucket = 0              # tested, working: fastest first
            elif not s:
                bucket = 1              # never tested
            else:
                bucket = 2              # failed its last test: last
            caps = self.capabilities(provider, m)
            free = 0 if ("free" in caps or m == "openrouter/free") else 1
            lat = int(s.get("latency_ms", 0)) if s else 0
            # free preference only matters among untested models
            return (bucket, free if (bucket == 1 and prefer_free) else 0,
                    lat, m)

        usable.sort(key=_key)
        return usable

    def best_model(self, provider: str, capability: str = "",
                   prefer_free: bool = False) -> Optional[str]:
        """Pick the best model: tested winners first, free when asked."""
        ranked = self.rank_models(provider, capability, prefer_free)
        if ranked:
            return ranked[0]
        return _default_for(provider) or None


def _default_for(provider: str) -> str:
    from ultroncli.ai.providers5 import PROVIDER_CLASSES
    cls = PROVIDER_CLASSES.get(provider)
    return cls.default_model if cls else ""
