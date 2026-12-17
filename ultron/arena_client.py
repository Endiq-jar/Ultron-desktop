"""Arena.ai OpenAI-compatible API client with account model discovery/failover."""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests

from .exceptions import (
    AuthenticationError,
    ModelUnavailableError,
    ProviderConnectionError,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderTimeoutError,
    RateLimitError,
    SecurityRefusalError,
    UserCancelledError,
)
from .logger import redact_secrets, register_secret_for_redaction

ARENA_API_BASE = "https://api.arena.ai/v1"

@dataclass(frozen=True)
class ArenaResponse:
    text: str
    model: str
    fallback_note: str = ""

class ArenaClient:
    def __init__(self, *, base_url: str = ARENA_API_BASE, session: requests.Session | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._lock = threading.Lock()
        self._models: list[str] = []

    def close(self) -> None:
        self._session.close()

    def get_cached_models(self) -> list[str]:
        with self._lock:
            return list(self._models)

    def list_models(self, api_key: str, *, timeout: int = 20) -> list[str]:
        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError("Arena.ai API key is not configured.", provider="arena")
        register_secret_for_redaction(key)
        try:
            response = self._session.get(f"{self.base_url}/models", headers={"Authorization": f"Bearer {key}"}, timeout=(8, timeout))
        except requests.Timeout as exc:
            raise ProviderTimeoutError("Timed out contacting Arena.ai.", provider="arena") from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError("Could not connect to Arena.ai.", provider="arena") from exc
        self._raise(response)
        try:
            data = response.json()
            models = sorted({str(item.get("id", "")).strip() for item in data.get("data", []) if isinstance(item, dict) and item.get("id")})
        except (ValueError, AttributeError) as exc:
            raise ProviderError("Arena.ai returned an invalid model list.", provider="arena") from exc
        if not models:
            raise ModelUnavailableError("Arena.ai returned no available models.", provider="arena")
        with self._lock:
            self._models = models
        return models

    def generate_chat(self, *, api_key: str, model: str, messages: list[dict[str, str]], system_instruction: str = "", temperature: float = 0.7, timeout: int = 60, stream: bool = False, on_chunk: Callable[[str], None] | None = None, on_notice: Callable[[str], None] | None = None, cancel_event: threading.Event | None = None, fallback_models: list[str] | None = None, attachments: list[Any] | None = None) -> ArenaResponse:
        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError("Arena.ai API key is not configured. Add it securely in Settings.", provider="arena")
        register_secret_for_redaction(key)
        candidates = list(dict.fromkeys([model, *(fallback_models or [])]))
        if not candidates:
            candidates = ["arena-auto"]
        payload_messages: list[dict[str, Any]] = []
        if system_instruction.strip():
            payload_messages.append({"role": "system", "content": system_instruction.strip()})
        payload_messages.extend({"role": "assistant" if m.get("role") == "model" else m.get("role", "user"), "content": m.get("content", "")} for m in messages)
        if attachments:
            parts: list[dict[str, Any]] = []
            for attachment in attachments:
                if not getattr(attachment, "supports_inline_binary", False):
                    continue
                kind = str(getattr(attachment, "kind", ""))
                mime = str(getattr(attachment, "mime_type", "application/octet-stream"))
                encoded = str(getattr(attachment, "base64_data", ""))
                name = str(getattr(attachment, "name", "attachment"))
                if kind == "image":
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
                elif kind == "pdf":
                    parts.append({"type": "file", "file": {"filename": name, "file_data": f"data:{mime};base64,{encoded}"}})
                elif kind == "audio":
                    audio_format = name.rsplit(".", 1)[-1].lower() if "." in name else "mp3"
                    parts.append({"type": "input_audio", "input_audio": {"data": encoded, "format": audio_format}})
            if parts:
                for turn in reversed(payload_messages):
                    if turn["role"] == "user":
                        turn["content"] = [{"type": "text", "text": str(turn["content"])}, *parts]
                        break
        last_error: ProviderError | None = None
        for index, candidate in enumerate(candidates):
            if cancel_event and cancel_event.is_set():
                raise UserCancelledError(provider="arena")
            if index and on_notice:
                on_notice(f"Arena.ai model unavailable; trying {candidate}…")
            payload = {"model": candidate, "messages": payload_messages, "temperature": max(0.0, min(2.0, float(temperature))), "stream": bool(stream and on_chunk)}
            candidate_streamed = False
            try:
                response = self._session.post(f"{self.base_url}/chat/completions", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json=payload, timeout=(8, timeout), stream=bool(stream and on_chunk))
                self._raise(response)
                if cancel_event and cancel_event.is_set():
                    raise UserCancelledError(provider="arena")
                if stream and on_chunk:
                    text_parts: list[str] = []
                    for line in response.iter_lines(decode_unicode=True):
                        if cancel_event and cancel_event.is_set():
                            raise UserCancelledError(provider="arena")
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            delta = json.loads(data)
                            choice = delta.get("choices", [{}])[0]
                            if choice.get("finish_reason") == "content_filter" or choice.get("delta", {}).get("refusal"):
                                raise SecurityRefusalError("Arena.ai refused this request for safety reasons.", provider="arena")
                            text = str(choice.get("delta", {}).get("content", "") or "")
                        except (ValueError, IndexError, TypeError):
                            continue
                        if text:
                            text_parts.append(text)
                            candidate_streamed = True
                            on_chunk(text)
                    result = "".join(text_parts)
                else:
                    data = response.json()
                    choice = data["choices"][0]
                    if choice.get("finish_reason") == "content_filter" or choice.get("message", {}).get("refusal"):
                        raise SecurityRefusalError("Arena.ai refused this request for safety reasons.", provider="arena")
                    result = str(choice["message"]["content"] or "")
                    if on_chunk:
                        on_chunk(result)
                if not result.strip():
                    raise ProviderError("Arena.ai returned an empty response.", provider="arena")
                return ArenaResponse(result, candidate, f"Arena.ai switched model to {candidate}." if index else "")
            except (UserCancelledError, SecurityRefusalError, AuthenticationError):
                raise
            except requests.Timeout as exc:
                error = ProviderTimeoutError("Arena.ai request timed out.", provider="arena")
                error.__cause__ = exc
                if candidate_streamed:
                    raise error from exc
                last_error = error
            except requests.RequestException as exc:
                error = ProviderConnectionError("Could not connect to Arena.ai.", provider="arena")
                error.__cause__ = exc
                if candidate_streamed:
                    raise error from exc
                last_error = error
            except ProviderError as exc:
                if candidate_streamed or not exc.recoverable:
                    raise
                last_error = exc
        assert last_error is not None
        raise last_error

    @staticmethod
    def _raise(response: requests.Response) -> None:
        if response.ok:
            return
        code = response.status_code
        try:
            error = response.json().get("error", {})
            message = str(error.get("message", "")) if isinstance(error, dict) else str(error)
        except (ValueError, AttributeError):
            message = ""
        message = redact_secrets(message[:240] or f"HTTP {code}")
        if code in (401, 403):
            raise AuthenticationError(f"Arena.ai authentication failed ({message}).", provider="arena", status_code=code)
        if code == 429:
            raise RateLimitError(f"Arena.ai rate limit/quota reached ({message}).", provider="arena", status_code=code)
        if code == 404:
            raise ModelUnavailableError(f"Arena.ai model unavailable ({message}).", provider="arena", status_code=code)
        raise ProviderError(
            f"Arena.ai API error ({message}).",
            provider="arena",
            status_code=code,
            recoverable=code in (402, 408, 409) or code >= 500,
        )
