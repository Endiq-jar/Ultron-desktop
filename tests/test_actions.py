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


def test_allowlisted_edge_launch_uses_explicit_executable_without_shell() -> None:
    with patch("ultron.actions.sys.platform", "win32"), patch(
        "ultron.actions._find_edge_executable", return_value=r"C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe"
    ), patch("ultron.actions.subprocess.Popen") as popen:
        result = launch_builtin_app("edge")

    assert result.ok is True
    popen.assert_called_once_with(
        [r"C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe"], shell=False
    )


def test_allowlisted_app_not_installed_returns_actionable_error() -> None:
    with patch("ultron.actions.sys.platform", "win32"), patch(
        "ultron.actions._find_app_executable", return_value=None
    ):
        result = launch_builtin_app("chrome")

    assert result.ok is False
    assert "Check that it is installed" in result.message


def test_installed_common_app_launches_without_shell() -> None:
    with patch("ultron.actions.sys.platform", "win32"), patch(
        "ultron.actions._find_app_executable", return_value=r"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
    ), patch("ultron.actions.subprocess.Popen") as popen:
        result = launch_builtin_app("chrome")

    assert result.ok is True
    popen.assert_called_once_with(
        [r"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"], shell=False
    )


def test_device_manager_launcher_uses_fixed_mmc_arguments() -> None:
    with patch("ultron.actions.sys.platform", "win32"), patch("ultron.actions.subprocess.Popen") as popen:
        result = launch_builtin_app("device_manager")

    assert result.ok is True
    popen.assert_called_once_with(["mmc.exe", "devmgmt.msc"], shell=False)


def test_task_manager_elevation_error_is_explained_without_auto_elevation() -> None:
    win_error = OSError("The requested operation requires elevation")
    win_error.winerror = 740  # type: ignore[attr-defined]
    with patch("ultron.actions.sys.platform", "win32"), patch(
        "ultron.actions.subprocess.Popen", side_effect=win_error
    ) as popen:
        result = launch_builtin_app("task_manager")

    assert result.ok is False
    assert "requires elevation" in result.message
    assert "will not bypass" in result.message
    popen.assert_called_once_with(["taskmgr.exe"], shell=False)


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


@pytest.mark.parametrize(
    ("user_prompt", "browser", "query"),
    [
        ("open Edge and search for weather in Patna", "edge", "weather in Patna"),
        ("open Edge and search Google for Python documentation", "edge", "Python documentation"),
        ("launch Chrome then search for best budget laptops under 50000", "chrome", "best budget laptops under 50000"),
    ],
)
def test_compound_browser_search_uses_the_requested_query(user_prompt: str, browser: str, query: str) -> None:
    from unittest.mock import Mock
    from urllib.parse import quote_plus

    plan = parse_command(user_prompt)
    expected_url = f"https://www.google.com/search?q={quote_plus(query)}"
    assert plan.intent == "search_in_app"
    assert plan.permission == PermissionLevel.SAFE
    assert query in plan.summary
    assert plan.exact_command == expected_url
    with patch("ultron.command_router.launch_builtin_app", return_value=Mock(ok=True)) as launch:
        result = plan.executor(False)
    assert result.ok
    launch.assert_called_once_with(browser, url=expected_url)

    # Arbitrary executable requests are not folded into the safe browser-search route.
    assert parse_command("open Edge and run powershell").intent != "search_in_app"


def test_compound_browser_launch_uses_argv_and_restricts_search_url() -> None:
    with (
        patch("ultron.actions.sys.platform", "win32"),
        patch("ultron.actions._find_app_executable", return_value="C:/Program Files/Edge/msedge.exe"),
        patch("ultron.actions.subprocess.Popen") as popen,
    ):
        result = launch_builtin_app("edge", url="https://www.google.com/search?q=Turtle+Launcher")
    assert result.ok
    popen.assert_called_once_with(
        ["C:/Program Files/Edge/msedge.exe", "https://www.google.com/search?q=Turtle+Launcher"],
        shell=False,
    )

    with pytest.raises(ActionSecurityError):
        launch_builtin_app("edge", url="https://example.com/anything")
    with pytest.raises(ActionSecurityError):
        launch_builtin_app("notepad", url="https://www.google.com/search?q=test")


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
