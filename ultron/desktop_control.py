"""Explicitly authorized desktop observation and bounded Windows UI input.

Screen images are returned in memory and are never saved by this module. Input actions
are intentionally narrow, Windows-only, and require a fresh ``confirmed=True`` call.
Shell paste is reserved for explicitly requested, separately approved ``type_text`` actions;
Enter/Tab remains blocked for shell windows. These actions do not elevate privileges or
bypass Windows secure-desktop boundaries.
"""
from __future__ import annotations

import base64
import ctypes
import io
import ntpath
import os
import re
import time
from typing import Any

from .actions import ActionResult
from .file_io import MAX_IMAGE_BYTES, Attachment

MAX_TYPED_CHARACTERS = 2_000
_BLOCKED_SHELL_TITLE_PARTS = (
    "powershell", "command prompt", "cmd.exe", "git bash", "windows terminal", "terminal", "shell",
    "wezterm", "alacritty", "kitty", "conemu", "cmder", "conhost", "openconsole", "mintty",
    "putty", "mobaxterm", "securecrt", "bitvise", "cygwin", "msys2", "wsl", "ubuntu", "debian", "kali",
    "hyper", "tabby", "ghostty", "terminus", "rio",
)
_BLOCKED_SHELL_TITLES = frozenset({"cmd", "pwsh", "powershell", "bash", "zsh", "wsl"})
_NON_SHELL_APP_TITLE_SUFFIXES = frozenset({
    "brave", "chrome", "chromium", "code", "edge", "excel", "firefox", "google chrome",
    "microsoft edge", "microsoft excel", "microsoft powerpoint", "microsoft word", "mozilla firefox",
    "notepad", "opera", "paint", "powerpoint", "vivaldi", "visual studio code", "vs code", "word",
})
_TERMINAL_PROCESS_NAMES = frozenset({
    "alacritty.exe", "bash.exe", "bvssh.exe", "bvsshclient.exe", "cmd.exe", "cmder.exe",
    "conhost.exe", "conemu.exe", "conemu64.exe", "cygwin.exe", "debian.exe", "ghostty.exe",
    "hyper.exe", "kali.exe", "kitty.exe", "mintty.exe", "mobaxterm.exe", "msys.exe", "msys2.exe",
    "openconsole.exe", "powershell.exe", "putty.exe", "pwsh.exe", "rio.exe", "securecrt.exe",
    "tabby.exe", "terminus.exe", "ubuntu.exe", "wezterm.exe", "wezterm-gui.exe",
    "windowsterminal.exe", "wsl.exe", "xshell.exe",
})


def is_shell_window_title(title: str) -> bool:
    """Return true when a target title identifies a command-shell window."""
    folded = (title or "").casefold().strip()
    title_parts = re.split(r"\s+[-–—|]\s+", folded)
    if len(title_parts) > 1 and title_parts[-1].strip() in _NON_SHELL_APP_TITLE_SUFFIXES:
        return False
    return folded in _BLOCKED_SHELL_TITLES or any(part in folded for part in _BLOCKED_SHELL_TITLE_PARTS)


def capture_screen_attachment() -> Attachment:
    """Capture one current desktop frame in memory for an explicitly shared chat turn."""
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        raise RuntimeError("Install the optional Pillow dependency to share your screen.") from exc

    image = ImageGrab.grab()
    try:
        image.thumbnail((2_048, 2_048))
        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
        raw = output.getvalue()
    finally:
        image.close()
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("The screen image exceeds the 8 MB safe upload limit.")

    return Attachment(
        name="current-screen.png",
        path="",  # Deliberately ephemeral; no screenshot path is persisted in chat history.
        mime_type="image/png",
        size_bytes=len(raw),
        kind="image",
        base64_data=base64.b64encode(raw).decode("ascii"),
        note="Current screen captured in memory for this message only.",
    )


def _windows_user32() -> Any:
    if os.name != "nt":
        raise OSError("Mouse and keyboard control is available only on Windows.")
    return ctypes.windll.user32  # type: ignore[attr-defined]


def click_screen(x: int, y: int, *, confirmed: bool = False) -> ActionResult:
    """Click once at an exact on-screen pixel after explicit confirmation."""
    if not confirmed:
        return ActionResult(ok=False, message="Screen clicking requires explicit approval.")
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        return ActionResult(ok=False, message="Screen coordinates must be whole numbers.")
    try:
        user32 = _windows_user32()
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.SetCursorPos.restype = ctypes.c_int
        width, height = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        if width <= 0 or height <= 0 or not (0 <= x < width and 0 <= y < height):
            return ActionResult(ok=False, message="Click coordinates are outside the current screen bounds.")
        if not user32.SetCursorPos(x, y):
            return ActionResult(ok=False, message="Windows did not allow the cursor to move to that point.")
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
        return ActionResult(ok=True, message=f"Clicked screen position ({x}, {y}).")
    except (OSError, AttributeError, ctypes.ArgumentError) as exc:
        return ActionResult(ok=False, message=f"Screen click failed ({type(exc).__name__}).")


def _find_visible_window(user32: Any, title_query: str) -> int:
    """Find exactly one visible top-level window whose title contains the query."""
    from ctypes import wintypes

    matches: list[int] = []
    callback_type = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    enum_callback = callback_type(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    def visit(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0 or length > 32_768:
                return True
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            if title_query.casefold() in title.value.casefold():
                matches.append(int(hwnd))
        except (OSError, ValueError, ctypes.ArgumentError):
            pass
        return True

    callback = enum_callback(visit)
    user32.EnumWindows(callback, 0)
    if not matches:
        raise ValueError(f"No visible window matches '{title_query}'.")
    if len(matches) > 1:
        raise ValueError(f"Target title '{title_query}' matches multiple visible windows.")
    return matches[0]


def _focus_target_window(user32: Any, window_title: str) -> int:
    """Focus one uniquely titled visible window or fail without sending keystrokes."""
    from ctypes import wintypes

    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    hwnd = _find_visible_window(user32, window_title)
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE; no elevation or security bypass.
    user32.SetForegroundWindow(hwnd)
    if int(user32.GetForegroundWindow() or 0) != hwnd:
        raise PermissionError("Windows did not focus the requested target window.")
    return hwnd


def is_notepad_window_title(title: str) -> bool:
    """Recognize only standard Notepad-style visible titles for explicit user writes."""
    folded = " ".join((title or "").casefold().split())
    return folded == "notepad" or folded.endswith((" - notepad", " — notepad"))


def _focus_window_when_visible(user32: Any, window_title: str, *, timeout_s: float = 8.0) -> int:
    """Wait briefly for a requested app window to appear after its launch."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            return _focus_target_window(user32, window_title)
        except ValueError as exc:
            if not str(exc).startswith("No visible window matches") or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def _focus_notepad_window(user32: Any, window_title: str, *, timeout_s: float = 8.0) -> int:
    """Wait briefly for Notepad to appear after an approved/explicit app launch."""
    return _focus_window_when_visible(user32, window_title, timeout_s=timeout_s)


def _is_trusted_notepad_path(
    image_path: str,
    windows_dir: str | None = None,
    program_files: str | None = None,
) -> bool:
    """Accept only the inbox Notepad binary or its package under WindowsApps."""
    normalized_path = ntpath.normcase(ntpath.normpath(image_path))
    windows_root = ntpath.normcase(ntpath.normpath(windows_dir or os.environ.get("WINDIR", r"C:\Windows")))
    trusted_locations = {
        ntpath.normcase(ntpath.join(windows_root, "System32", "notepad.exe")),
        ntpath.normcase(ntpath.join(windows_root, "SysWOW64", "notepad.exe")),
        ntpath.normcase(ntpath.join(windows_root, "notepad.exe")),
    }
    if program_files:
        program_files_roots = [program_files]
    else:
        # A 32-bit Python process on 64-bit Windows can see ProgramFiles as
        # "Program Files (x86)" even though inbox Store packages live under the
        # native Program Files directory. Check both environment roots and the
        # Windows drive's conventional native location.
        program_files_roots = [
            os.environ.get("ProgramW6432"),
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            ntpath.join(ntpath.dirname(windows_root), "Program Files"),
        ]
    windows_apps_roots = {
        ntpath.normcase(ntpath.join(ntpath.normcase(ntpath.normpath(root)), "WindowsApps"))
        for root in program_files_roots
        if root
    }
    is_store_notepad = False
    if ntpath.basename(normalized_path) == "notepad.exe":
        for windows_apps_root in windows_apps_roots:
            try:
                in_windows_apps = ntpath.commonpath((normalized_path, windows_apps_root)) == windows_apps_root
            except ValueError:
                continue
            if not in_windows_apps:
                continue
            relative_path = ntpath.relpath(normalized_path, windows_apps_root)
            package_parts = relative_path.split(ntpath.sep)
            if len(package_parts) > 1 and package_parts[0].startswith("microsoft.windowsnotepad_"):
                is_store_notepad = True
                break
    return normalized_path in trusted_locations or is_store_notepad


def _is_trusted_notepad_process(user32: Any, hwnd: int) -> bool:
    """Verify a window belongs to Windows Notepad, not an app spoofing its title."""
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id)) or not process_id.value:
        return False

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    process_handle = kernel32.OpenProcess(0x1000, False, process_id.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process_handle:
        return False
    try:
        image_path = ctypes.create_unicode_buffer(32_768)
        path_length = wintypes.DWORD(len(image_path))
        if not kernel32.QueryFullProcessImageNameW(
            process_handle, 0, image_path, ctypes.byref(path_length),
        ):
            return False
    finally:
        kernel32.CloseHandle(process_handle)

    return _is_trusted_notepad_path(image_path.value)


def _is_known_terminal_image_path(image_path: str) -> bool:
    executable = ntpath.basename(ntpath.normpath(image_path)).casefold()
    return executable in _TERMINAL_PROCESS_NAMES


def _is_terminal_process(user32: Any, hwnd: int) -> bool:
    """Ensure a shell-looking window is owned by a known terminal process, not a browser tab."""
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id)) or not process_id.value:
        return False

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    process_handle = kernel32.OpenProcess(0x1000, False, process_id.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process_handle:
        return False
    try:
        image_path = ctypes.create_unicode_buffer(32_768)
        path_length = wintypes.DWORD(len(image_path))
        if not kernel32.QueryFullProcessImageNameW(
            process_handle, 0, image_path, ctypes.byref(path_length),
        ):
            return False
    finally:
        kernel32.CloseHandle(process_handle)
    return _is_known_terminal_image_path(image_path.value)


def _send_keyboard_events(user32: Any, events: list[tuple[int, int, int]]) -> bool:
    """Send a bounded list of (virtual-key, scan-code, flags) keyboard events."""
    from ctypes import wintypes

    ulong_ptr = getattr(wintypes, "ULONG_PTR", wintypes.WPARAM)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("value",)
        _fields_ = [("type", wintypes.DWORD), ("value", INPUTUNION)]

    input_events = [
        INPUT(type=1, ki=KEYBDINPUT(vk, scan, flags, 0, 0))
        for vk, scan, flags in events
    ]
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    batch = (INPUT * len(input_events))(*input_events)
    sent = int(user32.SendInput(len(input_events), batch, ctypes.sizeof(INPUT)))
    return sent == len(input_events)


def _validate_key_target(window_title: str, *, allow_shell: bool = False) -> ActionResult | None:
    if not isinstance(window_title, str) or not window_title.strip() or len(window_title) > 160:
        return ActionResult(ok=False, message="A specific visible target window title is required.")
    if is_shell_window_title(window_title) and not allow_shell:
        return ActionResult(ok=False, message="ULTRON will not send GUI input to a command shell or terminal.")
    return None


def _set_clipboard_unicode_text(text: str, owner_hwnd: int) -> bool:
    """Replace the Windows clipboard with one exact Unicode text value."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    hglobal_type = getattr(wintypes, "HGLOBAL", wintypes.HANDLE)

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, hglobal_type]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = hglobal_type
    kernel32.GlobalLock.argtypes = [hglobal_type]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [hglobal_type]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [hglobal_type]
    kernel32.GlobalFree.restype = hglobal_type

    payload = (text + "\0").encode("utf-16-le", errors="strict")
    movable_zeroed = 0x0002 | 0x0040  # GMEM_MOVEABLE | GMEM_ZEROINIT
    handle = kernel32.GlobalAlloc(movable_zeroed, len(payload))
    if not handle:
        return False

    pointer = None
    clipboard_open = False
    clipboard_owns_handle = False
    try:
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return False
        ctypes.memmove(pointer, payload, len(payload))
        kernel32.GlobalUnlock(handle)
        pointer = None

        if not user32.OpenClipboard(owner_hwnd):
            return False
        clipboard_open = True
        if not user32.EmptyClipboard():
            return False
        if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT
            return False
        clipboard_owns_handle = True
        return True
    finally:
        if pointer:
            kernel32.GlobalUnlock(handle)
        if clipboard_open:
            user32.CloseClipboard()
        if not clipboard_owns_handle:
            kernel32.GlobalFree(handle)


def type_into_window(
    text: str,
    window_title: str,
    *,
    confirmed: bool = False,
    notepad_only: bool = False,
    wait_for_window: bool = False,
    allow_shell: bool = False,
) -> ActionResult:
    """Paste bounded literal text; shell targets require the proposal layer's approval gate."""
    if not confirmed:
        return ActionResult(ok=False, message="Typing requires explicit approval.")
    if not isinstance(text, str) or not text or len(text) > MAX_TYPED_CHARACTERS:
        return ActionResult(ok=False, message=f"Text must contain 1–{MAX_TYPED_CHARACTERS} characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return ActionResult(ok=False, message="Control characters are blocked; use an approved Enter/Tab action separately.")
    invalid = _validate_key_target(window_title, allow_shell=allow_shell)
    if invalid:
        return invalid

    try:
        user32 = _windows_user32()
        title = window_title.strip()
        if notepad_only:
            hwnd = _focus_notepad_window(user32, title)
        elif wait_for_window:
            hwnd = _focus_window_when_visible(user32, title)
        else:
            hwnd = _focus_target_window(user32, title)
        if notepad_only and not _is_trusted_notepad_process(user32, hwnd):
            return ActionResult(ok=False, message="Automatic writing is limited to the genuine Windows Notepad process; no text was pasted.")
        if allow_shell and is_shell_window_title(title) and not _is_terminal_process(user32, hwnd):
            return ActionResult(ok=False, message="The selected window is not a recognized terminal process; no text was pasted.")
        if not _set_clipboard_unicode_text(text, hwnd):
            return ActionResult(ok=False, message="Could not place the requested text on the Windows clipboard; nothing was pasted.")
        if int(user32.GetForegroundWindow() or 0) != hwnd:
            return ActionResult(ok=False, message="The target window lost focus; text is on the clipboard but was not pasted.")

        key_up = 0x0002
        paste_events = [
            (0x11, 0, 0),  # VK_CONTROL down
            (0x56, 0, 0),  # V down
            (0x56, 0, key_up),
            (0x11, 0, key_up),  # VK_CONTROL up
        ]
        sent = False
        try:
            sent = _send_keyboard_events(user32, paste_events)
        finally:
            if not sent:
                # Ensure a short/partial SendInput call cannot leave Ctrl or V held down.
                try:
                    _send_keyboard_events(user32, [(0x56, 0, key_up), (0x11, 0, key_up)])
                except (OSError, AttributeError, ctypes.ArgumentError):
                    pass
        if not sent:
            return ActionResult(ok=False, message="Windows did not accept the complete paste shortcut; the text remains on the clipboard, but insertion is unconfirmed.")
        return ActionResult(
            ok=True,
            message=(
                f"Sent Ctrl+V for {len(text)} character(s) to the approved foreground window. "
                "No Enter or Tab was sent; Windows accepted the paste shortcut, but the target app's contents were not read back."
            ),
        )
    except ValueError as exc:
        return ActionResult(ok=False, message=f"Typing failed safely: {exc}. No text was pasted.")
    except (OSError, AttributeError, ctypes.ArgumentError) as exc:
        return ActionResult(
            ok=False,
            message=f"Typing failed safely ({type(exc).__name__}); no Enter/Tab was sent, and clipboard contents may have changed.",
        )


def press_key_in_window(key: str, window_title: str, *, confirmed: bool = False) -> ActionResult:
    """Send one explicit Enter or Tab keystroke to a specific visible non-shell window."""
    if not confirmed:
        return ActionResult(ok=False, message="Enter/Tab input requires explicit approval.")
    normalized_key = key.strip().lower() if isinstance(key, str) else ""
    virtual_keys = {"enter": 0x0D, "tab": 0x09}
    if normalized_key not in virtual_keys:
        return ActionResult(ok=False, message="Only Enter or Tab is supported by this action.")
    invalid = _validate_key_target(window_title)
    if invalid:
        return invalid

    try:
        user32 = _windows_user32()
        _focus_target_window(user32, window_title.strip())
        vk = virtual_keys[normalized_key]
        key_up = 0x0002
        if not _send_keyboard_events(user32, [(vk, 0, 0), (vk, 0, key_up)]):
            return ActionResult(ok=False, message=f"Windows did not accept the {normalized_key.title()} keystroke.")
        return ActionResult(ok=True, message=f"Sent {normalized_key.title()} to the approved window.")
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError) as exc:
        return ActionResult(ok=False, message=f"Key input failed safely ({type(exc).__name__}); no shell or clipboard was used.")
