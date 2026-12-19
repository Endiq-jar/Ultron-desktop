"""WindowManager - find/focus/minimize/maximize/restore/close windows
(Parts 4 & 5) using the Win32 API (ctypes) on Windows.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ultroncli.pc import PlatformError, is_windows

IS_WINDOWS = is_windows()

SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
SW_SHOW = 5
WM_CLOSE = 0x0010


class WindowManager:
    # ----------------------------------------------------------- listing
    def list_windows(self, title_contains: str = "") -> Dict[str, Any]:
        if not IS_WINDOWS:
            return {"ok": False, "error":
                    "Window enumeration needs Windows (Win32 EnumWindows). "
                    "On Linux use xdotool if available."}
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32  # type: ignore
        needle = title_contains.lower()
        results: List[Dict[str, Any]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
            if needle and needle not in title.lower():
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            minimized = bool(user32.IsIconic(hwnd))
            results.append({"hwnd": int(hwnd), "title": title,
                            "pid": pid.value, "minimized": minimized})
            return True

        user32.EnumWindows(cb, 0)
        return {"ok": True, "windows": results[:60], "count": len(results)}

    def _find(self, title_contains: str) -> Optional[int]:
        r = self.list_windows(title_contains)
        wins = r.get("windows") or []
        if not wins:
            return None
        # exact title first
        for w in wins:
            if w["title"].lower() == title_contains.lower():
                return w["hwnd"]
        return wins[0]["hwnd"]

    # ------------------------------------------------------------ actions
    def focus(self, title_contains: str) -> Dict[str, Any]:
        hwnd = self._find(title_contains)
        if not hwnd:
            return {"ok": False, "error":
                    f"No visible window matching '{title_contains}'"}
        import ctypes
        user32 = ctypes.windll.user32  # type: ignore
        # restore if minimized
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # AttachThreadInput trick for reliable foreground switching
        try:
            fg = user32.GetForegroundWindow()
            cur = ctypes.windll.kernel32.GetCurrentThreadId()  # type: ignore
            tgt = user32.GetWindowThreadProcessId(fg, None)
            own = user32.GetWindowThreadProcessId(hwnd, None)
            ctypes.windll.kernel32.AttachThreadInput(cur, tgt, True)  # type: ignore
            ctypes.windll.kernel32.AttachThreadInput(cur, own, True)  # type: ignore
            user32.SetForegroundWindow(hwnd)
            ctypes.windll.kernel32.AttachThreadInput(cur, own, False)  # type: ignore
            ctypes.windll.kernel32.AttachThreadInput(cur, tgt, False)  # type: ignore
        except Exception:
            user32.SetForegroundWindow(hwnd)
        user32.ShowWindow(hwnd, SW_SHOW)
        return {"ok": True, "hwnd": int(hwnd), "action": "focus"}

    def _show(self, title_contains: str, cmd: int, action: str
              ) -> Dict[str, Any]:
        hwnd = self._find(title_contains)
        if not hwnd:
            return {"ok": False, "error":
                    f"No visible window matching '{title_contains}'"}
        import ctypes
        ctypes.windll.user32.ShowWindow(hwnd, cmd)  # type: ignore
        return {"ok": True, "hwnd": int(hwnd), "action": action}

    def minimize(self, title: str) -> Dict[str, Any]:
        return self._show(title, SW_MINIMIZE, "minimize")

    def maximize(self, title: str) -> Dict[str, Any]:
        return self._show(title, SW_MAXIMIZE, "maximize")

    def restore(self, title: str) -> Dict[str, Any]:
        return self._show(title, SW_RESTORE, "restore")

    def close(self, title: str, confirm: bool = True) -> Dict[str, Any]:
        hwnd = self._find(title)
        if not hwnd:
            return {"ok": False, "error":
                    f"No visible window matching '{title}'"}
        import ctypes
        user32 = ctypes.windll.user32  # type: ignore
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return {"ok": True, "hwnd": int(hwnd), "action": "close",
                "note": "WM_CLOSE posted (app may prompt to save)"}

    def rect(self, title: str) -> Dict[str, Any]:
        hwnd = self._find(title)
        if not hwnd:
            return {"ok": False, "error": f"No window matching '{title}'"}
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32  # type: ignore
        rc = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        return {"ok": True, "hwnd": int(hwnd),
                "left": rc.left, "top": rc.top,
                "right": rc.right, "bottom": rc.bottom,
                "width": rc.right - rc.left, "height": rc.bottom - rc.top}

    @staticmethod
    def available() -> Dict[str, Any]:
        return {"is_windows": IS_WINDOWS,
                "note": "" if IS_WINDOWS else
                        "Window management requires Windows (Win32)."}
