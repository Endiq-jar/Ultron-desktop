"""Hybrid AI Brain orchestrating Gemini Free, OpenRouter Free, and Ollama Local.

Smart free-only routing:
- Detects task category (``text``, ``reasoning``, ``coding``, ``image``, ``video``,
  ``audio``, ``other``) or honors the user's manual override.
- Automatically selects the best available FREE-tier model for each provider
  (NEVER silently selects paid-only models!).

Mode behavior:
- ``gemini``: Uses Gemini Free only.
- ``openrouter``: Uses OpenRouter Free only (``:free`` / ``openrouter/free``).
- ``ollama``: Uses Ollama Local only.
- ``hybrid``: Tries Gemini Free → OpenRouter Free → Ollama Local, skipping
  unconfigured/disabled providers cleanly and tagging fallbacks explicitly.

Strict non-fallback rules:
- NEVER falls back after ``UserCancelledError`` (user clicked Stop/Cancel).
- NEVER falls back after ``SecurityRefusalError`` (safety/policy refusal).
- NEVER fakes success when no provider is configured or reachable.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from . import AI_MODE_GEMINI, AI_MODE_HYBRID, AI_MODE_OLLAMA, AI_MODE_OPENROUTER
from .coding_agent import (
    BADGE_CLAUDE_CODE,
    CODING_BACKEND_CLAUDE,
    run_claude_code,
)
from .config import ConfigManager, UltronConfig
from .exceptions import (
    ProviderError,
    ProviderNotConfiguredError,
    SecurityRefusalError,
    UserCancelledError,
)
from .gemini_client import GeminiClient
from .logger import get_logger, redact_secrets
from .ollama_client import OllamaClient
from .openrouter_client import OpenRouterClient
from .task_router import (
    TASK_AUTO,
    TASK_CODING,
    TASK_TEXT,
    detect_task_category,
    select_free_gemini_model,
    select_free_openrouter_models,
)

logger = get_logger("brain")

BADGE_GEMINI = "GEMINI ONLINE"
BADGE_OPENROUTER = "OPENROUTER FREE"
BADGE_OLLAMA = "OLLAMA LOCAL"
BADGE_HYBRID_FALLBACK = "HYBRID FALLBACK"


@dataclass
class BrainResponse:
    """Complete result from one AI chat turn."""

    text: str
    provider: str           # "gemini" | "openrouter" | "ollama"
    provider_badge: str     # "GEMINI ONLINE" | "OPENROUTER FREE" | "OLLAMA LOCAL" | "HYBRID FALLBACK"
    model: str
    fallback_used: bool = False
    fallback_reason: str = ""
    task_category: str = TASK_TEXT
    routing_note: str = ""


def trim_messages_for_context(
    messages: list[dict[str, str]],
    *,
    max_messages: int = 20,
    max_chars: int = 24000,
) -> list[dict[str, str]]:
    """Trim conversation history cleanly so unbounded context is never sent to providers."""
    valid = [
        {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
        for m in messages
        if str(m.get("content", "")).strip() and str(m.get("role", "")) in ("user", "assistant", "model")
    ]
    if not valid:
        return []

    recent = valid[-max(2, max_messages):]
    selected: list[dict[str, str]] = []
    total_chars = 0
    for msg in reversed(recent):
        msg_len = len(msg["content"])
        if selected and total_chars + msg_len > max_chars:
            break
        selected.append(msg)
        total_chars += msg_len
    selected.reverse()

    if not selected:
        last = valid[-1]
        return [{"role": last["role"], "content": last["content"][-max_chars:]}]
    return selected


class UltronBrain:
    """High-level 3-provider Hybrid Free AI controller used by the UI and tests."""

    def __init__(
        self,
        config_manager: ConfigManager,
        gemini_client: GeminiClient | None = None,
        ollama_client: OllamaClient | None = None,
        openrouter_client: OpenRouterClient | None = None,
    ) -> None:
        self.config_manager = config_manager
        self.gemini = gemini_client or GeminiClient()
        self.ollama = ollama_client or OllamaClient()
        self.openrouter = openrouter_client or OpenRouterClient()

    def close(self) -> None:
        """Close network sessions held by provider clients."""
        self.gemini.close()
        self.openrouter.close()
        self.ollama.close()

    def compute_header_status(self, *, ollama_running: bool | None = None) -> tuple[str, str]:
        """Compute an honest status label and color key reflecting real configuration state."""
        cfg = self.config_manager.config
        gemini_ready = cfg.online_ai_enabled and bool(self.config_manager.get_gemini_api_key())
        openrouter_ready = cfg.openrouter_enabled and bool(self.config_manager.get_openrouter_api_key())
        ollama_configured = cfg.local_ai_enabled and bool(cfg.ollama_model)
        if ollama_running is False:
            ollama_ready = False
        else:
            ollama_ready = ollama_configured

        if cfg.ai_mode == AI_MODE_GEMINI:
            if not cfg.online_ai_enabled:
                return "AI NOT CONFIGURED", "warn"
            return ("ONLINE", "ok") if gemini_ready else ("AI NOT CONFIGURED", "warn")

        if cfg.ai_mode == AI_MODE_OPENROUTER:
            if not cfg.openrouter_enabled:
                return "AI NOT CONFIGURED", "warn"
            return ("OPENROUTER FREE", "ok") if openrouter_ready else ("AI NOT CONFIGURED", "warn")

        if cfg.ai_mode == AI_MODE_OLLAMA:
            if not cfg.local_ai_enabled:
                return "AI NOT CONFIGURED", "warn"
            if ollama_running is False:
                return "OFFLINE", "error"
            return ("LOCAL MODE", "local") if ollama_ready else ("AI NOT CONFIGURED", "warn")

        # Hybrid mode
        online_count = int(gemini_ready) + int(openrouter_ready)
        if (online_count >= 1 and ollama_ready) or online_count >= 2:
            return "HYBRID MODE", "hybrid"
        if gemini_ready:
            return "ONLINE", "ok"
        if openrouter_ready:
            return "OPENROUTER FREE", "ok"
        if ollama_ready:
            return "LOCAL MODE", "local"
        return "AI NOT CONFIGURED", "warn"

    def ask(
        self,
        messages: list[dict[str, str]],
        *,
        on_chunk: Callable[[str], None] | None = None,
        on_provider_notice: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        config_override: UltronConfig | None = None,
        task_override: str = TASK_AUTO,
        attached_extension: str = "",
        attachments: list[object] | None = None,
    ) -> BrainResponse:
        """Route a chat conversation across Gemini Free, OpenRouter Free, and Ollama."""
        cfg = config_override or self.config_manager.config
        trimmed = trim_messages_for_context(
            messages,
            max_messages=cfg.max_history_messages,
            max_chars=cfg.max_context_chars,
        )
        if not trimmed or not any(m["role"] == "user" for m in trimmed):
            raise ProviderError("Please enter a message before sending.", recoverable=False)

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError()

        eff_ext = attached_extension
        if not eff_ext and attachments:
            for att in attachments:
                kind = str(getattr(att, "kind", ""))
                ext = str(getattr(att, "extension", ""))
                if kind in ("image", "video", "audio") and ext:
                    eff_ext = ext
                    break
            if not eff_ext:
                eff_ext = str(getattr(attachments[0], "extension", ""))

        eff_override = task_override if task_override != TASK_AUTO else cfg.preferred_task_type
        task_cat = detect_task_category(
            trimmed,
            override=eff_override,
            attached_extension=eff_ext,
        )

        # Dedicated coding agent routing (Claude Code via OpenRouter Anthropic API)
        # Only activates when the user explicitly selects Claude Code in Settings.
        if task_cat == TASK_CODING and cfg.coding_backend == CODING_BACKEND_CLAUDE:
            return self._call_coding_backend(
                cfg,
                trimmed,
                on_chunk=on_chunk,
                on_provider_notice=on_provider_notice,
                cancel_event=cancel_event,
            )

        mode = cfg.ai_mode
        if mode == AI_MODE_GEMINI:
            return self._call_gemini(
                cfg,
                trimmed,
                task_category=task_cat,
                on_chunk=on_chunk,
                on_provider_notice=on_provider_notice,
                cancel_event=cancel_event,
                attachments=attachments,
            )

        if mode == AI_MODE_OPENROUTER:
            return self._call_openrouter(
                cfg,
                trimmed,
                task_category=task_cat,
                on_chunk=on_chunk,
                on_provider_notice=on_provider_notice,
                cancel_event=cancel_event,
                attachments=attachments,
            )

        if mode == AI_MODE_OLLAMA:
            return self._call_ollama(
                cfg,
                trimmed,
                task_category=task_cat,
                on_chunk=on_chunk,
                cancel_event=cancel_event,
                attachments=attachments,
            )

        if mode == AI_MODE_HYBRID:
            return self._call_hybrid(
                cfg,
                trimmed,
                task_category=task_cat,
                on_chunk=on_chunk,
                on_provider_notice=on_provider_notice,
                cancel_event=cancel_event,
                attachments=attachments,
            )

        raise ProviderError(f"Unknown AI mode '{mode}'.", recoverable=False)

    def _call_coding_backend(
        self,
        cfg: UltronConfig,
        messages: list[dict[str, str]],
        *,
        on_chunk: Callable[[str], None] | None,
        on_provider_notice: Callable[[str], None] | None,
        cancel_event: threading.Event | None,
    ) -> BrainResponse:
        if on_provider_notice is not None:
            on_provider_notice(
                f"Routing coding request to Claude Code ({cfg.claude_sonnet_model}) via {cfg.claude_base_url} (paid Anthropic model)."
            )
        res = run_claude_code(
            openrouter_api_key=self.config_manager.get_openrouter_api_key(),
            messages=messages,
            base_url=cfg.claude_base_url,
            sonnet_model=cfg.claude_sonnet_model,
            haiku_model=cfg.claude_haiku_model,
            system_instruction=cfg.system_instruction,
            prefer_cli=cfg.coding_prefer_cli,
            timeout=cfg.request_timeout,
            cancel_event=cancel_event,
        )
        if on_chunk is not None:
            on_chunk(res.text)
        return BrainResponse(
            text=res.text,
            provider="claude_code",
            provider_badge=BADGE_CLAUDE_CODE,
            model=res.model,
            fallback_used=False,
            task_category=TASK_CODING,
            routing_note=res.note,
        )

    def _call_gemini(
        self,
        cfg: UltronConfig,
        messages: list[dict[str, str]],
        *,
        task_category: str,
        on_chunk: Callable[[str], None] | None,
        on_provider_notice: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None,
        fallback_reason: str = "",
        attachments: list[object] | None = None,
    ) -> BrainResponse:
        if not cfg.online_ai_enabled:
            raise ProviderNotConfiguredError(
                "Online AI (Gemini) is disabled in Settings. Enable it or switch modes.",
                provider="gemini",
            )
        api_key = self.config_manager.get_gemini_api_key()
        if not api_key:
            raise ProviderNotConfiguredError(
                "Gemini API key is not configured. Open Settings, paste your key into "
                "'Gemini API Key', and click 'Save Key' (or 'Save Settings').",
                provider="gemini",
            )

        cached = []
        if hasattr(self.gemini, "get_cached_free_models"):
            try:
                cached = self.gemini.get_cached_free_models()
            except Exception:
                cached = []
        sel = select_free_gemini_model(
            task_category,
            preferred=cfg.gemini_model,
            available_models=cached or None,
            auto_route=cfg.auto_route_models,
            messages=messages,
        )
        chosen_model = sel.model
        if sel.note and on_provider_notice is not None:
            on_provider_notice(sel.note)

        res = self.gemini.generate_chat(
            api_key=api_key,
            model=chosen_model,
            messages=messages,
            system_instruction=cfg.system_instruction,
            temperature=cfg.temperature,
            timeout=cfg.request_timeout,
            stream=cfg.stream_responses and on_chunk is not None,
            on_chunk=on_chunk,
            on_notice=on_provider_notice,
            cancel_event=cancel_event,
            **({"attachments": attachments} if attachments else {}),
        )
        note = getattr(res, "fallback_note", "") or ""
        combined_reason = fallback_reason or note
        return BrainResponse(
            text=res.text,
            provider="gemini",
            provider_badge=BADGE_HYBRID_FALLBACK if fallback_reason else BADGE_GEMINI,
            model=res.model,
            fallback_used=bool(combined_reason),
            fallback_reason=combined_reason,
            task_category=task_category,
            routing_note=sel.note,
        )

    def _call_openrouter(
        self,
        cfg: UltronConfig,
        messages: list[dict[str, str]],
        *,
        task_category: str,
        on_chunk: Callable[[str], None] | None,
        on_provider_notice: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None,
        fallback_reason: str = "",
        attachments: list[object] | None = None,
    ) -> BrainResponse:
        if not cfg.openrouter_enabled:
            raise ProviderNotConfiguredError(
                "OpenRouter Free is disabled in Settings. Enable it or switch modes.",
                provider="openrouter",
            )
        api_key = self.config_manager.get_openrouter_api_key()
        if not api_key:
            raise ProviderNotConfiguredError(
                "OpenRouter API key is not configured. Open Settings, paste your key into "
                "'OpenRouter API Key', and click 'Save Key'.",
                provider="openrouter",
            )

        catalog = []
        if hasattr(self.openrouter, "get_cached_catalog"):
            try:
                catalog = self.openrouter.get_cached_catalog()
            except Exception:
                catalog = []
        primary_or, fallbacks_or, note_or = select_free_openrouter_models(
            task_category,
            preferred=cfg.openrouter_model,
            catalog=catalog or None,
            auto_route=cfg.auto_route_models,
            messages=messages,
        )
        if note_or and on_provider_notice is not None:
            on_provider_notice(note_or)

        res = self.openrouter.generate_chat(
            api_key=api_key,
            model=primary_or,
            fallback_models=fallbacks_or,
            messages=messages,
            system_instruction=cfg.system_instruction,
            temperature=cfg.temperature,
            timeout=cfg.request_timeout,
            stream=cfg.stream_responses and on_chunk is not None,
            on_chunk=on_chunk,
            on_notice=on_provider_notice,
            cancel_event=cancel_event,
            **({"attachments": attachments} if attachments else {}),
        )
        or_note = getattr(res, "fallback_note", "") or ""
        combined_reason = fallback_reason or or_note
        return BrainResponse(
            text=res.text,
            provider="openrouter",
            provider_badge=BADGE_HYBRID_FALLBACK if fallback_reason else BADGE_OPENROUTER,
            model=res.model,
            fallback_used=bool(combined_reason),
            fallback_reason=combined_reason,
            task_category=task_category,
            routing_note=note_or,
        )

    def _call_ollama(
        self,
        cfg: UltronConfig,
        messages: list[dict[str, str]],
        *,
        task_category: str = TASK_TEXT,
        on_chunk: Callable[[str], None] | None,
        cancel_event: threading.Event | None,
        fallback_reason: str = "",
        attachments: list[object] | None = None,
    ) -> BrainResponse:
        if not cfg.local_ai_enabled:
            raise ProviderNotConfiguredError(
                "Local AI (Ollama) is disabled in Settings. Enable it or switch to Gemini/OpenRouter.",
                provider="ollama",
            )
        if not cfg.ollama_model:
            raise ProviderNotConfiguredError(
                "No Ollama model is selected. Click Detect Ollama in Settings and choose an installed model.",
                provider="ollama",
            )

        res = self.ollama.chat(
            base_url=cfg.ollama_url,
            model=cfg.ollama_model,
            messages=messages,
            system_instruction=cfg.system_instruction,
            temperature=cfg.temperature,
            timeout=cfg.request_timeout,
            stream=cfg.stream_responses and on_chunk is not None,
            on_chunk=on_chunk,
            cancel_event=cancel_event,
            **({"attachments": attachments} if attachments else {}),
        )
        return BrainResponse(
            text=res.text,
            provider="ollama",
            provider_badge=BADGE_HYBRID_FALLBACK if fallback_reason else BADGE_OLLAMA,
            model=res.model,
            fallback_used=bool(fallback_reason),
            fallback_reason=fallback_reason,
            task_category=task_category,
        )

    def _call_hybrid(
        self,
        cfg: UltronConfig,
        messages: list[dict[str, str]],
        *,
        task_category: str,
        on_chunk: Callable[[str], None] | None,
        on_provider_notice: Callable[[str], None] | None,
        cancel_event: threading.Event | None,
        attachments: list[object] | None = None,
    ) -> BrainResponse:
        """Try Gemini Free → OpenRouter Free → Ollama Local on recoverable failures."""
        errors: list[tuple[str, str]] = []
        streamed_any = False

        def _tracked_chunk(chunk: str) -> None:
            nonlocal streamed_any
            streamed_any = True
            if on_chunk is not None:
                on_chunk(chunk)

        # 1. Gemini Free
        if cfg.online_ai_enabled:
            try:
                return self._call_gemini(
                    cfg,
                    messages,
                    task_category=task_category,
                    on_chunk=_tracked_chunk if on_chunk is not None else None,
                    on_provider_notice=on_provider_notice,
                    cancel_event=cancel_event,
                    attachments=attachments,
                )
            except (UserCancelledError, SecurityRefusalError):
                raise
            except ProviderError as exc:
                if not exc.recoverable:
                    raise
                msg = redact_secrets(str(exc))
                errors.append(("Gemini", msg))
                logger.warning("Hybrid mode: Gemini failed (%s).", msg)
                if streamed_any:
                    raise ProviderError(
                        f"Gemini stream interrupted after partial output ({msg}).",
                        provider="gemini",
                        recoverable=True,
                    ) from exc
        else:
            errors.append(("Gemini", "Online AI (Gemini) is disabled in Settings."))

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError()

        # 2. OpenRouter Free (only attempted if enabled AND API key is configured)
        has_or_key = bool(self.config_manager.get_openrouter_api_key())
        if cfg.openrouter_enabled and has_or_key:
            prior_reason = "; ".join(f"{p}: {m}" for p, m in errors)
            if on_provider_notice is not None:
                on_provider_notice(f"Switching to OpenRouter Free ({errors[-1][0]} unavailable)...")
            try:
                return self._call_openrouter(
                    cfg,
                    messages,
                    task_category=task_category,
                    on_chunk=_tracked_chunk if on_chunk is not None else None,
                    on_provider_notice=on_provider_notice,
                    cancel_event=cancel_event,
                    fallback_reason=prior_reason,
                    attachments=attachments,
                )
            except (UserCancelledError, SecurityRefusalError):
                raise
            except ProviderError as exc:
                if not exc.recoverable:
                    raise
                msg = redact_secrets(str(exc))
                errors.append(("OpenRouter", msg))
                logger.warning("Hybrid mode: OpenRouter Free failed (%s).", msg)
                if streamed_any:
                    raise ProviderError(
                        f"OpenRouter stream interrupted after partial output ({msg}).",
                        provider="openrouter",
                        recoverable=True,
                    ) from exc

        if cancel_event and cancel_event.is_set():
            raise UserCancelledError()

        # 3. Local Ollama fallback
        last_reason = "; ".join(f"{p}: {m}" for p, m in errors)
        if on_provider_notice is not None and errors:
            on_provider_notice(f"{errors[-1][0]} unavailable ({errors[-1][1]}). Switching to local Ollama...")

        if not cfg.local_ai_enabled:
            bullet_lines = "\n".join(f"• {p}: {m}" for p, m in errors)
            raise ProviderError(
                f"Both providers unavailable.\n{bullet_lines}\n• Ollama: Local AI is disabled in Settings.",
                recoverable=False,
            )

        try:
            return self._call_ollama(
                cfg,
                messages,
                task_category=task_category,
                on_chunk=on_chunk,
                cancel_event=cancel_event,
                fallback_reason=last_reason or "Cloud providers unavailable",
                attachments=attachments,
            )
        except (UserCancelledError, SecurityRefusalError):
            raise
        except ProviderError as ollama_exc:
            ollama_msg = redact_secrets(str(ollama_exc))
            errors.append(("Ollama", ollama_msg))
            logger.error("Hybrid mode: all enabled providers failed.")
            bullet_lines = "\n".join(f"• {p}: {m}" for p, m in errors)
            raise ProviderError(
                f"Hybrid AI failed — no enabled provider could answer.\n{bullet_lines}\n\n"
                "Tip: Add a free OpenRouter API key in Settings (uses :free models only), "
                "switch Gemini to a free backup model (e.g. gemini-3.8-flash), "
                "or select a local Ollama model for offline fallback.",
                recoverable=False,
            ) from ollama_exc
