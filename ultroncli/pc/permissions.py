"""PermissionManager - the three-level security model (Part 12).

  Level 1 - Automatic   : low-risk actions, run without asking
  Level 2 - Approval     : installs, deletes, elevated commands, ... need
                           explicit confirmation (confirm=True from the
                           model after the user says yes, or an approval
                           entry from the UI/task planner)
  Level 3 - Restricted   : destructive system ops, credential access,
                           disabling security - always denied

Every action passes ``check()`` before execution and is recorded in the
ActionHistory. AI-generated commands are validated (command guard) and
permission-checked - never executed raw.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, log_line

LEVEL1_AUTO = 1
LEVEL2_APPROVAL = 2
LEVEL3_RESTRICTED = 3

ALLOW = "allow"
NEED_APPROVAL = "need_approval"
DENY = "deny"


@dataclass
class PermissionDecision:
    action: str
    level: int
    verdict: str          # allow | need_approval | deny
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.verdict == ALLOW

    def to_dict(self) -> Dict[str, Any]:
        return {"action": self.action, "level": self.level,
                "verdict": self.verdict, "reason": self.reason}


# action name (tool / op) -> level
LEVELS: Dict[str, int] = {
    # Level 1 - automatic
    "pc_mouse": 1, "pc_keys": 1, "pc_clipboard_read": 1,
    "pc_clipboard_write": 1, "pc_screenshot": 1, "pc_vision": 1,
    "pc_window": 1, "pc_app_open": 1, "pc_app_list": 1,
    "pc_file_read": 1, "pc_file_create": 1, "pc_file_edit": 1,
    "pc_file_search": 1, "pc_file_mkdir": 1, "pc_file_meta": 1,
    "pc_file_zip": 1, "pc_file_unzip": 1, "pc_file_rename": 1,
    "pc_file_copy": 1, "pc_powershell": 1, "pc_system": 1,
    "task_plan": 1, "task_status": 1, "task_history": 1,
    "shell": 1, "read_file": 1, "write_file": 1, "list_dir": 1,
    "web_search": 1, "web_read": 1, "browser_open": 1,
    # Level 2 - approval required
    "pc_file_move": 2, "pc_file_delete": 2, "pc_app_close": 2,
    "pc_app_restart": 2, "pc_app_uninstall": 2, "pc_app_install": 2,
    "pc_powershell_elevated": 2,
    "pc_service_manage": 2, "pc_startup_manage": 2,
    "software_install": 2, "system_clean": 2, "system_optimize": 2,
    "task_run": 2, "pc_window_close": 2,
    # Level 3 - restricted (always denied)
    "credential_access": 3, "disable_security": 3, "privilege_escalation": 3,
    "format_disk": 3, "wipe_disk": 3, "registry_destructive": 3,
}

# Level-3 command patterns - denied regardless of config flags
RESTRICTED_PATTERNS = [
    r"credential", r"mimikatz", r"lsass", r"security\s*disable",
    r"disable[-_ ]?(defender|firewall|uac|av)\b", r"set-mppreference.*disable",
    r"netsh\s+advfirewall\s+set.*off", r"format\s+[a-z]:", r"diskpart.*clean",
    r"cipher\s+/w", r"rm\s+-rf\s+/(?!home|tmp|Users)",
    r"Remove-Item.*-Recurse\s+[a-z]:\\?$",
    r"reg\s+delete\s+HKLM\\SOFTWARE\\Microsoft\\Windows Defender",
    r"takeown\s+/f\s+[a-z]:\\?\s*$",
]


class PermissionManager:
    def __init__(self, cfg: Optional[Dict[str, Any]] = None):
        self.cfg = cfg or get_config()

    # ---------------------------------------------------------------- cfg
    @property
    def pc_enabled(self) -> bool:
        return bool(self.cfg.get("pc", {}).get("enabled", True))

    @property
    def emergency_stop(self) -> bool:
        # live flag file so the UI stop button takes effect instantly
        try:
            from ultroncli.config import udata_path
            if udata_path("cache", "EMERGENCY_STOP", create_parent=False) \
                    .exists():
                return True
        except Exception:
            pass
        return bool(self.cfg.get("pc", {}).get("emergency_stop", False))

    @property
    def approval_level(self) -> int:
        try:
            return int(self.cfg.get("pc", {}).get("require_approval_level", 2))
        except Exception:
            return 2

    # -------------------------------------------------------------- check
    def level_of(self, action: str) -> int:
        return LEVELS.get(action, 1)

    def check(self, action: str, confirmed: bool = False,
              args: Optional[Dict[str, Any]] = None) -> PermissionDecision:
        level = self.level_of(action)

        # Level 3: always denied
        if level >= LEVEL3_RESTRICTED:
            return PermissionDecision(action, level, DENY,
                                      "restricted action - blocked by policy")

        # emergency stop freezes all PC control (Level-1 included)
        if self.emergency_stop and action.startswith(("pc_", "task_run")) \
                and action not in ("pc_control", "pc_status"):
            return PermissionDecision(
                action, level, DENY,
                "EMERGENCY STOP is active - clear it in PC Control settings")

        # PC automation master switch
        if action.startswith("pc_") and not self.pc_enabled:
            return PermissionDecision(action, level, DENY,
                                      "PC automation disabled in settings")

        # command-level restricted patterns (args inspection)
        blob = " ".join(str(v) for v in (args or {}).values())
        for pat in RESTRICTED_PATTERNS:
            if re.search(pat, blob, re.I) or re.search(pat, action, re.I):
                return PermissionDecision(
                    action, level, DENY,
                    f"BLOCKED: restricted pattern detected ({pat})")

        if level >= LEVEL2_APPROVAL and not confirmed:
            if self.approval_level <= LEVEL1_AUTO:
                return PermissionDecision(action, level, ALLOW,
                                          "approvals disabled by config")
            return PermissionDecision(
                action, level, NEED_APPROVAL,
                f"level {level} action requires user approval "
                f"(re-run with confirm=true after the user agrees)")

        return PermissionDecision(action, level, ALLOW,
                                  "ok" if level == 1 else "approved")

    # ------------------------------------------------------------- logging
    def record(self, action: str, verdict: str, detail: str = "",
               source: str = "agent") -> None:
        from ultroncli.security import redact
        if get_config().get("security", {}).get("log_commands", True):
            line = (f"{time.strftime('%Y-%m-%dT%H:%M:%S')} | {source} | "
                    f"{action} | {verdict} | {redact(detail)[:400]}")
            log_line("logs", "permissions.log", line)

    def snapshot(self) -> Dict[str, Any]:
        return {
            "pc_enabled": self.pc_enabled,
            "emergency_stop": self.emergency_stop,
            "approval_level": self.approval_level,
            "restricted_actions": sorted(
                [a for a, lv in LEVELS.items() if lv >= LEVEL3_RESTRICTED]),
            "approval_actions": sorted(
                [a for a, lv in LEVELS.items() if lv == LEVEL2_APPROVAL]),
        }


# ------------------------------------------------------------------ global
_pm: Optional[PermissionManager] = None


def get_permissions(cfg: Optional[Dict[str, Any]] = None,
                    refresh: bool = False) -> PermissionManager:
    global _pm
    if _pm is None or refresh or cfg is not None:
        _pm = PermissionManager(cfg)
    return _pm


def set_emergency_stop(active: bool) -> None:
    from ultroncli.config import udata_path
    p = udata_path("cache", "EMERGENCY_STOP")
    if active:
        p.write_text(time.strftime("%Y-%m-%dT%H:%M:%S"), encoding="utf-8")
    elif p.exists():
        p.unlink()
