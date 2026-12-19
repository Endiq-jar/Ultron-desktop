"""MouseKeyboardEngine - real mouse & keyboard control (Part 4).

Primary engine: ctypes user32 (zero dependencies, Windows):
  SetCursorPos, mouse_event, keybd_event, SendInput-compatible handling.
Enhanced engine: PyAutoGUI when installed (pixel colours, FAILSAFE
corner, cross-platform). Falls back honestly when neither exists.
"""

from __future__ import annotations

import platform
import time
from typing import Any, Dict, List, Optional

from ultroncli.pc import PlatformError, is_windows

try:
    import pyautogui  # type: ignore
    HAVE_PYAUTOGUI = True
except Exception:  # optional dependency
    pyautogui = None  # type: ignore
    HAVE_PYAUTOGUI = False

IS_WINDOWS = is_windows()

# key name -> (vk, scan) common virtual-key codes
_VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B,
    "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
    "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79,
    "f11": 0x7A, "f12": 0x7B, "insert": 0x2D, "printscreen": 0x2C,
    "pause": 0x13, "menu": 0x5D,
}


class MouseKeyboardEngine:
    """Coordinate-based + visual interaction with real OS calls."""

    # ------------------------------------------------------------ status
    @staticmethod
    def capabilities() -> Dict[str, Any]:
        return {
            "engine": ("pyautogui" if HAVE_PYAUTOGUI else
                       "ctypes" if IS_WINDOWS else "none"),
            "pyautogui": HAVE_PYAUTOGUI,
            "is_windows": IS_WINDOWS,
            "available": HAVE_PYAUTOGUI or IS_WINDOWS,
            "note": ("" if (HAVE_PYAUTOGUI or IS_WINDOWS) else
                     "Mouse/keyboard control needs Windows (built-in ctypes) "
                     "or: pip install pyautogui"),
        }

    def _require(self) -> str:
        caps = self.capabilities()
        if not caps["available"]:
            raise PlatformError(caps["note"])
        return caps["engine"]

    # ------------------------------------------------------------- mouse
    def move(self, x: int, y: int, duration: float = 0.1) -> Dict[str, Any]:
        engine = self._require()
        if engine == "pyautogui":
            pyautogui.moveTo(int(x), int(y), duration=min(duration, 2.0))
        else:
            import ctypes
            ctypes.windll.user32.SetCursorPos(int(x), int(y))  # type: ignore
            time.sleep(min(duration, 1.0))
        return {"ok": True, "x": int(x), "y": int(y), "engine": engine}

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left", clicks: int = 1) -> Dict[str, Any]:
        engine = self._require()
        button = button.lower()
        if button not in ("left", "right", "middle"):
            return {"ok": False, "error": "button must be left/right/middle"}
        if engine == "pyautogui":
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y))
            pyautogui.click(button=button, clicks=max(1, min(int(clicks), 5)))
        else:
            import ctypes
            if x is not None and y is not None:
                ctypes.windll.user32.SetCursorPos(int(x), int(y))  # type: ignore
                time.sleep(0.03)
            down_flag, up_flag = {
                "left": (0x0002, 0x0004),
                "right": (0x0008, 0x0010),
                "middle": (0x0020, 0x0040),
            }[button]
            user32 = ctypes.windll.user32  # type: ignore
            for _ in range(max(1, min(int(clicks), 5))):
                user32.mouse_event(down_flag, 0, 0, 0, 0)
                time.sleep(0.02)
                user32.mouse_event(up_flag, 0, 0, 0, 0)
                time.sleep(0.03)
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_mouse",
                               {"op": "click", "x": x, "y": y,
                                "button": button, "clicks": clicks},
                               "allow", engine, True)
        return {"ok": True, "engine": engine, "button": button,
                "clicks": clicks, "x": x, "y": y}

    def double_click(self, x: Optional[int] = None,
                     y: Optional[int] = None) -> Dict[str, Any]:
        return self.click(x, y, "left", 2)

    def right_click(self, x: Optional[int] = None,
                    y: Optional[int] = None) -> Dict[str, Any]:
        return self.click(x, y, "right", 1)

    def scroll(self, amount: int, x: Optional[int] = None,
               y: Optional[int] = None) -> Dict[str, Any]:
        """amount > 0 scrolls up, < 0 scrolls down (notches)."""
        engine = self._require()
        amount = int(max(-20, min(int(amount), 20)))
        if engine == "pyautogui":
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y))
            pyautogui.scroll(amount)
        else:
            import ctypes
            if x is not None and y is not None:
                ctypes.windll.user32.SetCursorPos(int(x), int(y))  # type: ignore
                time.sleep(0.03)
            ctypes.windll.user32.mouse_event(  # type: ignore
                0x0800 if amount > 0 else 0x0001, 0, 0,
                amount * 120, 0)
        return {"ok": True, "engine": engine, "amount": amount}

    def drag(self, x1: int, y1: int, x2: int, y2: int,
             button: str = "left", duration: float = 0.3) -> Dict[str, Any]:
        engine = self._require()
        if engine == "pyautogui":
            pyautogui.moveTo(int(x1), int(y1))
            pyautogui.dragTo(int(x2), int(y2), duration=min(duration, 2.0),
                             button=button)
        else:
            import ctypes
            user32 = ctypes.windll.user32  # type: ignore
            user32.SetCursorPos(int(x1), int(y1))
            time.sleep(0.05)
            down, up = (0x0002, 0x0004) if button == "left" else \
                       (0x0008, 0x0010)
            user32.mouse_event(down, 0, 0, 0, 0)
            steps = max(5, int(duration / 0.02))
            for i in range(1, steps + 1):
                nx = int(x1 + (x2 - x1) * i / steps)
                ny = int(y1 + (y2 - y1) * i / steps)
                user32.SetCursorPos(nx, ny)
                time.sleep(0.02)
            user32.mouse_event(up, 0, 0, 0, 0)
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_mouse", {"op": "drag", "from": [x1, y1],
                                            "to": [x2, y2]},
                               "allow", engine, True)
        return {"ok": True, "engine": engine, "from": [x1, y1], "to": [x2, y2]}

    # ----------------------------------------------------------- keyboard
    def type_text(self, text: str, interval: float = 0.02) -> Dict[str, Any]:
        engine = self._require()
        if engine == "pyautogui":
            pyautogui.typewrite(text, interval=min(interval, 0.5)) \
                if text.isascii() else pyautogui.write(text)
            # non-ascii: use clipboard paste path for reliability
            if not text.isascii():
                self.write_clipboard(text)
                self.hotkey("ctrl", "v")
        else:
            self._type_unicode_ctypes(text)
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_keys", {"op": "type",
                                           "text": text[:80]},
                               "allow", f"{len(text)} chars", True)
        return {"ok": True, "chars": len(text), "engine": engine}

    @staticmethod
    def _type_unicode_ctypes(text: str) -> None:
        """Unicode-safe typing via clipboard+Ctrl+V (ctypes path)."""
        import ctypes
        user32 = ctypes.windll.user32  # type: ignore
        # try direct keybd_event for ascii, clipboard for the rest
        if all(ord(c) < 128 for c in text):
            for ch in text:
                if ch == "\n":
                    user32.keybd_event(0x0D, 0, 0, 0)
                    user32.keybd_event(0x0D, 0, 2, 0)
                elif ch == "\t":
                    user32.keybd_event(0x09, 0, 0, 0)
                    user32.keybd_event(0x09, 0, 2, 0)
                elif ch == " ":
                    user32.keybd_event(0x20, 0, 0, 0)
                    user32.keybd_event(0x20, 0, 2, 0)
                else:
                    shift = "A" <= ch <= "Z" or ch in "~!@#$%^&*()_+{}|:"
                    vk = ord(ch.upper()) if ch.isalpha() or ch.isdigit() \
                        else _VK.get(ch.lower(), 0)
                    if shift:
                        user32.keybd_event(0x10, 0, 0, 0)
                    if vk:
                        user32.keybd_event(vk, 0, 0, 0)
                        user32.keybd_event(vk, 0, 2, 0)
                    if shift:
                        user32.keybd_event(0x10, 0, 2, 0)
                time.sleep(0.01)
        else:
            # unicode via clipboard paste
            engine = MouseKeyboardEngine()
            engine.write_clipboard(text)
            engine.hotkey("ctrl", "v")

    def press(self, key: str) -> Dict[str, Any]:
        engine = self._require()
        key = key.lower().strip()
        vk = _VK.get(key)
        if vk is None and len(key) == 1:
            vk = ord(key.upper())
        if vk is None:
            return {"ok": False, "error":
                    f"unknown key '{key}'. Known: {', '.join(sorted(_VK))}"}
        if engine == "pyautogui":
            pyautogui.press(key if key in pyautogui.KEYBOARD_KEYS else key)
        else:
            import ctypes
            user32 = ctypes.windll.user32  # type: ignore
            user32.keybd_event(vk, 0, 0, 0)
            time.sleep(0.02)
            user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        return {"ok": True, "key": key, "engine": engine}

    def hotkey(self, *keys: str) -> Dict[str, Any]:
        """Key combination, e.g. hotkey('ctrl','shift','esc')."""
        engine = self._require()
        vks = []
        for k in keys:
            k = k.lower().strip()
            vk = _VK.get(k) or (ord(k.upper()) if len(k) == 1 else None)
            if vk is None:
                return {"ok": False, "error": f"unknown key '{k}' in combo"}
            vks.append(vk)
        if engine == "pyautogui":
            pyautogui.hotkey(*keys)
        else:
            import ctypes
            user32 = ctypes.windll.user32  # type: ignore
            for vk in vks:
                user32.keybd_event(vk, 0, 0, 0)
                time.sleep(0.02)
            for vk in reversed(vks):
                user32.keybd_event(vk, 0, 2, 0)
                time.sleep(0.02)
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_keys", {"op": "hotkey",
                                           "keys": list(keys)},
                               "allow", engine, True)
        return {"ok": True, "keys": list(keys), "engine": engine}

    # ----------------------------------------------------------- clipboard
    def read_clipboard(self) -> Dict[str, Any]:
        if HAVE_PYAUTOGUI:
            try:
                return {"ok": True, "text": pyautogui.paste(),
                        "engine": "pyautogui"}
            except Exception:
                pass
        if IS_WINDOWS:
            import ctypes
            from ctypes import wintypes
            user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore
            CF_UNICODETEXT = 13
            if not user32.OpenClipboard(None):
                return {"ok": False, "error": "clipboard locked"}
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return {"ok": True, "text": "", "engine": "win32"}
                ptr = kernel32.GlobalLock(handle)
                text = ctypes.wstring_at(ptr)
                kernel32.GlobalUnlock(handle)
                return {"ok": True, "text": text, "engine": "win32"}
            finally:
                user32.CloseClipboard()
        # POSIX fallback: xclip/pbpaste if present
        import shutil
        import subprocess
        for cmd, args in (("xclip", ["-selection", "clipboard", "-o"]),
                          ("xsel", ["--clipboard", "--output"]),
                          ("pbpaste", [])):
            if shutil.which(cmd):
                try:
                    out = subprocess.run([cmd] + args, capture_output=True,
                                         text=True, timeout=5)
                    return {"ok": True, "text": out.stdout,
                            "engine": cmd}
                except Exception:
                    continue
        return {"ok": False, "error":
                "no clipboard backend (install pyautogui or xclip)"}

    def write_clipboard(self, text: str) -> Dict[str, Any]:
        if HAVE_PYAUTOGUI:
            try:
                pyautogui.copy(text)
                return {"ok": True, "engine": "pyautogui"}
            except Exception:
                pass
        if IS_WINDOWS:
            import ctypes
            user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore
            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            if not user32.OpenClipboard(None):
                return {"ok": False, "error": "clipboard locked"}
            try:
                user32.EmptyClipboard()
                data = text.encode("utf-16-le") + b"\x00\x00"
                h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                ptr = kernel32.GlobalLock(h)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(h)
                user32.SetClipboardData(CF_UNICODETEXT, h)
                return {"ok": True, "engine": "win32"}
            finally:
                user32.CloseClipboard()
        import shutil
        import subprocess
        for cmd, args in (("xclip", ["-selection", "clipboard"]),
                          ("xsel", ["--clipboard", "--input"]),
                          ("pbcopy", [])):
            if shutil.which(cmd):
                try:
                    subprocess.run([cmd] + args if cmd != "pbcopy" else
                                   ["pbcopy"], input=text, text=True,
                                   timeout=5)
                    return {"ok": True, "engine": cmd}
                except Exception:
                    continue
        return {"ok": False, "error":
                "no clipboard backend (install pyautogui or xclip)"}

    # ---------------------------------------------------------- alt-tab
    def switch_window(self, forward: bool = True) -> Dict[str, Any]:
        return self.hotkey("alt", "tab" if forward else "shift", "tab")

    @staticmethod
    def position() -> Dict[str, Any]:
        if HAVE_PYAUTOGUI:
            x, y = pyautogui.position()
            return {"ok": True, "x": x, "y": y}
        if IS_WINDOWS:
            import ctypes
            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
            pt = POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))  # type: ignore
            return {"ok": True, "x": pt.x, "y": pt.y}
        return {"ok": False, "error": "position needs pyautogui or Windows"}
