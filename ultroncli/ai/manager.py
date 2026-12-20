"""AIProviderManager - the centralized AI provider management system.

Owns the five provider instances, health/quota/usage tracking, the
IntelligentRouter, FailoverManager and ParallelAIEngine. All higher layers
(agent loop, planner, vision, learner) call into this facade so a provider
can be replaced without touching anything else.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from ultroncli.ai.base import (CAP_VISION, CompletionResult, ProviderBase,
                               ProviderError, Usage)
from ultroncli.ai.failover import FailoverManager
from ultroncli.ai.health import (ProviderHealthMonitor, QuotaTracker,
                                 TokenUsageTracker)
from ultroncli.ai.parallel import ParallelAIEngine
from ultroncli.ai.providers5 import PROVIDER_CLASSES
from ultroncli.ai.registry import ModelCapabilityRegistry
from ultroncli.ai.router import IntelligentRouter, RouteDecision
from ultroncli.ai.validator import ResponseValidator
from ultroncli.config import get_config, load_config


def _cfg_get(cfg: Dict[str, Any], name: str, field: str, default: str = "") -> str:
    return (cfg.get("providers", {}).get(name, {}) or {}).get(field, default) or default


class AIProviderManager:
    """Facade over providers + router + failover + parallel + telemetry."""

    def __init__(self, cfg: Optional[Dict[str, Any]] = None):
        self.cfg = cfg or load_config()
        self.health = ProviderHealthMonitor()
        self.quota = QuotaTracker()
        self.usage = TokenUsageTracker()
        self.registry = ModelCapabilityRegistry()
        self.validator = ResponseValidator()
        self.router = IntelligentRouter(self.cfg, health=self.health,
                                        quota=self.quota,
                                        registry=self.registry)
        self.failover = FailoverManager(
            self, self.health, self.validator,
            max_providers=int(self.cfg.get("routing", {})
                              .get("max_failover_attempts", 4)),
            max_models_per_provider=int(
                self.cfg.get("routing", {})
                .get("max_models_per_provider", 0)))
        self.parallel = ParallelAIEngine(self, self.health, self.quota)
        self._instances: Dict[str, ProviderBase] = {}

    # ------------------------------------------------------------ providers
    def provider_names(self) -> List[str]:
        if os.environ.get("ULTRON_MOCK") == "1":
            return ["mock"]
        names = []
        for name, p in (self.cfg.get("providers") or {}).items():
            if name == "mock":
                continue
            if p.get("api_key") or p.get("base_url", "").startswith("http://127"):
                names.append(name)
        return names

    def get(self, name: str) -> ProviderBase:
        if name in self._instances:
            # refresh mutable config (key/model can change at runtime)
            inst = self._instances[name]
            inst.api_key = _cfg_get(self.cfg, name, "api_key",
                                    inst.api_key)
            inst.base_url = (_cfg_get(self.cfg, name, "base_url",
                                      inst.base_url) or inst.base_url)
            inst.model = _cfg_get(self.cfg, name, "model", inst.model)
            return inst
        cls = PROVIDER_CLASSES.get(name)
        if cls is None:
            raise ProviderError(f"Unknown provider '{name}'. "
                                f"Available: {', '.join(PROVIDER_CLASSES)}",
                                provider=name)
        inst = cls(
            api_key=_cfg_get(self.cfg, name, "api_key"),
            base_url=_cfg_get(self.cfg, name, "base_url"),
            model=_cfg_get(self.cfg, name, "model"),
            cfg=self.cfg,
        )
        self._instances[name] = inst
        return inst

    def reload_config(self, cfg: Optional[Dict[str, Any]] = None) -> None:
        self.cfg = cfg or load_config()
        self.router = IntelligentRouter(self.cfg, health=self.health,
                                        quota=self.quota,
                                        registry=self.registry)
        self.failover.max_providers = int(
            self.cfg.get("routing", {}).get("max_failover_attempts", 4))
        self.failover.max_models_per_provider = int(
            self.cfg.get("routing", {}).get("max_models_per_provider", 0))

    # --------------------------------------------------------------- route
    def route(self, task_text: str, purpose: str = "",
              manual_provider: str = "",
              capability: str = "") -> RouteDecision:
        return self.router.route(task_text, purpose=purpose,
                                 manual_provider=manual_provider,
                                 capability=capability)

    # -------------------------------------------------------------- single
    def stream_one(self, messages: List[Dict[str, Any]], provider: str,
                   tools: Optional[List[Dict[str, Any]]] = None,
                   model: Optional[str] = None, capability: str = "",
                   max_tokens: int = 4096, temperature: float = 0.4,
                   timeout: float = 120.0) -> Iterator[Dict[str, Any]]:
        p = self.get(provider)
        if provider != "mock" and not p.configured:
            yield {"type": "error",
                   "message": f"No API key configured for '{provider}' "
                              f"({p.label}). Add it in Settings → Providers.",
                   "provider": provider, "retryable": False, "status": 401}
            return
        chosen = model or self._model_for(p, capability)
        t0 = time.time()
        usage: Dict[str, int] = {}
        try:
            for ev in p.stream(messages, tools=tools, model=chosen,
                               max_tokens=max_tokens,
                               temperature=temperature, timeout=timeout):
                if ev.get("type") == "end":
                    usage = ev.get("usage") or {}
                    ev["provider"] = provider
                    ev["model"] = ev.get("model") or chosen
                    latency = int((time.time() - t0) * 1000)
                    ev["latency_ms"] = latency
                    self.health.record_ok(provider, latency, usage)
                    self.usage.record(provider, ev.get("model", chosen),
                                      usage, latency, True)
                    self.quota.add(provider, usage.get("total_tokens", 0))
                    self.router.observe_latency(provider, latency)
                elif ev.get("type") == "error":
                    self.health.record_error(
                        provider, ev.get("message", ""),
                        int(ev.get("status") or 0))
                    self.usage.record(provider, chosen, {}, 0, False)
                    ev.setdefault("provider", provider)
                yield ev
        except ProviderError as e:
            self.health.record_error(provider, str(e), e.status)
            yield {"type": "error", "message": str(e), "provider": provider,
                   "retryable": e.retryable, "status": e.status}

    def complete_one(self, messages: List[Dict[str, Any]], provider: str,
                     tools: Optional[List[Dict[str, Any]]] = None,
                     model: Optional[str] = None, capability: str = "",
                     max_tokens: int = 4096, temperature: float = 0.3,
                     json_mode: bool = False,
                     timeout: float = 120.0) -> CompletionResult:
        p = self.get(provider)
        if provider != "mock" and not p.configured:
            raise ProviderError(
                f"No API key configured for '{provider}' ({p.label}).",
                provider=provider, status=401)
        chosen = model or self._model_for(p, capability)
        result = p.chat(messages, tools=tools, model=chosen,
                        max_tokens=max_tokens, temperature=temperature,
                        json_mode=json_mode, timeout=timeout)
        self.health.record_ok(provider, result.latency_ms,
                              result.usage.to_dict())
        self.usage.record(provider, result.model or chosen,
                          result.usage.to_dict(), result.latency_ms, True)
        self.quota.add(provider, result.usage.total_tokens)
        self.router.observe_latency(provider, result.latency_ms)
        return result

    def _model_for(self, p: ProviderBase, capability: str) -> str:
        prefer_free = bool(self.cfg.get("routing", {})
                           .get("prefer_free_models", True))
        return self.router.selector.select(
            p.name, self.cfg.get("providers", {}).get(p.name, {}),
            capability=capability, prefer_free=prefer_free)

    # ----------------------------------------------------------- failover
    def stream(self, messages: List[Dict[str, Any]],
               tools: Optional[List[Dict[str, Any]]] = None,
               provider: str = "", purpose: str = "",
               capability: str = "tools",
               max_tokens: int = 4096, temperature: float = 0.4,
               timeout: float = 90.0,
               emit: Optional[Callable[[Dict[str, Any]], None]] = None,
               known_tools: Optional[set] = None
               ) -> Iterator[Dict[str, Any]]:
        """Routed streaming with automatic failover (unless manual)."""
        emit = emit or (lambda e: None)
        try:
            decision = self.route(messages[-1].get("content", "")
                                  if messages else "",
                                  purpose=purpose,
                                  manual_provider=provider,
                                  capability=capability)
        except RuntimeError as e:
            yield {"type": "error", "message": str(e), "provider": "",
                   "retryable": False}
            return

        route_ev = {"type": "route", **decision.to_dict()}
        emit(route_ev)
        yield route_ev

        if decision.manual or not self.cfg.get("routing", {}).get(
                "auto_failover", True):
            model_by = {decision.provider: decision.model}
            candidates = [decision.provider]
        else:
            model_by = {decision.provider: decision.model}
            # other candidates get their configured model at stream time
            candidates = decision.candidates

        yield from self.failover.stream_with_failover(
            messages, candidates, tools=tools, model_by_provider=model_by,
            capability=capability, max_tokens=max_tokens,
            temperature=temperature, timeout=timeout, emit=emit,
            known_tools=known_tools)

    def complete(self, messages: List[Dict[str, Any]],
                 tools: Optional[List[Dict[str, Any]]] = None,
                 provider: str = "", purpose: str = "",
                 capability: str = "tools", max_tokens: int = 2000,
                 temperature: float = 0.3, json_mode: bool = False,
                 timeout: float = 90.0,
                 known_tools: Optional[set] = None) -> CompletionResult:
        decision = self.route(str(messages[-1].get("content", ""))[:2000]
                              if messages else "",
                              purpose=purpose, manual_provider=provider,
                              capability=capability)
        model_by = {decision.provider: decision.model}
        candidates = [decision.provider] if decision.manual else decision.candidates
        return self.failover.complete_with_failover(
            messages, candidates, tools=tools, model_by_provider=model_by,
            capability=capability, max_tokens=max_tokens,
            temperature=temperature, json_mode=json_mode, timeout=timeout,
            known_tools=known_tools)

    # ----------------------------------------------------------- parallel
    def parallel_compare(self, messages: List[Dict[str, Any]],
                         providers: Optional[List[str]] = None,
                         synthesize: bool = True) -> Dict[str, Any]:
        providers = providers or self.cfg.get("routing", {}).get(
            "parallel_providers") or self.provider_names()
        return self.parallel.compare(
            messages, providers, budget=self.router.budget(),
            synthesize=synthesize)

    # -------------------------------------------------------------- status
    def status(self) -> Dict[str, Any]:
        """Full status payload for the Providers UI page."""
        providers_out = []
        for name, defaults in (self.cfg.get("providers") or {}).items():
            if name == "mock" and os.environ.get("ULTRON_MOCK") != "1":
                continue
            try:
                p = self.get(name)
            except ProviderError:
                continue
            h = self.health.state(name).to_dict()
            providers_out.append({
                "name": name,
                "label": p.label or defaults.get("label", name),
                "configured": p.configured,
                "base_url": p.base_url,
                "model": p.model,
                "capabilities": sorted(p.capabilities),
                "key_hint": _key_hint(p.api_key),
                "health": h,
                "models": list(self.registry.known_models(name)),
                "model_count": len(self.registry.known_models(name)),
                "default": self.cfg.get("provider") == name,
            })
        return {
            "providers": providers_out,
            "active": self.cfg.get("provider"),
            "routing": {
                "enabled": self.router.enabled,
                "auto_failover": self.cfg.get("routing", {})
                    .get("auto_failover", True),
                "prefer_free_models": self.cfg.get("routing", {})
                    .get("prefer_free_models", True),
                "max_failover_attempts": self.cfg.get("routing", {})
                    .get("max_failover_attempts", 4),
                "max_models_per_provider": self.cfg.get("routing", {})
                    .get("max_models_per_provider", 0),
                "strategy": self.cfg.get("routing", {})
                    .get("strategy", "cascade"),
                "daily_token_budget": self.router.budget(),
                "parallel_enabled": self.cfg.get("routing", {})
                    .get("parallel_enabled", False),
                "parallel_providers": self.cfg.get("routing", {})
                    .get("parallel_providers", []),
                "fallback_order": self.cfg.get("routing", {})
                    .get("fallback_order", []),
                "preferences": self.router.preferences(),
            },
            "quota": self.quota.snapshot(self.router.budget()),
            "recent_errors": self.health.errors(15),
            "usage_tail": self.usage.tail(20),
        }

    def test_provider(self, name: str) -> Dict[str, Any]:
        try:
            p = self.get(name)
        except ProviderError as e:
            return {"ok": False, "message": str(e)}
        if name == "mock":
            return {"ok": True, "message": "Mock provider works offline."}
        if not p.configured:
            return {"ok": False,
                    "message": f"No API key configured for {name}."}
        t0 = time.time()
        try:
            r = p.chat([{"role": "user", "content": "Reply with exactly: pong"}],
                       max_tokens=16, temperature=0, timeout=30)
            latency = int((time.time() - t0) * 1000)
            self.health.record_ok(name, latency, r.usage.to_dict())
            models = p.list_models(timeout=15)
            if models:
                self.registry.refresh(name, models)
            return {"ok": True, "latency_ms": latency,
                    "model": r.model,
                    "message": f"{name} replied in {latency} ms "
                               f"(model: {r.model or p.model}): "
                               f"{(r.text or 'pong').strip()[:60]}",
                    "models_available": len(models)}
        except ProviderError as e:
            self.health.record_error(name, str(e), e.status)
            return {"ok": False, "message": str(e), "status": e.status}


    def refresh_provider_models(self, name: str) -> int:
        """Pull ONE provider's full live /models list into the
        registry. Returns how many chat models were found."""
        if name == "mock":
            return len(self.registry.known_models(name))
        pcfg = (self.cfg.get("providers") or {}).get(name) or {}
        if not pcfg.get("api_key"):
            return len(self.registry.known_models(name))
        p = self.get(name)
        models = p.list_models(timeout=15)
        if models:
            self.registry.refresh(name, models)
        return len(self.registry.known_models(name))

    def refresh_all_models(self) -> Dict[str, int]:
        """Fetch every configured provider's live /models list (best
        effort) so conversations can use the provider's FULL model
        pool from the first message - not just the static catalog."""
        out: Dict[str, int] = {}
        for name in list((self.cfg.get("providers") or {}).keys()):
            try:
                out[name] = self.refresh_provider_models(name)
            except Exception:
                continue
        return out

    def test_models(self, name: str, limit: int = 0) -> Dict[str, Any]:
        """Ping every known model of a provider with a tiny prompt and
        rank them by result - explicit user action, each ping is a real
        (small) API call. Results feed registry ranking, so routing and
        failover start with the best-performing models."""
        try:
            p = self.get(name)
        except ProviderError as e:
            return {"ok": False, "message": str(e), "results": []}
        if name == "mock":
            return {"ok": True, "provider": "mock", "tested": 1, "total": 1,
                    "message": "Mock provider has a single offline model.",
                    "results": [{"model": "mock-1", "ok": True,
                                 "latency_ms": 0}],
                    "ranked": ["mock-1"]}
        if not p.configured:
            return {"ok": False,
                    "message": f"No API key configured for {name}.",
                    "results": []}
        # refresh the full live model list first (the cascade and this
        # sweep both work off static catalog + provider /models)
        try:
            models = p.list_models(timeout=15)
            if models:
                self.registry.refresh(name, models)
        except ProviderError:
            pass
        routing = self.cfg.get("routing", {}) or {}
        pool = self.registry.rank_models(
            name, capability="tools",
            prefer_free=bool(routing.get("prefer_free_models", True)))
        configured = (self.cfg.get("providers", {})
                      .get(name, {}) or {}).get("model")
        if configured:
            pool = [m for m in pool if m != configured]
            pool.insert(0, configured)
        total = len(pool)
        # sweep untested models first: each click progresses through
        # the whole pool instead of retesting the same leaders
        scored = self.registry.scores(name)
        untested = [m for m in pool if m not in scored]
        tested = [m for m in pool if m in scored]
        if configured and configured in untested:
            untested.remove(configured)
            untested.insert(0, configured)
        pool = untested + tested
        bound = int(limit) if limit and int(limit) > 0 else 50
        pool = pool[:bound]
        results: List[Dict[str, Any]] = []
        for m in pool:
            t0 = time.time()
            try:
                r = p.chat([{"role": "user",
                             "content": "Reply with exactly: pong"}],
                           model=m, max_tokens=8, temperature=0, timeout=25)
                lat = int((time.time() - t0) * 1000)
                self.registry.record_score(name, m, True, lat)
                results.append({"model": m, "ok": True, "latency_ms": lat,
                                "reply": (r.text or "").strip()[:60]})
            except ProviderError as e:
                lat = int((time.time() - t0) * 1000)
                self.registry.record_score(name, m, False, lat, str(e))
                results.append({"model": m, "ok": False, "latency_ms": lat,
                                "error": str(e)[:200], "status": e.status})
        ranked = [x["model"] for x in sorted(
            results, key=lambda x: (not x["ok"], x["latency_ms"]))]
        okn = sum(1 for x in results if x["ok"])
        note = f" (of {total} known)" if total > len(results) else ""
        return {"ok": okn > 0, "provider": name, "tested": len(results),
                "total": total, "truncated": total > len(results),
                "results": results, "ranked": ranked,
                "message": f"{okn}/{len(results)} model(s) replied{note}"}


def _key_hint(key: str) -> str:
    if not key:
        return ""
    return ("*" * 4 + key[-4:]) if len(key) > 8 else "****"


# ------------------------------------------------------------ module-level
_manager: Optional[AIProviderManager] = None


def get_manager(cfg: Optional[Dict[str, Any]] = None,
                refresh: bool = False) -> AIProviderManager:
    global _manager
    if _manager is None or refresh:
        _manager = AIProviderManager(cfg)
    elif cfg is not None:
        _manager.reload_config(cfg)
    return _manager
