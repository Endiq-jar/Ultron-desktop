"""Groq's OpenAI-compatible chat API with live model discovery and safe fallback.

The client tries the configured model first, then the other active chat models
returned by Groq's own API. API credentials are sent only as bearer headers and
never included in logs or surfaced error text.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

import requests

from .exceptions import (
    AuthenticationError,
    ModelUnavailableError,
    ProviderConnectionError,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderTimeoutError,
    RateLimitError,
    UserCancelledError,
)
from .logger import get_logger, redact_secrets, register_secret_for_redaction

logger = get_logger("groq_client")
GROQ_API_BASE = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
_NON_CHAT_MODEL_MARKERS = (
    "whisper",
    "transcribe",
    "tts",
    "speech",
    "embed",
    "guard",
    "moderation",
)


@dataclass(frozen=True)
class GroqResponse:
    text: str
    model: str
    fallback_note: str = ""


@dataclass(frozen=True)
class GroqTestResult:
    ok: bool
    message: str
    model_count: int = 0


class GroqClient:
    """Small thread-safe client for Groq's API-compatible endpoints."""

    def __init__(self, base_url: str = GROQ_API_BASE) -> None:
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()
        self._cached_models: list[str] = []
        self._cache_lock = threading.Lock()

    def close(self) -> None:
        self._session.close()

    @staticmethod
    def _headers(api_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def get_cached_models(self) -> list[str]:
        with self._cache_lock:
            return list(self._cached_models)

    def list_models(self, api_key: str, *, timeout: int = 20) -> list[str]:
        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError(
                "Groq API key is not configured.", provider="groq"
            )
        register_secret_for_redaction(key)
        try:
            response = self._session.get(
                f"{self.base_url}/models",
                headers=self._headers(key),
                timeout=(8, timeout),
            )
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                "Timed out fetching Groq models.", provider="groq"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Could not connect to Groq.", provider="groq"
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Groq model discovery failed: {redact_secrets(str(exc))}",
                provider="groq",
            ) from exc

        self._raise_for_response(response, "model discovery")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(
                "Groq returned invalid JSON for model discovery.", provider="groq"
            ) from exc

        models: set[str] = set()
        for item in payload.get("data", []) if isinstance(payload, dict) else []:
            if not isinstance(item, dict) or item.get("active") is False:
                continue
            model_id = str(item.get("id", "")).strip()
            if not model_id or any(
                marker in model_id.lower() for marker in _NON_CHAT_MODEL_MARKERS
            ):
                continue
            models.add(model_id)

        if not models:
            raise ProviderError("Groq returned no active chat models.", provider="groq")
        result = sorted(models)
        if DEFAULT_GROQ_MODEL in result:
            result.remove(DEFAULT_GROQ_MODEL)
            result.insert(0, DEFAULT_GROQ_MODEL)
        with self._cache_lock:
            self._cached_models = result
        return list(result)

    @staticmethod
    def _raise_for_response(response: requests.Response, model: str) -> None:
        code = response.status_code
        if response.ok:
            return
        try:
            payload = response.json()
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            detail = str(err.get("message", "")) if isinstance(err, dict) else str(err)
        except ValueError:
            detail = ""
        detail = redact_secrets(detail.strip())[:300] or f"HTTP {code}"
        if code in (401, 403):
            raise AuthenticationError(
                f"Groq rejected the API key ({detail}).",
                provider="groq",
                status_code=code,
            )
        if code == 429:
            raise RateLimitError(
                f"Groq rate limit for '{model}' ({detail}).",
                provider="groq",
                status_code=code,
            )
        if code == 404:
            raise ModelUnavailableError(
                f"Groq model '{model}' is unavailable ({detail}).",
                provider="groq",
                status_code=code,
            )
        raise ProviderError(
            f"Groq request for '{model}' failed ({detail}).",
            provider="groq",
            status_code=code,
            recoverable=True,
        )

    def generate_chat(
        self,
        *,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        system_instruction: str = "",
        temperature: float = 0.7,
        timeout: int = 60,
        on_notice: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        fallback_models: list[str] | None = None,
        attachments: list[object] | None = None,
    ) -> GroqResponse:
        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError(
                "Groq API key is not configured.", provider="groq"
            )
        register_secret_for_redaction(key)
        if attachments and any(
            getattr(item, "supports_inline_binary", False) for item in attachments
        ):
            raise ProviderError(
                "Groq fallback supports text only; continuing to the next provider.",
                provider="groq",
            )

        candidates: list[str] = []
        for candidate in (model, *(fallback_models or []), *self.get_cached_models()):
            candidate = str(candidate or "").strip()
            if candidate and candidate not in candidates:
                candidates.append(candidate)
        if not candidates:
            raise ProviderNotConfiguredError(
                "No Groq chat models are available.", provider="groq"
            )

        api_messages: list[dict[str, str]] = []
        if system_instruction.strip():
            api_messages.append(
                {"role": "system", "content": system_instruction.strip()}
            )
        for item in messages:
            role = (
                "assistant"
                if item.get("role") == "model"
                else str(item.get("role", "user"))
            )
            content = str(item.get("content", "")).strip()
            if role in ("system", "user", "assistant") and content:
                api_messages.append({"role": role, "content": content})
        if not any(item["role"] == "user" for item in api_messages):
            raise ProviderError(
                "Cannot send an empty message to Groq.",
                provider="groq",
                recoverable=False,
            )

        last_error: ProviderError | None = None
        first_model = candidates[0]
        for index, candidate in enumerate(candidates):
            if cancel_event and cancel_event.is_set():
                raise UserCancelledError(provider="groq")
            if index and on_notice:
                on_notice(
                    f"Groq model '{candidates[index - 1]}' unavailable; "
                    f"trying '{candidate}'..."
                )
            try:
                response = self._session.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(key),
                    json={
                        "model": candidate,
                        "messages": api_messages,
                        "temperature": max(0.0, min(2.0, float(temperature))),
                        "stream": False,
                    },
                    timeout=(8, timeout),
                )
            except requests.Timeout as exc:
                raise ProviderTimeoutError(
                    f"Groq request timed out for '{candidate}'.", provider="groq"
                ) from exc
            except requests.ConnectionError as exc:
                raise ProviderConnectionError(
                    "Could not connect to Groq chat API.", provider="groq"
                ) from exc
            except requests.RequestException as exc:
                raise ProviderConnectionError(
                    f"Groq request failed: {redact_secrets(str(exc))}", provider="groq"
                ) from exc

            try:
                self._raise_for_response(response, candidate)
            except (UserCancelledError, AuthenticationError):
                raise
            except ProviderError as exc:
                if exc.recoverable and index + 1 < len(candidates):
                    last_error = exc
                    continue
                raise

            try:
                data = response.json()
                choices = data.get("choices") or []
                text = str(
                    (choices[0].get("message") or {}).get("content") or ""
                ).strip()
            except (ValueError, IndexError, AttributeError, TypeError) as exc:
                last_error = ProviderError(
                    "Groq returned an invalid chat response.", provider="groq"
                )
                if index + 1 < len(candidates):
                    continue
                raise last_error from exc
            if not text:
                last_error = ProviderError(
                    "Groq returned an empty chat response.", provider="groq"
                )
                if index + 1 < len(candidates):
                    continue
                raise last_error
            note = (
                f"Groq model '{first_model}' failed; answered with '{candidate}'."
                if index
                else ""
            )
            return GroqResponse(text=text, model=candidate, fallback_note=note)

        if last_error:
            raise last_error
        raise ProviderError("No Groq model could answer the request.", provider="groq")

    def test_connection(self, api_key: str, *, timeout: int = 15) -> GroqTestResult:
        try:
            models = self.list_models(api_key, timeout=timeout)
            return GroqTestResult(
                True,
                f"Groq connected; discovered {len(models)} active chat model(s).",
                len(models),
            )
        except ProviderError as exc:
            return GroqTestResult(False, redact_secrets(str(exc)))
