"""Startup-app navigation must be explicit and avoid blanket disabling."""

from ultron.command_router import parse_command
from ultron.security import PermissionLevel


def test_task_manager_startup_request_opens_startup_settings_without_toggling() -> None:
    plan = parse_command("open taskmgr and go to startup and disable all apps")

    assert plan.intent == "open_startup_apps"
    assert plan.permission == PermissionLevel.SAFE
    assert plan.exact_command == "ms-settings:startupapps"
    assert "No apps will be disabled automatically" in plan.summary
    assert plan.executor is not None
    result = plan.executor(False)
    # Non-Windows test hosts report the target URI without trying to launch Windows.
    assert "ms-settings:startupapps" in result.message
