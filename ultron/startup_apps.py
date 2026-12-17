"""Consent-gated control of Windows Startup Apps entries.

Only the StartupApproved entries Windows presents to Task Manager are toggled. Windows
security/antivirus entries are deliberately excluded, and changes never require a shell
or an automatic elevation prompt. The user can review results in Task Manager afterward.
"""
from __future__ import annotations

import subprocess
import sys
from typing import Any

from .actions import ActionResult
from .logger import get_logger

logger = get_logger("startup_apps")

_APPROVED_PATHS = (
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run",
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run32",
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder",
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupTask",
)
_PROTECTED_NAME_PARTS = (
    "defender", "securityhealth", "windows security", "antivirus", "anti-virus",
    "endpoint protection", "firewall", "microsoft defender",
)


def _disable_approved_entries(winreg: Any) -> tuple[int, int, int, int]:
    """Return (disabled, already_disabled, protected, errors) for known registry states."""
    disabled = already_disabled = protected = errors = 0
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for subkey in _APPROVED_PATHS:
            try:
                key = winreg.OpenKey(
                    hive,
                    subkey,
                    0,
                    winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
                )
            except FileNotFoundError:
                continue
            except OSError:
                errors += 1
                continue

            with key:
                index = 0
                while True:
                    try:
                        name, value, value_type = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    if value_type != winreg.REG_BINARY or not isinstance(value, bytes) or not value:
                        errors += 1
                        continue
                    if any(part in name.casefold() for part in _PROTECTED_NAME_PARTS):
                        protected += 1
                        continue
                    state = value[0]
                    if state == 0x03:
                        already_disabled += 1
                        continue
                    if state != 0x02:
                        # Unknown/managed values are not rewritten.
                        errors += 1
                        continue
                    try:
                        winreg.SetValueEx(key, name, 0, winreg.REG_BINARY, b"\x03" + value[1:])
                    except OSError:
                        errors += 1
                    else:
                        disabled += 1
    return disabled, already_disabled, protected, errors


def disable_all_startup_apps(*, confirmed: bool = False) -> ActionResult:
    """Disable all known enabled Task Manager startup entries after user confirmation."""
    if not confirmed:
        return ActionResult(
            ok=False,
            message="Explicit confirmation is required before disabling startup apps.",
        )
    if sys.platform != "win32":
        return ActionResult(
            ok=False,
            message="Bulk Startup Apps controls are supported on Windows 10/11 only.",
        )

    try:
        import winreg
    except ImportError:
        return ActionResult(ok=False, message="Windows registry APIs are unavailable; no startup entries were changed.")

    disabled, already_disabled, protected, errors = _disable_approved_entries(winreg)
    summary = (
        f"Disabled {disabled} startup app(s); {already_disabled} were already disabled; "
        f"{protected} Windows security/antivirus item(s) were protected."
    )
    if errors:
        summary += f" {errors} item(s) could not be changed or had an unknown state (some system entries may require administrator rights)."
    if disabled == 0 and already_disabled == 0 and errors:
        return ActionResult(ok=False, message=f"{summary}\nNo entries were changed.")

    try:
        subprocess.Popen(["taskmgr.exe"], shell=False)  # noqa: S603 - fixed OS utility, no user input
        summary += "\nTask Manager opened so you can review the Startup apps list."
    except OSError:
        summary += "\nOpen Task Manager → Startup apps to review the resulting states."
    logger.info("Startup Apps updated after explicit confirmation: %s", summary)
    return ActionResult(ok=True, message=summary, data={
        "disabled": disabled,
        "already_disabled": already_disabled,
        "protected": protected,
        "errors": errors,
    })
