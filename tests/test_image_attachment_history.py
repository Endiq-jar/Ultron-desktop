"""History-safe image attachment reference persistence and preview validation."""

from __future__ import annotations

import json
from pathlib import Path

from ultron.file_io import MAX_IMAGE_BYTES, validate_image_preview_path
from ultron.history import HistoryManager


def test_history_restores_image_reference_without_storing_image_bytes(tmp_path: Path) -> None:
    data_dir = tmp_path / "app-data"
    image = tmp_path / "diagram.png"
    image_bytes = b"private-image-content-not-for-json"
    image.write_bytes(image_bytes)

    history = HistoryManager(data_dir)
    conversation = history.create_conversation()
    history.add_message(
        conversation.id,
        role="user",
        content="What is in this picture?",
        attachments=[{
            "name": image.name,
            "path": str(image),
            "kind": "image",
            "mime_type": "image/png",
            "size_bytes": len(image_bytes),
        }],
    )

    raw_json = (data_dir / "conversations.json").read_text(encoding="utf-8")
    assert image.name in raw_json
    assert image_bytes.decode() not in raw_json
    saved = json.loads(raw_json)
    assert saved[0]["messages"][0]["attachments"][0]["path"] == str(image)

    restored = HistoryManager(data_dir).get_conversation(conversation.id)
    assert restored is not None
    assert len(restored.messages[0].attachments) == 1
    reference = restored.messages[0].attachments[0]
    assert reference.name == image.name
    assert reference.path == str(image)
    assert reference.kind == "image"


def test_history_ignores_invalid_and_non_image_references(tmp_path: Path) -> None:
    manager = HistoryManager(tmp_path)
    conversation = manager.create_conversation()
    manager.add_message(
        conversation.id,
        role="user",
        content="Attached files",
        attachments=[
            {"name": "report.pdf", "path": str(tmp_path / "report.pdf"), "kind": "pdf"},
            {"name": "", "path": str(tmp_path / "no-name.png"), "kind": "image"},
            {"name": "valid.png", "path": str(tmp_path / "valid.png"), "kind": "image"},
            {
                "name": "secret.png",
                "path": str(tmp_path / "AIzaSyHISTORYLEAK1234567890abcdefghijk.png"),
                "kind": "image",
            },
        ],
    )

    saved = json.loads((tmp_path / "conversations.json").read_text(encoding="utf-8"))
    assert [entry["name"] for entry in saved[0]["messages"][0]["attachments"]] == ["valid.png"]


def test_image_preview_path_is_local_bounded_and_rejects_sensitive_locations(tmp_path: Path) -> None:
    image = tmp_path / "preview.webp"
    image.write_bytes(b"not decoded until viewer opens it")
    assert validate_image_preview_path(image) == str(image.resolve())

    too_large = tmp_path / "large.png"
    with too_large.open("wb") as handle:
        handle.truncate(MAX_IMAGE_BYTES + 1)
    assert validate_image_preview_path(too_large) is None

    secret_dir = tmp_path / ".ssh"
    secret_dir.mkdir()
    sensitive = secret_dir / "private.png"
    sensitive.write_bytes(b"opaque")
    assert validate_image_preview_path(sensitive) is None
    assert validate_image_preview_path(tmp_path / "missing.png") is None
    assert validate_image_preview_path(tmp_path / "not-image.txt") is None
