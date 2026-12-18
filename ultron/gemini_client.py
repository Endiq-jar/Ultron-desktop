"""Google Gemini Developer API client using the official REST generateContent API.

Authentication uses the ``x-goog-api-key`` HTTP header exclusively (never query strings).
Keys are never printed, logged, or embedded into error messages.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests

from . import DEFAULT_GEMINI_MODEL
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
from .logger import get_logger, redact_secrets, register_secret_for_redaction
from .task_router import is_free_gemini_model

logger = get_logger("gemini_client")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_BLOCK_FINISH_REASONS = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"})
# Last-resort known Gemini models when live account discovery is unavailable.
GEMINI_OVERLOAD_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
    "gemma-4-31b-it",
)
_TRANSIENT_OVERLOAD_CODES = frozenset({429, 500, 502, 503, 504})


@dataclass
class GeminiResponse:
    """Structured result returned by Gemini generateContent calls."""

    text: str
    model: str
    finish_reason: str = ""
    usage: dict[str, Any] | None = None
    fallback_note: str = ""


@dataclass
class ConnectionTestResult:
    """Result from an active provider connection test."""

    ok: bool
    message: str
    latency_ms: float = 0.0
    model: str = ""
    available_models: list[str] | None = None


def _is_gemini_4_model(model: str) -> bool:
    """Gemini 4 models ignore/reject legacy sampling parameters (temperature/topP/topK)."""
    normalized = model.strip().lower().removeprefix("models/")
    return normalized.startswith("gemini-4")


def format_gemini_contents(messages: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Convert standard {role, content} chat history into valid Gemini ``contents``.

    Skips system messages (passed via ``system_instruction``), maps ``assistant`` to
    ``model``, drops empty entries, merges consecutive same-role turns, and ensures the
    conversation starts with a ``user`` turn.
    """
    contents: list[dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role", "")).strip().lower()
        text = str(msg.get("content", "")).strip()
        if not text or role == "system":
            continue
        gemini_role = "model" if role in ("assistant", "model") else "user"
        if not contents and gemini_role == "model":
            # Gemini expects the first turn in contents to be from the user
            continue
        if contents and contents[-1]["role"] == gemini_role:
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": gemini_role, "parts": [{"text": text}]})
    return contents


def _extract_error_message(response: requests.Response) -> str:
    """Safely extract a concise, redacted error message from a Gemini error response."""
    try:
        data = response.json()
        err = data.get("error", {})
        if isinstance(err, dict):
            msg = str(err.get("message", "")).strip()
            status = str(err.get("status", "")).strip()
            if msg and status:
                return redact_secrets(f"{status}: {msg}")
            if msg:
                return redact_secrets(msg)
    except Exception:
        pass
    snippet = (response.text or "").strip().replace("\n", " ")[:220]
    return redact_secrets(snippet or f"HTTP {response.status_code}")


def _raise_for_gemini_error(response: requests.Response, model: str) -> None:
    """Translate HTTP error statuses into typed ULTRON exceptions."""
    code = response.status_code
    detail = _extract_error_message(response).rstrip(".")
    lower_detail = detail.lower()

    if code in (401, 403) or "api_key_invalid" in lower_detail or "api key not valid" in lower_detail:
        raise AuthenticationError(
            f"Gemini authentication failed (HTTP {code}): {detail}. "
            "Check your Gemini API key in Settings.",
            provider="gemini",
            status_code=code,
        )
    if code == 404 or ("not found" in lower_detail and "model" in lower_detail):
        raise ModelUnavailableError(
            f"Gemini model '{model}' is unavailable (HTTP {code}): {detail}. "
            "Choose a different model or click Fetch Models in Settings.",
            provider="gemini",
            status_code=code,
        )
    if code == 429 or "resource_exhausted" in lower_detail or "quota" in lower_detail:
        raise RateLimitError(
            f"Gemini rate limit or quota exceeded (HTTP {code}): {detail}.",
            provider="gemini",
            status_code=code,
        )
    if code >= 500:
        raise ProviderError(
            f"Gemini service error (HTTP {code}): {detail}.",
            provider="gemini",
            status_code=code,
            recoverable=True,
        )
    if code == 400 and ("safety" in lower_detail or "blocked" in lower_detail):
        raise SecurityRefusalError(
            f"Gemini blocked this request for safety reasons: {detail}.",
            provider="gemini",
        )
    raise ProviderError(
        f"Gemini request failed (HTTP {code}): {detail}.",
        provider="gemini",
        status_code=code,
        recoverable=(code in (408, 409, 429) or code >= 500),
    )


def _extract_candidate_text(payload: dict[str, Any]) -> tuple[str, str]:
    """Parse response text and finishReason from a GenerateContentResponse payload."""
    prompt_feedback = payload.get("promptFeedback") or {}
    block_reason = str(prompt_feedback.get("blockReason", "")).strip()
    if block_reason:
        raise SecurityRefusalError(
            f"Gemini refused the prompt (reason: {block_reason}).",
            provider="gemini",
        )

    candidates = payload.get("candidates") or []
    if not candidates:
        raise ProviderError(
            "Gemini returned an empty response with no candidates.",
            provider="gemini",
            recoverable=True,
        )

    first = candidates[0]
    finish_reason = str(first.get("finishReason", "")).strip()
    parts = (first.get("content") or {}).get("parts") or []
    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        # Skip internal reasoning trace parts so only user-facing text is displayed
        if part.get("thought") is True:
            continue
        text = part.get("text")
        if isinstance(text, str):
            chunks.append(text)

    combined = "".join(chunks)
    if not combined.strip() and finish_reason in _BLOCK_FINISH_REASONS:
        raise SecurityRefusalError(
            f"Gemini refused to generate this response (finish reason: {finish_reason}).",
            provider="gemini",
        )
    return combined, finish_reason


class GeminiClient:
    """Thread-safe REST client for Google Gemini Developer API."""

    def __init__(self, base_url: str = GEMINI_API_BASE) -> None:
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()
        self._cached_free_models: list[str] = []
        self._cached_models: list[str] = []
        self._all_models_loaded = False
        self._cache_lock = threading.Lock()

    def close(self) -> None:
        """Close the underlying HTTP session cleanly."""
        try:
            self._session.close()
        except Exception:
            pass

    @staticmethod
    def _headers(api_key: str) -> dict[str, str]:
        return {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    @staticmethod
    def _build_payload(
        messages: list[dict[str, str]],
        *,
        model: str,
        system_instruction: str = "",
        temperature: float = 0.7,
        attachments: list[Any] | None = None,
    ) -> dict[str, Any]:
        contents = format_gemini_contents(messages)
        if not contents:
            raise ProviderError("Cannot send an empty message to Gemini.", provider="gemini", recoverable=False)

        # Attach inline multimodal parts (images, PDFs, audio, video) to the latest user turn
        if attachments:
            inline_parts: list[dict[str, Any]] = []
            for att in attachments:
                if getattr(att, "supports_inline_binary", False):
                    inline_parts.append({
                        "inline_data": {
                            "mime_type": str(getattr(att, "mime_type", "application/octet-stream")),
                            "data": str(getattr(att, "base64_data", "")),
                        }
                    })
            if inline_parts:
                for turn in reversed(contents):
                    if turn.get("role") == "user":
                        turn["parts"].extend(inline_parts)
                        break

        payload: dict[str, Any] = {"contents": contents}
        if system_instruction and system_instruction.strip():
            payload["system_instruction"] = {"parts": [{"text": system_instruction.strip()}]}

        generation_config: dict[str, Any] = {}
        # Per Google Gemini 4 API docs, omit legacy sampling parameters on Gemini 4 models
        if not _is_gemini_4_model(model):
            generation_config["temperature"] = max(0.0, min(2.0, float(temperature)))

        if generation_config:
            payload["generationConfig"] = generation_config
        return payload

    def get_cached_free_models(self) -> list[str]:
        with self._cache_lock:
            return list(self._cached_free_models)

    def get_cached_models(self) -> list[str]:
        """Return the complete account model catalog, never a free-only picker list."""
        with self._cache_lock:
            return list(self._cached_models) if self._all_models_loaded else []

    def list_models(self, api_key: str, *, timeout: int = 20, free_only: bool = True) -> list[str]:
        """Fetch Gemini model IDs supporting ``generateContent`` (free-tier only by default)."""
        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError(
                "Gemini API key is missing. Add your key in Settings first.",
                provider="gemini",
            )
        register_secret_for_redaction(key)

        url = f"{self.base_url}/models"
        try:
            resp = self._session.get(url, headers=self._headers(key), timeout=(10, timeout))
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Timed out contacting Gemini API after {timeout}s.", provider="gemini"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Could not connect to Google Gemini API. Check your internet connection.",
                provider="gemini",
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Gemini network error: {redact_secrets(str(exc))}", provider="gemini"
            ) from exc

        if not resp.ok:
            _raise_for_gemini_error(resp, "models")

        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Gemini returned invalid JSON for model list.", provider="gemini") from exc

        models: list[str] = []
        for entry in data.get("models") or []:
            if not isinstance(entry, dict):
                continue
            methods = entry.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = str(entry.get("name", "")).strip().removeprefix("models/")
            if not name or "embedding" in name.lower():
                continue
            if free_only and not is_free_gemini_model(name):
                continue
            models.append(name)
        result = sorted(set(models))
        with self._cache_lock:
            if free_only:
                self._cached_free_models = result
            else:
                self._cached_models = result
                self._cached_free_models = [name for name in result if is_free_gemini_model(name)]
                self._all_models_loaded = True
        return result

    def generate_chat(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        messages: list[dict[str, str]],
        system_instruction: str = "",
        temperature: float = 0.7,
        timeout: int = 60,
        stream: bool = False,
        on_chunk: Callable[[str], None] | None = None,
        on_notice: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        auto_fallback_models: bool = True,
        retry_delay_s: float = 1.0,
        fallback_models: list[str] | None = None,
        attachments: list[Any] | None = None,
    ) -> GeminiResponse:
        """Send a multi-turn conversation to Gemini ``generateContent`` (or SSE stream).

        Retries recoverable model failures and walks every discovered account model
        (including paid models) before returning a provider failure. Account billing/quota
        applies. Cancellation, safety refusals, and authentication failures never switch
        models inside this provider; hybrid routing may still try the next provider.
        """
        import time

        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError(
                "Gemini API key is not configured. Open Settings, paste your key into "
                "'Gemini API Key', and click 'Save Key' (or 'Save Settings').",
                provider="gemini",
            )
        register_secret_for_redaction(key)

        primary_model = (model or DEFAULT_GEMINI_MODEL).strip().removeprefix("models/")
        if not primary_model:
            raise ProviderNotConfiguredError("Gemini model is not selected.", provider="gemini")
        if not is_free_gemini_model(primary_model):
            raise ProviderNotConfiguredError(
                f"Gemini model '{primary_model}' is not verified for the free tier; paid or unknown models are blocked.",
                provider="gemini",
            )

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError(provider="gemini")

        # Build ordered candidate list: [primary, primary_retry] + backup models on 5xx overload
        backup_models: list[str] = []
        if auto_fallback_models:
            # Try every discovered eligible model before fixed known-good fallbacks.
            for alt in [*(fallback_models or []), *GEMINI_OVERLOAD_FALLBACK_MODELS]:
                alt = str(alt or "").strip().removeprefix("models/")
                if (
                    alt
                    and is_free_gemini_model(alt)
                    and alt.lower() != primary_model.lower()
                    and alt not in backup_models
                ):
                    backup_models.append(alt)

        attempts: list[tuple[str, bool]] = [(primary_model, False)]
        if retry_delay_s >= 0:
            attempts.append((primary_model, True))
        for alt in backup_models:
            attempts.append((alt, False))

        last_err: ProviderError | None = None
        for idx, (candidate_model, is_retry) in enumerate(attempts):
            if cancel_event and cancel_event.is_set():
                raise UserCancelledError(provider="gemini")

            if is_retry and retry_delay_s > 0:
                if on_notice is not None:
                    on_notice(f"Gemini ({candidate_model}) is busy (HTTP {last_err.status_code if last_err else 503}). Retrying shortly...")
                if cancel_event is not None:
                    if cancel_event.wait(retry_delay_s):
                        raise UserCancelledError(provider="gemini")
                else:
                    time.sleep(retry_delay_s)
            elif candidate_model != primary_model and on_notice is not None:
                on_notice(
                    f"Gemini '{primary_model}' is experiencing high demand. Trying '{candidate_model}'..."
                )

            candidate_streamed = False

            def _candidate_chunk(chunk: str) -> None:
                nonlocal candidate_streamed
                candidate_streamed = True
                if on_chunk is not None:
                    on_chunk(chunk)

            payload = self._build_payload(
                messages,
                model=candidate_model,
                system_instruction=system_instruction,
                temperature=temperature,
                attachments=attachments,
            )

            try:
                if stream and on_chunk is not None:
                    resp = self._stream_generate(
                        api_key=key,
                        model_id=candidate_model,
                        payload=payload,
                        timeout=timeout,
                        on_chunk=_candidate_chunk,
                        cancel_event=cancel_event,
                    )
                else:
                    resp = self._unary_generate(
                        api_key=key,
                        model_id=candidate_model,
                        payload=payload,
                        timeout=timeout,
                        cancel_event=cancel_event,
                    )
                if candidate_model != primary_model:
                    resp.fallback_note = (
                        f"'{primary_model}' was overloaded (HTTP {last_err.status_code if last_err else 503}); "
                        f"answered by '{candidate_model}'."
                    )
                elif is_retry:
                    resp.fallback_note = f"Succeeded on retry after temporary overload on '{primary_model}'."
                return resp
            except (UserCancelledError, SecurityRefusalError, AuthenticationError):
                raise
            except (ProviderTimeoutError, ProviderConnectionError):
                # Network down / timeout: don't burn time looping through backup models
                raise
            except ModelUnavailableError as exc:
                if candidate_streamed:
                    raise
                # If a *backup* model happens to be unavailable for this account, continue trying next backup
                if idx + 1 < len(attempts):
                    if candidate_model == primary_model and attempts[idx + 1] == (primary_model, True):
                        attempts.pop(idx + 1)
                    logger.warning("Gemini model '%s' unavailable; trying next eligible model.", candidate_model)
                    last_err = exc
                    continue
                raise
            except ProviderError as exc:
                # Recover model-specific errors without an HTTP status too (e.g. empty content),
                # but never switch after streaming partial output to avoid mixing answers.
                if candidate_streamed:
                    raise
                if exc.recoverable and (
                    exc.status_code is None or exc.status_code in _TRANSIENT_OVERLOAD_CODES
                ) and idx + 1 < len(attempts):
                    last_err = exc
                    logger.warning(
                        "Gemini '%s' returned HTTP %s; attempting recovery.",
                        candidate_model,
                        exc.status_code,
                    )
                    continue
                # If a partial stream error occurred (not HTTP status), re-raise immediately
                raise

        assert last_err is not None
        raise last_err

    def _unary_generate(
        self,
        *,
        api_key: str,
        model_id: str,
        payload: dict[str, Any],
        timeout: int,
        cancel_event: threading.Event | None,
    ) -> GeminiResponse:
        url = f"{self.base_url}/models/{model_id}:generateContent"
        try:
            resp = self._session.post(
                url,
                headers=self._headers(api_key),
                json=payload,
                timeout=(10, timeout),
            )
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Gemini request timed out after {timeout}s.", provider="gemini"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Cannot reach Google Gemini API. Check your internet connection.",
                provider="gemini",
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Gemini network error: {redact_secrets(str(exc))}", provider="gemini"
            ) from exc

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError(provider="gemini")

        if not resp.ok:
            _raise_for_gemini_error(resp, model_id)

        try:
            resp.encoding = "utf-8"
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Gemini returned invalid JSON response.", provider="gemini") from exc

        text, finish_reason = _extract_candidate_text(data)
        logger.info("Gemini response received (model=%s, finish=%s, chars=%d).", model_id, finish_reason or "OK", len(text))
        return GeminiResponse(
            text=text,
            model=model_id,
            finish_reason=finish_reason,
            usage=data.get("usageMetadata"),
        )

    def _stream_generate(
        self,
        *,
        api_key: str,
        model_id: str,
        payload: dict[str, Any],
        timeout: int,
        on_chunk: Callable[[str], None],
        cancel_event: threading.Event | None,
    ) -> GeminiResponse:
        url = f"{self.base_url}/models/{model_id}:streamGenerateContent?alt=sse"
        try:
            resp = self._session.post(
                url,
                headers=self._headers(api_key),
                json=payload,
                timeout=(10, timeout),
                stream=True,
            )
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Gemini streaming request timed out after {timeout}s.", provider="gemini"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Cannot reach Google Gemini API. Check your internet connection.",
                provider="gemini",
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Gemini network error: {redact_secrets(str(exc))}", provider="gemini"
            ) from exc

        try:
            if not resp.ok:
                _raise_for_gemini_error(resp, model_id)

            accumulated: list[str] = []
            finish_reason = ""
            usage: dict[str, Any] | None = None

            resp.encoding = "utf-8"
            for raw_item in resp.iter_lines(decode_unicode=False):
                if cancel_event and cancel_event.is_set():
                    raise UserCancelledError(provider="gemini")
                if not raw_item:
                    continue
                raw_line = raw_item.decode("utf-8", errors="replace") if isinstance(raw_item, (bytes, bytearray)) else str(raw_item)
                if not raw_line.startswith("data:"):
                    continue
                data_str = raw_line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    event = json.loads(data_str)
                except ValueError:
                    continue

                if "error" in event:
                    err_msg = redact_secrets(str(event["error"].get("message", "Unknown streaming error")))
                    raise ProviderError(f"Gemini stream error: {err_msg}", provider="gemini", recoverable=True)

                chunk_text, chunk_finish = _extract_candidate_text(event)
                if chunk_finish:
                    finish_reason = chunk_finish
                if event.get("usageMetadata"):
                    usage = event["usageMetadata"]
                if chunk_text:
                    accumulated.append(chunk_text)
                    on_chunk(chunk_text)

            full_text = "".join(accumulated)
            if not full_text.strip() and finish_reason in _BLOCK_FINISH_REASONS:
                raise SecurityRefusalError(
                    f"Gemini refused to generate this response (finish reason: {finish_reason}).",
                    provider="gemini",
                )
            logger.info(
                "Gemini stream finished (model=%s, finish=%s, chars=%d).",
                model_id,
                finish_reason or "OK",
                len(full_text),
            )
            return GeminiResponse(text=full_text, model=model_id, finish_reason=finish_reason, usage=usage)
        finally:
            resp.close()

    def test_connection(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        *,
        timeout: int = 20,
    ) -> ConnectionTestResult:
        """Actively test Gemini connectivity, API key validity, and selected model."""
        import time

        key = (api_key or "").strip()
        if not key:
            return ConnectionTestResult(ok=False, message="No Gemini API key provided.")

        model_id = (model or DEFAULT_GEMINI_MODEL).strip().removeprefix("models/")
        if not is_free_gemini_model(model_id):
            return ConnectionTestResult(
                ok=False,
                message="Skipped an unverified/paid Gemini model to keep the connection test within the free tier. Fetch the Gemini free-tier model list and select one.",
                model=model_id,
            )
        start = time.monotonic()
        try:
            # Run a real minimal generateContent request to confirm key + model eligibility
            res = self.generate_chat(
                api_key=key,
                model=model_id,
                messages=[{"role": "user", "content": "Reply with exactly: OK"}],
                temperature=0.0,
                timeout=timeout,
                stream=False,
                auto_fallback_models=False,
                retry_delay_s=0.0,
            )
            elapsed = (time.monotonic() - start) * 1000.0
            preview = res.text.strip()[:40] or "OK"
            return ConnectionTestResult(
                ok=True,
                message=f"Connected to Gemini ({model_id}) in {elapsed:.0f} ms. Reply: '{preview}'",
                latency_ms=elapsed,
                model=model_id,
            )
        except ProviderError as exc:
            elapsed = (time.monotonic() - start) * 1000.0
            return ConnectionTestResult(
                ok=False,
                message=redact_secrets(str(exc)),
                latency_ms=elapsed,
                model=model_id,
            )
