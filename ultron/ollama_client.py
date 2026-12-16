"""Real Ollama local AI client using Ollama's REST API (/api/tags, /api/chat)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from . import DEFAULT_OLLAMA_URL
from .config import validate_ollama_url
from .exceptions import (
    ConfigError,
    ModelUnavailableError,
    ProviderConnectionError,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderTimeoutError,
    UserCancelledError,
)
from .gemini_client import ConnectionTestResult
from .logger import get_logger

logger = get_logger("ollama_client")


@dataclass
class OllamaModelInfo:
    """Metadata for a locally installed Ollama model."""

    name: str
    size_bytes: int = 0
    parameter_size: str = ""
    quantization: str = ""
    family: str = ""
    modified_at: str = ""

    @property
    def display_size(self) -> str:
        if self.size_bytes <= 0:
            return "—"
        gb = self.size_bytes / (1024 ** 3)
        if gb >= 1.0:
            return f"{gb:.1f} GB"
        mb = self.size_bytes / (1024 ** 2)
        return f"{mb:.0f} MB"


@dataclass
class OllamaStatus:
    """Complete detection snapshot for local Ollama."""

    installed: bool
    executable_path: str
    running: bool
    url: str
    version: str = ""
    models: list[OllamaModelInfo] | None = None
    error: str = ""


@dataclass
class OllamaResponse:
    """Structured result returned by Ollama ``/api/chat``."""

    text: str
    model: str
    done_reason: str = ""


def detect_ollama_binary() -> tuple[bool, str]:
    """Check whether the ``ollama`` CLI executable is installed on this machine."""
    found = shutil.which("ollama")
    if found:
        return True, found

    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Ollama" / "ollama.exe",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return True, str(candidate)
    else:
        for candidate in (Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")):
            if candidate.is_file():
                return True, str(candidate)
    return False, ""


def _extract_ollama_error(response: requests.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"]).strip()
    except Exception:
        pass
    return (response.text or "").strip()[:220] or f"HTTP {response.status_code}"


class OllamaClient:
    """Thread-safe REST client for local or custom Ollama instances."""

    def __init__(self) -> None:
        self._session = requests.Session()

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

    @staticmethod
    def _normalize_url(base_url: str) -> str:
        try:
            return validate_ollama_url(base_url or DEFAULT_OLLAMA_URL)
        except ConfigError as exc:
            raise ProviderError(str(exc), provider="ollama", recoverable=False) from exc

    def get_version(self, base_url: str = DEFAULT_OLLAMA_URL, *, timeout: int = 3) -> str:
        """Query ``GET /api/version``; returns version string or raises on failure."""
        url = self._normalize_url(base_url)
        try:
            resp = self._session.get(f"{url}/api/version", timeout=(2, timeout))
            if resp.ok:
                data = resp.json()
                return str(data.get("version", "unknown")).strip()
        except Exception:
            pass
        # Older Ollama builds might not implement /api/version; probe /api/tags
        try:
            resp = self._session.get(f"{url}/api/tags", timeout=(2, timeout))
            if resp.ok:
                return "running"
            raise ProviderConnectionError(
                f"Ollama responded with HTTP {resp.status_code} at {url}.",
                provider="ollama",
            )
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Timed out contacting Ollama at {url}.", provider="ollama"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                f"Ollama service is not reachable at {url}. Start Ollama or check the URL in Settings.",
                provider="ollama",
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Failed to contact Ollama at {url}: {exc}", provider="ollama"
            ) from exc

    def list_models(self, base_url: str = DEFAULT_OLLAMA_URL, *, timeout: int = 5) -> list[OllamaModelInfo]:
        """Fetch installed models from ``GET /api/tags``."""
        url = self._normalize_url(base_url)
        try:
            resp = self._session.get(f"{url}/api/tags", timeout=(3, timeout))
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Timed out listing Ollama models at {url}.", provider="ollama"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                f"Cannot connect to Ollama at {url}. Make sure the Ollama service is running.",
                provider="ollama",
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Error contacting Ollama at {url}: {exc}", provider="ollama"
            ) from exc

        if not resp.ok:
            raise ProviderError(
                f"Ollama failed to list models (HTTP {resp.status_code}): {_extract_ollama_error(resp)}",
                provider="ollama",
                status_code=resp.status_code,
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Ollama returned invalid JSON from /api/tags.", provider="ollama") from exc

        models: list[OllamaModelInfo] = []
        for entry in data.get("models") or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("model") or "").strip()
            if not name:
                continue
            details = entry.get("details") or {}
            models.append(
                OllamaModelInfo(
                    name=name,
                    size_bytes=int(entry.get("size") or 0),
                    parameter_size=str(details.get("parameter_size") or ""),
                    quantization=str(details.get("quantization_level") or ""),
                    family=str(details.get("family") or ""),
                    modified_at=str(entry.get("modified_at") or ""),
                )
            )
        return sorted(models, key=lambda m: m.name.lower())

    def detect_status(self, base_url: str = DEFAULT_OLLAMA_URL, *, timeout: int = 4) -> OllamaStatus:
        """Inspect installation state, service reachability, version, and local models."""
        installed, exe_path = detect_ollama_binary()
        try:
            url = self._normalize_url(base_url)
        except ProviderError as exc:
            return OllamaStatus(
                installed=installed,
                executable_path=exe_path,
                running=False,
                url=base_url,
                error=str(exc),
            )

        try:
            version = self.get_version(url, timeout=timeout)
            models = self.list_models(url, timeout=timeout)
            return OllamaStatus(
                installed=installed,
                executable_path=exe_path,
                running=True,
                url=url,
                version=version,
                models=models,
            )
        except ProviderError as exc:
            return OllamaStatus(
                installed=installed,
                executable_path=exe_path,
                running=False,
                url=url,
                error=str(exc),
            )

    def chat(
        self,
        *,
        base_url: str = DEFAULT_OLLAMA_URL,
        model: str,
        messages: list[dict[str, str]],
        system_instruction: str = "",
        temperature: float = 0.7,
        timeout: int = 60,
        stream: bool = False,
        on_chunk: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        attachments: list[Any] | None = None,
    ) -> OllamaResponse:
        """Send a multi-turn conversation to Ollama ``POST /api/chat``."""
        url = self._normalize_url(base_url)
        model_name = (model or "").strip()
        if not model_name:
            raise ProviderNotConfiguredError(
                "No Ollama model is selected. Detect Ollama and select a model in Settings.",
                provider="ollama",
            )

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError(provider="ollama")

        formatted: list[dict[str, Any]] = []
        if system_instruction and system_instruction.strip():
            formatted.append({"role": "system", "content": system_instruction.strip()})
        for msg in messages:
            role = str(msg.get("role", "")).strip().lower()
            content = str(msg.get("content", "")).strip()
            if not content or role == "system":
                continue
            ollama_role = "assistant" if role in ("assistant", "model") else "user"
            formatted.append({"role": ollama_role, "content": content})

        if attachments:
            img_b64s = [
                str(getattr(att, "base64_data", ""))
                for att in attachments
                if getattr(att, "kind", "") == "image" and getattr(att, "base64_data", "")
            ]
            if img_b64s:
                for turn in reversed(formatted):
                    if turn["role"] == "user":
                        turn["images"] = img_b64s
                        break

        if not any(m["role"] == "user" for m in formatted):
            raise ProviderError("Cannot send an empty message to Ollama.", provider="ollama", recoverable=False)

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": formatted,
            "stream": bool(stream and on_chunk is not None),
            "options": {"temperature": max(0.0, min(2.0, float(temperature)))},
        }

        endpoint = f"{url}/api/chat"
        if payload["stream"]:
            return self._stream_chat(
                endpoint=endpoint,
                model_name=model_name,
                payload=payload,
                timeout=timeout,
                on_chunk=on_chunk,  # type: ignore[arg-type]
                cancel_event=cancel_event,
            )

        try:
            resp = self._session.post(endpoint, json=payload, timeout=(5, timeout))
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Ollama request timed out after {timeout}s. Try a smaller model or increase timeout.",
                provider="ollama",
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                f"Could not connect to Ollama at {url}. Make sure Ollama is running.",
                provider="ollama",
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(
                f"Ollama network error: {exc}", provider="ollama"
            ) from exc

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError(provider="ollama")

        if not resp.ok:
            self._raise_for_ollama_error(resp, model_name)

        try:
            resp.encoding = "utf-8"
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Ollama returned invalid JSON from /api/chat.", provider="ollama") from exc

        if data.get("error"):
            self._raise_error_text(str(data["error"]), model_name, status_code=resp.status_code)

        message = data.get("message") or {}
        content = str(message.get("content", ""))
        if not content.strip():
            raise ProviderError(
                f"Ollama model '{model_name}' returned an empty response.",
                provider="ollama",
                recoverable=True,
            )
        logger.info("Ollama response received (model=%s, chars=%d).", model_name, len(content))
        return OllamaResponse(text=content, model=model_name, done_reason=str(data.get("done_reason") or ""))

    def _stream_chat(
        self,
        *,
        endpoint: str,
        model_name: str,
        payload: dict[str, Any],
        timeout: int,
        on_chunk: Callable[[str], None],
        cancel_event: threading.Event | None,
    ) -> OllamaResponse:
        try:
            resp = self._session.post(endpoint, json=payload, timeout=(5, timeout), stream=True)
        except requests.Timeout as exc:
            raise ProviderTimeoutError(
                f"Ollama streaming request timed out after {timeout}s.", provider="ollama"
            ) from exc
        except requests.ConnectionError as exc:
            raise ProviderConnectionError(
                "Could not connect to Ollama. Make sure Ollama is running.", provider="ollama"
            ) from exc
        except requests.RequestException as exc:
            raise ProviderConnectionError(f"Ollama network error: {exc}", provider="ollama") from exc

        try:
            if not resp.ok:
                self._raise_for_ollama_error(resp, model_name)

            resp.encoding = "utf-8"
            chunks: list[str] = []
            done_reason = ""
            for raw_item in resp.iter_lines(decode_unicode=False):
                if cancel_event and cancel_event.is_set():
                    raise UserCancelledError(provider="ollama")
                if not raw_item:
                    continue
                raw_line = raw_item.decode("utf-8", errors="replace") if isinstance(raw_item, (bytes, bytearray)) else str(raw_item)
                try:
                    event = json.loads(raw_line)
                except ValueError:
                    continue
                if event.get("error"):
                    self._raise_error_text(str(event["error"]), model_name, status_code=resp.status_code)
                part = str((event.get("message") or {}).get("content", ""))
                if part:
                    chunks.append(part)
                    on_chunk(part)
                if event.get("done"):
                    done_reason = str(event.get("done_reason") or "")
                    break

            full_text = "".join(chunks)
            if not full_text.strip():
                raise ProviderError(
                    f"Ollama model '{model_name}' returned an empty stream.",
                    provider="ollama",
                    recoverable=True,
                )
            logger.info("Ollama stream finished (model=%s, chars=%d).", model_name, len(full_text))
            return OllamaResponse(text=full_text, model=model_name, done_reason=done_reason)
        finally:
            resp.close()

    @classmethod
    def _raise_for_ollama_error(cls, response: requests.Response, model_name: str) -> None:
        detail = _extract_ollama_error(response)
        cls._raise_error_text(detail, model_name, status_code=response.status_code)

    @staticmethod
    def _raise_error_text(detail: str, model_name: str, *, status_code: int = 500) -> None:
        low = detail.lower()
        if status_code == 404 or "not found" in low or "pull" in low:
            raise ModelUnavailableError(
                f"Ollama model '{model_name}' is not available locally ({detail}). "
                f"Run 'ollama pull {model_name}' or select another installed model.",
                provider="ollama",
                status_code=status_code,
            )
        if "memory" in low or "oom" in low or "load" in low:
            raise ProviderError(
                f"Ollama failed to load model '{model_name}': {detail}. "
                "Try closing heavy apps or using a smaller quantized model.",
                provider="ollama",
                status_code=status_code,
                recoverable=True,
            )
        raise ProviderError(
            f"Ollama error (HTTP {status_code}): {detail}",
            provider="ollama",
            status_code=status_code,
            recoverable=True,
        )

    def test_connection(
        self,
        base_url: str = DEFAULT_OLLAMA_URL,
        model: str = "",
        *,
        timeout: int = 20,
    ) -> ConnectionTestResult:
        """Actively test Ollama connectivity, installed models, and optional chat probe."""
        start = time.monotonic()
        status = self.detect_status(base_url, timeout=min(timeout, 8))
        if not status.running:
            elapsed = (time.monotonic() - start) * 1000.0
            install_hint = " (Ollama executable detected)" if status.installed else " (Ollama executable not found)"
            return ConnectionTestResult(
                ok=False,
                message=f"{status.error}{install_hint}",
                latency_ms=elapsed,
                model=model,
            )

        model_names = [m.name for m in (status.models or [])]
        if not model_names:
            elapsed = (time.monotonic() - start) * 1000.0
            return ConnectionTestResult(
                ok=True,
                message=(
                    f"Ollama {status.version} is running at {status.url}, but no models are installed yet. "
                    "Pull one with: ollama pull llama3.2"
                ),
                latency_ms=elapsed,
                available_models=[],
            )

        selected = model.strip() or model_names[0]
        if selected not in model_names:
            elapsed = (time.monotonic() - start) * 1000.0
            return ConnectionTestResult(
                ok=False,
                message=(
                    f"Ollama {status.version} is running, but model '{selected}' is not installed. "
                    f"Available: {', '.join(model_names[:6])}"
                ),
                latency_ms=elapsed,
                model=selected,
                available_models=model_names,
            )

        try:
            res = self.chat(
                base_url=base_url,
                model=selected,
                messages=[{"role": "user", "content": "Reply with OK"}],
                temperature=0.0,
                timeout=timeout,
                stream=False,
            )
            elapsed = (time.monotonic() - start) * 1000.0
            return ConnectionTestResult(
                ok=True,
                message=f"Ollama {status.version} connected using '{selected}' in {elapsed:.0f} ms. Reply: '{res.text.strip()[:40]}'",
                latency_ms=elapsed,
                model=selected,
                available_models=model_names,
            )
        except ProviderError as exc:
            elapsed = (time.monotonic() - start) * 1000.0
            return ConnectionTestResult(
                ok=False,
                message=str(exc),
                latency_ms=elapsed,
                model=selected,
                available_models=model_names,
            )
