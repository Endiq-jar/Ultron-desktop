"""Persistent conversation history manager with redaction and retention controls."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import DATA_DIR
from .logger import get_logger, redact_secrets

logger = get_logger("history")

HISTORY_FILENAME = "conversations.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def format_timestamp_local(iso_ts: str) -> str:
    """Convert an ISO UTC timestamp into compact local display time."""
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        local_dt = dt.astimezone()
        now_local = datetime.now().astimezone()
        if local_dt.date() == now_local.date():
            return local_dt.strftime("%H:%M")
        return local_dt.strftime("%b %d %H:%M")
    except ValueError:
        return ""


@dataclass
class ChatAttachment:
    """A local reference to an image attached to a user turn (no file bytes)."""

    name: str
    path: str
    kind: str = "image"
    mime_type: str = ""
    size_bytes: int = 0


@dataclass
class ChatMessage:
    role: str                    # "user" | "assistant"
    content: str
    timestamp: str = field(default_factory=_utc_now_iso)
    provider_badge: str = ""     # "GEMINI ONLINE" | "OLLAMA LOCAL" | "HYBRID FALLBACK"
    model: str = ""
    fallback_reason: str = ""
    error: bool = False
    attachments: list[ChatAttachment] = field(default_factory=list)


@dataclass
class Conversation:
    id: str
    title: str
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)
    messages: list[ChatMessage] = field(default_factory=list)

    def to_provider_messages(self) -> list[dict[str, str]]:
        """Export non-error user/assistant turns for AI provider calls."""
        return [
            {"role": m.role, "content": m.content}
            for m in self.messages
            if not m.error and m.role in ("user", "assistant") and m.content.strip()
        ]


def _load_image_references(raw: object) -> list[ChatAttachment]:
    """Load bounded image path references from history; older records remain valid."""
    if not isinstance(raw, list):
        return []
    references: list[ChatAttachment] = []
    for item in raw[:6]:
        if not isinstance(item, dict) or str(item.get("kind", "image")) != "image":
            continue
        name = str(item.get("name", "")).strip()
        path = str(item.get("path", "")).strip()
        if (
            not name
            or not path
            or len(name) > 255
            or len(path) > 4096
            or not Path(path).expanduser().is_absolute()
            or redact_secrets(name) != name
            or redact_secrets(path) != path
        ):
            continue
        try:
            size = max(0, int(item.get("size_bytes", 0)))
        except (TypeError, ValueError):
            size = 0
        references.append(
            ChatAttachment(
                name=Path(name.replace("\\", "/")).name,
                path=path,
                kind="image",
                mime_type=str(item.get("mime_type", ""))[:128],
                size_bytes=size,
            )
        )
    return references


def _make_title(text: str) -> str:
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return "New Conversation"
    return cleaned[:42] + ("…" if len(cleaned) > 42 else "")


class HistoryManager:
    """Thread-safe JSON persistence for multi-conversation chat history."""

    def __init__(self, data_dir: Path | None = None, *, retention_days: int = 30) -> None:
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.history_path = self.data_dir / HISTORY_FILENAME
        self.retention_days = max(1, int(retention_days))
        self._lock = threading.RLock()
        self._conversations: list[Conversation] = []
        self.load()

    def load(self) -> None:
        """Load persisted conversations from disk and prune expired ones."""
        with self._lock:
            self._conversations = []
            if not self.history_path.exists():
                return
            try:
                raw = json.loads(self.history_path.read_text(encoding="utf-8"))
                if not isinstance(raw, list):
                    return
                for item in raw:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    msgs: list[ChatMessage] = []
                    for m in item.get("messages") or []:
                        if not isinstance(m, dict):
                            continue
                        msgs.append(
                            ChatMessage(
                                role=str(m.get("role", "user")),
                                content=redact_secrets(str(m.get("content", ""))),
                                timestamp=str(m.get("timestamp", _utc_now_iso())),
                                provider_badge=str(m.get("provider_badge", "")),
                                model=str(m.get("model", "")),
                                fallback_reason=redact_secrets(str(m.get("fallback_reason", ""))),
                                error=bool(m.get("error", False)),
                                attachments=_load_image_references(m.get("attachments", [])),
                            )
                        )
                    self._conversations.append(
                        Conversation(
                            id=str(item["id"]),
                            title=redact_secrets(str(item.get("title", "Conversation"))),
                            created_at=str(item.get("created_at", _utc_now_iso())),
                            updated_at=str(item.get("updated_at", _utc_now_iso())),
                            messages=msgs,
                        )
                    )
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                logger.warning("Could not read conversation history (%s); starting fresh.", exc)
                self._conversations = []

            self.prune_expired(self.retention_days)

    def prune_expired(self, retention_days: int) -> int:
        """Delete conversations older than ``retention_days``. Returns count removed."""
        with self._lock:
            self.retention_days = max(1, int(retention_days))
            cutoff = datetime.now(timezone.utc) - timedelta(days=self.retention_days)
            kept: list[Conversation] = []
            removed = 0
            for conv in self._conversations:
                try:
                    updated = datetime.fromisoformat(conv.updated_at.replace("Z", "+00:00"))
                    if updated.tzinfo is None:
                        updated = updated.replace(tzinfo=timezone.utc)
                    if updated >= cutoff:
                        kept.append(conv)
                    else:
                        removed += 1
                except ValueError:
                    kept.append(conv)
            if removed > 0:
                self._conversations = kept
                self._save_locked()
            return removed

    def list_conversations(self) -> list[Conversation]:
        """Return conversations sorted newest-first."""
        with self._lock:
            return sorted(self._conversations, key=lambda c: c.updated_at, reverse=True)

    def get_conversation(self, conv_id: str) -> Conversation | None:
        with self._lock:
            for c in self._conversations:
                if c.id == conv_id:
                    return c
            return None

    def create_conversation(self, title: str = "New Conversation") -> Conversation:
        with self._lock:
            conv = Conversation(
                id=uuid.uuid4().hex[:12],
                title=redact_secrets(title),
            )
            self._conversations.insert(0, conv)
            self._save_locked()
            return conv

    def add_message(
        self,
        conv_id: str,
        *,
        role: str,
        content: str,
        provider_badge: str = "",
        model: str = "",
        fallback_reason: str = "",
        error: bool = False,
        attachments: list[dict[str, Any] | ChatAttachment] | None = None,
    ) -> ChatMessage:
        """Append a redacted message to a conversation and persist immediately."""
        with self._lock:
            conv = self.get_conversation(conv_id)
            if conv is None:
                conv = self.create_conversation()
            safe_content = redact_secrets(content)
            msg = ChatMessage(
                role=role,
                content=safe_content,
                timestamp=_utc_now_iso(),
                provider_badge=provider_badge,
                model=model,
                fallback_reason=redact_secrets(fallback_reason),
                error=error,
                attachments=_load_image_references([
                    asdict(item) if isinstance(item, ChatAttachment) else item
                    for item in (attachments or [])
                ]),
            )
            conv.messages.append(msg)
            conv.updated_at = msg.timestamp
            if role == "user" and (conv.title == "New Conversation" or not conv.title.strip()):
                conv.title = _make_title(safe_content)
            self._save_locked()
            return msg

    def clear_conversation(self, conv_id: str) -> bool:
        """Remove all messages from a conversation while keeping its slot."""
        with self._lock:
            conv = self.get_conversation(conv_id)
            if conv is None:
                return False
            conv.messages.clear()
            conv.title = "New Conversation"
            conv.updated_at = _utc_now_iso()
            self._save_locked()
            return True

    def delete_conversation(self, conv_id: str) -> bool:
        """Permanently delete a stored conversation."""
        with self._lock:
            before = len(self._conversations)
            self._conversations = [c for c in self._conversations if c.id != conv_id]
            if len(self._conversations) != before:
                self._save_locked()
                return True
            return False

    def _save_locked(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload: list[dict[str, Any]] = [asdict(c) for c in self._conversations]
        fd, tmp_name = tempfile.mkstemp(prefix=".ultron_hist_", dir=str(self.data_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, self.history_path)
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            logger.warning("Failed to persist conversation history: %s", exc)
