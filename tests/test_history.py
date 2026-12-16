"""Tests for persistent conversation history, redaction, and retention pruning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from ultron.history import HistoryManager


def test_history_persistence_titles_clear_delete(tmp_path: Path) -> None:
    hm = HistoryManager(tmp_path, retention_days=30)
    conv = hm.create_conversation()
    hm.add_message(conv.id, role="user", content="Explain hybrid AI fallback simply")
    hm.add_message(
        conv.id,
        role="assistant",
        content="Try Gemini first, then Ollama if offline.",
        provider_badge="GEMINI ONLINE",
        model="gemini-4-hydrogen",
    )

    # Reload from disk (simulate restart)
    hm2 = HistoryManager(tmp_path, retention_days=30)
    reloaded = hm2.get_conversation(conv.id)
    assert reloaded is not None
    assert "Explain hybrid AI" in reloaded.title
    assert len(reloaded.messages) == 2
    assert reloaded.messages[1].provider_badge == "GEMINI ONLINE"

    assert hm2.clear_conversation(conv.id) is True
    assert len(hm2.get_conversation(conv.id).messages) == 0  # type: ignore[union-attr]

    assert hm2.delete_conversation(conv.id) is True
    assert hm2.get_conversation(conv.id) is None


def test_history_redacts_api_keys(tmp_path: Path) -> None:
    hm = HistoryManager(tmp_path)
    conv = hm.create_conversation()
    secret = "AIzaSyHISTORYLEAK1234567890abcdefghijk"
    hm.add_message(conv.id, role="user", content=f"My key is {secret}")

    raw = (tmp_path / "conversations.json").read_text(encoding="utf-8")
    assert secret not in raw


def test_history_retention_prunes_expired_conversations(tmp_path: Path) -> None:
    hm = HistoryManager(tmp_path, retention_days=7)
    old_conv = hm.create_conversation("Old Chat")
    old_time = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat(timespec="seconds")
    old_conv.updated_at = old_time
    new_conv = hm.create_conversation("Fresh Chat")
    hm._save_locked()

    removed = hm.prune_expired(7)
    assert removed == 1
    assert hm.get_conversation(old_conv.id) is None
    assert hm.get_conversation(new_conv.id) is not None
