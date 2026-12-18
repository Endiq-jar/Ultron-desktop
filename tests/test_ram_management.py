"""RAM relief routing and explicit-consent safety tests."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

from ultron.action_proposals import _build_proposal
from ultron.command_router import parse_command
from ultron.pc_power import free_memory
from ultron.security import PermissionLevel


def test_ram_requests_route_to_confirmation_not_disk_cleanup() -> None:
    for text in ("free up RAM", "free some memory", "reclaim my PC memory"):
        plan = parse_command(text)
        assert plan.intent == "free_memory"
        assert plan.permission == PermissionLevel.CONFIRMATION_REQUIRED
        assert "unsaved work" in plan.summary
        assert plan.exact_command


def test_free_memory_requires_approval_before_inspection_or_close() -> None:
    with patch("ultron.pc_power._process_memory_rows") as inspect:
        result = free_memory(confirmed=False)
    assert not result.ok
    assert "approval" in result.message.lower()
    inspect.assert_not_called()


def test_free_memory_closes_only_largest_eligible_non_system_app() -> None:
    processes = [
        ("System", 4, 900 * 1024 * 1024),
        ("explorer.exe", 100, 500 * 1024 * 1024),
        (Path(sys.executable).name, 7, 800 * 1024 * 1024),
        ("notepad.exe", 123, 75 * 1024 * 1024),
        ("chrome.exe", 456, 325 * 1024 * 1024),
    ]
    with (
        patch("ultron.pc_power.sys.platform", "win32"),
        patch("ultron.pc_power._process_memory_rows", return_value=processes),
        patch("ultron.pc_power.subprocess.run") as run,
    ):
        run.return_value.returncode = 0
        run.return_value.stdout = "SUCCESS"
        run.return_value.stderr = ""
        result = free_memory(confirmed=True)

    assert result.ok
    assert result.data == {
        "process": "chrome.exe",
        "pid": 456,
        "resident_bytes": 325 * 1024 * 1024,
    }
    assert "unsaved work may be lost" in result.message.lower()
    run.assert_called_once_with(
        ["taskkill.exe", "/PID", "456"],
        shell=False,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


def test_free_memory_action_proposal_is_confirmation_gated() -> None:
    proposal = _build_proposal({"action": "free_memory"})
    assert proposal.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert proposal.executor is not None
    assert not proposal.executor(False).ok
