"""Small, offline-first SQLite memory store with explicit user approval.

This stores retrievable notes; it never changes or trains model weights. FTS5 is
used when available, with a bounded LIKE-search fallback for minimal SQLite builds.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import DATA_DIR, IS_FROZEN, PORTABLE_MODE, PROJECT_ROOT
from ..logger import redact_secrets

MEMORY_FOLDER_NAME = "CDATA-AGI"
MEMORY_DATABASE_NAME = "memory.sqlite3"


def memory_store_path(base_dir: str | Path | None = None) -> Path:
    """Return the application memory DB under repo ``CDATA-AGI`` (or isolated test data)."""
    if base_dir is not None:
        base = Path(base_dir)
    else:
        base = PROJECT_ROOT if PORTABLE_MODE or not IS_FROZEN else DATA_DIR
    return base / MEMORY_FOLDER_NAME / MEMORY_DATABASE_NAME


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: int
    content: str
    source: str
    metadata: dict[str, Any]
    created_at: str
    approved: bool


class MemoryStore:
    def __init__(self, path: str | Path, *, timeout: float = 5.0) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.timeout = timeout
        self._restrict_permissions(self.path.parent, 0o700)
        self._lock = threading.RLock()
        self._fts = False
        self._initialize()

    @staticmethod
    def _restrict_permissions(path: Path, mode: int) -> None:
        if os.name == "nt":
            return  # Windows uses inherited ACLs; do not attempt POSIX chmod semantics.
        try:
            os.chmod(path, mode)
        except OSError:
            pass

    @contextmanager
    def _session(self):
        conn = sqlite3.connect(str(self.path), timeout=self.timeout)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(self.timeout * 1000)}")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            for candidate in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")):
                if candidate.exists():
                    self._restrict_permissions(candidate, 0o600)

    def _initialize(self) -> None:
        with self._lock, self._session() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY,
                content TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                metadata TEXT NOT NULL DEFAULT '{}',
                approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0,1)),
                content_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(content_hash, source)
            )""")
            try:
                conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(content, content='memories', content_rowid='id')")
                conn.executescript("""
                    CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                      INSERT INTO memory_fts(rowid, content) VALUES (new.id, new.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                      INSERT INTO memory_fts(memory_fts, rowid, content) VALUES('delete', old.id, old.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE OF content ON memories BEGIN
                      INSERT INTO memory_fts(memory_fts, rowid, content) VALUES('delete', old.id, old.content);
                      INSERT INTO memory_fts(rowid, content) VALUES (new.id, new.content);
                    END;
                """)
                conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild')")
                self._fts = True
            except sqlite3.OperationalError:
                self._fts = False

    @staticmethod
    def _normalize(content: str) -> str:
        return re.sub(r"\s+", " ", content).strip()

    def add(self, content: str, *, source: str = "", metadata: dict[str, Any] | None = None,
            approved: bool = False) -> int:
        """Save a note. Unapproved notes are retained but never returned by search."""
        if not isinstance(content, str):
            raise TypeError("Memory content must be text.")
        text = self._normalize(redact_secrets(content))
        if not text:
            raise ValueError("Memory content cannot be empty.")
        if len(text) > 100_000:
            raise ValueError("Memory content exceeds the 100,000 character limit.")
        clean_source = redact_secrets(str(source).strip())[:500]
        safe_metadata = metadata or {}
        if not isinstance(safe_metadata, dict):
            raise TypeError("Memory metadata must be a dictionary.")
        meta = redact_secrets(json.dumps(safe_metadata, ensure_ascii=False, sort_keys=True))
        if len(meta) > 20_000:
            raise ValueError("Memory metadata exceeds the 20,000 character limit.")
        digest = hashlib.sha256(text.casefold().encode("utf-8")).hexdigest()
        created = datetime.now(UTC).isoformat()
        with self._lock, self._session() as conn:
            conn.execute("""INSERT INTO memories(content,source,metadata,approved,content_hash,created_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(content_hash,source) DO UPDATE SET
                metadata=excluded.metadata, approved=excluded.approved""",
                (text, clean_source, meta, int(bool(approved)), digest, created))
            row = conn.execute("SELECT id FROM memories WHERE content_hash=? AND source=?", (digest, clean_source)).fetchone()
            return int(row["id"])

    def approve(self, memory_id: int, approved: bool = True) -> bool:
        with self._lock, self._session() as conn:
            cur = conn.execute("UPDATE memories SET approved=? WHERE id=?", (int(approved), int(memory_id)))
            return cur.rowcount > 0

    def search(self, query: str, *, limit: int = 10) -> list[MemoryRecord]:
        terms = re.findall(r"[\w-]{2,}", self._normalize(query)[:2_000], flags=re.UNICODE)[:20]
        if not terms:
            return []
        limit = max(1, min(int(limit), 50))
        with self._lock, self._session() as conn:
            if self._fts:
                expression = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
                try:
                    rows = conn.execute("""SELECT m.* FROM memory_fts f JOIN memories m ON m.id=f.rowid
                        WHERE memory_fts MATCH ? AND m.approved=1 ORDER BY bm25(memory_fts), m.created_at DESC LIMIT ?""",
                        (expression, limit)).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            else:
                # One bound query per normalized term avoids constructing SQL from user text.
                found: dict[int, sqlite3.Row] = {}
                for term in terms:
                    rows = conn.execute(
                        "SELECT * FROM memories WHERE approved=1 AND content LIKE ? ORDER BY created_at DESC LIMIT ?",
                        (f"%{term}%", limit),
                    ).fetchall()
                    found.update({int(row["id"]): row for row in rows})
                rows = sorted(found.values(), key=lambda row: row["created_at"], reverse=True)[:limit]
            return [self._record(row) for row in rows]

    def get(self, memory_id: int, *, include_unapproved: bool = False) -> MemoryRecord | None:
        with self._lock, self._session() as conn:
            if include_unapproved:
                row = conn.execute("SELECT * FROM memories WHERE id=?", (int(memory_id),)).fetchone()
            else:
                row = conn.execute("SELECT * FROM memories WHERE id=? AND approved=1", (int(memory_id),)).fetchone()
            return self._record(row) if row else None

    def list_records(self, *, include_unapproved: bool = True, limit: int = 100) -> list[MemoryRecord]:
        limit = max(1, min(int(limit), 500))
        with self._lock, self._session() as conn:
            if include_unapproved:
                rows = conn.execute("SELECT * FROM memories ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM memories WHERE approved=1 ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
            return [self._record(row) for row in rows]

    def delete(self, memory_id: int) -> bool:
        with self._lock, self._session() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id=?", (int(memory_id),))
            return cur.rowcount > 0

    def clear(self) -> int:
        with self._lock, self._session() as conn:
            cur = conn.execute("DELETE FROM memories")
            return cur.rowcount

    @staticmethod
    def _record(row: sqlite3.Row) -> MemoryRecord:
        try:
            meta = json.loads(row["metadata"])
            if not isinstance(meta, dict):
                meta = {}
        except (TypeError, json.JSONDecodeError):
            meta = {}
        return MemoryRecord(int(row["id"]), row["content"], row["source"], meta, row["created_at"], bool(row["approved"]))
