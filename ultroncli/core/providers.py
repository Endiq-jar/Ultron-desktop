"""LLM providers for UltronCLI.

All four real providers speak the OpenAI-compatible chat-completions
protocol, so one streaming client covers them:

  gemini     https://generativelanguage.googleapis.com/v1beta/openai
  groq       https://api.groq.com/openai/v1
  openrouter https://openrouter.ai/api/v1
  arena      https://api.arena.ai/v1            (model: arena-auto)

A ``mock`` provider is included for offline testing of the agent loop.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

from ultroncli.config import load_config


class ProviderError(RuntimeError):
    """Raised when a provider rejects a request or is misconfigured."""


def active_provider_name(cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg or load_config()
    name = (cfg.get("provider") or "gemini").lower()
    if os.environ.get("ULTRON_MOCK") == "1":
        return "mock"
    return name if name in cfg.get("providers", {}) else "gemini"


def provider_settings(name: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = cfg or load_config()
    prov = dict(cfg.get("providers", {}).get(name, {}))
    prov.setdefault("base_url", "")
    prov.setdefault("model", "")
    prov.setdefault("api_key", "")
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


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------

def _headers(prov: Dict[str, Any]) -> Dict[str, str]:
    h = {"Content-Type": "application/json"}
    key = prov.get("api_key", "")
    if key and prov.get("name") != "mock":
        h["Authorization"] = f"Bearer {key}"
    return h


def _endpoint(prov: Dict[str, Any]) -> str:
    base = (prov.get("base_url") or "").rstrip("/")
    if not base:
        raise ProviderError(f"Provider '{prov.get('name')}' has no base_url configured.")
    return base + "/chat/completions"


def _http_error_body(err: urllib.error.HTTPError) -> str:
    try:
        body = err.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
            body = parsed.get("error", {}).get("message") or body
        except Exception:
            pass
        return body[:800]
    except Exception:
        return str(err)


def _post(url: str, payload: Dict[str, Any], headers: Dict[str, str],
          timeout: float = 120.0, stream: bool = False):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise ProviderError(f"HTTP {e.code}: {_http_error_body(e)}") from e
    except urllib.error.URLError as e:
        raise ProviderError(f"Network error reaching {url}: {e.reason}") from e
    if not stream:
        with resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    return resp


# --------------------------------------------------------------------------
# Streaming chat with tool calls
# --------------------------------------------------------------------------

def chat_stream(messages: List[Dict[str, Any]],
                tools: Optional[List[Dict[str, Any]]] = None,
                cfg: Optional[Dict[str, Any]] = None,
                provider: Optional[str] = None,
                max_tokens: Optional[int] = None,
                temperature: float = 0.4) -> Iterator[Dict[str, Any]]:
    """Yield events from a chat completion.

    Events:
      {"type": "delta", "text": str}                    - streamed text
      {"type": "end", "finish": str|None, "tool_calls": [...]}
      {"type": "error", "message": str}                 - then stops
    """
    cfg = cfg or load_config()
    name = provider or active_provider_name(cfg)
    prov = provider_settings(name, cfg)
    prov["name"] = name

    if name == "mock":
        yield from _mock_stream(messages, tools)
        return

    if not prov.get("api_key"):
        yield {"type": "error", "message": (
            f"No API key configured for '{name}'. Open Settings in the chat UI, "
            f"paste your {prov.get('label', name)} API key and save - or set "
            f"the environment variable (see .env.example).")}
        return

    payload: Dict[str, Any] = {
        "model": prov.get("model") or "gpt-4o-mini",
        "messages": messages,
        "stream": True,
        "temperature": temperature,
        "max_tokens": int(max_tokens or cfg.get("agent", {}).get("max_tokens", 4096)),
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    try:
        resp = _post(_endpoint(prov), payload, _headers(prov), stream=True)
    except ProviderError as e:
        yield {"type": "error", "message": str(e)}
        return

    tool_acc: Dict[int, Dict[str, str]] = {}
    finish: Optional[str] = None
    got_any = False

    with resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except Exception:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}
            text = delta.get("content")
            if text:
                got_any = True
                yield {"type": "delta", "text": text}
            for tc in delta.get("tool_calls") or []:
                got_any = True
                idx = tc.get("index", len(tool_acc))
                acc = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    acc["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    acc["name"] += fn["name"]
                if fn.get("arguments"):
                    acc["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                finish = choice["finish_reason"]

    if not got_any and not tool_acc:
        yield {"type": "error", "message": "Provider returned an empty response."}
        return

    tool_calls = []
    for idx in sorted(tool_acc):
        acc = tool_acc[idx]
        args = acc["arguments"] or "{}"
        try:
            json.loads(args)
        except Exception:
            args = "{}"
        tool_calls.append({
            "id": acc["id"] or f"call_{idx}",
            "type": "function",
            "function": {"name": acc["name"], "arguments": args},
        })
    yield {"type": "end", "finish": finish, "tool_calls": tool_calls}


def chat_once(messages: List[Dict[str, Any]],
              cfg: Optional[Dict[str, Any]] = None,
              provider: Optional[str] = None,
              max_tokens: int = 1500,
              temperature: float = 0.3,
              json_mode: bool = False) -> str:
    """One-shot non-streaming completion (used by the learning loop)."""
    cfg = cfg or load_config()
    name = provider or active_provider_name(cfg)
    prov = provider_settings(name, cfg)
    prov["name"] = name

    if name == "mock":
        return _mock_once(messages, json_mode)

    if not prov.get("api_key"):
        raise ProviderError(
            f"No API key configured for '{name}'. Set it in the app's "
            f"Settings or via environment variable.")

    payload: Dict[str, Any] = {
        "model": prov.get("model") or "gpt-4o-mini",
        "messages": messages,
        "stream": False,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        data = _post(_endpoint(prov), payload, _headers(prov), stream=False)
    except ProviderError:
        if json_mode:
            # some providers reject response_format - retry plainly
            payload.pop("response_format", None)
            data = _post(_endpoint(prov), payload, _headers(prov), stream=False)
        else:
            raise
    try:
        return data["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError) as e:
        raise ProviderError(f"Unexpected provider response: {e}") from e


def test_provider(name: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Tiny ping used by the Settings 'Test' button."""
    try:
        if name == "mock":
            return {"ok": True, "message": "Mock provider always works offline."}
        prov = provider_settings(name, cfg)
        if not prov.get("api_key"):
            return {"ok": False, "message": f"No API key configured for {name}."}
        text = chat_once(
            [{"role": "user", "content": "Reply with exactly: pong"}],
            cfg=cfg, provider=name, max_tokens=16, temperature=0,
        )
        return {"ok": True, "message": f"{name} replied: {text.strip()[:80]}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


# --------------------------------------------------------------------------
# Mock provider (offline agent-loop testing)
# --------------------------------------------------------------------------

def _mock_stream(messages, tools):
    text, tool_calls = _mock_reply(messages, tools)
    if text:
        # stream in two chunks to exercise the delta path
        half = max(1, len(text) // 2)
        yield {"type": "delta", "text": text[:half]}
        yield {"type": "delta", "text": text[half:]}
    yield {"type": "end", "finish": "tool_calls" if tool_calls else "stop",
           "tool_calls": tool_calls}


def _mock_once(messages, json_mode=False):
    text, tool_calls = _mock_reply(messages, None)
    if json_mode and not text.startswith("{"):
        return json.dumps({"skills": [], "facts": [], "summary": text or "ok"})
    return text or "ok"


def _mock_reply(messages, tools):
    """Deterministic scripted behaviour for tests.

    1st call  -> list UData (tool call)
    2nd call  -> write a note file (tool call)
    3rd+ call -> final answer
    """
    tool_results = [m for m in messages if m.get("role") == "tool"]
    has_write = any("note.txt" in (m.get("content") or "") for m in tool_results)

    if not tool_results and tools and any(t["function"]["name"] == "list_dir" for t in tools):
        from ultroncli.config import udata_path
        return "", [{
            "id": "call_mock_1", "type": "function",
            "function": {"name": "list_dir", "arguments": json.dumps({"path": str(udata_path("_").parent)})},
        }]
    if not has_write and tool_results and tools and any(
            t["function"]["name"] == "write_file" for t in tools):
        from ultroncli.config import udata_path
        return "", [{
            "id": "call_mock_2", "type": "function",
            "function": {"name": "write_file", "arguments": json.dumps({
                "path": str(udata_path("cache", "note.txt")),
                "content": "written by mock provider",
            })},
        }]
    if tool_results:
        return ("Done. I listed the UData folder and wrote UData/cache/note.txt. "
                "Self-learning check: nothing durable to persist from this run."), []
    return ("Hello! I am UltronCLI (mock provider). Set a real API key in "
            "Settings to start doing things."), []
