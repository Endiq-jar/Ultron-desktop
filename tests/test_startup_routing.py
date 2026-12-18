"""Startup-app requests are consent-gated and protect Windows security entries."""
from __future__ import annotations

from ultron.action_proposals import _build_proposal
from ultron.command_router import parse_command
from ultron.security import PermissionLevel
from ultron.startup_apps import (
    _disable_approved_entries,
    _disable_missing_run_approvals,
)


class FakeRegistryKey:
    def __init__(self, values: list[tuple[str, bytes, int]]) -> None:
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_QUERY_VALUE = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1
    REG_BINARY = 3

    def __init__(self):
        self.keys = {
            (self.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"):
                FakeRegistryKey([
                    ("ChatApp", b"\x02" + b"\x00" * 11, self.REG_BINARY),
                    ("Windows Security notification", b"\x02" + b"\x00" * 11, self.REG_BINARY),
                    ("OldUpdater", b"\x03" + b"\x00" * 11, self.REG_BINARY),
                ]),
            (self.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"):
                FakeRegistryKey([("VendorApp", b"\x02" + b"\x01" * 11, self.REG_BINARY)]),
            (self.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"):
                FakeRegistryKey([
                    ("NewApp", r"C:\\Apps\\new.exe", self.REG_SZ),
                    ("SecurityHealthTray", r"C:\\Windows\\SecurityHealthSystray.exe", self.REG_SZ),
                ]),
        }

    def OpenKey(self, hive, subkey, _reserved, _access):
        try:
            return self.keys[(hive, subkey)]
        except KeyError as exc:
            raise FileNotFoundError from exc

    def CreateKeyEx(self, hive, subkey, _reserved, _access):
        key = FakeRegistryKey([])
        self.keys[(hive, subkey)] = key
        return key

    def EnumValue(self, key, index):
        try:
            return key.values[index]
        except IndexError as exc:
            raise OSError("no more registry values") from exc

    def SetValueEx(self, key, name, _reserved, value_type, value):
        found = any(entry_name == name for entry_name, _current, _kind in key.values)
        key.values = [
            (entry_name, value if entry_name == name else current, entry_type)
            for entry_name, current, entry_type in key.values
        ]
        if not found:
            key.values.append((name, value, value_type))


def test_task_manager_request_disables_all_after_approval() -> None:
    plan = parse_command("open task manager, go to startup apps and disable all apps")

    assert plan.intent == "disable_all_startup_apps"
    assert plan.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "security/antivirus entries are protected" in plan.summary
    assert plan.executor is not None


def test_navigation_only_request_does_not_change_startup_apps() -> None:
    plan = parse_command("open task manager and show startup apps")

    assert plan.intent == "open_startup_apps"
    assert plan.permission == PermissionLevel.SAFE
    assert plan.exact_command == "ms-settings:startupapps"
    assert "no entries will be changed" in plan.summary


def test_registry_toggle_disables_enabled_and_leaves_protected_and_existing_states() -> None:
    registry = FakeWinreg()
    result = _disable_approved_entries(registry)

    assert result == (2, 1, 1, 0)
    user_key = registry.keys[(
        registry.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run",
    )]
    states = {name: state[0] for name, state, _kind in user_key.values}
    assert states == {"ChatApp": 0x03, "Windows Security notification": 0x02, "OldUpdater": 0x03}


def test_untracked_run_apps_get_a_disabled_approval_record() -> None:
    registry = FakeWinreg()
    disabled, protected, errors = _disable_missing_run_approvals(registry)

    assert (disabled, protected, errors) == (1, 0, 0)
    approvals = registry.keys[(
        registry.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run",
    )]
    assert next(value[0] for name, value, _kind in approvals.values if name == "NewApp") == 0x03
    assert all(name != "SecurityHealthTray" for name, _value, _kind in approvals.values)


def test_chat_action_is_confirmation_gated() -> None:
    proposal = _build_proposal({"action": "disable_startup_apps"})

    assert proposal.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert proposal.executor is not None
    assert "after you approve" in proposal.reason
