"""FailoverManager - automatic provider switching without losing context.

Rules (per ULTRON spec):
  * try the routed provider; on error/timeout/invalid output switch to
    the next compatible candidate;
  * never infinite-retry: bounded attempts across distinct providers;
  * the original messages list is never mutated or truncated during
    failover - the user instruction always reaches the winning provider;
  * every attempt is recorded in the health monitor.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from ultroncli.ai.base import ProviderError
from ultroncli.ai.health import ProviderHealthMonitor
from ultroncli.ai.validator import ResponseValidator

# attempts = number of *distinct* providers tried before giving up
DEFAULT_MAX_PROVIDERS = 3


class FailoverManager:
    def __init__(self, manager: Any,                  # AIProviderManager
                 health: ProviderHealthMonitor,
                 validator: Optional[ResponseValidator] = None,
                 max_providers: int = DEFAULT_MAX_PROVIDERS):
        self.manager = manager
        self.health = health
        self.validator = validator or ResponseValidator()
        self.max_providers = max(1, int(max_providers))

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
        """Yield stream events, switching providers on failure.

        Yields additionally: {"type":"failover", "from","to","reason"} and
        a final {"type":"end", ...} from the winning provider (or a final
        {"type":"error", ...} when all candidates are exhausted).
        """
        emit = emit or (lambda e: None)
        tried: List[str] = []
        last_error = ""
        order = [c for c in dict.fromkeys(candidates) if c] or ["gemini"]

        for provider in order[: self.max_providers]:
            if provider in tried:
                continue
            if not self.health.is_available(provider) and len(order) > 1 \
                    and provider != order[0]:
                # skip known-sick providers unless it's our only hope
                if any(p not in tried for p in order if p != provider):
                    continue
            tried.append(provider)

            if tried and len(tried) > 1:
                ev = {"type": "failover", "from": tried[-2], "to": provider,
                      "reason": last_error[:300]}
                emit(ev)
                yield ev

            model = (model_by_provider or {}).get(provider)
            t0 = time.time()
            saw_end = False
            buffer_ok = True
            pending_text: List[str] = []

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
                        buffer_ok = False
                        break
                    else:
                        yield ev
            except ProviderError as e:
                last_error = str(e)
                self.health.record_error(provider, last_error, e.status)
                buffer_ok = False

            if buffer_ok and saw_end:
                return
            # validation failure or stream error -> try next provider
            if not buffer_ok:
                continue

        yield {"type": "error",
               "message": (f"All providers failed after {len(tried)} attempt(s) "
                           f"({', '.join(tried)}). Last error: {last_error}"),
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
        for provider in order[: self.max_providers]:
            if provider in tried:
                continue
            tried.append(provider)
            try:
                model = (model_by_provider or {}).get(provider)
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
                    continue
                result.raw = dict(result.raw or {})
                result.raw["attempts"] = list(tried)
                return result
            except ProviderError as e:
                last_error = str(e)
                self.health.record_error(provider, last_error, e.status)
                continue
        raise ProviderError(
            f"All providers failed ({', '.join(tried)}): {last_error}",
            provider=tried[-1] if tried else "")
