from __future__ import annotations

from ultron.memory import MemoryStore


def test_memory_requires_approval_for_retrieval_and_persists(tmp_path) -> None:
    path = tmp_path / "memory.sqlite3"
    store = MemoryStore(path)
    hidden = store.add("The project uses SQLite for local persistence.", source="notes.md")
    assert store.search("SQLite persistence") == []
    assert store.approve(hidden)
    results = store.search("SQLite local")
    assert len(results) == 1
    assert results[0].source == "notes.md"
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


def test_memory_redacts_secrets_in_notes_and_metadata(tmp_path) -> None:
    store = MemoryStore(tmp_path / "mem.sqlite3")
    secret = "AIzaSy123456789012345678901234"
    memory_id = store.add(f"Key copied from notes: {secret}", metadata={"api_key": secret}, approved=True)
    record = store.get(memory_id)
    assert secret not in record.content
    assert secret not in str(record.metadata)
    assert "[REDACTED]" in record.content
