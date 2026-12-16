"""Tests for unified configuration management, persistence, and credential isolation."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ultron import AI_MODE_GEMINI, AI_MODE_HYBRID, AI_MODE_OLLAMA, DEFAULT_GEMINI_MODEL
from ultron.config import ConfigManager, UltronConfig, validate_ollama_url
from ultron.credentials import CredentialStore
from ultron.exceptions import ConfigError


def _make_manager(tmp_path: Path) -> ConfigManager:
    store = CredentialStore(tmp_path, use_system_store=False)
    return ConfigManager(tmp_path, credential_store=store)


def test_default_config_values(tmp_path: Path) -> None:
    cm = _make_manager(tmp_path)
    cfg = cm.config
    assert cfg.ai_mode == AI_MODE_HYBRID
    assert cfg.gemini_model == DEFAULT_GEMINI_MODEL
    assert cfg.ollama_url == "http://localhost:11434"
    assert cfg.online_ai_enabled is True
    assert cfg.local_ai_enabled is True
    assert 0.0 <= cfg.temperature <= 2.0
    assert cfg.request_timeout == 60
    assert not cm.credentials.has_gemini_api_key()


def test_gemini_key_persists_separately_from_config_json(tmp_path: Path) -> None:
    secret_key = "AIzaSyTESTKEY1234567890abcdefghijklmno"
    cm = _make_manager(tmp_path)
    cfg = cm.config
    cfg.ai_mode = AI_MODE_GEMINI
    cfg.ollama_model = "llama3.2"
    cm.save(cfg, new_gemini_api_key=secret_key)

    # config.json must never contain the API key
    raw_cfg = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert secret_key not in raw_cfg
    assert "gemini_api_key" not in raw_cfg
    assert "online_api_key" not in raw_cfg

    # Simulate application restart
    cm_restarted = _make_manager(tmp_path)
    assert cm_restarted.config.ai_mode == AI_MODE_GEMINI
    assert cm_restarted.config.ollama_model == "llama3.2"
    assert cm_restarted.get_gemini_api_key() == secret_key


def test_empty_key_never_overwrites_existing_valid_key(tmp_path: Path) -> None:
    secret_key = "AIzaSyKEEPME1234567890abcdefghijklmnop"
    cm = _make_manager(tmp_path)
    cm.save(cm.config, new_gemini_api_key=secret_key)

    # Save settings again with empty / whitespace key
    cfg = cm.config
    cfg.temperature = 0.3
    cm.save(cfg, new_gemini_api_key="")
    cm.save(cfg, new_gemini_api_key="   ")
    assert cm.get_gemini_api_key() == secret_key
    assert cm.config.temperature == 0.3


def test_clear_gemini_key_removes_it(tmp_path: Path) -> None:
    cm = _make_manager(tmp_path)
    cm.save(cm.config, new_gemini_api_key="AIzaSyDELETEME1234567890abcdefghijklm")
    assert cm.credentials.has_gemini_api_key() is True
    cm.clear_gemini_api_key()
    assert cm.credentials.has_gemini_api_key() is False
    assert cm.get_gemini_api_key() == ""


def test_legacy_config_migration_strips_inline_keys(tmp_path: Path) -> None:
    legacy_key = "AIzaSyLEGACYKEY1234567890abcdefghijkl"
    legacy_cfg = {
        "ai_mode": "hybrid_automatic",
        "online_api_key": legacy_key,
        "openai_api_key": "sk-old-unused-openai-key-123456",
        "gemini_model": "gemini-4-hydrogen",
        "ollama_url": "http://localhost:11434",
        "ollama_model": "qwen2.5:7b",
    }
    (tmp_path / "config.json").write_text(json.dumps(legacy_cfg), encoding="utf-8")

    cm = _make_manager(tmp_path)
    assert cm.get_gemini_api_key() == legacy_key
    assert cm.config.ai_mode == AI_MODE_HYBRID
    assert cm.config.ollama_model == "qwen2.5:7b"

    cleaned = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert "online_api_key" not in cleaned
    assert "gemini_api_key" not in cleaned
    assert "openai_api_key" not in cleaned
    assert legacy_key not in json.dumps(cleaned)


def test_posix_secrets_file_permissions(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("POSIX permission test")
    cm = _make_manager(tmp_path)
    cm.save(cm.config, new_gemini_api_key="AIzaSyPERMCHECK1234567890abcdefghijk")
    sec_file = tmp_path / ".secrets.json"
    assert sec_file.exists()
    mode = sec_file.stat().st_mode & 0o777
    assert mode == 0o600


def test_validation_rejects_invalid_values() -> None:
    with pytest.raises(ConfigError):
        UltronConfig(ai_mode="unknown_mode").validate()
    with pytest.raises(ConfigError):
        UltronConfig(temperature=2.5).validate()
    with pytest.raises(ConfigError):
        UltronConfig(request_timeout=2).validate()
    with pytest.raises(ConfigError):
        UltronConfig(ollama_url="ftp://localhost:11434").validate()
    with pytest.raises(ConfigError):
        UltronConfig(gemini_model="models/gemini-4-hydrogen").validate()
    assert validate_ollama_url("http://localhost:11434/") == "http://localhost:11434"


def test_reset_defaults_preserves_key_unless_requested(tmp_path: Path) -> None:
    cm = _make_manager(tmp_path)
    cm.save(UltronConfig(ai_mode=AI_MODE_OLLAMA, temperature=1.4), new_gemini_api_key="AIzaSyPRESERVE1234567890abcdefghijkl")
    cm.reset_defaults(clear_api_key=False)
    assert cm.config.ai_mode == AI_MODE_HYBRID
    assert cm.config.temperature == 0.7
    assert cm.credentials.has_gemini_api_key() is True

    cm.reset_defaults(clear_api_key=True)
    assert cm.credentials.has_gemini_api_key() is False


def test_silent_failing_system_backend_falls_back_after_readback_check(tmp_path: Path) -> None:
    class _BrokenKeyring:
        backend_label = "BrokenKeyring"

        def set(self, service: str, account: str, secret: str) -> None:
            # Pretend write succeeded without persisting
            pass

        def get(self, service: str, account: str) -> str | None:
            return None

        def delete(self, service: str, account: str) -> None:
            pass

    store = CredentialStore(tmp_path, use_system_store=False)
    store._backend = _BrokenKeyring()
    store.backend_name = "BrokenKeyring"

    secret = "AIzaSyREADBACK1234567890abcdefghijklm"
    used_backend = store.set_gemini_api_key(secret)
    assert "secrets file" in used_backend.lower()
    assert store.get_gemini_api_key() == secret
    assert (tmp_path / ".secrets.json").exists()


def test_sanitize_api_key_strips_quotes_and_prefix(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, use_system_store=False)
    raw = '  GEMINI_API_KEY="AIzaSyQUOTED1234567890abcdefghijklmn"  '
    store.set_gemini_api_key(raw)
    assert store.get_gemini_api_key() == "AIzaSyQUOTED1234567890abcdefghijklmn"
