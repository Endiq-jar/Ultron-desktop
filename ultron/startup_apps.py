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

_RUN_ENTRIES = (
    ("HKEY_CURRENT_USER", r"Software\Microsoft\Windows\CurrentVersion\Run", "Run"),
    ("HKEY_CURRENT_USER", r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Run32"),
    ("HKEY_LOCAL_MACHINE", r"Software\Microsoft\Windows\CurrentVersion\Run", "Run"),
    ("HKEY_LOCAL_MACHINE", r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Run32"),
)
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


def _is_protected_startup(name: str, command: str = "") -> bool:
    searchable = f"{name} {command}".casefold()
    return any(part in searchable for part in _PROTECTED_NAME_PARTS)


def _disable_missing_run_approvals(winreg: Any) -> tuple[int, int, int]:
    """Disable Run-key apps with no StartupApproved record, creating that state safely."""
    disabled = protected = errors = 0
    for hive_name, run_path, approved_kind in _RUN_ENTRIES:
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            continue
        try:
            run_key = winreg.OpenKey(hive, run_path, 0, winreg.KEY_QUERY_VALUE)
        except FileNotFoundError:
            continue
        except OSError:
            errors += 1
            continue
        with run_key:
            index = 0
            while True:
                try:
                    name, command, _value_type = winreg.EnumValue(run_key, index)
                except OSError:
                    break
                index += 1
                if _is_protected_startup(name, str(command)):
                    # Never create a disabled approval state for protected security software.
                    continue
                approved_path = rf"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\{approved_kind}"
                try:
                    approved_key = winreg.OpenKey(
                        hive,
                        approved_path,
                        0,
                        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
                    )
                except FileNotFoundError:
                    try:
                        approved_key = winreg.CreateKeyEx(
                            hive,
                            approved_path,
                            0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
                        )
                    except OSError:
                        errors += 1
                        continue
                except OSError:
                    errors += 1
                    continue
                with approved_key:
                    if _approval_value_exists(winreg, approved_key, name):
                        continue
                    try:
                        winreg.SetValueEx(
                            approved_key,
                            name,
                            0,
                            winreg.REG_BINARY,
                            b"\x03" + b"\x00" * 11,
                        )
                    except OSError:
                        errors += 1
                    else:
                        disabled += 1
    return disabled, protected, errors


def _approval_value_exists(winreg: Any, key: Any, expected_name: str) -> bool:
    index = 0
    while True:
        try:
            name, _value, _value_type = winreg.EnumValue(key, index)
        except OSError:
            return False
        if name.casefold() == expected_name.casefold():
            return True
        index += 1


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
                    if _is_protected_startup(name):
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
    missing_disabled, missing_protected, missing_errors = _disable_missing_run_approvals(winreg)
    disabled += missing_disabled
    protected += missing_protected
    errors += missing_errors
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
