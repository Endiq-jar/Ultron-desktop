"""Provider base layer for UltronCLI's multi-AI intelligence system.

Every provider speaks HTTP with a real API; nothing here fabricates
responses. OpenAI-compatible providers share ``OpenAICompatProvider``;
capabilities are declared per provider so the router only sends work to
models that can actually handle it (tools, vision, free tier, ...).
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional

# Capabilities
CAP_TOOLS = "tools"          # function / tool calling
CAP_VISION = "vision"        # image understanding
CAP_STREAM = "stream"        # SSE streaming
CAP_FREE = "free_models"     # offers free-tier models
CAP_TRANSCRIBE = "transcribe"  # speech-to-text capable models


class ProviderError(RuntimeError):
    """A provider rejected a request, timed out or is misconfigured."""

    def __init__(self, message: str, provider: str = "", status: int = 0,
                 retryable: bool = False):
        super().__init__(message)
        self.provider = provider
        self.status = status
        self.retryable = retryable


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_api(cls, data: Optional[Dict[str, Any]]) -> "Usage":
        u = (data or {}).get("usage") or {}
        return cls(
            prompt_tokens=int(u.get("prompt_tokens") or 0),
            completion_tokens=int(u.get("completion_tokens") or 0),
            total_tokens=int(u.get("total_tokens") or
                            ((u.get("prompt_tokens") or 0) +
                             (u.get("completion_tokens") or 0))),
        )

    def to_dict(self) -> Dict[str, int]:
        return {"prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens}


@dataclass
class CompletionResult:
    """One complete (non-streaming) chat result."""
    text: str
    provider: str
    model: str
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    finish: str = ""
    usage: Usage = field(default_factory=Usage)
    latency_ms: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)


class ProviderBase:
    """Interface every provider implements."""

    name: str = ""
    label: str = ""
    default_base_url: str = ""
    default_model: str = ""
    capabilities: set = set()

    def __init__(self, api_key: str = "", base_url: str = "",
                 model: str = "", cfg: Optional[Dict[str, Any]] = None):
        self.api_key = api_key or ""
        self.base_url = (base_url or self.default_base_url).rstrip("/")
        self.model = model or self.default_model
        self.cfg = cfg or {}

    # -- helpers ----------------------------------------------------------
    @property
    def configured(self) -> bool:
        return bool(self.api_key or self.name == "mock")

    def endpoint(self, path: str = "/chat/completions") -> str:
        if not self.base_url:
            raise ProviderError(f"Provider '{self.name}' has no base_url "
                                f"configured.", provider=self.name)
        return self.base_url + path

    def headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json",
             # Cloudflare 1010-bans urllib's default Python UA (Groq
             # sits behind it) - send a normal client signature
             "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; "
                            "rv:131.0) Gecko/20100101 Firefox/131.0 "
                            "UltronCLI/1.0")}
        if self.api_key and self.name != "mock":
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    # -- API --------------------------------------------------------------
    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             model: Optional[str] = None, max_tokens: int = 4096,
             temperature: float = 0.4, json_mode: bool = False,
             timeout: float = 120.0) -> CompletionResult:
        """Blocking completion. Raises ProviderError on failure."""
        raise NotImplementedError

    def stream(self, messages: List[Dict[str, Any]],
               tools: Optional[List[Dict[str, Any]]] = None,
               model: Optional[str] = None, max_tokens: int = 4096,
               temperature: float = 0.4,
               timeout: float = 180.0) -> Iterator[Dict[str, Any]]:
        """Yield delta/end/error events (same shape the agent loop uses)."""
        raise NotImplementedError

    def list_models(self, timeout: float = 15.0) -> List[Dict[str, Any]]:
        """GET {base}/models - real model list from the provider."""
        try:
            data = self._get_json("/models", timeout=timeout)
        except ProviderError:
            return []
        out = []
        for m in data.get("data", []) if isinstance(data, dict) else []:
            mid = m.get("id") if isinstance(m, dict) else None
            if not mid:
                continue
            # keep chat models only - embeddings/rerankers/TTS/etc.
            # would waste failover attempts in a conversation
            if _NON_CHAT_RE.search(mid):
                continue
            out.append({"id": mid, "owned_by": m.get("owned_by", "")})
        return out

    def health_check(self, timeout: float = 15.0) -> Dict[str, Any]:
        """Real ping: tiny completion (or /models when no key)."""
        t0 = time.time()
        try:
            if not self.configured:
                return {"ok": False, "provider": self.name,
                        "latency_ms": 0,
                        "error": "No API key configured."}
            self.chat([{"role": "user", "content": "ping"}],
                      max_tokens=8, temperature=0, timeout=timeout)
            return {"ok": True, "provider": self.name,
                    "latency_ms": int((time.time() - t0) * 1000), "error": ""}
        except ProviderError as e:
            return {"ok": False, "provider": self.name,
                    "latency_ms": int((time.time() - t0) * 1000),
                    "error": str(e)}

    # -- HTTP -------------------------------------------------------------
    def _request(self, path: str, payload: Dict[str, Any],
                 timeout: float = 120.0, stream: bool = False):
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.endpoint(path), data=body,
                                     headers=self.headers(), method="POST")
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            detail = _http_detail(e)
            retryable = e.code in (408, 429, 500, 502, 503, 504, 529)
            raise ProviderError(f"HTTP {e.code}: {detail}", provider=self.name,
                                status=e.code, retryable=retryable) from e
        except urllib.error.URLError as e:
            raise ProviderError(f"Network error: {e.reason}",
                                provider=self.name, retryable=True) from e
        except TimeoutError as e:
            raise ProviderError(f"Timeout after {timeout}s",
                                provider=self.name, retryable=True) from e

    def _get_json(self, path: str, timeout: float = 15.0) -> Dict[str, Any]:
        req = urllib.request.Request(self.endpoint(path), headers=self.headers())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise ProviderError(f"HTTP {e.code}: {_http_detail(e)}",
                                provider=self.name, status=e.code) from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise ProviderError(f"Network error: {e}",
                                provider=self.name, retryable=True) from e

    def _post_json(self, path: str, payload: Dict[str, Any],
                   timeout: float = 120.0) -> Dict[str, Any]:
        with self._request(path, payload, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception as e:
            # gateway returned non-JSON (HTML error page, truncation, ...)
            head = raw[:200].replace("\n", " ")
            raise ProviderError(
                f"Malformed JSON response ({e}): {head}",
                provider=self.name, retryable=True) from e


_NON_CHAT_RE = re.compile(
    # generic non-chat services
    r"embed|rerank|whisper|transcribe|tts|orpheus|lyria|music|moderation|"
    r"reward|parse|prompt-guard|guard-|score|safety|"
    # gemini live/audio-only (WebSocket bidiGenerateContent only)
    r"native-audio|[-_]live([-_.]|$)|live-translate|"
    # gemini models that are not plain generateContent chat
    r"antigravity|deep-research|robotics|computer-use|decision|"
    r"aqa|nano-banana|-image|"
    # nvidia catalogue junk: code-completion / NER / PII classifiers
    r"starcoder|gliner|pii", re.I)


# ------------------------------------------------------- thought signatures
# Google's OpenAI-compatible endpoint attaches an opaque per-tool-call
# token (extra_content.google.thought_signature) and REJECTS any replayed
# functionCall part without one: HTTP 400 "Function call is missing a
# thought_signature in functionCall parts". Signatures must survive
# streaming capture, history persistence, and cross-model failover.
_GOOGLE_SENTINEL = "skip_thought_signature_validator"


def _sig_of(tc: Any) -> str:
    """Read a thought signature from any known wire location."""
    if not isinstance(tc, dict):
        return ""
    sig = tc.get("thought_signature") or ""
    if not sig:
        try:
            sig = ((tc.get("extra_content") or {}).get("google")
                   or {}).get("thought_signature") or ""
        except Exception:
            sig = ""
    if not sig:
        sig = (tc.get("function") or {}).get("thought_signature") or ""
    return str(sig)


def _google_signed(msg: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure every assistant tool call carries a thought signature.

    Real signatures are normalized into the location Google reads
    (extra_content.google.thought_signature). Unsigned parts - e.g. a
    tool call produced by another provider/model before a failover
    landed on Gemini - get Google's documented sentinel, which the
    validator accepts in place of a real signature. Only Gemini's own
    provider applies this; other endpoints never see the extra field.
    """
    tcs = msg.get("tool_calls")
    if msg.get("role") != "assistant" or not tcs:
        return msg
    out: List[Any] = []
    changed = False
    for tc in tcs:
        if not isinstance(tc, dict):
            out.append(tc)
            continue
        want = _sig_of(tc) or _GOOGLE_SENTINEL
        ec = dict(tc.get("extra_content") or {})
        g = ec.get("google") or {}
        if not isinstance(g, dict):
            g = {}
        if g.get("thought_signature") != want:
            ec["google"] = {**g, "thought_signature": want}
            tc = dict(tc)
            tc["extra_content"] = ec
            changed = True
        out.append(tc)
    if not changed:
        return msg
    m = dict(msg)
    m["tool_calls"] = out
    return m


def _http_detail(err: urllib.error.HTTPError) -> str:
    try:
        raw = err.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
            for k in ("error", "message"):
                if isinstance(parsed.get(k), dict) and parsed[k].get("message"):
                    return parsed[k]["message"][:500]
                if isinstance(parsed.get(k), str):
                    return parsed[k][:500]
            if isinstance(parsed.get("message"), str):
                return parsed["message"][:500]
        except Exception:
            pass
        return raw[:500] or str(err)
    except Exception:
        return str(err)


# --------------------------------------------------------------------------
# OpenAI-compatible implementation (Gemini, Groq, OpenRouter, NIM)
# --------------------------------------------------------------------------

class OpenAICompatProvider(ProviderBase):
    """Real OpenAI chat-completions client (streaming + tool calls)."""

    capabilities = {CAP_TOOLS, CAP_STREAM}

    # -- streaming core ----------------------------------------------------
    def _stream_events(self, payload: Dict[str, Any], timeout: float
                       ) -> Iterator[Dict[str, Any]]:
        resp = self._request("/chat/completions", payload, timeout=timeout,
                             stream=True)
        tool_acc: Dict[int, Dict[str, str]] = {}
        finish: Optional[str] = None
        usage = Usage()
        got_any = False
        msg_sig = ""
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except Exception:
                    continue
                if chunk.get("usage"):
                    usage = Usage.from_api(chunk)
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                # message-level thought signature (some gateways attach
                # it here instead of per tool call) - first non-empty wins
                if not msg_sig:
                    msg_sig = str(delta.get("thought_signature")
                                  or choice.get("thought_signature") or "")
                # deep-thinking stream: reasoning deltas (Groq gpt-oss,
                # NIM nemotron, OpenRouter normalized) surface as their
                # own event type so the UI can show the thought process
                rtext = (delta.get("reasoning")
                         or delta.get("reasoning_content"))
                if rtext:
                    yield {"type": "reasoning", "text": str(rtext)}
                text = delta.get("content")
                if text:
                    got_any = True
                    yield {"type": "delta", "text": text}
                for tc in delta.get("tool_calls") or []:
                    got_any = True
                    idx = tc.get("index", len(tool_acc))
                    acc = tool_acc.setdefault(idx, {"id": "", "name": "",
                                                    "arguments": "",
                                                    "extra": {},
                                                    "fn_extra": {}})
                    if tc.get("id"):
                        acc["id"] = tc["id"]
                    # keep provider-specific fields (Gemini returns
                    # thought_signature on tool calls; dropping it makes
                    # every multi-turn tool replay fail with HTTP 400)
                    for k, v in tc.items():
                        if k not in ("index", "id", "type", "function") \
                                and v is not None:
                            acc["extra"][k] = v
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        acc["name"] += fn["name"]
                    if fn.get("arguments"):
                        acc["arguments"] += fn["arguments"]
                    for k, v in fn.items():
                        if k not in ("name", "arguments") and v is not None:
                            acc["fn_extra"][k] = v
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
        if not got_any and not tool_acc:
            yield {"type": "error",
                   "message": f"{self.name}: empty response",
                   "retryable": True}
            return
        tool_calls = []
        for idx in sorted(tool_acc):
            acc = tool_acc[idx]
            args = acc["arguments"] or "{}"
            try:
                json.loads(args)
            except Exception:
                args = "{}"
            fn_out = {"name": acc["name"], "arguments": args}
            fn_out.update(acc.get("fn_extra") or {})
            tc_out = {
                "id": acc["id"] or f"call_{idx}", "type": "function",
                "function": fn_out,
            }
            tc_out.update(acc.get("extra") or {})
            tool_calls.append(tc_out)
        # reattach a message-level signature so the next round's replay
        # does not400 ("Function call is missing a thought_signature")
        if msg_sig:
            for tc in tool_calls:
                if not _sig_of(tc):
                    tc["thought_signature"] = msg_sig
        yield {"type": "end", "finish": finish, "tool_calls": tool_calls,
               "usage": usage.to_dict(), "model": payload.get("model", ""),
               "provider": self.name,
               **({"thought_signature": msg_sig} if msg_sig else {})}

    def stream(self, messages, tools=None, model=None, max_tokens=4096,
               temperature=0.4, timeout=180.0):
        payload = self._payload(messages, tools, model, max_tokens,
                                temperature, stream=True)
        try:
            yield from self._stream_events(payload, timeout)
        except ProviderError as e:
            yield {"type": "error", "message": str(e),
                   "provider": self.name, "retryable": e.retryable,
                   "status": e.status}

    def chat(self, messages, tools=None, model=None, max_tokens=4096,
             temperature=0.4, json_mode=False, timeout=120.0) -> CompletionResult:
        t0 = time.time()
        payload = self._payload(messages, tools, model, max_tokens,
                                temperature, stream=False)
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = self._post_json("/chat/completions", payload, timeout=timeout)
        except ProviderError:
            if json_mode:
                payload.pop("response_format", None)
                data = self._post_json("/chat/completions", payload,
                                       timeout=timeout)
            else:
                raise
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"Malformed response: {e}",
                                provider=self.name) from e
        tool_calls = []
        for tc in (msg.get("tool_calls") or []):
            fn = tc.get("function", {}) or {}
            args = fn.get("arguments") or "{}"
            try:
                json.loads(args)
            except Exception:
                args = "{}"
            fn_out = {"name": fn.get("name", ""), "arguments": args}
            # preserve provider extras (Gemini thought_signature, ...)
            for k, v in fn.items():
                if k not in ("name", "arguments") and v is not None:
                    fn_out[k] = v
            tc_out = {"id": tc.get("id", "call_0"), "type": "function",
                      "function": fn_out}
            for k, v in tc.items():
                if k not in ("id", "type", "function") and v is not None:
                    tc_out[k] = v
            tool_calls.append(tc_out)
        msg_sig = str(msg.get("thought_signature") or "")
        if msg_sig:
            for tc in tool_calls:
                if not _sig_of(tc):
                    tc["thought_signature"] = msg_sig
        return CompletionResult(
            text=msg.get("content") or "",
            provider=self.name,
            model=data.get("model", payload.get("model", "")),
            tool_calls=tool_calls,
            finish=(data.get("choices") or [{}])[0].get("finish_reason", ""),
            usage=Usage.from_api(data),
            latency_ms=int((time.time() - t0) * 1000),
            raw={"choices_count": len(data.get("choices") or [])},
        )

    def _reasoning_fields(self, model: str) -> Dict[str, Any]:
        """Always-on deep-thinking request fields.

        Hardwired on purpose - there is no config switch to turn this
        off. The base returns {} because unknown endpoints may reject
        unknown parameters with a 400; provider subclasses add their
        own documented field (see providers5.py).
        """
        return {}

    def _payload(self, messages, tools, model, max_tokens, temperature,
                 stream: bool) -> Dict[str, Any]:
        if self.name == "gemini":
            # echo/inject thought signatures on replayed tool calls -
            # otherwise every multi-turn tool round after a failover
            # dies with HTTP 400 (see _google_signed)
            messages = [_google_signed(m)
                        if isinstance(m, dict) else m
                        for m in messages]
        payload: Dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "stream": stream,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        # deep thinking: always requested, never disable-able
        payload.update(self._reasoning_fields(
            str(model or self.model or "")))
        if tools and CAP_TOOLS in self.capabilities:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload
