"""The chat action parser must expose archive helpers only behind consent."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from ultron.action_proposals import _build_proposal, extract_proposals
from ultron.security import PermissionLevel


def test_chat_can_create_zip_through_approval_card(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("archive through ULTRON", encoding="utf-8")
    destination = tmp_path / "notes.zip"
    proposal = _build_proposal({
        "action": "create_zip_archive",
        "paths": [str(source)],
        "destination": str(destination),
    })

    assert proposal.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert proposal.executor is not None
    with pytest.raises(PermissionError, match="confirmation"):
        proposal.executor(False)
    assert not destination.exists()
    result = proposal.executor(True)
    assert result.ok
    assert destination.is_file()


def test_chat_can_extract_zip_through_approval_card(tmp_path: Path) -> None:
    source = tmp_path / "payload.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("nested/hello.txt", "hello")
    destination = tmp_path / "unpacked"
    proposal = _build_proposal({
        "action": "extract_zip_archive",
        "archive_path": str(source),
        "destination_dir": str(destination),
    })

    assert proposal.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert proposal.executor is not None
    with pytest.raises(PermissionError, match="confirmation"):
        proposal.executor(False)
    assert not destination.exists()
    result = proposal.executor(True)
    assert result.ok
    assert (destination / "nested" / "hello.txt").read_text(encoding="utf-8") == "hello"


def test_chat_parser_recognizes_archive_action_and_rejects_sensitive_inputs(tmp_path: Path) -> None:
    archive = tmp_path / "archive.zip"
    archive.write_bytes(b"not opened until execution")
    action_json = json.dumps({
        "action": "extract_zip_archive",
        "archive_path": str(archive),
        "destination_dir": str(tmp_path / "out"),
    })
    content, proposals = extract_proposals(f"```ultron-action\n{action_json}\n```")
    assert not content
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.CONFIRMATION_REQUIRED

    blocked = _build_proposal({
        "action": "create_zip_archive",
        "paths": [str(tmp_path / ".env")],
        "destination": str(tmp_path / "secrets.zip"),
    })
    assert blocked.permission == PermissionLevel.DENIED
    assert blocked.executor is None


def test_archive_action_rejects_sensitive_destination(tmp_path: Path) -> None:
    archive = tmp_path / "payload.zip"
    archive.write_bytes(b"placeholder")
    proposal = _build_proposal({
        "action": "extract_zip_archive",
        "archive_path": str(archive),
        "destination_dir": str(tmp_path / ".ssh" / "unpacked"),
    })
    assert proposal.permission == PermissionLevel.DENIED
