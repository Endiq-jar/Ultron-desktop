"""OpenRouter OpenAI-compatible API client for verified free chat models.

Keys are sent only as bearer headers and redacted from logs/errors. Ordinary chat
accepts only ``openrouter/free`` and ``:free`` model IDs; streaming uses strict UTF-8 decoding.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import requests

from . import APP_NAME, DEFAULT_OPENROUTER_MODEL, OPENROUTER_API_BASE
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
from .task_router import is_free_openrouter_pricing

logger = get_logger("openrouter_client")

_RETRYABLE_STATUS_CODES = frozenset({402, 404, 408, 429, 500, 502, 503, 504})


@dataclass
class OpenRouterModelInfo:
    """Metadata for one account-accessible OpenRouter model."""

    id: str
    name: str
    context_length: int = 0
    input_modalities: tuple[str, ...] = ("text",)
    output_modalities: tuple[str, ...] = ("text",)
    supports_reasoning: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def display_label(self) -> str:
        mods = "/".join(m for m in self.input_modalities if m in ("text", "image", "video", "audio"))
        ctx_k = f"{self.context_length // 1000}K" if self.context_length >= 1000 else ""
        parts = [self.id]
        meta = [p for p in (ctx_k, mods, "reasoning" if self.supports_reasoning else "") if p]
        if meta:
            parts.append(f"({', '.join(meta)})")
        return " ".join(parts)


@dataclass
class OpenRouterResponse:
    """Structured result returned by an OpenRouter chat completion call."""

    text: str
    model: str
    finish_reason: str = ""
    fallback_note: str = ""


@dataclass
class OpenRouterTestResult:
    """Result from an OpenRouter connection test."""

    ok: bool
    message: str
    model: str = ""
    quota_summary: str = ""


def _extract_openrouter_error(response: requests.Response) -> str:
    try:
        data = response.json()
        err = data.get("error") or {}
        if isinstance(err, dict):
            msg = str(err.get("message") or "").strip()
            meta = err.get("metadata") or {}
            if isinstance(meta, dict) and meta.get("raw"):
                raw = str(meta["raw"]).strip()[:140]
                if raw and raw not in msg:
                    msg = f"{msg} ({raw})" if msg else raw
            if msg:
                return redact_secrets(msg)
        if isinstance(err, str) and err.strip():
            return redact_secrets(err.strip())
    except ValueError:
        pass
    snippet = (response.text or "").strip()[:240]
    return redact_secrets(snippet) or f"HTTP {response.status_code}"


def _raise_for_openrouter_error(response: requests.Response, model_id: str) -> None:
    code = response.status_code
    detail = _extract_openrouter_error(response).rstrip(".")

    if code in (401, 403):
        raise AuthenticationError(
            f"OpenRouter rejected your API key (HTTP {code}: {detail}). "
            "Check the key in Settings and ensure it starts with 'sk-or-'.",
            provider="openrouter",
            status_code=code,
        )
    if code == 402:
        raise ProviderError(
            f"OpenRouter returned HTTP 402 ({detail}). Check the account's balance or model billing requirements.",
            provider="openrouter",
            status_code=code,
            recoverable=True,
        )
    if code == 404:
        raise ModelUnavailableError(
            f"OpenRouter model '{model_id}' is currently unavailable (HTTP 404: {detail}).",
            provider="openrouter",
            status_code=code,
        )
    if code == 429:
        rem = response.headers.get("X-RateLimit-Remaining", "")
        hint = f" (remaining: {rem})" if rem else ""
        raise RateLimitError(
            f"OpenRouter rate limit reached on '{model_id}'{hint}. {detail}.",
            provider="openrouter",
            status_code=code,
        )
    raise ProviderError(
        f"OpenRouter error on '{model_id}' (HTTP {code}): {detail}.",
        provider="openrouter",
        status_code=code,
        recoverable=(code >= 500 or code == 408),
    )


class OpenRouterClient:
    """Thread-safe REST client for OpenRouter account models (free or paid)."""

    def __init__(self, base_url: str = OPENROUTER_API_BASE) -> None:
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()
        self._cached_catalog: list[dict[str, Any]] = []
        self._catalog_complete = False
        self._cache_lock = threading.Lock()

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

    @staticmethod
    def _headers(api_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "HTTP-Referer": "https://ultron.local",
            "X-Title": APP_NAME,
            "X-OpenRouter-Title": APP_NAME,
        }

    def get_cached_catalog(self) -> list[dict[str, Any]]:
        """Return the full account catalog only after a non-free-only fetch."""
        with self._cache_lock:
            return list(self._cached_catalog) if self._catalog_complete else []

    def list_free_models(self, api_key: str = "", *, timeout: int = 20) -> list[OpenRouterModelInfo]:
        """Fetch live OpenRouter catalog of free models (for the legacy Settings picker)."""
        return self._list_models(api_key, timeout=timeout, free_only=True)

    def list_models(self, api_key: str = "", *, timeout: int = 20) -> list[dict[str, Any]]:
        """Fetch all OpenRouter catalog models available for chat; model usage can be paid."""
        return [model.raw for model in self._list_models(api_key, timeout=timeout, free_only=False) if model.raw]

    def _list_models(self, api_key: str, *, timeout: int, free_only: bool) -> list[OpenRouterModelInfo]:
        key = (api_key or "").strip()
        if key:
            register_secret_for_redaction(key)
        headers = self._headers(key) if key else {"Accept": "application/json", "X-Title": APP_NAME}
        url = f"{self.base_url}/models"
        try:
            resp = self._session.get(url, headers=headers, timeout=(10, timeout))
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Timed out fetching OpenRouter models after {timeout}s.", provider="openrouter"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Could not connect to OpenRouter. Check your internet connection.", provider="openrouter"
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"OpenRouter network error: {redact_secrets(str(exc))}", provider="openrouter"
            ) from exc

        if not resp.ok:
            _raise_for_openrouter_error(resp, "models")

        try:
            resp.encoding = "utf-8"
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("OpenRouter returned invalid JSON for model list.", provider="openrouter") from exc

        raw_list = data.get("data") or []
        free_models: list[OpenRouterModelInfo] = []
        raw_selected: list[dict[str, Any]] = []
        raw_account_catalog = [entry for entry in raw_list if isinstance(entry, dict)]

        for entry in raw_account_catalog:
            if free_only and not is_free_openrouter_pricing(entry):
                continue
            mid = str(entry.get("id", "")).strip()
            if not mid:
                continue
            arch = entry.get("architecture") or {}
            in_mods = tuple(str(x).lower() for x in (arch.get("input_modalities") or ["text"]))
            out_mods = tuple(str(x).lower() for x in (arch.get("output_modalities") or ["text"]))
            params = {str(x).lower() for x in (entry.get("supported_parameters") or [])}
            raw_selected.append(entry)
            free_models.append(
                OpenRouterModelInfo(
                    id=mid,
                    name=str(entry.get("name") or mid),
                    context_length=int(entry.get("context_length") or 0),
                    input_modalities=in_mods,
                    output_modalities=out_mods,
                    supports_reasoning=("reasoning" in params),
                    raw=entry,
                )
            )

        # Ensure openrouter/free is always at the top of the selectable list
        free_models.sort(key=lambda m: (0 if m.id == "openrouter/free" else 1, m.id.lower()))
        if not any(m.id == "openrouter/free" for m in free_models):
            free_models.insert(0, OpenRouterModelInfo(id="openrouter/free", name="OpenRouter Free Models Router"))

        if not free_only:
            with self._cache_lock:
                self._cached_catalog = raw_selected
                self._catalog_complete = True

        logger.info("Loaded %d OpenRouter %s model(s).", len(free_models), "free" if free_only else "account")
        return free_models

    def get_key_quota_summary(self, api_key: str, *, timeout: int = 12) -> str:
        """Query ``GET /api/v1/key`` for remaining free daily requests (best-effort)."""
        key = (api_key or "").strip()
        if not key:
            return ""
        register_secret_for_redaction(key)
        try:
            resp = self._session.get(f"{self.base_url}/key", headers=self._headers(key), timeout=(6, timeout))
            if not resp.ok:
                return ""
            resp.encoding = "utf-8"
            info = (resp.json() or {}).get("data") or {}
            daily = info.get("free_model_daily_requests")
            if isinstance(daily, dict):
                used = daily.get("used")
                limit = daily.get("limit")
                rem = daily.get("remaining")
                if limit is not None and rem is not None:
                    return f"Free daily quota: {rem}/{limit} left (used {used})"
            is_free_tier = info.get("is_free_tier")
            if is_free_tier is True:
                return "Free tier active (up to 50 free req/day, 20 req/min)"
            return ""
        except Exception:
            return ""

    def generate_chat(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_OPENROUTER_MODEL,
        messages: list[dict[str, str]],
        system_instruction: str = "",
        temperature: float = 0.7,
        timeout: int = 60,
        stream: bool = False,
        on_chunk: Callable[[str], None] | None = None,
        on_notice: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        fallback_models: list[str] | None = None,
        retry_delay_s: float = 0.8,
        attachments: list[Any] | None = None,
    ) -> OpenRouterResponse:
        """Send chat completion to OpenRouter models; paid models may incur account charges."""
        key = (api_key or "").strip()
        if not key:
            raise ProviderNotConfiguredError(
                "OpenRouter API key is missing. Add your key in Settings first.",
                provider="openrouter",
            )
        register_secret_for_redaction(key)

        candidates: list[str] = []
        for raw_id in [model, *(fallback_models or [])]:
            mid = (raw_id or "").strip()
            if mid and (mid == "openrouter/free" or mid.endswith(":free")) and mid not in candidates:
                candidates.append(mid)
        if not candidates:
            candidates = ["openrouter/free"]

        api_messages: list[dict[str, Any]] = []
        if system_instruction and system_instruction.strip():
            api_messages.append({"role": "system", "content": system_instruction.strip()})
        for m in messages:
            role = str(m.get("role", "user"))
            if role == "model":
                role = "assistant"
            if role not in ("system", "user", "assistant"):
                continue
            content = str(m.get("content", "")).strip()
            if content:
                api_messages.append({"role": role, "content": content})

        # Upgrade latest user message to OpenRouter multimodal parts if binary files are attached
        if attachments:
            media_parts: list[dict[str, Any]] = []
            for att in attachments:
                if not getattr(att, "supports_inline_binary", False):
                    continue
                kind = str(getattr(att, "kind", ""))
                mime = str(getattr(att, "mime_type", "application/octet-stream"))
                b64 = str(getattr(att, "base64_data", ""))
                fname = str(getattr(att, "name", "file"))
                if kind == "image":
                    media_parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                elif kind == "pdf":
                    media_parts.append({"type": "file", "file": {"filename": fname, "file_data": f"data:{mime};base64,{b64}"}})
                elif kind == "audio":
                    fmt = fname.rsplit(".", 1)[-1].lower() if "." in fname else "mp3"
                    media_parts.append({"type": "input_audio", "input_audio": {"data": b64, "format": fmt}})
            if media_parts:
                for turn in reversed(api_messages):
                    if turn["role"] == "user":
                        turn["content"] = [{"type": "text", "text": str(turn["content"])}, *media_parts]
                        break

        if not any(m["role"] == "user" for m in api_messages):
            raise ProviderError("Cannot send an empty message to OpenRouter.", provider="openrouter", recoverable=False)

        last_err: ProviderError | None = None
        primary_model = candidates[0]

        for idx, model_id in enumerate(candidates):
            if cancel_event and cancel_event.is_set():
                raise UserCancelledError(provider="openrouter")

            if idx > 0:
                if on_notice is not None:
                    on_notice(f"OpenRouter model '{candidates[idx - 1]}' unavailable/rate-limited. Trying '{model_id}'...")
                if retry_delay_s > 0:
                    time.sleep(min(retry_delay_s, 1.5))

            candidate_streamed = False

            def _candidate_chunk(chunk: str) -> None:
                nonlocal candidate_streamed
                candidate_streamed = True
                if on_chunk is not None:
                    on_chunk(chunk)

            payload: dict[str, Any] = {
                "model": model_id,
                "messages": api_messages,
                "temperature": max(0.0, min(2.0, float(temperature))),
                "stream": bool(stream and on_chunk is not None),
            }

            try:
                if stream and on_chunk is not None:
                    res = self._stream_chat(
                        api_key=key,
                        requested_model=model_id,
                        payload=payload,
                        timeout=timeout,
                        on_chunk=_candidate_chunk,
                        cancel_event=cancel_event,
                    )
                else:
                    res = self._unary_chat(
                        api_key=key,
                        requested_model=model_id,
                        payload=payload,
                        timeout=timeout,
                        cancel_event=cancel_event,
                    )
                if idx > 0:
                    res.fallback_note = f"Switched from '{primary_model}' to account model '{res.model}'."
                return res
            except (UserCancelledError, SecurityRefusalError, AuthenticationError):
                raise
            except ProviderError as exc:
                last_err = exc
                if (
                    not candidate_streamed
                    and exc.recoverable
                    and (exc.status_code is None or exc.status_code in _RETRYABLE_STATUS_CODES)
                    and idx + 1 < len(candidates)
                ):
                    logger.warning(
                        "OpenRouter model '%s' failed (HTTP %s); trying next available model.",
                        model_id,
                        exc.status_code,
                    )
                    continue
                raise

        assert last_err is not None
        raise last_err

    def _unary_chat(
        self,
        *,
        api_key: str,
        requested_model: str,
        payload: dict[str, Any],
        timeout: int,
        cancel_event: threading.Event | None,
    ) -> OpenRouterResponse:
        url = f"{self.base_url}/chat/completions"
        try:
            resp = self._session.post(url, headers=self._headers(api_key), json=payload, timeout=(10, timeout))
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"OpenRouter request timed out after {timeout}s.", provider="openrouter"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Cannot reach OpenRouter. Check your internet connection.", provider="openrouter"
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"OpenRouter network error: {redact_secrets(str(exc))}", provider="openrouter"
            ) from exc

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError(provider="openrouter")
        if not resp.ok:
            _raise_for_openrouter_error(resp, requested_model)

        try:
            resp.encoding = "utf-8"
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("OpenRouter returned invalid JSON.", provider="openrouter") from exc

        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(
                f"OpenRouter model '{requested_model}' returned no choices.",
                provider="openrouter",
                recoverable=True,
            )
        choice = choices[0]
        finish = str(choice.get("finish_reason") or "")
        if finish == "content_filter":
            raise SecurityRefusalError("OpenRouter refused to generate this response (content_filter).", provider="openrouter")
        msg = choice.get("message") or {}
        raw_content = msg.get("content")
        if isinstance(raw_content, list):
            text = "\n".join(
                str(p.get("text", "")) for p in raw_content if isinstance(p, dict) and p.get("text")
            )
        else:
            text = str(raw_content or "")
        if not text.strip():
            raise ProviderError(
                f"OpenRouter model '{requested_model}' returned an empty reply.",
                provider="openrouter",
                recoverable=True,
            )
        actual_model = str(data.get("model") or requested_model)
        logger.info("OpenRouter response received (model=%s, chars=%d).", actual_model, len(text))
        return OpenRouterResponse(text=text, model=actual_model, finish_reason=finish)

    def _stream_chat(
        self,
        *,
        api_key: str,
        requested_model: str,
        payload: dict[str, Any],
        timeout: int,
        on_chunk: Callable[[str], None],
        cancel_event: threading.Event | None,
    ) -> OpenRouterResponse:
        url = f"{self.base_url}/chat/completions"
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
                f"OpenRouter streaming request timed out after {timeout}s.", provider="openrouter"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Cannot reach OpenRouter. Check your internet connection.", provider="openrouter"
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"OpenRouter network error: {redact_secrets(str(exc))}", provider="openrouter"
            ) from exc

        try:
            if not resp.ok:
                _raise_for_openrouter_error(resp, requested_model)

            resp.encoding = "utf-8"
            accumulated: list[str] = []
            finish = ""
            actual_model = requested_model

            for raw_item in resp.iter_lines(decode_unicode=False):
                if cancel_event and cancel_event.is_set():
                    raise UserCancelledError(provider="openrouter")
                if not raw_item:
                    continue
                raw_line = raw_item.decode("utf-8", errors="replace") if isinstance(raw_item, (bytes, bytearray)) else str(raw_item)
                if raw_line.startswith(":"):
                    # SSE keep-alive comment from OpenRouter
                    continue
                if not raw_line.startswith("data:"):
                    continue
                data_str = raw_line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    if data_str == "[DONE]":
                        break
                    continue
                try:
                    event = json.loads(data_str)
                except ValueError:
                    continue
                if "error" in event:
                    err = event["error"]
                    msg = redact_secrets(str(err.get("message", err) if isinstance(err, dict) else err))
                    raise ProviderError(f"OpenRouter stream error: {msg}", provider="openrouter", recoverable=True)
                if event.get("model"):
                    actual_model = str(event["model"])
                choices = event.get("choices") or []
                if not choices:
                    continue
                c0 = choices[0]
                if c0.get("finish_reason"):
                    finish = str(c0["finish_reason"])
                delta = (c0.get("delta") or {}).get("content")
                if isinstance(delta, list):
                    delta = "".join(
                        str(p.get("text", "")) for p in delta if isinstance(p, dict) and p.get("text")
                    )
                if isinstance(delta, str) and delta:
                    accumulated.append(delta)
                    on_chunk(delta)

            full_text = "".join(accumulated)
            if not full_text.strip():
                if finish == "content_filter":
                    raise SecurityRefusalError("OpenRouter refused to generate this response.", provider="openrouter")
                raise ProviderError(
                    f"OpenRouter model '{requested_model}' returned an empty stream.",
                    provider="openrouter",
                    recoverable=True,
                )
            logger.info("OpenRouter stream finished (model=%s, chars=%d).", actual_model, len(full_text))
            return OpenRouterResponse(text=full_text, model=actual_model, finish_reason=finish)
        finally:
            resp.close()

    def test_connection(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_OPENROUTER_MODEL,
        timeout: int = 20,
    ) -> OpenRouterTestResult:
        """Perform a tiny real free-model ping to verify the OpenRouter key."""
        key = (api_key or "").strip()
        if not key:
            return OpenRouterTestResult(ok=False, message="Enter your OpenRouter API key first.")
        test_model = (model or "openrouter/free").strip()
        if test_model != "openrouter/free" and not test_model.endswith(":free"):
            return OpenRouterTestResult(
                ok=False,
                message="Skipped an unverified/paid model to avoid charges. Choose openrouter/free or a catalog-verified :free model.",
                model=test_model,
            )
        try:
            res = self.generate_chat(
                api_key=key,
                model=test_model,
                messages=[{"role": "user", "content": "Reply with OK only."}],
                timeout=timeout,
                stream=False,
                retry_delay_s=0.3,
            )
            quota = self.get_key_quota_summary(key, timeout=10)
            msg = f"OpenRouter connected via '{res.model}'."
            if quota:
                msg += f"  ({quota})"
            return OpenRouterTestResult(ok=True, message=msg, model=res.model, quota_summary=quota)
        except ProviderError as exc:
            return OpenRouterTestResult(ok=False, message=redact_secrets(str(exc)), model=model)
