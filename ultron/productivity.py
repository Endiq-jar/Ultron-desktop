"""Consent-based reminders and public-page change monitoring.

Only user-created reminders and read-only public HTTP(S) watches are supported. On Windows,
reminders may create a fixed ULTRON reminder-display task; user text never becomes a command.
Watches have a 15-minute minimum interval, bounded response sizes, public-address validation,
and remain active in local storage across app restarts.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3

# The only subprocess use here invokes schtasks.exe with generated IDs and a fixed ULTRON entrypoint.
import subprocess  # nosec B404
import sys
import threading
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import requests

from . import DATA_DIR
from .exceptions import ActionSecurityError
from .logger import get_logger, redact_secrets
from .web_research import WebResearch, _validate_public_http_url

logger = get_logger("productivity")

MAX_REMINDER_CHARS = 300
MAX_ACTIVE_REMINDERS = 100
MAX_ACTIVE_WATCHES = 20
MIN_WATCH_MINUTES = 15
MAX_WATCH_MINUTES = 1_439  # schtasks.exe minute schedules are limited to under 24 hours.


@dataclass(frozen=True)
class AutomationItem:
    item_id: str
    kind: str
    title: str
    url: str
    due_at: str
    interval_minutes: int
    active: bool
    task_name: str = ""


def _db_path(path: str | Path | None = None) -> Path:
    target = Path(path) if path is not None else DATA_DIR / "automations.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        try:
            os.chmod(target.parent, 0o700)
        except OSError:
            pass
    return target


def _safe_watch_url(value: str) -> str:
    url = str(value or "").strip()
    if len(url) > 2_000:
        raise ValueError("Website URL is too long.")
    _validate_public_http_url(url)
    parsed = urlsplit(url)
    sensitive_names = {"key", "api_key", "apikey", "token", "access_token", "auth", "password", "secret", "client_secret"}
    if any(name.casefold() in sensitive_names for name, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        raise ValueError("URLs containing credential-like query parameters cannot be monitored.")
    return parsed._replace(fragment="").geturl()


def _windows_task_name(item_id: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{12}", item_id):
        raise ValueError("Invalid reminder identifier.")
    return f"ULTRONLLM_Reminder_{item_id}"


def _create_windows_reminder_task(item_id: str, due_at: str, database_path: Path) -> str:
    """Create only a fixed ULTRON reminder task; user text never enters its command."""
    if sys.platform != "win32":
        return ""
    scheduler = shutil.which("schtasks.exe") or shutil.which("schtasks")
    if not scheduler:
        return ""
    local_due = datetime.fromisoformat(due_at).astimezone()
    # Task Scheduler has minute granularity; add a minute to avoid firing early.
    if local_due.second or local_due.microsecond:
        local_due = local_due.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if getattr(sys, "frozen", False):
        command_parts = [sys.executable, "--notify-reminder", item_id, "--data-dir", str(database_path.parent)]
    else:
        entrypoint = Path(__file__).resolve().parent.parent / "main.py"
        command_parts = [sys.executable, str(entrypoint), "--notify-reminder", item_id,
                         "--data-dir", str(database_path.parent)]
    task = _windows_task_name(item_id)
    argv = [
        scheduler, "/Create", "/SC", "ONCE", "/TN", task,
        "/TR", subprocess.list2cmdline(command_parts),
        "/SD", local_due.strftime("%m/%d/%Y"), "/ST", local_due.strftime("%H:%M"),
        "/IT", "/RL", "LIMITED", "/F",
    ]
    try:
        # argv contains only schtasks.exe, a generated task name, and ULTRON's fixed reminder entrypoint.
        result = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=15, check=False)  # nosec B603
        return task if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _create_windows_watch_task(item_id: str, interval_minutes: int, database_path: Path) -> str:
    """Schedule only a fixed read-only public-page check, never URL text or a user command."""
    if sys.platform != "win32":
        return ""
    scheduler = shutil.which("schtasks.exe") or shutil.which("schtasks")
    if not scheduler:
        return ""
    interval = max(MIN_WATCH_MINUTES, min(int(interval_minutes), MAX_WATCH_MINUTES))
    first_run = datetime.now().astimezone().replace(second=0, microsecond=0) + timedelta(minutes=2)
    if getattr(sys, "frozen", False):
        command_parts = [sys.executable, "--check-watch", item_id, "--data-dir", str(database_path.parent)]
    else:
        entrypoint = Path(__file__).resolve().parent.parent / "main.py"
        command_parts = [sys.executable, str(entrypoint), "--check-watch", item_id,
                         "--data-dir", str(database_path.parent)]
    task = f"ULTRONLLM_Watch_{item_id}"
    argv = [scheduler, "/Create", "/SC", "MINUTE", "/MO", str(interval), "/TN", task,
            "/TR", subprocess.list2cmdline(command_parts), "/SD", first_run.strftime("%m/%d/%Y"),
            "/ST", first_run.strftime("%H:%M"), "/IT", "/RL", "LIMITED", "/F"]
    try:
        result = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=15, check=False)  # nosec B603
        return task if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _delete_windows_reminder_task(task_name: str) -> None:
    if sys.platform != "win32" or not re.fullmatch(r"ULTRONLLM_(?:Reminder|Watch)_[0-9a-f]{12}", task_name):
        return
    scheduler = shutil.which("schtasks.exe") or shutil.which("schtasks")
    if not scheduler:
        return
    try:
        # Deletion is limited to a regex-validated ULTRON reminder task name.
        subprocess.run([scheduler, "/Delete", "/TN", task_name, "/F"], shell=False,
                       capture_output=True, text=True, timeout=15, check=False)  # nosec B603
    except (OSError, subprocess.SubprocessError):
        return


class ProductivityStore:
    """Small SQLite store for explicitly approved reminders and URL watches."""

    def __init__(self, path: str | Path | None = None, *, enable_windows_tasks: bool = True) -> None:
        self.path = _db_path(path)
        self.enable_windows_tasks = bool(enable_windows_tasks)
        self._lock = threading.RLock()
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS automations (
                item_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK(kind IN ('reminder','watch')),
                title TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                due_at TEXT NOT NULL,
                interval_minutes INTEGER NOT NULL DEFAULT 0,
                last_digest TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
                created_at TEXT NOT NULL,
                task_name TEXT NOT NULL DEFAULT ''
            )""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(automations)")}
            if "task_name" not in columns:
                db.execute("ALTER TABLE automations ADD COLUMN task_name TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
            if os.name != "nt" and self.path.exists():
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass

    def add_reminder(self, title: str, *, minutes: int, confirmed: bool = False) -> AutomationItem:
        if not confirmed:
            raise PermissionError("Creating a reminder requires explicit confirmation.")
        clean = redact_secrets(" ".join(str(title).split()))[:MAX_REMINDER_CHARS]
        if not clean:
            raise ValueError("Reminder text is required.")
        delay = max(1, min(int(minutes), 365 * 24 * 60))
        due_dt = datetime.now(UTC) + timedelta(minutes=delay)
        if due_dt.second or due_dt.microsecond:
            due_dt = due_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        due = due_dt.isoformat()
        item = AutomationItem(uuid.uuid4().hex[:12], "reminder", clean, "", due, 0, True)
        with self._lock, self._connect() as db:
            count = db.execute("SELECT COUNT(*) FROM automations WHERE kind='reminder' AND active=1").fetchone()[0]
            if count >= MAX_ACTIVE_REMINDERS:
                raise ValueError(f"At most {MAX_ACTIVE_REMINDERS} active reminders are allowed.")
            db.execute("INSERT INTO automations(item_id,kind,title,due_at,created_at) VALUES(?,?,?,?,?)",
                       (item.item_id, item.kind, item.title, item.due_at, datetime.now(UTC).isoformat()))
        task_name = (
            _create_windows_reminder_task(item.item_id, item.due_at, self.path)
            if self.enable_windows_tasks else ""
        )
        if task_name:
            with self._lock, self._connect() as db:
                db.execute("UPDATE automations SET task_name=? WHERE item_id=?", (task_name, item.item_id))
            item = AutomationItem(item.item_id, item.kind, item.title, item.url, item.due_at,
                                  item.interval_minutes, item.active, task_name)
        return item

    def add_watch(self, url: str, *, title: str = "", minutes: int = MIN_WATCH_MINUTES,
                  confirmed: bool = False) -> AutomationItem:
        if not confirmed:
            raise PermissionError("Starting a website watch requires explicit confirmation.")
        clean_url = _safe_watch_url(url)
        interval = max(MIN_WATCH_MINUTES, min(int(minutes), MAX_WATCH_MINUTES))
        label = redact_secrets(" ".join(str(title or clean_url).split()))[:MAX_REMINDER_CHARS]
        due = datetime.now(UTC).isoformat()
        item = AutomationItem(uuid.uuid4().hex[:12], "watch", label, clean_url[:2_000], due, interval, True)
        with self._lock, self._connect() as db:
            count = db.execute("SELECT COUNT(*) FROM automations WHERE kind='watch' AND active=1").fetchone()[0]
            if count >= MAX_ACTIVE_WATCHES:
                raise ValueError(f"At most {MAX_ACTIVE_WATCHES} active website watches are allowed.")
            db.execute("""INSERT INTO automations(item_id,kind,title,url,due_at,interval_minutes,created_at)
                VALUES(?,?,?,?,?,?,?)""", (item.item_id, item.kind, item.title, item.url, item.due_at,
                                               item.interval_minutes, datetime.now(UTC).isoformat()))
        task_name = (
            _create_windows_watch_task(item.item_id, item.interval_minutes, self.path)
            if self.enable_windows_tasks else ""
        )
        if task_name:
            with self._lock, self._connect() as db:
                db.execute("UPDATE automations SET task_name=? WHERE item_id=?", (task_name, item.item_id))
            item = AutomationItem(item.item_id, item.kind, item.title, item.url, item.due_at,
                                  item.interval_minutes, item.active, task_name)
        return item

    def list_items(self, *, limit: int = 50) -> list[AutomationItem]:
        with self._lock, self._connect() as db:
            rows = db.execute("SELECT * FROM automations WHERE active=1 ORDER BY due_at LIMIT ?",
                              (max(1, min(int(limit), 100)),)).fetchall()
        return [AutomationItem(row["item_id"], row["kind"], row["title"], row["url"],
                               row["due_at"], int(row["interval_minutes"]), bool(row["active"]),
                               str(row["task_name"] or "")) for row in rows]

    def remove(self, item_id: str, *, confirmed: bool = False) -> bool:
        if not confirmed:
            raise PermissionError("Cancelling a reminder or website watch requires explicit confirmation.")
        task_name = ""
        with self._lock, self._connect() as db:
            row = db.execute("SELECT task_name FROM automations WHERE item_id=? AND active=1", (str(item_id)[:40],)).fetchone()
            if row is None:
                return False
            task_name = str(row["task_name"] or "")
            db.execute("UPDATE automations SET active=0 WHERE item_id=?", (str(item_id)[:40],))
        _delete_windows_reminder_task(task_name)
        return True

    def due_items(self, now: datetime | None = None) -> list[AutomationItem]:
        current = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
        with self._lock, self._connect() as db:
            rows = db.execute("SELECT * FROM automations WHERE active=1 AND due_at<=? ORDER BY due_at LIMIT 10",
                              (current,)).fetchall()
        return [AutomationItem(row["item_id"], row["kind"], row["title"], row["url"],
                               row["due_at"], int(row["interval_minutes"]), bool(row["active"]),
                               str(row["task_name"] or "")) for row in rows]

    def get_active_reminder(self, item_id: str) -> AutomationItem | None:
        return self._get_active_item(item_id, "reminder")

    def get_active_watch(self, item_id: str) -> AutomationItem | None:
        return self._get_active_item(item_id, "watch")

    def _get_active_item(self, item_id: str, kind: str) -> AutomationItem | None:
        if kind not in {"reminder", "watch"} or not re.fullmatch(r"[0-9a-f]{12}", item_id):
            return None
        with self._lock, self._connect() as db:
            row = db.execute("SELECT * FROM automations WHERE item_id=? AND kind=? AND active=1",
                             (item_id, kind)).fetchone()
        if row is None:
            return None
        return AutomationItem(row["item_id"], row["kind"], row["title"], row["url"], row["due_at"],
                              int(row["interval_minutes"]), bool(row["active"]), str(row["task_name"] or ""))

    def complete_reminder(self, item_id: str) -> None:
        task_name = ""
        with self._lock, self._connect() as db:
            row = db.execute("SELECT task_name FROM automations WHERE item_id=? AND kind='reminder'",
                             (item_id,)).fetchone()
            if row is not None:
                task_name = str(row["task_name"] or "")
                db.execute("UPDATE automations SET active=0 WHERE item_id=? AND kind='reminder'", (item_id,))
        _delete_windows_reminder_task(task_name)

    def update_watch(self, item_id: str, *, digest: str, next_due: datetime) -> bool:
        with self._lock, self._connect() as db:
            row = db.execute("SELECT last_digest FROM automations WHERE item_id=? AND kind='watch' AND active=1",
                             (item_id,)).fetchone()
            if row is None:
                return False
            changed = bool(row["last_digest"] and row["last_digest"] != digest)
            db.execute("UPDATE automations SET last_digest=?, due_at=? WHERE item_id=?",
                       (digest, next_due.astimezone(UTC).isoformat(), item_id))
            return changed

    def defer_watch(self, item_id: str, *, next_due: datetime) -> None:
        with self._lock, self._connect() as db:
            db.execute("UPDATE automations SET due_at=? WHERE item_id=? AND kind='watch' AND active=1",
                       (next_due.astimezone(UTC).isoformat(), item_id))


class ProductivityService:
    """Daemon poller that delivers local notifications; never runs arbitrary actions."""

    def __init__(self, store: ProductivityStore, notify: Callable[[str, str], None],
                 *, poll_seconds: int = 30, researcher_factory: Callable[[], WebResearch] = WebResearch) -> None:
        self.store = store
        self.notify = notify
        self.poll_seconds = max(10, min(int(poll_seconds), 300))
        self.researcher_factory = researcher_factory
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ultron-productivity", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(max(0.0, min(timeout, 5.0)))

    def run_due_once(self) -> None:
        now = datetime.now(UTC)
        for item in self.store.due_items(now):
            if self._stop.is_set():
                return
            if item.kind == "reminder":
                if item.task_name:
                    continue  # Windows Task Scheduler owns this opted-in one-shot reminder.
                self.store.complete_reminder(item.item_id)
                self.notify("ULTRON reminder", item.title)
                continue
            if item.task_name:
                continue  # Windows Task Scheduler owns this opted-in public-page watch.
            try:
                researcher = self.researcher_factory()
                try:
                    page = researcher.read_url(item.url)
                finally:
                    researcher.close()
                body = (page.title + "\n" + page.text)[:50_000]
                digest = hashlib.sha256(body.encode("utf-8", errors="replace")).hexdigest()
                next_due = now + timedelta(minutes=max(MIN_WATCH_MINUTES, item.interval_minutes))
                if self.store.update_watch(item.item_id, digest=digest, next_due=next_due):
                    self.notify("Website changed", f"{item.title}\n{item.url}")
            except (ActionSecurityError, ValueError, requests.RequestException, sqlite3.Error, OSError) as exc:
                next_due = now + timedelta(minutes=max(MIN_WATCH_MINUTES, item.interval_minutes))
                self.store.update_watch(item.item_id, digest="", next_due=next_due)
                self.notify("Website watch unavailable", f"{item.title}: {type(exc).__name__}")

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_due_once()
            # Unexpected task errors must not terminate the long-lived polling thread.
            except Exception as exc:  # noqa: BLE001
                logger.warning("Productivity poll failed (%s).", type(exc).__name__)
            self._stop.wait(self.poll_seconds)


_DEFAULT_STORE: ProductivityStore | None = None
_DEFAULT_STORE_LOCK = threading.Lock()


def configure_productivity_store(path: str | Path) -> ProductivityStore:
    """Bind the lazy process-wide store to the active app profile directory."""
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        target = _db_path(path)
        if _DEFAULT_STORE is None or _DEFAULT_STORE.path != target:
            _DEFAULT_STORE = ProductivityStore(target)
        return _DEFAULT_STORE


def get_productivity_store() -> ProductivityStore:
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = ProductivityStore()
        return _DEFAULT_STORE


def create_reminder(title: str, *, minutes: int, confirmed: bool = False) -> AutomationItem:
    return get_productivity_store().add_reminder(title, minutes=minutes, confirmed=confirmed)


def create_website_watch(url: str, *, title: str = "", minutes: int = MIN_WATCH_MINUTES,
                         confirmed: bool = False) -> AutomationItem:
    return get_productivity_store().add_watch(url, title=title, minutes=minutes, confirmed=confirmed)


def list_automations() -> list[AutomationItem]:
    return get_productivity_store().list_items()


def cancel_automation(item_id: str, *, confirmed: bool = False) -> bool:
    return get_productivity_store().remove(item_id, confirmed=confirmed)


def deliver_scheduled_watch(item_id: str, *, data_dir: str | Path | None = None) -> bool:
    """Perform one bounded public-page check from ULTRON's fixed scheduled task."""
    if sys.platform != "win32":
        return False
    store = ProductivityStore(Path(data_dir) / "automations.sqlite3") if data_dir is not None else get_productivity_store()
    item = store.get_active_watch(item_id)
    expected_task = f"ULTRONLLM_Watch_{item_id}"
    if item is None or item.task_name != expected_task:
        return False
    now = datetime.now(UTC)
    try:
        reader = WebResearch()
        try:
            page = reader.read_url(item.url)
        finally:
            reader.close()
        digest = hashlib.sha256((page.title + "\n" + page.text[:50_000]).encode("utf-8", errors="replace")).hexdigest()
        changed = store.update_watch(
            item.item_id,
            digest=digest,
            next_due=now + timedelta(minutes=max(MIN_WATCH_MINUTES, item.interval_minutes)),
        )
        if changed:
            import ctypes

            body = f"{item.title}\n{redact_secrets(page.url)}"
            ctypes.windll.user32.MessageBoxW(None, body, "ULTRONLLM — Website changed", 0x40)
        return True
    except (ActionSecurityError, ValueError, requests.RequestException, sqlite3.Error, OSError, RuntimeError) as exc:
        store.defer_watch(item.item_id, next_due=now + timedelta(minutes=max(MIN_WATCH_MINUTES, item.interval_minutes)))
        logger.warning("Scheduled public-page check failed (%s).", type(exc).__name__)
        return False


def deliver_scheduled_reminder(item_id: str, *, data_dir: str | Path | None = None) -> bool:
    """Show a validated due reminder from its fixed Windows Task Scheduler entry."""
    if sys.platform != "win32":
        return False
    store = ProductivityStore(Path(data_dir) / "automations.sqlite3") if data_dir is not None else get_productivity_store()
    item = store.get_active_reminder(item_id)
    if item is None or item.task_name != _windows_task_name(item_id):
        return False
    due = datetime.fromisoformat(item.due_at).astimezone(UTC)
    if due > datetime.now(UTC) + timedelta(seconds=5):
        return False
    store.complete_reminder(item.item_id)
    import ctypes

    ctypes.windll.user32.MessageBoxW(None, item.title, "ULTRONLLM Reminder", 0x40)
    return True
