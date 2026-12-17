"""Unified configuration management for ULTRON.

Single source of truth for all non-secret settings. API credentials are stored
separately in :class:`~ultron.credentials.CredentialStore`.

Automatically migrates legacy configuration keys (such as ``online_api_key``,
``gemini_api_key``, or ``groq_api_key`` stored inside ``config.json``) into the credential store and
removes them from plain configuration files.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import (
    AI_MODE_HYBRID,
    DATA_DIR,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_SYSTEM_INSTRUCTION,
    PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS,
    VALID_AI_MODES,
)
from .coding_agent import (
    CODING_BACKEND_FREE,
    DEFAULT_CLAUDE_BASE_URL,
    DEFAULT_CLAUDE_HAIKU_MODEL,
    DEFAULT_CLAUDE_SONNET_MODEL,
    VALID_CODING_BACKENDS,
    normalize_claude_base_url,
)
from .credentials import CredentialStore
from .exceptions import ConfigError
from .logger import get_logger
from .task_router import TASK_AUTO, VALID_TASK_TYPES

logger = get_logger("config")

CONFIG_FILENAME = "config.json"

# Legacy keys stripped from plain JSON config during migration
_LEGACY_SECRET_KEYS = ("online_api_key", "gemini_api_key", "openrouter_api_key", "groq_api_key", "arena_api_key", "api_key")
_DEPRECATED_KEYS = ("openai_api_key", "openai_model")


def validate_ollama_url(url: str) -> str:
    """Validate and normalize an Ollama endpoint URL."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise ConfigError("Ollama URL cannot be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ConfigError("Ollama URL must start with http:// or https://.")
    if not parsed.netloc:
        raise ConfigError("Ollama URL must include a valid hostname and optional port.")
    return cleaned


@dataclass
class UltronConfig:
    """Typed, validated configuration schema for ULTRON (zero secrets)."""

    config_version: int = 2
    ai_mode: str = AI_MODE_HYBRID
    gemini_model: str = DEFAULT_GEMINI_MODEL
    openrouter_model: str = DEFAULT_OPENROUTER_MODEL
    ollama_url: str = DEFAULT_OLLAMA_URL
    ollama_model: str = ""
    online_ai_enabled: bool = True
    openrouter_enabled: bool = True
    groq_enabled: bool = True
    local_ai_enabled: bool = True
    auto_route_models: bool = True
    preferred_task_type: str = TASK_AUTO
    require_permission_always: bool = False
    allow_consented_commands: bool = True
    coding_backend: str = CODING_BACKEND_FREE
    claude_base_url: str = DEFAULT_CLAUDE_BASE_URL
    claude_sonnet_model: str = DEFAULT_CLAUDE_SONNET_MODEL
    claude_haiku_model: str = DEFAULT_CLAUDE_HAIKU_MODEL
    coding_prefer_cli: bool = True
    temperature: float = 0.7
    request_timeout: int = 60
    stream_responses: bool = True
    history_retention_days: int = 30
    max_history_messages: int = 20
    max_context_chars: int = 24000
    system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION
    custom_apps: list[dict[str, str]] = field(default_factory=list)

    def validate(self) -> None:
        """Validate all fields and raise ConfigError with clear guidance on invalid data."""
        if self.coding_backend not in VALID_CODING_BACKENDS:
            self.coding_backend = CODING_BACKEND_FREE
        self.claude_base_url = normalize_claude_base_url(self.claude_base_url)
        self.claude_sonnet_model = (self.claude_sonnet_model or DEFAULT_CLAUDE_SONNET_MODEL).strip()
        self.claude_haiku_model = (self.claude_haiku_model or DEFAULT_CLAUDE_HAIKU_MODEL).strip()
        self.coding_prefer_cli = bool(self.coding_prefer_cli)
        if self.ai_mode not in VALID_AI_MODES:
            raise ConfigError(
                f"Invalid AI mode '{self.ai_mode}'. Choose one of: {', '.join(VALID_AI_MODES)}."
            )

        self.gemini_model = (self.gemini_model or "").strip()
        if not self.gemini_model:
            raise ConfigError("Gemini model name cannot be empty.")
        if any(ch.isspace() for ch in self.gemini_model) or "/" in self.gemini_model:
            raise ConfigError("Gemini model ID must not contain spaces or slashes.")

        self.ollama_url = validate_ollama_url(self.ollama_url)
        self.ollama_model = (self.ollama_model or "").strip()

        try:
            self.temperature = float(self.temperature)
        except (TypeError, ValueError) as exc:
            raise ConfigError("Temperature must be a number between 0.0 and 2.0.") from exc
        if not (0.0 <= self.temperature <= 2.0):
            raise ConfigError("Temperature must be between 0.0 and 2.0.")

        try:
            self.request_timeout = int(self.request_timeout)
        except (TypeError, ValueError) as exc:
            raise ConfigError("Request timeout must be an integer between 5 and 300 seconds.") from exc
        if not (5 <= self.request_timeout <= 300):
            raise ConfigError("Request timeout must be between 5 and 300 seconds.")

        try:
            self.history_retention_days = int(self.history_retention_days)
        except (TypeError, ValueError) as exc:
            raise ConfigError("History retention must be between 1 and 365 days.") from exc
        if not (1 <= self.history_retention_days <= 365):
            raise ConfigError("History retention must be between 1 and 365 days.")

        try:
            self.max_history_messages = int(self.max_history_messages)
        except (TypeError, ValueError) as exc:
            raise ConfigError("Max context messages must be between 2 and 100.") from exc
        if not (2 <= self.max_history_messages <= 100):
            raise ConfigError("Max context messages must be between 2 and 100.")

        try:
            self.max_context_chars = int(self.max_context_chars)
        except (TypeError, ValueError) as exc:
            raise ConfigError("Max context characters must be between 2000 and 200000.") from exc
        if not (2000 <= self.max_context_chars <= 200000):
            raise ConfigError("Max context characters must be between 2000 and 200000.")

        self.openrouter_model = (self.openrouter_model or DEFAULT_OPENROUTER_MODEL).strip()
        if not self.openrouter_model or any(ch.isspace() for ch in self.openrouter_model):
            raise ConfigError("OpenRouter model ID cannot be empty or contain spaces.")
        self.online_ai_enabled = bool(self.online_ai_enabled)
        self.openrouter_enabled = bool(self.openrouter_enabled)
        self.groq_enabled = bool(self.groq_enabled)
        self.local_ai_enabled = bool(self.local_ai_enabled)
        self.auto_route_models = bool(self.auto_route_models)
        t = str(self.preferred_task_type or TASK_AUTO).strip().lower()
        self.preferred_task_type = t if t in VALID_TASK_TYPES else TASK_AUTO
        self.require_permission_always = bool(self.require_permission_always)
        self.stream_responses = bool(self.stream_responses)
        self.system_instruction = str(self.system_instruction or "").strip() or DEFAULT_SYSTEM_INSTRUCTION

        if not isinstance(self.custom_apps, list):
            self.custom_apps = []
        cleaned_apps: list[dict[str, str]] = []
        for entry in self.custom_apps:
            if isinstance(entry, dict) and entry.get("name") and entry.get("path"):
                cleaned_apps.append({"name": str(entry["name"]).strip(), "path": str(entry["path"]).strip()})
        self.custom_apps = cleaned_apps

    def to_dict(self) -> dict[str, Any]:
        """Serialize configuration to a plain JSON-safe dictionary (never includes keys)."""
        return asdict(self)


class ConfigManager:
    """Thread-safe configuration loader/saver paired with a CredentialStore."""

    def __init__(
        self,
        data_dir: Path | None = None,
        credential_store: CredentialStore | None = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.config_path = self.data_dir / CONFIG_FILENAME
        self.credentials = credential_store or CredentialStore(self.data_dir)
        self._lock = threading.RLock()
        self._config = UltronConfig()
        self.load()

    @property
    def config(self) -> UltronConfig:
        """Current in-memory validated configuration."""
        with self._lock:
            return UltronConfig(**asdict(self._config))

    def load(self) -> UltronConfig:
        """Load config.json, migrating any legacy API key fields securely."""
        with self._lock:
            if not self.config_path.exists():
                self._config = UltronConfig()
                return self.config

            try:
                raw_text = self.config_path.read_text(encoding="utf-8")
                raw_data = json.loads(raw_text)
                if not isinstance(raw_data, dict):
                    raise ValueError("Configuration root must be a JSON object.")
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                logger.warning("Could not load %s (%s); using defaults.", self.config_path.name, exc)
                self._config = UltronConfig()
                return self.config

            migrated = self._migrate_legacy_fields(raw_data)

            defaults = asdict(UltronConfig())
            merged: dict[str, Any] = {}
            for key, default_val in defaults.items():
                merged[key] = raw_data.get(key, default_val)

            # Support legacy mode alias strings if any existed
            mode = str(merged.get("ai_mode", AI_MODE_HYBRID)).strip().lower()
            mode_aliases = {
                "online": "gemini",
                "gemini_online": "gemini",
                "local": "ollama",
                "ollama_local": "ollama",
                "hybrid_auto": "hybrid",
                "hybrid_automatic": "hybrid",
            }
            merged["ai_mode"] = mode_aliases.get(mode, mode)

            candidate = UltronConfig(**merged)
            try:
                candidate.validate()
            except ConfigError as exc:
                logger.warning("Invalid saved config value (%s); falling back to safe defaults.", exc)
                candidate = UltronConfig()

            self._config = candidate
            if migrated:
                self._write_atomic(candidate.to_dict())
            return self.config

    def _migrate_legacy_fields(self, raw_data: dict[str, Any]) -> bool:
        """Move legacy inline API keys into CredentialStore and strip deprecated fields."""
        changed = False
        migrated_key: str | None = None

        for legacy_key in _LEGACY_SECRET_KEYS:
            if legacy_key in raw_data:
                val = str(raw_data.pop(legacy_key) or "").strip()
                changed = True
                if val and not migrated_key:
                    migrated_key = val

        legacy_groq_key = ""
        if "groq_api_key" in raw_data:
            legacy_groq_key = str(raw_data.pop("groq_api_key") or "").strip()
            changed = True

        for deprecated_key in _DEPRECATED_KEYS:
            if deprecated_key in raw_data:
                raw_data.pop(deprecated_key, None)
                changed = True
                logger.info("Removed deprecated config field '%s'.", deprecated_key)

        saved_ver = int(raw_data.get("config_version", 1) or 1)
        if saved_ver < 2:
            raw_data["config_version"] = 2
            # v2.2.0 default: SAFE tasks run instantly; buttons only for risky tasks
            raw_data["require_permission_always"] = False
            changed = True
            logger.info("Upgraded config schema to v2 (instant SAFE tasks, buttons only for risky tasks).")

        saved_prompt = str(raw_data.get("system_instruction", "") or "").strip()
        if saved_prompt in {p.strip() for p in PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS}:
            raw_data["system_instruction"] = DEFAULT_SYSTEM_INSTRUCTION
            changed = True
            logger.info("Upgraded default system_instruction to v2.4.0 (Endiq + multi-action PC power controls).")

        if migrated_key and not self.credentials.has_gemini_api_key():
            try:
                self.credentials.set_gemini_api_key(migrated_key)
                logger.info("Migrated legacy Gemini API key out of config.json into credential store.")
            except Exception as exc:
                logger.warning("Failed to migrate legacy key into credential store: %s", exc)
        elif migrated_key:
            logger.info("Removed duplicate legacy key from config.json (credential store already populated).")

        if legacy_groq_key and not self.credentials.has_groq_api_key():
            try:
                self.credentials.set_groq_api_key(legacy_groq_key)
                logger.info("Migrated legacy Groq API key into the secure credential store.")
            except Exception as exc:
                logger.warning("Failed to migrate legacy Groq key into credential store: %s", exc)

        return changed

    def save(
        self,
        new_config: UltronConfig,
        *,
        new_gemini_api_key: str | None = None,
        new_openrouter_api_key: str | None = None,
        new_groq_api_key: str | None = None,
        new_arena_api_key: str | None = None,
    ) -> UltronConfig:
        """Validate and atomically persist configuration.

        API keys passed here are saved separately in the credential store.
        Empty/None values NEVER overwrite an existing valid key.
        """
        candidate = UltronConfig(**asdict(new_config))
        candidate.validate()

        with self._lock:
            self._write_atomic(candidate.to_dict())
            self._config = candidate

        if new_gemini_api_key is not None and new_gemini_api_key.strip():
            self.credentials.set_gemini_api_key(new_gemini_api_key.strip())
        if new_openrouter_api_key is not None and new_openrouter_api_key.strip():
            self.credentials.set_openrouter_api_key(new_openrouter_api_key.strip())
        if new_groq_api_key is not None and new_groq_api_key.strip():
            self.credentials.set_groq_api_key(new_groq_api_key.strip())
        if new_arena_api_key is not None and new_arena_api_key.strip():
            self.credentials.set_arena_api_key(new_arena_api_key.strip())

        logger.info(
            "Saved settings (mode=%s, gemini=%s, groq=%s, openrouter=%s, ollama=%s, auto_route=%s).",
            candidate.ai_mode,
            candidate.gemini_model,
            "enabled" if candidate.groq_enabled else "disabled",
            candidate.openrouter_model,
            candidate.ollama_model or "<none>",
            candidate.auto_route_models,
        )
        return self.config

    def update(self, **kwargs: Any) -> UltronConfig:
        """Update specific configuration fields, validate, and save."""
        with self._lock:
            data = self._config.to_dict()
            data.update(kwargs)
            return self.save(UltronConfig(**data))

    def reset_defaults(self, *, clear_api_key: bool = False) -> UltronConfig:
        """Reset all ordinary configuration values to factory defaults."""
        default_cfg = UltronConfig()
        with self._lock:
            self._write_atomic(default_cfg.to_dict())
            self._config = default_cfg
        if clear_api_key:
            self.credentials.delete_gemini_api_key()
            self.credentials.delete_openrouter_api_key()
            self.credentials.delete_groq_api_key()
            self.credentials.delete_arena_api_key()
        logger.info("Configuration reset to defaults (clear_api_key=%s).", clear_api_key)
        return self.config

    def get_arena_api_key(self) -> str:
        """Return the Arena.ai key from secure credential storage or environment."""
        return self.credentials.get_arena_api_key()

    def set_arena_api_key(self, api_key: str) -> str:
        return self.credentials.set_arena_api_key(api_key)

    def clear_arena_api_key(self) -> None:
        self.credentials.delete_arena_api_key()

    def get_gemini_api_key(self) -> str:
        """Return the active Gemini API key from the credential store (or env)."""
        return self.credentials.get_gemini_api_key()

    def clear_gemini_api_key(self) -> None:
        """Explicitly clear the saved Gemini API key."""
        self.credentials.delete_gemini_api_key()

    def get_openrouter_api_key(self) -> str:
        """Return the active OpenRouter API key from the credential store (or env)."""
        return self.credentials.get_openrouter_api_key()

    def get_groq_api_key(self) -> str:
        """Return the active Groq API key from the credential store (or env)."""
        return self.credentials.get_groq_api_key()

    def clear_groq_api_key(self) -> None:
        """Remove the saved Groq API key."""
        self.credentials.delete_groq_api_key()

    def clear_openrouter_api_key(self) -> None:
        """Explicitly clear the saved OpenRouter API key."""
        self.credentials.delete_openrouter_api_key()

    def _write_atomic(self, payload: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # Double-check zero secret keys ever enter config.json
        for forbidden in _LEGACY_SECRET_KEYS + _DEPRECATED_KEYS:
            payload.pop(forbidden, None)

        fd, tmp_name = tempfile.mkstemp(prefix=".ultron_cfg_", dir=str(self.data_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=4, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, self.config_path)
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise ConfigError(f"Failed to save configuration file: {exc}") from exc
