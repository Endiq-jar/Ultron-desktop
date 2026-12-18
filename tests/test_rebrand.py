from __future__ import annotations

import json

from ultron import (
    APP_NAME,
    APP_TAGLINE,
    DEFAULT_SYSTEM_INSTRUCTION,
    PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS,
)
from ultron.config import ConfigManager
from ultron.credentials import CredentialStore


def test_ultronllm_identity_keeps_import_package_and_legacy_prompt_migration(tmp_path) -> None:
    assert APP_NAME == "ULTRONLLM"
    assert "Windows" in APP_TAGLINE
    assert "ULTRONLLM" in DEFAULT_SYSTEM_INSTRUCTION
    manager = ConfigManager(tmp_path, CredentialStore(tmp_path, use_system_store=False))
    manager.save(manager.config)
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    raw["system_instruction"] = PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS[0]
    (tmp_path / "config.json").write_text(json.dumps(raw), encoding="utf-8")
    migrated = ConfigManager(tmp_path, CredentialStore(tmp_path, use_system_store=False))
    assert migrated.config.system_instruction == DEFAULT_SYSTEM_INSTRUCTION
    assert (tmp_path / "config.json").exists()
    assert __import__("ultron").APP_NAME == "ULTRONLLM"
