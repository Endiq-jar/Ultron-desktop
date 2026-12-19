"""Backward-compatible provider API (kept so agent/learner/modules work
unchanged). All real logic now lives in ``ultroncli.ai`` - the five
providers, intelligent router, failover, parallel engine and telemetry.

New code should use ``ultroncli.ai.get_manager()`` directly.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterator, List, Optional

from ultroncli.ai.base import ProviderError  # re-export  # noqa: F401
from ultroncli.ai.manager import get_manager
from ultroncli.config import load_config

# legacy alias used by older code
ProviderError = ProviderError


def active_provider_name(cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg or load_config()
    if os.environ.get("ULTRON_MOCK") == "1":
        return "mock"
    name = (cfg.get("provider") or "gemini").lower()
    return name if name in cfg.get("providers", {}) else "gemini"


def provider_settings(name: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = cfg or load_config()
    prov = dict(cfg.get("providers", {}).get(name, {}))
    prov.setdefault("base_url", "")
    prov.setdefault("model", "")
    prov.setdefault("api_key", "")
    prov.setdefault("label", name)
    prov["name"] = name
    return prov


def describe_providers(cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Provider cards for the settings UI (keys masked)."""
    cfg = cfg or load_config()
    out = []
    for name, p in cfg.get("providers", {}).items():
        key = p.get("api_key", "")
        out.append({
            "name": name,
            "label": p.get("label", name),
            "base_url": p.get("base_url", ""),
            "model": p.get("model", ""),
            "api_key_set": bool(key),
            "api_key_hint": ("*" * 4 + key[-4:]) if len(key) > 4 else "",
        })
    return out


def chat_stream(messages: List[Dict[str, Any]],
                tools: Optional[List[Dict[str, Any]]] = None,
                cfg: Optional[Dict[str, Any]] = None,
                provider: Optional[str] = None,
                max_tokens: Optional[int] = None,
                temperature: float = 0.4) -> Iterator[Dict[str, Any]]:
    """Stream a completion with routing + automatic failover.

    Events: {"type":"delta"} / {"type":"end", tool_calls} /
            {"type":"error"} plus route/failover/usage extras.
    """
    mgr = get_manager(cfg or load_config())
    # provider="" -> automatic routing + failover; provider="x" -> pinned
    manual = provider or ""
    yield from mgr.stream(
        messages, tools=tools, provider=manual,
        capability="tools",
        max_tokens=int(max_tokens or (cfg or load_config())
                       .get("agent", {}).get("max_tokens", 4096)),
        temperature=temperature,
        known_tools={t["function"]["name"] for t in (tools or [])},
    )


def chat_once(messages: List[Dict[str, Any]],
              cfg: Optional[Dict[str, Any]] = None,
              provider: Optional[str] = None,
              max_tokens: int = 1500,
              temperature: float = 0.3,
              json_mode: bool = False) -> str:
    """One-shot completion (routing + failover) -> text."""
    mgr = get_manager(cfg or load_config())
    result = mgr.complete(
        messages, provider=provider or "", capability="tools",
        max_tokens=max_tokens, temperature=temperature,
        json_mode=json_mode, timeout=120.0)
    return result.text


def test_provider(name: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    mgr = get_manager(cfg or load_config())
    return mgr.test_provider(name)


def parallel_compare(messages: List[Dict[str, Any]],
                     providers: Optional[List[str]] = None,
                     cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Optional parallel multi-provider comparison (Part 2)."""
    mgr = get_manager(cfg or load_config())
    return mgr.parallel_compare(messages, providers=providers)
