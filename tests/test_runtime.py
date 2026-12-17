from __future__ import annotations

import os
import stat

from ultron.runtime import migrate_legacy_data


def test_legacy_data_migration_copies_only_user_state_and_preserves_source(tmp_path) -> None:
    source = tmp_path / "old-install" / "data"
    target = tmp_path / "profile" / "ULTRONLLM"
    source.mkdir(parents=True)
    (source / "config.json").write_text('{"ai_mode":"ollama"}', encoding="utf-8")
    (source / "conversations.json").write_text("[]", encoding="utf-8")
    (source / ".secrets.json").write_text('{"gemini_api_key":"masked"}', encoding="utf-8")
    (source / "ultron.log").write_text("do not migrate logs", encoding="utf-8")

    migrated = migrate_legacy_data(source, target)
    assert set(migrated) == {"config.json", "conversations.json", ".secrets.json"}
    assert (source / "config.json").exists()  # source remains a recovery copy
    assert not (target / "ultron.log").exists()
    assert (target / "config.json").read_text(encoding="utf-8").find("ollama") > -1

    # A later migration never overwrites newer profile data.
    (target / "config.json").write_text('{"ai_mode":"gemini"}', encoding="utf-8")
    assert migrate_legacy_data(source, target) == ()
    assert "gemini" in (target / "config.json").read_text(encoding="utf-8")

    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o700
        assert stat.S_IMODE((target / ".secrets.json").stat().st_mode) == 0o600


def test_same_location_is_a_noop_and_missing_legacy_path_is_safe(tmp_path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "config.json").write_text("{}", encoding="utf-8")
    assert migrate_legacy_data(data, data) == ()
    assert migrate_legacy_data(tmp_path / "does-not-exist", tmp_path / "profile") == ()


def test_existing_target_files_win_and_migration_is_idempotent(tmp_path) -> None:
    source = tmp_path / "old"
    target = tmp_path / "new"
    source.mkdir()
    target.mkdir()
    (source / "config.json").write_text("old", encoding="utf-8")
    (target / "config.json").write_text("new", encoding="utf-8")
    assert migrate_legacy_data(source, target) == ()
    assert (target / "config.json").read_text(encoding="utf-8") == "new"
