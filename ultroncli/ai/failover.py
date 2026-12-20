"""FailoverManager - automatic provider switching without losing context.

Rules (per ULTRON spec + user cascade request):
  * try providers in the routed order; within a provider try ALL of its
    models (configured model first, then the capability registry list);
  * provider-wide failures (auth, DNS/connection, timeouts, no key)
    skip the rest of that provider's models immediately;
  * model-specific failures (404 unknown model, 400, 429, 5xx, invalid
    output) move to the next model of the same provider;
  * when a provider's models are exhausted, move to the next provider
    (gemini -> groq -> openrouter -> nvidia by default);
  * never infinite-retry: bounded by max_providers x max_models;
  * the original messages list is never mutated or truncated during
    failover - the user instruction always reaches the winning provider;
  * every attempt is recorded in the health monitor.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from ultroncli.ai.base import ProviderError
from ultroncli.ai.health import ProviderHealthMonitor
from ultroncli.ai.validator import ResponseValidator

# attempts = number of *distinct* providers tried before giving up
DEFAULT_MAX_PROVIDERS = 5
# models tried per provider before moving to the next provider
# (0 = every model the provider knows - the list itself is the bound)
DEFAULT_MAX_MODELS = 0

# messages that mean the whole provider is unreachable/forbidden
_PROVIDER_WIDE_PATTERNS = (
    "name or service not known", "nodename nor servname", "getaddrinfo",
    "connection refused", "connection reset", "network is unreachable",
    "no route to host", "temporary failure in name resolution",
    "certificate", "ssl", "proxy", "unauthorized", "invalid api key",
    "api key not", "permission denied", "no api key", "not configured",
    "timed out", "timeout", "read timed out",
)


def provider_wide_failure(status: int, message: str) -> bool:
    """True when trying this provider's other models is pointless."""
    if status in (401, 402, 403):
        return True   # auth / no credits / org restriction: account-wide
    m = (message or "").lower()
    return any(pat in m for pat in _PROVIDER_WIDE_PATTERNS)


# errors that mean THIS MODEL can never work (as opposed to the whole
# provider being down): without these the walk re-tries the same dead
# model on every attempt - the failure storm where one user message
# produced dozens of identical permanent errors.
_PERMANENT_MODEL_PATTERNS = (
    "requires terms acceptance",            # gated models (Orpheus TTS)
    "tool calling` is not supported",       # Groq: no tools on the model
    "tool calling is not supported",
    "does not exist or you do not have access",   # retired model id
    "only available through the interactions api",
    "degraded function",                    # NVIDIA: function disabled
    "not found for account",                # NVIDIA: model not enabled
    "is no longer available to new users",
    "no longer available",
    "end of life",
)


def model_permanent_failure(status: int, message: str) -> bool:
    """True when this specific model should be retired from the walk."""
    if status == 410:
        return True
    m = (message or "").lower()
    return any(pat in m for pat in _PERMANENT_MODEL_PATTERNS)


class FailoverManager:
    def __init__(self, manager: Any,                  # AIProviderManager
                 health: ProviderHealthMonitor,
                 validator: Optional[ResponseValidator] = None,
                 max_providers: int = DEFAULT_MAX_PROVIDERS,
                 max_models_per_provider: int = DEFAULT_MAX_MODELS):
        self.manager = manager
        self.health = health
        self.validator = validator or ResponseValidator()
        self.max_providers = max(1, int(max_providers))
        # 0 = every model of the provider (the catalog list is the bound)
        self.max_models_per_provider = max(0, int(max_models_per_provider))

    # ---------------------------------------------------------- sequences
    def _primary_for(self, provider: str,
                     model_by: Optional[Dict[str, str]]) -> Optional[str]:
        """The user's configured model for this provider - used for
        EVERY provider in the cascade, not just the routed lead."""
        if model_by and model_by.get(provider):
            return model_by[provider]
        try:
            pcfg = (self.manager.cfg.get("providers", {})
                    .get(provider, {}) or {})
            return pcfg.get("model") or None
        except Exception:
            return None

    def _model_sequence(self, provider: str, primary: Optional[str],
                        capability: str,
                        prefer_free: bool) -> List[Optional[str]]:
        """Configured model first, then every known model of this
        provider in best-first order (tested winners, free-first when
        preferred); bounded only when max_models_per_provider > 0."""
        seq: List[Optional[str]] = []
        reg = getattr(self.manager, "registry", None)
        ranked: List[str] = []
        dead: set = set()
        if reg is not None:
            try:
                ranked = list(reg.rank_models(provider, capability,
                                              prefer_free))
            except Exception:
                ranked = []
            try:
                dead = set(reg.dead_models(provider))
            except Exception:
                dead = set()
        # permanently-failed models are skipped entirely (they would
        # only repeat the same error)
        if primary and primary not in dead:
            seq.append(primary)
        for m in ranked:
            if m not in seq and m not in dead:
                seq.append(m)
        if not seq:
            # everything is retired-marked (or nothing ranked): fall
            # back to the full list - a stale mark beats no attempt
            if primary:
                seq.append(primary)
            for m in ranked:
                if m not in seq:
                    seq.append(m)
        if not seq:
            seq = [None]                  # provider's own default model
        cap = self.max_models_per_provider
        return seq[:cap] if cap and cap > 0 else seq

    def _mark_model_retired(self, provider: str,
                            model: Optional[str]) -> None:
        """Remember models the provider retired (HTTP 410 / 'no longer
        available') so later conversations deprioritize them instead of
        retrying every time."""
        if not model:
            return
        reg = getattr(self.manager, "registry", None)
        if reg is None:
            return
        try:
            reg.record_score(provider, model, False, 0, "retired")
        except Exception:
            pass

    @staticmethod
    def _next_provider(attempts: List[Tuple[str, Optional[str]]],
                       i: int) -> int:
        provider = attempts[i][0]
        for j in range(i + 1, len(attempts)):
            if attempts[j][0] != provider:
                return j
        return len(attempts)

    def _prefer_free(self) -> bool:
        try:
            return bool(self.manager.cfg.get("routing", {})
                        .get("prefer_free_models", True))
        except Exception:
            return True

    # -------------------------------------------------------------- stream
    def stream_with_failover(
        self,
        messages: List[Dict[str, Any]],
        candidates: List[str],
        tools: Optional[List[Dict[str, Any]]] = None,
        model_by_provider: Optional[Dict[str, str]] = None,
        capability: str = "tools",
        max_tokens: int = 4096,
        temperature: float = 0.4,
        timeout: float = 90.0,
        emit: Optional[Callable[[Dict[str, Any]], None]] = None,
        validate: bool = True,
        known_tools: Optional[set] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Yield stream events, switching models then providers on failure.

        Yields additionally: {"type":"failover", "from","to","reason"} and
        a final {"type":"end", ...} from the winning attempt (or a final
        {"type":"error", ...} when everything is exhausted).
        """
        emit = emit or (lambda e: None)
        tried: List[str] = []
        last_error = ""
        order = [c for c in dict.fromkeys(candidates) if c] or ["gemini"]
        order = order[: self.max_providers]
        prefer_free = self._prefer_free()

        # flat (provider, model) attempt list - all models per provider
        attempts: List[Tuple[str, Optional[str]]] = []
        for p in order:
            primary = self._primary_for(p, model_by_provider)
            for m in self._model_sequence(p, primary, capability,
                                          prefer_free):
                attempts.append((p, m))

        i = 0
        while i < len(attempts):
            provider, model = attempts[i]
            if provider not in tried:
                if not self.health.is_available(provider) and len(order) > 1 \
                        and provider != order[0]:
                    # skip known-sick providers unless it's our only hope
                    if any(p != provider and p not in tried for p in order):
                        i = self._next_provider(attempts, i)
                        continue
                tried.append(provider)
                if len(tried) > 1:
                    ev = {"type": "failover", "from": tried[-2],
                          "to": provider, "reason": last_error[:300],
                          "to_model": model}
                    emit(ev)
                    yield ev

            saw_end = False
            buffer_ok = True
            pending_text: List[str] = []
            provider_wide = False

            try:
                for ev in self.manager.stream_one(
                        messages, provider, tools=tools, model=model,
                        capability=capability, max_tokens=max_tokens,
                        temperature=temperature, timeout=timeout):
                    etype = ev.get("type")
                    if etype == "delta":
                        pending_text.append(ev.get("text", ""))
                        yield ev
                    elif etype == "end":
                        # validate before committing
                        if validate:
                            ok, why = self._validate_end(ev, pending_text,
                                                         known_tools)
                            if not ok:
                                last_error = f"invalid output: {why}"
                                self.health.record_error(provider, last_error)
                                buffer_ok = False
                                break
                        # health/usage already recorded by stream_one
                        ev["provider"] = provider
                        ev["attempts"] = list(tried)
                        saw_end = True
                        yield ev
                        return
                    elif etype == "error":
                        last_error = ev.get("message", "unknown error")
                        status = int(ev.get("status") or 0)
                        retry_after = ev.get("retry_after")
                        self.health.record_error(provider, last_error, status,
                                                 retry_after)
                        if model_permanent_failure(status, last_error):
                            self._mark_model_retired(provider, model)
                        provider_wide = provider_wide_failure(status,
                                                              last_error)
                        buffer_ok = False
                        break
                    else:
                        yield ev
            except ProviderError as e:
                last_error = str(e)
                self.health.record_error(provider, last_error, e.status)
                if model_permanent_failure(e.status, last_error):
                    self._mark_model_retired(provider, model)
                provider_wide = provider_wide_failure(e.status, last_error)
                buffer_ok = False

            if buffer_ok and saw_end:
                return
            if not buffer_ok:
                # provider-wide failure -> skip this provider's other
                # models; otherwise try the next model of THIS provider
                if provider_wide:
                    i = self._next_provider(attempts, i)
                else:
                    nxt = i + 1
                    if nxt < len(attempts) and attempts[nxt][0] == provider:
                        ev = {"type": "model_failover",
                              "provider": provider,
                              "from_model": attempts[i][1],
                              "to_model": attempts[nxt][1],
                              "reason": last_error[:300]}
                        emit(ev)
                        yield ev
                    i = nxt
                continue
            i += 1

        yield {"type": "error",
               "message": (f"All providers failed after {len(tried)} "
                           f"attempt(s) ({', '.join(tried)}). "
                           f"Last error: {last_error}"),
               "provider": "", "attempts": tried, "retryable": True}

    def _validate_end(self, end_ev: Dict[str, Any], text_parts: List[str],
                      known_tools: Optional[set]) -> tuple:
        tool_calls = end_ev.get("tool_calls") or []
        if tool_calls:
            return self.validator.validate_tool_calls(tool_calls, known_tools)
        text = "".join(text_parts)
        return self.validator.validate_text(text, min_len=1)

    # ----------------------------------------------------------- one-shot
    def complete_with_failover(
        self,
        messages: List[Dict[str, Any]],
        candidates: List[str],
        tools: Optional[List[Dict[str, Any]]] = None,
        model_by_provider: Optional[Dict[str, str]] = None,
        capability: str = "tools",
        max_tokens: int = 2000,
        temperature: float = 0.3,
        json_mode: bool = False,
        timeout: float = 90.0,
        known_tools: Optional[set] = None,
    ) -> Any:
        """Blocking variant; raises ProviderError when all candidates fail."""
        from ultroncli.ai.base import CompletionResult
        tried: List[str] = []
        last_error = ""
        order = [c for c in dict.fromkeys(candidates) if c] or ["gemini"]
        order = order[: self.max_providers]
        prefer_free = self._prefer_free()

        attempts: List[Tuple[str, Optional[str]]] = []
        for p in order:
            primary = self._primary_for(p, model_by_provider)
            for m in self._model_sequence(p, primary, capability,
                                          prefer_free):
                attempts.append((p, m))

        i = 0
        while i < len(attempts):
            provider, model = attempts[i]
            if provider not in tried:
                tried.append(provider)
            try:
                result = self.manager.complete_one(
                    messages, provider, tools=tools, model=model,
                    capability=capability, max_tokens=max_tokens,
                    temperature=temperature, json_mode=json_mode,
                    timeout=timeout)
                ok, why = self.validator.validate_completion(
                    result, known_tools, require_json=json_mode)
                if not ok:
                    last_error = f"invalid output: {why}"
                    self.health.record_error(provider, last_error)
                    i += 1
                    continue
                result.raw = dict(result.raw or {})
                result.raw["attempts"] = list(tried)
                return result
            except ProviderError as e:
                last_error = str(e)
                self.health.record_error(provider, last_error, e.status)
                if model_permanent_failure(e.status, last_error):
                    self._mark_model_retired(provider, model)
                if provider_wide_failure(e.status, last_error):
                    i = self._next_provider(attempts, i)
                else:
                    i += 1
                continue
        raise ProviderError(
            f"All providers failed ({', '.join(tried)}): {last_error}",
            provider=tried[-1] if tried else "")
