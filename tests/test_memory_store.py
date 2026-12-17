from __future__ import annotations

import os
import stat

import pytest

from ultron.memory import MemoryStore, memory_store_path


def test_default_memory_store_location_and_isolated_data_directory(tmp_path) -> None:
    from ultron import PROJECT_ROOT

    assert memory_store_path() == PROJECT_ROOT / "CDATA-AGI" / "memory.sqlite3"
    assert memory_store_path(tmp_path) == tmp_path / "CDATA-AGI" / "memory.sqlite3"


def test_memory_requires_approval_for_retrieval_and_persists(tmp_path) -> None:
    path = tmp_path / "memory.sqlite3"
    store = MemoryStore(path)
    hidden = store.add("The project uses SQLite for local persistence.", source="notes.md")
    assert store.search("SQLite persistence") == []
    assert store.approve(hidden)
    results = store.search("SQLite local")
    assert len(results) == 1
    assert results[0].source == "notes.md"
    assert results[0].approved is True
    pending = store.list_records()[0]
    assert pending.memory_id == hidden and pending.approved is True
    reopened = MemoryStore(path)
    assert reopened.get(hidden).content.startswith("The project")


def test_memory_deduplicates_and_is_user_deletable(tmp_path) -> None:
    store = MemoryStore(tmp_path / "mem.sqlite3")
    first = store.add("Remember this useful solution.", approved=True)
    again = store.add("Remember this useful   solution.", approved=True)
    assert first == again
    assert len(store.search("useful solution")) == 1
    assert store.delete(first)
    assert store.search("useful") == []


def test_memory_limits_query_and_clear(tmp_path) -> None:
    store = MemoryStore(tmp_path / "mem.sqlite3")
    assert store.search("!@#") == []
    for i in range(4):
        store.add(f"Note {i} contains green sky.", approved=True)
    assert len(store.search("green sky", limit=2)) == 2
    assert store.clear() == 4


def test_memory_store_uses_private_posix_permissions_when_available(tmp_path) -> None:
    store = MemoryStore(tmp_path / "private" / "memory.sqlite3")
    store.add("private note")
    if os.name != "nt":
        assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_memory_rejects_non_text_content(tmp_path) -> None:
    store = MemoryStore(tmp_path / "mem.sqlite3")
    with pytest.raises(TypeError, match="must be text"):
        store.add(None)


def test_memory_redacts_secrets_in_notes_and_metadata(tmp_path) -> None:
    store = MemoryStore(tmp_path / "mem.sqlite3")
    secret = "AIzaSy123456789012345678901234"
    memory_id = store.add(f"Key copied from notes: {secret}", metadata={"api_key": secret}, approved=True)
    record = store.get(memory_id)
    assert secret not in record.content
    assert secret not in str(record.metadata)
    assert "[REDACTED]" in record.content
