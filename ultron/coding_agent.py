"""Dedicated coding agent router supporting Claude Code via OpenRouter Anthropic API.

Security & billing invariants:
- General chat (text, reasoning, image, video, audio, other) stays strictly FREE-ONLY.
- Coding requests only switch to Claude Code when the user explicitly selects
  that backend in Settings (never silently spends paid Anthropic credits).
- API keys are loaded strictly from CredentialStore / environment at call time and are
  never written into config.json, logs, or shell scripts.
- Export snippets always use placeholders (``<your-openrouter-api-key>``).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import requests

from .exceptions import (
    AuthenticationError,
    ProviderConnectionError,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderTimeoutError,
    UserCancelledError,
)
from .logger import get_logger, redact_secrets, register_secret_for_redaction

logger = get_logger("coding_agent")

CODING_BACKEND_FREE = "free"
CODING_BACKEND_CLAUDE = "claude_code"
VALID_CODING_BACKENDS = (CODING_BACKEND_FREE, CODING_BACKEND_CLAUDE)

CODING_BACKEND_LABELS: dict[str, str] = {
    CODING_BACKEND_FREE: "Free AI ($0 only)",
    CODING_BACKEND_CLAUDE: "Claude Code (OpenRouter Anthropic API — PAID)",
}

DEFAULT_CLAUDE_BASE_URL = "https://openrouter.ai/api"
DEFAULT_CLAUDE_SONNET_MODEL = "anthropic/claude-sonnet-4.6"
DEFAULT_CLAUDE_HAIKU_MODEL = "anthropic/claude-haiku-4.5"

BADGE_CLAUDE_CODE = "CLAUDE CODE"


@dataclass
class CodingResponse:
    """Result from a Claude Code coding request."""

    text: str
    backend: str       # "claude_code"
    badge: str         # "CLAUDE CODE"
    model: str
    via_cli: bool = False
    note: str = ""


def normalize_claude_base_url(url: str) -> str:
    """Normalize ANTHROPIC_BASE_URL (must NOT end with ``/v1`` — avoids ``/api/v1/v1/messages`` 404)."""
    cleaned = (url or DEFAULT_CLAUDE_BASE_URL).strip().rstrip("/")
    if cleaned.lower().endswith("/v1"):
        cleaned = cleaned[:-3].rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return DEFAULT_CLAUDE_BASE_URL
    return cleaned


def build_claude_env(
    openrouter_api_key: str,
    *,
    base_url: str = DEFAULT_CLAUDE_BASE_URL,
    sonnet_model: str = DEFAULT_CLAUDE_SONNET_MODEL,
    haiku_model: str = DEFAULT_CLAUDE_HAIKU_MODEL,
    inherit_os_env: bool = True,
) -> dict[str, str]:
    """Construct the exact OpenRouter Anthropic-compatible environment for Claude Code."""
    env = dict(os.environ) if inherit_os_env else {}
    norm_url = normalize_claude_base_url(base_url)
    env["OPENROUTER_API_KEY"] = openrouter_api_key
    env["ANTHROPIC_BASE_URL"] = norm_url
    env["ANTHROPIC_AUTH_TOKEN"] = openrouter_api_key
    # MUST be explicitly empty string so direct-Anthropic x-api-key never leaks or conflicts
    env["ANTHROPIC_API_KEY"] = ""
    if sonnet_model.strip():
        env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = sonnet_model.strip()
    if haiku_model.strip():
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = haiku_model.strip()
    return env


def detect_coding_clis() -> dict[str, str]:
    """Return resolved executable path for ``claude`` (empty if missing)."""
    return {
        "claude": shutil.which("claude") or "",
    }


def format_claude_export_snippets(
    *,
    base_url: str = DEFAULT_CLAUDE_BASE_URL,
    sonnet_model: str = DEFAULT_CLAUDE_SONNET_MODEL,
    haiku_model: str = DEFAULT_CLAUDE_HAIKU_MODEL,
) -> str:
    """Safe copyable shell config using placeholders (never leaks real API keys)."""
    url = normalize_claude_base_url(base_url)
    sm = sonnet_model.strip() or DEFAULT_CLAUDE_SONNET_MODEL
    hm = haiku_model.strip() or DEFAULT_CLAUDE_HAIKU_MODEL
    return (
        "# === Claude Code via OpenRouter (Bash / Zsh: ~/.bashrc or ~/.zshrc) ===\n"
        'export OPENROUTER_API_KEY="<your-openrouter-api-key>"\n'
        f'export ANTHROPIC_BASE_URL="{url}"\n'
        'export ANTHROPIC_AUTH_TOKEN="$OPENROUTER_API_KEY"\n'
        'export ANTHROPIC_API_KEY=""\n'
        f'export ANTHROPIC_DEFAULT_SONNET_MODEL="{sm}"\n'
        f'export ANTHROPIC_DEFAULT_HAIKU_MODEL="{hm}"\n'
        "# Run: claude\n\n"
        "# === Claude Code via OpenRouter (Windows PowerShell) ===\n"
        '$env:OPENROUTER_API_KEY = "<your-openrouter-api-key>"\n'
        f'$env:ANTHROPIC_BASE_URL = "{url}"\n'
        '$env:ANTHROPIC_AUTH_TOKEN = $env:OPENROUTER_API_KEY\n'
        '$env:ANTHROPIC_API_KEY = ""\n'
        f'$env:ANTHROPIC_DEFAULT_SONNET_MODEL = "{sm}"\n'
        f'$env:ANTHROPIC_DEFAULT_HAIKU_MODEL = "{hm}"\n'
        "# Run: claude\n"
    )



def _messages_to_prompt_text(messages: list[dict[str, str]]) -> str:
    """Flatten chat history into a single concise coding prompt for non-interactive CLIs."""
    lines: list[str] = []
    for m in messages[-10:]:
        role = str(m.get("role", "user")).upper()
        content = str(m.get("content", "")).strip()
        if content:
            lines.append(f"{role}:\n{content}")
    return "\n\n".join(lines).strip()


def run_claude_code(
    *,
    openrouter_api_key: str,
    messages: list[dict[str, str]],
    base_url: str = DEFAULT_CLAUDE_BASE_URL,
    sonnet_model: str = DEFAULT_CLAUDE_SONNET_MODEL,
    haiku_model: str = DEFAULT_CLAUDE_HAIKU_MODEL,
    system_instruction: str = "",
    prefer_cli: bool = True,
    timeout: int = 90,
    cancel_event: threading.Event | None = None,
) -> CodingResponse:
    """Route a coding request via Claude Code CLI or OpenRouter Anthropic Messages API."""
    key = (openrouter_api_key or "").strip()
    if not key:
        raise ProviderNotConfiguredError(
            "Claude Code (OpenRouter) requires your OpenRouter API key. Save it in Settings → OpenRouter API Key.",
            provider="claude_code",
        )
    register_secret_for_redaction(key)
    norm_url = normalize_claude_base_url(base_url)
    model_id = (sonnet_model or DEFAULT_CLAUDE_SONNET_MODEL).strip()
    if cancel_event and cancel_event.is_set():
        raise UserCancelledError(provider="claude_code")

    cli_path = shutil.which("claude") if prefer_cli else None
    if cli_path:
        env = build_claude_env(
            key,
            base_url=norm_url,
            sonnet_model=model_id,
            haiku_model=haiku_model,
        )
        prompt = _messages_to_prompt_text(messages)
        argv = [cli_path, "-p", prompt]
        try:
            res = subprocess.run(
                argv,
                shell=False,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(10, min(300, int(timeout))),
                check=False,
            )
            if res.returncode == 0 and (res.stdout or "").strip():
                return CodingResponse(
                    text=redact_secrets(res.stdout.strip()),
                    backend=CODING_BACKEND_CLAUDE,
                    badge=BADGE_CLAUDE_CODE,
                    model=model_id,
                    via_cli=True,
                    note=f"Executed via claude CLI → {norm_url} (paid Anthropic model).",
                )
            err = redact_secrets((res.stderr or res.stdout or "").strip())
            logger.warning("claude CLI returned exit %d (%s); falling back to HTTP Messages API.", res.returncode, err[:160])
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("claude CLI unavailable (%s); falling back to HTTP Messages API.", exc)

    # Direct HTTP call to OpenRouter's Anthropic-compatible POST {base_url}/v1/messages
    endpoint = f"{norm_url}/v1/messages"
    api_msgs: list[dict[str, str]] = []
    for m in messages:
        role = "assistant" if str(m.get("role", "")) in ("assistant", "model") else "user"
        content = str(m.get("content", "")).strip()
        if not content or str(m.get("role", "")) == "system":
            continue
        if not api_msgs and role == "assistant":
            continue
        if api_msgs and api_msgs[-1]["role"] == role:
            api_msgs[-1]["content"] += "\n\n" + content
        else:
            api_msgs.append({"role": role, "content": content})

    if not api_msgs or not any(m["role"] == "user" for m in api_msgs):
        raise ProviderError("Cannot send an empty message to Claude Code.", provider="claude_code", recoverable=False)

    payload: dict[str, Any] = {
        "model": model_id,
        "max_tokens": 4096,
        "messages": api_msgs,
    }
    if system_instruction.strip():
        payload["system"] = system_instruction.strip()

    headers = {
        "Authorization": f"Bearer {key}",
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }

    t0 = time.monotonic()
    try:
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=(10, timeout))
    except requests.Timeout as exc:
        raise ProviderTimeoutError(f"Claude Code (OpenRouter) timed out after {timeout}s.", provider="claude_code") from exc
    except requests.ConnectionError as exc:
        raise ProviderConnectionError(f"Could not connect to {norm_url}.", provider="claude_code") from exc
    except requests.RequestException as exc:
        raise ProviderConnectionError(f"Claude Code network error: {redact_secrets(str(exc))}", provider="claude_code") from exc

    if cancel_event and cancel_event.is_set():
        raise UserCancelledError(provider="claude_code")

    if resp.status_code in (401, 403):
        raise AuthenticationError(
            f"Claude Code / OpenRouter rejected the key (HTTP {resp.status_code}). Check your OpenRouter API key.",
            provider="claude_code",
            status_code=resp.status_code,
        )
    if not resp.ok:
        detail = redact_secrets((resp.text or "")[:240])
        raise ProviderError(
            f"Claude Code (OpenRouter) error HTTP {resp.status_code} on '{model_id}': {detail}",
            provider="claude_code",
            status_code=resp.status_code,
            recoverable=(resp.status_code >= 500 or resp.status_code == 429),
        )

    resp.encoding = "utf-8"
    try:
        data = resp.json()
    except ValueError as exc:
        raise ProviderError("Claude Code (OpenRouter) returned invalid JSON.", provider="claude_code") from exc
    blocks = data.get("content") or []
    parts = [str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    text = "\n".join(parts).strip()
    if not text:
        raise ProviderError("Claude Code returned an empty response.", provider="claude_code")
    elapsed_ms = (time.monotonic() - t0) * 1000
    return CodingResponse(
        text=text,
        backend=CODING_BACKEND_CLAUDE,
        badge=BADGE_CLAUDE_CODE,
        model=str(data.get("model") or model_id),
        via_cli=False,
        note=f"OpenRouter Anthropic API ({norm_url}/v1/messages) · {elapsed_ms:.0f} ms (paid Anthropic model).",
    )
