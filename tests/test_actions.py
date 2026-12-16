"""Tests for system metrics, file search, safe actions, and command router."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from ultron.actions import (
    get_file_metadata,
    launch_builtin_app,
    launch_custom_app,
    run_allowlisted_command,
    search_files,
)
from ultron.command_router import parse_command
from ultron.exceptions import ActionSecurityError
from ultron.security import PermissionLevel
from ultron.system_info import collect_system_snapshot, format_snapshot_summary


def test_system_snapshot_and_summary() -> None:
    snap = collect_system_snapshot()
    assert snap.hostname
    assert snap.cpu_count >= 1
    assert len(snap.disks) >= 1
    summary = format_snapshot_summary(snap)
    assert "Hostname:" in summary
    assert "CPU Usage:" in summary
    assert "Disk" in summary


def test_system_snapshot_without_psutil_fallback() -> None:
    with patch("ultron.system_info.HAS_PSUTIL", False), patch("ultron.system_info.psutil", None):
        snap = collect_system_snapshot()
        assert snap.using_psutil is False
        assert snap.hostname
        assert len(snap.disks) >= 1


def test_file_search_and_metadata(tmp_path: Path) -> None:
    (tmp_path / "invoice_2026.pdf").write_bytes(b"%PDF-1.4 hello")
    (tmp_path / "notes.txt").write_text("meeting notes", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "report_final.pdf").write_bytes(b"%PDF-1.4 world")

    res_pdf = search_files(tmp_path, extension="pdf")
    assert res_pdf.ok is True
    names = sorted(e.name for e in res_pdf.data)
    assert names == ["invoice_2026.pdf", "report_final.pdf"]

    res_q = search_files(tmp_path, query="invoice")
    assert len(res_q.data) == 1
    assert res_q.data[0].name == "invoice_2026.pdf"

    meta = get_file_metadata(tmp_path / "notes.txt")
    assert meta.ok is True
    assert meta.data["Name"] == "notes.txt"


def test_safe_app_launch_on_mocked_windows() -> None:
    with patch("ultron.actions.sys.platform", "win32"), patch("ultron.actions.subprocess.Popen") as popen:
        res = launch_builtin_app("notepad")
        assert res.ok is True
        popen.assert_called_once_with(["notepad.exe"], shell=False)

    with pytest.raises(ActionSecurityError):
        launch_builtin_app("powershell")


def test_sensitive_actions_require_confirmation(tmp_path: Path) -> None:
    exe = tmp_path / "tool.exe"
    exe.write_text("stub", encoding="utf-8")

    # Unconfirmed custom app launch must NOT execute
    with patch("ultron.actions.subprocess.Popen") as popen:
        res = launch_custom_app(exe, confirmed=False)
        assert res.ok is False
        popen.assert_not_called()

    # Unconfirmed diagnostic command must NOT execute
    with patch("ultron.actions.subprocess.run") as run:
        res = run_allowlisted_command("hostname", confirmed=False)
        assert res.ok is False
        run.assert_not_called()

    # Confirmed safe command runs with shell=False
    res_ok = run_allowlisted_command("hostname", confirmed=True)
    assert res_ok.ok is True
    assert res_ok.message.strip() != ""


def test_command_router_classifications() -> None:
    assert parse_command("Open Notepad").permission == PermissionLevel.SAFE
    assert parse_command("Show my PC status").permission == PermissionLevel.SAFE
    assert parse_command("Open Downloads").permission == PermissionLevel.SAFE
    assert parse_command("Search for PDF files").permission == PermissionLevel.SAFE
    assert parse_command("Open Task Manager").permission == PermissionLevel.SAFE
    assert parse_command("Show available disk space").permission == PermissionLevel.SAFE
    assert parse_command("Open Windows Settings").permission == PermissionLevel.SAFE

    plan_cmd = parse_command("run: ipconfig /all")
    assert plan_cmd.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert plan_cmd.exact_command == "ipconfig /all"

    assert parse_command("Extract Chrome browser passwords").permission == PermissionLevel.DENIED
    assert parse_command("run: whoami && format C:").permission == PermissionLevel.DENIED
    assert parse_command("Disable Windows Defender").permission == PermissionLevel.DENIED
