"""PCController - single facade over the whole automation engine.

Every higher layer (agent tools, task executor, CLI) talks to this one
object; the sub-engines stay independent and replaceable (Part 13).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ultroncli.pc import PlatformError, is_windows
from ultroncli.pc.apps import ApplicationManager
from ultroncli.pc.files import FileSystemManager
from ultroncli.pc.history import ActionHistory
from ultroncli.pc.mouse_keyboard import MouseKeyboardEngine
from ultroncli.pc.ocr import OCRManager
from ultroncli.pc.permissions import (PermissionManager, get_permissions,
                                      set_emergency_stop)
from ultroncli.pc.powershell import PowerShellExecutor
from ultroncli.pc.executor import ActionExecutor, ApprovalHub
from ultroncli.pc.planner import TaskPlanner
from ultroncli.pc.systemmon import SystemMonitor
from ultroncli.pc.vision import ScreenVision
from ultroncli.pc.windowmgr import WindowManager


class PCController:
    """Facade with lazy sub-engine construction."""

    def __init__(self, cfg: Optional[Dict[str, Any]] = None):
        from ultroncli.config import load_config
        self.cfg = cfg or load_config()
        self.perms: PermissionManager = get_permissions(self.cfg)
        self._apps: Optional[ApplicationManager] = None
        self._files: Optional[FileSystemManager] = None
        self._mk: Optional[MouseKeyboardEngine] = None
        self._ps: Optional[PowerShellExecutor] = None
        self._win: Optional[WindowManager] = None
        self._vision: Optional[ScreenVision] = None
        self._ocr: Optional[OCRManager] = None
        self._mon: Optional[SystemMonitor] = None
        self._planner: Optional[TaskPlanner] = None
        self._executor: Optional[ActionExecutor] = None

    # ---------------------------------------------------------- engines
    @property
    def apps(self) -> ApplicationManager:
        self._apps = self._apps or ApplicationManager()
        return self._apps

    @property
    def files(self) -> FileSystemManager:
        self._files = self._files or FileSystemManager()
        return self._files

    @property
    def mouse_keyboard(self) -> MouseKeyboardEngine:
        self._mk = self._mk or MouseKeyboardEngine()
        return self._mk

    @property
    def powershell(self) -> PowerShellExecutor:
        self._ps = self._ps or PowerShellExecutor()
        return self._ps

    @property
    def windows(self) -> WindowManager:
        self._win = self._win or WindowManager()
        return self._win

    @property
    def vision(self) -> ScreenVision:
        self._vision = self._vision or ScreenVision()
        return self._vision

    @property
    def ocr(self) -> OCRManager:
        self._ocr = self._ocr or OCRManager()
        return self._ocr

    @property
    def monitor(self) -> SystemMonitor:
        self._mon = self._mon or SystemMonitor()
        return self._mon

    @property
    def planner(self) -> TaskPlanner:
        self._planner = self._planner or TaskPlanner()
        return self._planner

    def executor(self, emit=None) -> ActionExecutor:
        self._executor = ActionExecutor(self.planner, emit=emit)
        return self._executor

    # ---------------------------------------------------------- status
    def status(self) -> Dict[str, Any]:
        """Automation status for the PC Control UI page."""
        from ultroncli import __version__
        mk = MouseKeyboardEngine.capabilities()
        cap_vision = self.vision.available()
        cap_ocr = self.ocr.available()
        cap_ps = PowerShellExecutor.available()
        cap_win = WindowManager.available()
        approvals = ApprovalHub().pending()
        return {
            "version": __version__,
            "platform": _platform(),
            "is_windows": is_windows(),
            "enabled": self.perms.pc_enabled,
            "emergency_stop": self.perms.emergency_stop,
            "permissions": self.perms.snapshot(),
            "capabilities": {
                "mouse_keyboard": mk,
                "screen_capture": {k: cap_vision.get(k) for k in
                                   ("capture_engine", "available", "note")},
                "ocr": cap_ocr,
                "powershell": cap_ps,
                "window_management": cap_win,
                "browser": _browser_cap(),
                "apps": ApplicationManager.available(),
            },
            "pending_approvals": len(approvals),
            "approvals": approvals,
            "history_stats": ActionHistory().stats(),
            "recent_actions": ActionHistory().tail(15),
        }

    def set_emergency(self, active: bool) -> None:
        set_emergency_stop(active)


def _platform() -> str:
    import platform
    return platform.platform()


def _browser_cap() -> Dict[str, Any]:
    try:
        from ultroncli.modules.browser import engine_status
        return engine_status()
    except Exception as e:
        return {"engine": "unknown", "note": str(e)}


# --------------------------------------------------------------- singleton
_controller: Optional[PCController] = None


def get_controller(refresh: bool = False) -> PCController:
    global _controller
    if _controller is None or refresh:
        _controller = PCController()
    return _controller
