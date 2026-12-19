"""ProviderHealthMonitor + QuotaTracker + TokenUsageTracker + latency history.

File-backed (UData/cache/provider_health.json + UData/logs/usage.jsonl) so
state survives restarts. Every real API call updates it; the router reads
it for failover decisions and the UI renders it.
"""

from __future__ import annotations

import json
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

from ultroncli.config import read_json, udata_path, write_json

MAX_ERRORS_BEFORE_UNHEALTHY = 3
HEALTHY_AFTER_OK = 1          # one success restores health
LATENCY_WINDOW = 50


class HealthState:
    def __init__(self, provider: str):
        self.provider = provider
        self.consecutive_errors = 0
        self.total_errors = 0
        self.total_calls = 0
        self.total_ok = 0
        self.last_error = ""
        self.last_error_ts = 0.0
        self.last_ok_ts = 0.0
        self.last_status = 0
        self.latencies: Deque[int] = deque(maxlen=LATENCY_WINDOW)
        self.tokens_prompt = 0
        self.tokens_completion = 0
        self.quota_remaining: Optional[int] = None
        self.quota_limit: Optional[int] = None
        self.quota_reset_ts: Optional[float] = None
        self.quota_exhausted_until: Optional[float] = None

    @property
    def healthy(self) -> bool:
        if self.quota_exhausted_until and time.time() < self.quota_exhausted_until:
            return False
        return self.consecutive_errors < MAX_ERRORS_BEFORE_UNHEALTHY

    @property
    def avg_latency_ms(self) -> Optional[int]:
        return int(sum(self.latencies) / len(self.latencies)) if self.latencies else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider, "healthy": self.healthy,
            "consecutive_errors": self.consecutive_errors,
            "total_calls": self.total_calls, "total_ok": self.total_ok,
            "total_errors": self.total_errors,
            "last_error": self.last_error,
            "last_error_ts": self.last_error_ts,
            "last_ok_ts": self.last_ok_ts,
            "avg_latency_ms": self.avg_latency_ms,
            "last_latency_ms": self.latencies[-1] if self.latencies else None,
            "tokens_prompt": self.tokens_prompt,
            "tokens_completion": self.tokens_completion,
            "tokens_total": self.tokens_prompt + self.tokens_completion,
            "quota_remaining": self.quota_remaining,
            "quota_limit": self.quota_limit,
            "quota_reset_ts": self.quota_reset_ts,
            "quota_exhausted_until": self.quota_exhausted_until,
        }

    def load(self, d: Dict[str, Any]) -> None:
        self.consecutive_errors = int(d.get("consecutive_errors", 0))
        self.total_errors = int(d.get("total_errors", 0))
        self.total_calls = int(d.get("total_calls", 0))
        self.total_ok = int(d.get("total_ok", 0))
        self.last_error = d.get("last_error", "")
        self.last_error_ts = float(d.get("last_error_ts", 0))
        self.last_ok_ts = float(d.get("last_ok_ts", 0))
        self.last_status = int(d.get("last_status", 0))
        self.latencies = deque(d.get("latencies", [])[-LATENCY_WINDOW:],
                               maxlen=LATENCY_WINDOW)
        self.tokens_prompt = int(d.get("tokens_prompt", 0))
        self.tokens_completion = int(d.get("tokens_completion", 0))
        self.quota_remaining = d.get("quota_remaining")
        self.quota_limit = d.get("quota_limit")
        self.quota_reset_ts = d.get("quota_reset_ts")
        self.quota_exhausted_until = d.get("quota_exhausted_until")

    def dump(self) -> Dict[str, Any]:
        d = self.to_dict()
        d["latencies"] = list(self.latencies)
        return d


class ProviderHealthMonitor:
    """Tracks per-provider health, latency and token usage."""

    def __init__(self):
        self._path = udata_path("cache", "provider_health.json")
        self._states: Dict[str, HealthState] = {}
        self._load()

    def _load(self) -> None:
        data = read_json(self._path, None)
        if isinstance(data, dict):
            for name, d in data.items():
                st = HealthState(name)
                st.load(d)
                self._states[name] = st

    def _save(self) -> None:
        try:
            write_json(self._path,
                       {n: s.dump() for n, s in self._states.items()})
        except Exception:
            pass

    def state(self, provider: str) -> HealthState:
        if provider not in self._states:
            self._states[provider] = HealthState(provider)
        return self._states[provider]

    # ------------------------------------------------------------- updates
    def record_ok(self, provider: str, latency_ms: int,
                  usage: Optional[Dict[str, int]] = None,
                  headers: Optional[Dict[str, str]] = None) -> None:
        st = self.state(provider)
        st.total_calls += 1
        st.total_ok += 1
        st.consecutive_errors = 0
        st.last_ok_ts = time.time()
        st.latencies.append(max(0, int(latency_ms)))
        if usage:
            st.tokens_prompt += int(usage.get("prompt_tokens") or 0)
            st.tokens_completion += int(usage.get("completion_tokens") or 0)
        if headers:
            self._apply_quota_headers(st, headers)
        self._save()

    def record_error(self, provider: str, message: str, status: int = 0,
                     retry_after: Optional[float] = None) -> None:
        st = self.state(provider)
        st.total_calls += 1
        st.total_errors += 1
        st.consecutive_errors += 1
        st.last_error = message[:500]
        st.last_error_ts = time.time()
        st.last_status = status
        if status == 429 or "rate limit" in message.lower():
            wait = retry_after or 60.0
            st.quota_exhausted_until = time.time() + wait
            st.quota_remaining = 0
        self._save()

    def mark_unhealthy(self, provider: str, seconds: float) -> None:
        st = self.state(provider)
        st.quota_exhausted_until = time.time() + seconds
        self._save()

    def _apply_quota_headers(self, st: HealthState,
                             headers: Dict[str, str]) -> None:
        lower = {k.lower(): v for k, v in headers.items()}
        for key in ("x-ratelimit-remaining", "ratelimit-remaining"):
            if key in lower:
                try:
                    st.quota_remaining = int(float(lower[key]))
                except Exception:
                    pass
        for key in ("x-ratelimit-limit", "ratelimit-limit"):
            if key in lower:
                try:
                    st.quota_limit = int(float(lower[key]))
                except Exception:
                    pass
        if st.quota_remaining == 0:
            st.quota_exhausted_until = time.time() + 60

    # ------------------------------------------------------------- queries
    def healthy_providers(self, configured: List[str]) -> List[str]:
        return [p for p in configured if self.state(p).healthy]

    def is_available(self, provider: str) -> bool:
        return self.state(provider).healthy

    def snapshot(self) -> Dict[str, Any]:
        return {n: s.to_dict() for n, s in self._states.items()}

    def errors(self, limit: int = 20) -> List[Dict[str, Any]]:
        out = []
        for name, st in sorted(self._states.items(),
                               key=lambda kv: kv[1].last_error_ts, reverse=True):
            if st.last_error:
                out.append({"provider": name, "error": st.last_error,
                            "ts": st.last_error_ts,
                            "status": st.last_status})
            if len(out) >= limit:
                break
        return out


class QuotaTracker:
    """Daily token budget (cost protection) across all providers."""

    def __init__(self):
        self._path = udata_path("cache", "quota_tracker.json")
        data = read_json(self._path, None)
        self.day = time.strftime("%Y-%m-%d")
        self.tokens_today = int((data or {}).get("tokens_today", 0))
        if (data or {}).get("day") != self.day:
            self.tokens_today = 0
        self.per_provider = (data or {}).get("per_provider", {})

    def _save(self) -> None:
        try:
            write_json(self._path, {"day": self.day,
                                    "tokens_today": self.tokens_today,
                                    "per_provider": self.per_provider})
        except Exception:
            pass

    def _roll(self) -> None:
        if time.strftime("%Y-%m-%d") != self.day:
            self.day = time.strftime("%Y-%m-%d")
            self.tokens_today = 0
            self.per_provider = {}

    def add(self, provider: str, tokens: int) -> None:
        self._roll()
        self.tokens_today += max(0, int(tokens))
        self.per_provider[provider] = int(
            self.per_provider.get(provider, 0)) + max(0, int(tokens))
        self._save()

    def remaining(self, budget: int) -> Optional[int]:
        """Tokens left in the daily budget (None = unlimited)."""
        if not budget or budget <= 0:
            return None
        self._roll()
        return max(0, budget - self.tokens_today)

    def can_spend(self, budget: int, estimate: int = 2000) -> bool:
        left = self.remaining(budget)
        if left is None:
            return True
        return left >= min(estimate, 1)

    def snapshot(self, budget: int = 0) -> Dict[str, Any]:
        self._roll()
        return {"day": self.day, "tokens_today": self.tokens_today,
                "budget": budget or None,
                "remaining": self.remaining(budget),
                "per_provider": self.per_provider}


class TokenUsageTracker:
    """Appends every call to UData/logs/usage.jsonl for auditing."""

    def __init__(self):
        self._path = udata_path("logs", "usage.jsonl")

    def record(self, provider: str, model: str, usage: Dict[str, int],
               latency_ms: int, ok: bool = True, purpose: str = "chat") -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                     "provider": provider, "model": model,
                     "usage": usage, "latency_ms": latency_ms,
                     "ok": ok, "purpose": purpose}
            with open(self._path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def tail(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                lines = fh.readlines()
            out = []
            for line in lines[-limit:]:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
            return out
        except FileNotFoundError:
            return []
