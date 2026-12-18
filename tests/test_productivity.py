from __future__ import annotations

import ctypes
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

import ultron.productivity as productivity
from ultron.productivity import (
    MIN_WATCH_MINUTES,
    ProductivityService,
    ProductivityStore,
)


def test_reminder_requires_approval_and_is_one_shot(tmp_path) -> None:
    store = ProductivityStore(tmp_path / "automation.sqlite3", enable_windows_tasks=False)
    with pytest.raises(PermissionError):
        store.add_reminder("Review notes", minutes=2, confirmed=False)
    item = store.add_reminder("Review notes", minutes=2, confirmed=True)
    assert item.kind == "reminder"
    assert store.list_items()[0].item_id == item.item_id
    db = sqlite3.connect(store.path)
    db.execute("UPDATE automations SET due_at=? WHERE item_id=?", ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), item.item_id))
    db.commit()
    db.close()
    notices = []
    service = ProductivityService(store, lambda title, text: notices.append((title, text)))
    service.run_due_once()
    service.run_due_once()
    assert notices == [("ULTRON reminder", "Review notes")]
    assert store.list_items() == []


def test_windows_reminder_task_uses_fixed_entrypoint_and_random_id(monkeypatch, tmp_path) -> None:
    calls = []
    monkeypatch.setattr(productivity.sys, "platform", "win32")
    monkeypatch.setattr(productivity.shutil, "which", lambda _name: r"C:\\Windows\\System32\\schtasks.exe")
    monkeypatch.setattr(productivity.sys, "frozen", False, raising=False)
    monkeypatch.setattr(productivity.subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)) or type("Result", (), {"returncode": 0})())
    task = productivity._create_windows_reminder_task(
        "012345abcdef", "2026-12-16T12:35:00+00:00", tmp_path / "automations.sqlite3",
    )
    assert task == "ULTRONLLM_Reminder_012345abcdef"
    args, kwargs = calls[0]
    assert args[0].endswith("schtasks.exe")
    assert args[args.index("/TN") + 1] == task
    assert "--notify-reminder 012345abcdef" in args[args.index("/TR") + 1]
    assert kwargs["shell"] is False
    assert "/IT" in args

    calls.clear()
    watch_task = productivity._create_windows_watch_task(
        "fedcba987654", 30, tmp_path / "automations.sqlite3",
    )
    watch_args, watch_kwargs = calls[0]
    assert watch_task == "ULTRONLLM_Watch_fedcba987654"
    assert watch_args[watch_args.index("/SC") + 1] == "MINUTE"
    assert watch_args[watch_args.index("/MO") + 1] == "30"
    assert "--check-watch fedcba987654" in watch_args[watch_args.index("/TR") + 1]
    assert "https://" not in " ".join(watch_args)
    assert watch_kwargs["shell"] is False


def test_scheduled_reminder_validates_record_before_display(monkeypatch, tmp_path) -> None:
    store = ProductivityStore(tmp_path / "automations.sqlite3", enable_windows_tasks=False)
    item = store.add_reminder("Notify safely", minutes=1, confirmed=True)
    db = sqlite3.connect(store.path)
    db.execute("UPDATE automations SET task_name=?, due_at=? WHERE item_id=?",
               (f"ULTRONLLM_Reminder_{item.item_id}", (datetime.now(UTC) - timedelta(seconds=1)).isoformat(), item.item_id))
    db.commit()
    db.close()
    calls = []
    notices = []
    ProductivityService(store, lambda title, text: notices.append((title, text))).run_due_once()
    assert notices == []
    monkeypatch.setattr(productivity.sys, "platform", "win32")
    monkeypatch.setattr(productivity.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        ctypes,
        "windll",
        type("WinDLL", (), {"user32": type("User32", (), {"MessageBoxW": staticmethod(lambda *args: calls.append(args))})()})(),
        raising=False,
    )
    assert productivity.deliver_scheduled_reminder(item.item_id, data_dir=tmp_path)
    assert calls and calls[0][1] == "Notify safely"
    assert store.list_items() == []


def test_scheduled_watch_notifies_only_for_changed_public_text(monkeypatch, tmp_path) -> None:
    store = ProductivityStore(tmp_path / "automations.sqlite3", enable_windows_tasks=False)
    item = store.add_watch("https://example.org", title="Public status", minutes=15, confirmed=True)
    task_name = f"ULTRONLLM_Watch_{item.item_id}"
    db = sqlite3.connect(store.path)
    db.execute("UPDATE automations SET task_name=?, last_digest=? WHERE item_id=?",
               (task_name, "old-digest", item.item_id))
    db.commit()
    db.close()

    class FakePage:
        title = "Status"
        text = "Updated public status"
        url = "https://example.org"

    class FakeResearcher:
        def read_url(self, url):
            assert url == "https://example.org"
            return FakePage()

        def close(self):
            pass

    calls = []
    monkeypatch.setattr(productivity.sys, "platform", "win32")
    monkeypatch.setattr(productivity, "WebResearch", FakeResearcher)
    monkeypatch.setattr(
        ctypes,
        "windll",
        type("WinDLL", (), {"user32": type("User32", (), {"MessageBoxW": staticmethod(lambda *args: calls.append(args))})()})(),
        raising=False,
    )
    assert productivity.deliver_scheduled_watch(item.item_id, data_dir=tmp_path)
    assert calls and calls[0][1] == "Public status\nhttps://example.org"


def test_public_watch_min_interval_change_notification_and_cancel(tmp_path) -> None:
    store = ProductivityStore(tmp_path / "automation.sqlite3", enable_windows_tasks=False)
    with pytest.raises(PermissionError):
        store.add_watch("https://example.org", confirmed=False)
    item = store.add_watch("https://example.org", minutes=1, confirmed=True)
    assert item.interval_minutes == MIN_WATCH_MINUTES
    first = "first-digest"
    assert not store.update_watch(item.item_id, digest=first, next_due=datetime.now(UTC))
    assert store.update_watch(item.item_id, digest="changed", next_due=datetime.now(UTC))
    with pytest.raises(PermissionError):
        store.remove(item.item_id, confirmed=False)
    assert store.remove(item.item_id, confirmed=True)
    assert store.list_items() == []


def test_public_watch_rejects_local_addresses_and_credential_urls(tmp_path) -> None:
    store = ProductivityStore(tmp_path / "automation.sqlite3", enable_windows_tasks=False)
    with pytest.raises(Exception):
        store.add_watch("http://127.0.0.1/admin", confirmed=True)
    with pytest.raises(ValueError, match="credential-like"):
        store.add_watch("https://example.org/?api_key=dummy", confirmed=True)


def test_service_notifies_when_public_page_text_changes(tmp_path) -> None:
    store = ProductivityStore(tmp_path / "automation.sqlite3", enable_windows_tasks=False)
    item = store.add_watch("https://example.org", title="Status page", confirmed=True)
    db = sqlite3.connect(store.path)
    db.execute("UPDATE automations SET last_digest=?, due_at=? WHERE item_id=?",
               ("old-hash", (datetime.now(UTC) - timedelta(seconds=1)).isoformat(), item.item_id))
    db.commit()
    db.close()

    class FakePage:
        title = "Status"
        text = "A changed public status page."

    class FakeResearcher:
        def read_url(self, url):
            assert url == "https://example.org"
            return FakePage()

        def close(self):
            pass

    notices = []
    service = ProductivityService(store, lambda title, text: notices.append((title, text)),
                                  researcher_factory=FakeResearcher)
    service.run_due_once()
    assert notices and notices[0][0] == "Website changed"
    assert "https://example.org" in notices[0][1]
