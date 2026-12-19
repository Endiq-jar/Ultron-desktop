"""Extended Windows PC power actions: deep Settings URIs, audio/media, cleanup,
video playback, web search, screenshots, brightness, process list, Recycle Bin.

Security invariants:
- ``SAFE`` actions (deep Settings pages, volume/media keys, cleanup scan, allowlisted
  local video playback, safe search URLs, process/folder listing, lock PC, cancel shutdown)
  can execute instantly with no button when ``require_permission_always`` is False.
- ``CONFIRMATION_REQUIRED`` actions (clean temp files, empty Recycle Bin, send file to
  Recycle Bin, flush DNS, close apps, sleep/restart/shutdown) strictly enforce ``confirmed=True``.
- ``DENIED`` targets (sensitive files, critical OS processes, system root deletion,
  arbitrary un-allowlisted shell strings) are blocked unconditionally in Python.
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path

from .actions import ActionResult, get_known_folder, open_file
from .exceptions import ActionSecurityError
from .logger import get_logger
from .security import VIDEO_FILE_EXTENSIONS, PermissionLevel, evaluate_file_access

logger = get_logger("pc_power")

# Verified Windows 10/11 ms-settings: deep URIs (key aliases -> URI)
WINDOWS_SETTINGS_PAGES: dict[str, str] = {
    "home": "ms-settings:",
    "settings": "ms-settings:",
    "storage": "ms-settings:storagesense",
    "storage_sense": "ms-settings:storagesense",
    "storagesense": "ms-settings:storagesense",
    "cleanup": "ms-settings:storagesense",
    "storage_cleanup": "ms-settings:storagesense",
    "disk_cleanup": "ms-settings:storagesense",
    "storage_recommendations": "ms-settings:storagerecommendations",
    "cleanup_recommendations": "ms-settings:storagerecommendations",
    "system": "ms-settings:system",
    "display": "ms-settings:display",
    "screen": "ms-settings:display",
    "resolution": "ms-settings:display",
    "night_light": "ms-settings:nightlight",
    "sound": "ms-settings:sound",
    "audio": "ms-settings:sound",
    "volume": "ms-settings:apps-volume",
    "app_volume": "ms-settings:apps-volume",
    "notifications": "ms-settings:notifications",
    "focus": "ms-settings:quiethours",
    "power": "ms-settings:powersleep",
    "sleep": "ms-settings:powersleep",
    "battery": "ms-settings:batterysaver",
    "bluetooth": "ms-settings:bluetooth",
    "network": "ms-settings:network-status",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "ethernet": "ms-settings:network-ethernet",
    "vpn": "ms-settings:network-vpn",
    "proxy": "ms-settings:network-proxy",
    "hotspot": "ms-settings:network-mobilehotspot",
    "airplane": "ms-settings:network-airplanemode",
    "personalization": "ms-settings:personalization",
    "background": "ms-settings:personalization-background",
    "wallpaper": "ms-settings:personalization-background",
    "colors": "ms-settings:personalization-colors",
    "themes": "ms-settings:themes",
    "lockscreen": "ms-settings:lockscreen",
    "taskbar": "ms-settings:taskbar",
    "apps": "ms-settings:appsfeatures",
    "installed_apps": "ms-settings:appsfeatures",
    "uninstall": "ms-settings:appsfeatures",
    "startup": "ms-settings:startupapps",
    "startup_apps": "ms-settings:startupapps",
    "default_apps": "ms-settings:defaultapps",
    "accounts": "ms-settings:yourinfo",
    "signin": "ms-settings:signinoptions",
    "privacy": "ms-settings:privacy",
    "microphone": "ms-settings:privacy-microphone",
    "camera": "ms-settings:privacy-webcam",
    "location": "ms-settings:privacy-location",
    "security": "ms-settings:windowsdefender",
    "defender": "ms-settings:windowsdefender",
    "windows_security": "ms-settings:windowsdefender",
    "windows_update": "ms-settings:windowsupdate",
    "update": "ms-settings:windowsupdate",
    "updates": "ms-settings:windowsupdate",
    "recovery": "ms-settings:recovery",
    "activation": "ms-settings:activation",
    "about": "ms-settings:about",
    "specs": "ms-settings:about",
    "time": "ms-settings:dateandtime",
    "date": "ms-settings:dateandtime",
    "language": "ms-settings:regionlanguage",
    "keyboard": "ms-settings:keyboard",
    "mouse": "ms-settings:mousetouchpad",
    "touchpad": "ms-settings:devices-touchpad",
    "printers": "ms-settings:printers",
    "devices": "ms-settings:connecteddevices",
    "clipboard": "ms-settings:clipboard",
    "multitasking": "ms-settings:multitasking",
    "gaming": "ms-settings:gaming-gamemode",
    "game_mode": "ms-settings:gaming-gamemode",
    "accessibility": "ms-settings:easeofaccess-display",
    "developer": "ms-settings:developers",
    "troubleshooting": "ms-settings:troubleshoot",
    "backup": "ms-settings:backup",
}

_EXTENDED_WIN_APPS: dict[str, tuple[str, ...]] = {
    "disk_cleanup": ("cleanmgr.exe",),
    "device_manager": ("mmc.exe", "devmgmt.msc"),
    "resource_monitor": ("resmon.exe",),
    "services": ("mmc.exe", "services.msc"),
    "event_viewer": ("mmc.exe", "eventvwr.msc"),
    "snipping_tool": ("snippingtool.exe",),
    "system_info": ("msinfo32.exe",),
    "magnifier": ("magnify.exe",),
    "osk": ("osk.exe",),
    "character_map": ("charmap.exe",),
    "media_player": ("mswindowsmusic:", "wmplayer.exe"),
    "photos": ("ms-photos:",),
    "clock": ("ms-clock:",),
    "calendar": ("outlookcal:",),
    "store": ("ms-windows-store:",),
    "voice_recorder": ("ms-callrecording:", "soundrecorder.exe"),
    "chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "vscode": ("code.cmd", "code"),
    "word": ("winword.exe",),
    "excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
    "spotify": ("spotify.exe",),
    "discord": ("discord.exe",),
    "vlc": ("vlc.exe",),
    "steam": ("steam.exe",),
}

_CRITICAL_PROCESSES: frozenset[str] = frozenset({
    "explorer.exe", "csrss.exe", "lsass.exe", "services.exe", "smss.exe",
    "wininit.exe", "winlogon.exe", "svchost.exe", "system", "dwm.exe",
    "fontdrvhost.exe", "taskmgr.exe", "registry", "memory compression",
})

_SEARCH_ENGINES: dict[str, str] = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "github": "https://github.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
}

_VIDEO_EXTENSIONS = VIDEO_FILE_EXTENSIONS


def resolve_settings_page(page: str) -> tuple[str, str] | None:
    """Resolve natural page name (e.g. 'storage sense cleanup') to ``(label, ms-settings:...)``."""
    raw = (page or "").strip().lower()
    if not raw:
        return "Windows Settings", "ms-settings:"
    if raw.startswith("ms-settings:"):
        # Allow only verified ms-settings URIs matching our allowlist
        if raw in WINDOWS_SETTINGS_PAGES.values():
            return raw.removeprefix("ms-settings:") or "home", raw
        return None
    norm = raw.replace(" ", "_").replace("-", "_")
    if norm in WINDOWS_SETTINGS_PAGES:
        return norm.replace("_", " ").title(), WINDOWS_SETTINGS_PAGES[norm]
    # Substring fallback matching (e.g., "storage page for cleanup" -> "storage")
    for key in sorted(WINDOWS_SETTINGS_PAGES.keys(), key=len, reverse=True):
        if key in norm:
            return key.replace("_", " ").title(), WINDOWS_SETTINGS_PAGES[key]
    return None


def open_settings_page(page: str) -> ActionResult:
    """Open a specific Windows 10/11 Settings page via ``ms-settings:`` URI."""
    resolved = resolve_settings_page(page)
    if resolved is None:
        return ActionResult(
            ok=False,
            message=f"Unknown Windows Settings page '{page}'. Try: storage, display, sound, wifi, bluetooth, startup, apps, windows_update, defender, power, battery, taskbar, about.",
        )
    label, uri = resolved
    try:
        if sys.platform == "win32":
            os.startfile(uri)  # type: ignore[attr-defined]
            logger.info("Opened Windows Settings page '%s' (%s).", label, uri)
            return ActionResult(ok=True, message=f"Opened Windows Settings → {label} ({uri}).")
        return ActionResult(
            ok=False,
            message=f"Would open Windows Settings → {label} ({uri}) on Windows 10/11 (current OS: {sys.platform}).",
            data={"uri": uri, "label": label},
        )
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to open Settings page '{uri}': {exc}")


def launch_extended_app(app_key: str) -> ActionResult:
    """Launch an extended built-in Windows tool or popular desktop app."""
    key = (app_key or "").strip().lower()
    if key not in _EXTENDED_WIN_APPS:
        return ActionResult(ok=False, message=f"App '{app_key}' is not in ULTRON's catalog.")
    candidates = _EXTENDED_WIN_APPS[key]
    if sys.platform != "win32":
        return ActionResult(
            ok=False,
            message=f"'{key.replace('_', ' ').title()}' runs on Windows 10/11 (current OS: {sys.platform}).",
        )
    for target in candidates:
        try:
            if target.endswith(":"):
                os.startfile(target)  # type: ignore[attr-defined]
                return ActionResult(ok=True, message=f"Launched {key.replace('_', ' ').title()}.")
            if target.endswith(".msc"):
                subprocess.Popen(["mmc.exe", target], shell=False)
                return ActionResult(ok=True, message=f"Opened {key.replace('_', ' ').title()} ({target}).")
            resolved = shutil.which(target)
            if resolved:
                subprocess.Popen([resolved], shell=False)
                return ActionResult(ok=True, message=f"Launched {key.replace('_', ' ').title()}.")
            # Common Windows Program Files / LocalAppData fallback for Chrome/VLC/VS Code/Spotify/Discord
            if key in ("chrome", "edge", "firefox", "vlc", "vscode", "spotify", "discord", "steam"):
                found = _find_common_app_exe(key)
                if found:
                    subprocess.Popen([str(found)], shell=False)
                    return ActionResult(ok=True, message=f"Launched {key.replace('_', ' ').title()} ({found.name}).")
            os.startfile(target)  # type: ignore[attr-defined]
            return ActionResult(ok=True, message=f"Launched {key.replace('_', ' ').title()}.")
        except (FileNotFoundError, OSError):
            continue
    return ActionResult(ok=False, message=f"Could not find '{key.replace('_', ' ').title()}' installed on this PC.")


def _find_common_app_exe(key: str) -> Path | None:
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pfx86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    checks: dict[str, list[Path]] = {
        "chrome": [pf / "Google/Chrome/Application/chrome.exe", pfx86 / "Google/Chrome/Application/chrome.exe"],
        "edge": [pfx86 / "Microsoft/Edge/Application/msedge.exe", pf / "Microsoft/Edge/Application/msedge.exe"],
        "firefox": [pf / "Mozilla Firefox/firefox.exe", pfx86 / "Mozilla Firefox/firefox.exe"],
        "vlc": [pf / "VideoLAN/VLC/vlc.exe", pfx86 / "VideoLAN/VLC/vlc.exe"],
        "vscode": [local / "Programs/Microsoft VS Code/Code.exe", pf / "Microsoft VS Code/Code.exe"],
        "spotify": [local / "Microsoft/WindowsApps/Spotify.exe", Path(os.environ.get("APPDATA", "")) / "Spotify/Spotify.exe"],
        "discord": [local / "Discord/Update.exe"],
        "steam": [pfx86 / "Steam/steam.exe", pf / "Steam/steam.exe"],
    }
    for cand in checks.get(key, []):
        if cand.is_file():
            return cand
    return None


def _win32_tap_vk(vk_code: int, presses: int = 1) -> None:
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    KEYEVENTF_KEYUP = 0x0002
    for _ in range(max(1, min(60, presses))):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)


def volume_control(command: str, *, level: int | None = None, steps: int = 5) -> ActionResult:
    """Adjust system audio volume on Windows using native Win32 virtual media keys."""
    cmd = (command or "up").strip().lower()
    if cmd not in ("up", "down", "mute", "unmute", "set"):
        return ActionResult(ok=False, message=f"Unknown volume command '{command}'. Use: up, down, mute, or set.")
    steps_n = max(1, min(25, int(steps or 5)))

    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Volume control ('{cmd}') requires Windows 10/11 (current OS: {sys.platform}).")
    try:
        if cmd == "up":
            _win32_tap_vk(0xAF, steps_n)  # VK_VOLUME_UP (~2% per tap)
            return ActionResult(ok=True, message=f"Increased system volume (~+{steps_n * 2}%).")
        if cmd == "down":
            _win32_tap_vk(0xAE, steps_n)  # VK_VOLUME_DOWN (~2% per tap)
            return ActionResult(ok=True, message=f"Decreased system volume (~-{steps_n * 2}%).")
        if cmd in ("mute", "unmute"):
            _win32_tap_vk(0xAD, 1)  # VK_VOLUME_MUTE (toggle)
            return ActionResult(ok=True, message="Toggled system audio mute.")
        # set exact approximate percentage (0..100) via zero-reset + step-up
        lvl = max(0, min(100, int(50 if level is None else level)))
        _win32_tap_vk(0xAE, 50)
        if lvl > 0:
            _win32_tap_vk(0xAF, lvl // 2)
        return ActionResult(ok=True, message=f"Set system volume to approximately {lvl}%.")
    except Exception as exc:
        return ActionResult(ok=False, message=f"Failed to adjust volume: {exc}")


def media_control(command: str) -> ActionResult:
    """Send global media playback keys (play/pause, next, prev, stop) on Windows."""
    mapping = {
        "play_pause": (0xB3, "Toggled media Play / Pause."),
        "play": (0xB3, "Toggled media Play / Pause."),
        "pause": (0xB3, "Toggled media Play / Pause."),
        "next": (0xB0, "Skipped to next media track."),
        "prev": (0xB1, "Returned to previous media track."),
        "previous": (0xB1, "Returned to previous media track."),
        "stop": (0xB2, "Stopped media playback."),
    }
    cmd = (command or "play_pause").strip().lower()
    if cmd not in mapping:
        return ActionResult(ok=False, message=f"Unknown media command '{command}'. Use: play_pause, next, prev, stop.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Media control ('{cmd}') requires Windows 10/11 (current OS: {sys.platform}).")
    vk, msg = mapping[cmd]
    try:
        _win32_tap_vk(vk, 1)
        return ActionResult(ok=True, message=msg)
    except Exception as exc:
        return ActionResult(ok=False, message=f"Media control failed: {exc}")


def set_brightness(level: int) -> ActionResult:
    """Set internal laptop display brightness (0-100%) on Windows via WMI."""
    lvl = max(0, min(100, int(level)))
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Brightness control requires Windows 10/11 (current OS: {sys.platform}).")
    ps_script = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{lvl})"
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            return ActionResult(ok=True, message=f"Set display brightness to {lvl}%.")
        return ActionResult(ok=False, message=f"Could not change brightness (external monitors may not support WMI): {(res.stderr or '').strip()[:160]}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ActionResult(ok=False, message=f"Brightness adjustment failed: {exc}")


def take_screenshot(*, confirmed: bool = False) -> ActionResult:
    """Capture a full-screen PNG screenshot after explicit user approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Screenshot capture requires explicit approval.")
    pics = get_known_folder("pictures") / "ULTRON_Screenshots"
    pics.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = pics / f"screenshot_{ts}.png"

    # Try PIL ImageGrab first if available
    try:
        from PIL import ImageGrab  # type: ignore[import-not-found]
        img = ImageGrab.grab()
        img.save(str(dest))
        return ActionResult(ok=True, message=f"Saved screenshot to {dest}", data={"path": str(dest)})
    except Exception:
        pass

    if sys.platform == "win32":
        safe_path = str(dest).replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
            "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
            "$g=[System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size); "
            f"$bmp.Save('{safe_path}',[System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose()"
        )
        try:
            res = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                shell=False,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if res.returncode == 0 and dest.exists():
                return ActionResult(ok=True, message=f"Saved screenshot to {dest}", data={"path": str(dest)})
            return ActionResult(ok=False, message=f"Screenshot failed: {(res.stderr or '').strip()[:160]}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ActionResult(ok=False, message=f"Screenshot failed: {exc}")

    return ActionResult(ok=False, message="Screenshot capture is available on Windows 10/11 (or install Pillow).")


def minimize_all_windows() -> ActionResult:
    """Minimize all windows / show Desktop (Win+D)."""
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Show Desktop shortcut requires Windows 10/11 (current OS: {sys.platform}).")
    try:
        import ctypes
        u = ctypes.windll.user32  # type: ignore[attr-defined]
        VK_LWIN, VK_D, KEYUP = 0x5B, 0x44, 0x0002
        u.keybd_event(VK_LWIN, 0, 0, 0)
        u.keybd_event(VK_D, 0, 0, 0)
        u.keybd_event(VK_D, 0, KEYUP, 0)
        u.keybd_event(VK_LWIN, 0, KEYUP, 0)
        return ActionResult(ok=True, message="Minimized all windows (Show Desktop).")
    except Exception as exc:
        return ActionResult(ok=False, message=f"Could not minimize windows: {exc}")


def lock_pc() -> ActionResult:
    """Lock the Windows workstation immediately."""
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Lock PC requires Windows 10/11 (current OS: {sys.platform}).")
    try:
        import ctypes
        ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
        return ActionResult(ok=True, message="Locked workstation.")
    except Exception as exc:
        return ActionResult(ok=False, message=f"Failed to lock PC: {exc}")


def cancel_shutdown() -> ActionResult:
    """Abort any pending Windows shutdown or restart."""
    if sys.platform != "win32":
        return ActionResult(ok=False, message="Cancel shutdown is a Windows command.")
    res = subprocess.run(["shutdown.exe", "/a"], shell=False, capture_output=True, text=True, check=False)
    if res.returncode == 0:
        return ActionResult(ok=True, message="Cancelled pending shutdown/restart.")
    return ActionResult(ok=False, message=(res.stderr or res.stdout or "No shutdown in progress.").strip())


def power_action(kind: str, *, confirmed: bool = False) -> ActionResult:
    """Sleep, restart, or shut down Windows ONLY after user approval."""
    k = (kind or "").strip().lower()
    if k not in ("sleep", "restart", "shutdown"):
        return ActionResult(ok=False, message=f"Unsupported power action '{kind}'.")
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required for power actions.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Power action '{k}' runs on Windows 10/11 (current OS: {sys.platform}).")
    try:
        if k == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], shell=False)
            return ActionResult(ok=True, message="Putting PC to sleep...")
        if k == "restart":
            subprocess.run(["shutdown.exe", "/r", "/t", "10", "/c", "ULTRON scheduled restart"], shell=False, check=False)
            return ActionResult(ok=True, message="Restart scheduled in 10 seconds. Say 'cancel shutdown' to abort.")
        subprocess.run(["shutdown.exe", "/s", "/t", "15", "/c", "ULTRON scheduled shutdown"], shell=False, check=False)
        return ActionResult(ok=True, message="Shutdown scheduled in 15 seconds. Say 'cancel shutdown' to abort.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Power action '{k}' failed: {exc}")


def close_app(app_name: str, *, confirmed: bool = False) -> ActionResult:
    """Close a non-critical user application via ``taskkill /IM`` after approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required to close an application.")
    raw = (app_name or "").strip().lower()
    if not raw or any(ch in raw for ch in (" ", ";", "&", "|", "/", "\\", '"', "'")):
        return ActionResult(ok=False, message=f"Invalid application name '{app_name}'. Use e.g. 'notepad' or 'chrome.exe'.")
    exe = raw if raw.endswith(".exe") else f"{raw}.exe"
    if exe in _CRITICAL_PROCESSES:
        raise ActionSecurityError(f"Refusing to terminate critical Windows system process '{exe}'.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Closing '{exe}' requires Windows 10/11 (current OS: {sys.platform}).")
    res = subprocess.run(["taskkill.exe", "/IM", exe], shell=False, capture_output=True, text=True, timeout=10, check=False)
    out = (res.stdout or res.stderr or "").strip()
    return ActionResult(ok=(res.returncode == 0), message=out or f"Sent close request to {exe}.")


def _dir_size_and_count(root: Path, max_files: int = 8000) -> tuple[int, int]:
    total = 0
    count = 0
    if not root.exists():
        return 0, 0
    try:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                count += 1
                try:
                    total += (Path(dirpath) / fn).stat().st_size
                except OSError:
                    pass
                if count >= max_files:
                    return total, count
    except OSError:
        pass
    return total, count


def _fmt_bytes(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 ** 2:
        return f"{num / 1024:.1f} KB"
    if num < 1024 ** 3:
        return f"{num / (1024 ** 2):.1f} MB"
    return f"{num / (1024 ** 3):.2f} GB"


def _query_recycle_bin_bytes() -> tuple[int, int]:
    if sys.platform != "win32":
        return 0, 0
    try:
        import ctypes
        from ctypes import wintypes

        class SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("i64Size", ctypes.c_int64),
                ("i64NumItems", ctypes.c_int64),
            ]

        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))  # type: ignore[attr-defined]
        if hr == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except Exception:
        pass
    return 0, 0


def analyze_cleanup() -> ActionResult:
    """Scan common junk/temp locations (read-only) and report reclaimable space."""
    user_temp = Path(tempfile.gettempdir())
    t_bytes, t_cnt = _dir_size_and_count(user_temp)
    lines = ["PC Cleanup Scan (Read-Only)", "─" * 34]
    total_bytes = t_bytes
    lines.append(f"• User Temp ({user_temp}): {_fmt_bytes(t_bytes)} ({t_cnt:,} files)")

    if sys.platform == "win32":
        win_temp = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Temp"
        wt_bytes, wt_cnt = _dir_size_and_count(win_temp)
        total_bytes += wt_bytes
        lines.append(f"• Windows Temp: {_fmt_bytes(wt_bytes)} ({wt_cnt:,} files)")

        rb_bytes, rb_cnt = _query_recycle_bin_bytes()
        total_bytes += rb_bytes
        lines.append(f"• Recycle Bin: {_fmt_bytes(rb_bytes)} ({rb_cnt:,} items)")

        local = Path(os.environ.get("LOCALAPPDATA", ""))
        for label, rel in (
            ("Chrome Cache", "Google/Chrome/User Data/Default/Cache"),
            ("Edge Cache", "Microsoft/Edge/User Data/Default/Cache"),
        ):
            p = local / rel
            if p.exists():
                cb, cc = _dir_size_and_count(p, max_files=4000)
                total_bytes += cb
                lines.append(f"• {label}: {_fmt_bytes(cb)} ({cc:,} files)")

    lines.append("─" * 34)
    lines.append(f"Estimated reclaimable: ~{_fmt_bytes(total_bytes)}")
    return ActionResult(ok=True, message="\n".join(lines), data={"total_bytes": total_bytes})


def clean_temp_files(*, confirmed: bool = False) -> ActionResult:
    """Safely remove unlocked temporary files strictly inside the user's TEMP folder."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required before cleaning temporary files.")

    temp_root = Path(tempfile.gettempdir()).resolve()
    # Sanity guard: refuse if temp_root ever resolves to a drive root or home root
    if len(temp_root.parts) <= 2 or temp_root == Path.home().resolve():
        raise ActionSecurityError(f"Refusing to clean unsafe temp directory '{temp_root}'.")

    removed_files = 0
    skipped = 0
    freed = 0

    for entry in list(temp_root.iterdir()):
        try:
            resolved = entry.resolve()
            if not resolved.is_relative_to(temp_root):
                skipped += 1
                continue
            if entry.is_file() or entry.is_symlink():
                sz = entry.stat().st_size if entry.is_file() else 0
                entry.unlink()
                removed_files += 1
                freed += sz
            elif entry.is_dir():
                for dp, _ds, fs in os.walk(entry, topdown=False):
                    for fn in fs:
                        fp = Path(dp) / fn
                        try:
                            sz = fp.stat().st_size
                            fp.unlink()
                            removed_files += 1
                            freed += sz
                        except OSError:
                            skipped += 1
                    try:
                        Path(dp).rmdir()
                    except OSError:
                        pass
        except OSError:
            skipped += 1

    logger.info("Cleaned user temp folder: %d removed, %d skipped, %d bytes freed.", removed_files, skipped, freed)
    return ActionResult(
        ok=True,
        message=(
            f"Cleaned temporary files in {temp_root}.\n"
            f"• Removed: {removed_files:,} file(s)\n"
            f"• Freed: {_fmt_bytes(freed)}\n"
            f"• Skipped (in use / protected): {skipped:,}"
        ),
        data={"removed": removed_files, "freed_bytes": freed, "skipped": skipped},
    )


def empty_recycle_bin(*, confirmed: bool = False) -> ActionResult:
    """Empty the Windows Recycle Bin ONLY after explicit user approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required to empty the Recycle Bin.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Empty Recycle Bin runs on Windows 10/11 (current OS: {sys.platform}).")
    try:
        import ctypes
        SHERB_NOCONFIRMATION = 0x00000001
        SHERB_NOPROGRESSUI = 0x00000002
        SHERB_NOSOUND = 0x00000004
        flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)  # type: ignore[attr-defined]
        if hr == 0 or hr == -2147418113:  # S_OK or E_UNEXPECTED (already empty)
            return ActionResult(ok=True, message="Recycle Bin emptied cleanly.")
        return ActionResult(ok=False, message=f"SHEmptyRecycleBinW returned code {hr}.")
    except Exception as exc:
        return ActionResult(ok=False, message=f"Failed to empty Recycle Bin: {exc}")


def flush_dns(*, confirmed: bool = False) -> ActionResult:
    """Flush Windows DNS resolver cache after explicit user approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required to flush DNS.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Flush DNS runs on Windows 10/11 (current OS: {sys.platform}).")
    res = subprocess.run(["ipconfig.exe", "/flushdns"], shell=False, capture_output=True, text=True, timeout=10, check=False)
    out = (res.stdout or res.stderr or "").strip()
    return ActionResult(ok=(res.returncode == 0), message=out or "DNS cache flushed.")


def play_video(path: str = "", query: str = "") -> ActionResult:
    """Open a local video file or find a matching video in Videos/Downloads (else YouTube search)."""
    p_str = (path or "").strip()
    q_str = (query or "").strip()

    if p_str:
        target = Path(p_str).expanduser().resolve(strict=False)
        if target.suffix.lower() not in _VIDEO_EXTENSIONS:
            return ActionResult(
                ok=False,
                message="Only supported video file types may be opened by the play_video action.",
            )
        if target.exists():
            if not target.is_file():
                return ActionResult(ok=False, message=f"Video path is not a file: {target}")
            return open_file(target)

    # Search Videos & Downloads for matching local video file
    q_low = q_str.lower()
    search_roots = [get_known_folder("videos"), get_known_folder("downloads"), get_known_folder("desktop")]
    best_match: Path | None = None
    for root in search_roots:
        if not root.exists():
            continue
        try:
            for item in sorted(root.iterdir()):
                if not item.is_file():
                    continue
                if item.suffix.lower() not in _VIDEO_EXTENSIONS:
                    continue
                if not q_low or q_low in item.name.lower():
                    best_match = item
                    break
        except OSError:
            continue
        if best_match is not None:
            break

    if best_match is not None:
        return open_file(best_match)

    if q_str:
        return search_web(q_str, engine="youtube")
    return ActionResult(
        ok=False,
        message="No local video file was found in Videos/Downloads/Desktop. Specify a file path or search keyword.",
    )


def search_web(query: str, *, engine: str = "google") -> ActionResult:
    """Open a safe URL-encoded web search in the default browser."""
    q = (query or "").strip()
    if not q:
        return ActionResult(ok=False, message="Search query cannot be empty.")
    eng = (engine or "google").strip().lower()
    tmpl = _SEARCH_ENGINES.get(eng, _SEARCH_ENGINES["google"])
    url = tmpl.format(q=urllib.parse.quote_plus(q))
    try:
        webbrowser.open(url)
        return ActionResult(ok=True, message=f"Opened {eng.title()} search for '{q}'.", data={"url": url})
    except Exception as exc:
        return ActionResult(ok=False, message=f"Could not open browser search: {exc}")


def list_folder(folder_path: str | Path) -> ActionResult:
    """List files and subfolders inside a non-sensitive folder (read-only)."""
    dec = evaluate_file_access(folder_path, action="open")
    if dec.level == PermissionLevel.DENIED:
        raise ActionSecurityError(dec.reason)
    target = Path(folder_path).expanduser().resolve()
    if not target.exists() or not target.is_dir():
        return ActionResult(ok=False, message=f"Folder does not exist: {target}")
    try:
        entries = sorted(target.iterdir(), key=lambda p: (0 if p.is_dir() else 1, p.name.lower()))
        lines = [f"Contents of {target} ({len(entries)} item(s)):"]
        for item in entries[:60]:
            if item.is_dir():
                lines.append(f"  [DIR]  {item.name}")
            else:
                try:
                    sz = _fmt_bytes(item.stat().st_size)
                except OSError:
                    sz = "—"
                lines.append(f"  {sz:>8}  {item.name}")
        if len(entries) > 60:
            lines.append(f"  ... and {len(entries) - 60} more.")
        return ActionResult(ok=True, message="\n".join(lines))
    except PermissionError:
        return ActionResult(ok=False, message=f"Permission denied listing '{target}'.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Could not list folder: {exc}")


def list_processes(top: int = 15) -> ActionResult:
    """List top running processes by memory usage (read-only)."""
    limit = max(3, min(30, int(top or 15)))
    try:
        import psutil  # type: ignore[import-not-found]
        rows: list[tuple[float, int, str]] = []
        for proc in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                mi = proc.info.get("memory_info")
                rss_mb = (mi.rss / (1024 ** 2)) if mi else 0.0
                rows.append((rss_mb, int(proc.info["pid"]), str(proc.info.get("name") or "")))
            except Exception:
                continue
        rows.sort(reverse=True)
        lines = [f"Top {min(limit, len(rows))} Running Processes (by RAM):"]
        for mb, pid, name in rows[:limit]:
            lines.append(f"  {mb:7.1f} MB  PID {pid:<6}  {name}")
        return ActionResult(ok=True, message="\n".join(lines))
    except ImportError:
        if sys.platform == "win32":
            res = subprocess.run(["tasklist.exe"], shell=False, capture_output=True, text=True, timeout=10, check=False)
            lines = (res.stdout or "").splitlines()[: limit + 4]
            return ActionResult(ok=True, message="\n".join(lines))
        return ActionResult(ok=False, message="Install optional 'psutil' to list processes on non-Windows systems.")


def _process_memory_rows() -> list[tuple[str, int, int]]:
    """Return process name, PID and resident bytes using psutil or native fallbacks."""
    try:
        import psutil  # type: ignore[import-not-found]
    except ImportError:
        psutil = None

    if psutil is not None:
        rows: list[tuple[str, int, int]] = []
        for proc in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                info = proc.info
                memory = info.get("memory_info")
                if memory is not None:
                    rows.append((str(info.get("name") or "?"), int(info["pid"]), int(memory.rss)))
            except Exception:
                continue
        return rows

    if sys.platform == "win32":
        result = subprocess.run(
            ["tasklist.exe", "/FO", "CSV", "/NH"], shell=False,
            capture_output=True, text=True, timeout=15, check=False,
        )
        if result.returncode:
            raise OSError(result.stderr.strip() or "tasklist failed")
        rows = []
        for fields in csv.reader(result.stdout.splitlines()):
            if len(fields) < 5 or not fields[1].isdigit():
                continue
            memory_kb = re.sub(r"[^0-9]", "", fields[4])
            if memory_kb:
                rows.append((fields[0], int(fields[1]), int(memory_kb) * 1024))
        return rows

    if sys.platform.startswith("linux") and Path("/proc").is_dir():
        rows = []
        for stat_path in Path("/proc").glob("[0-9]*/stat"):
            try:
                stat = stat_path.read_text(encoding="utf-8")
                name = stat[stat.find("(") + 1:stat.rfind(")")]
                fields = stat[stat.rfind(")") + 2:].split()
                rss_bytes = int(fields[21]) * os.sysconf("SC_PAGE_SIZE")
                rows.append((name, int(stat_path.parent.name), rss_bytes))
            except (OSError, ValueError, IndexError):
                continue
        return rows
    raise RuntimeError("Process memory listing requires psutil or a supported OS fallback")


def free_memory(*, confirmed: bool = False) -> ActionResult:
    """Close the largest eligible user app to reclaim RAM, only after explicit approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required before closing an app to free RAM.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Closing an app to free RAM requires Windows (current OS: {sys.platform}).")
    try:
        rows = _process_memory_rows()
    except Exception as exc:
        return ActionResult(ok=False, message=f"Could not inspect process memory: {exc}")

    own_name = Path(sys.executable).name.lower()
    eligible = [
        row for row in rows
        if row[0].lower() not in _CRITICAL_PROCESSES
        and row[0].lower() != own_name
        and row[2] > 0
    ]
    if not eligible:
        return ActionResult(ok=False, message="No eligible user application was found to close.")
    name, pid, rss = max(eligible, key=lambda row: row[2])
    if name.lower() in _CRITICAL_PROCESSES:
        return ActionResult(ok=False, message=f"Refusing to close protected system process {name}.")
    try:
        # Target one selected PID, rather than /IM which can kill every app instance.
        result = subprocess.run(
            ["taskkill.exe", "/PID", str(pid)], shell=False,
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return ActionResult(ok=False, message=f"Could not close {name} (PID {pid}): {exc}")
    output = (result.stdout or result.stderr or "").strip()
    if result.returncode == 0:
        return ActionResult(
            ok=True,
            message=(f"Requested Windows to close {name} (PID {pid}, about {rss / (1024 ** 2):.0f} MB resident). "
                     "Unsaved work may be lost. Check RAM again shortly; Windows may reclaim memory asynchronously."),
            data={"process": name, "pid": pid, "resident_bytes": rss},
        )
    return ActionResult(ok=False, message=output or f"Could not close {name} (PID {pid}).")


def delete_to_recycle_bin(file_path: str | Path, *, confirmed: bool = False) -> ActionResult:
    """Send a single non-sensitive file/folder to the Recycle Bin (recoverable) after approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required to move a file to the Recycle Bin.")
    target = Path(file_path).expanduser().resolve()
    dec = evaluate_file_access(target, action="open")
    if dec.level == PermissionLevel.DENIED:
        raise ActionSecurityError(dec.reason)
    if len(target.parts) <= 2 or target == Path.home().resolve():
        raise ActionSecurityError(f"Refusing to delete protected root path '{target}'.")
    if not target.exists():
        return ActionResult(ok=False, message=f"Path does not exist: {target}")
    if sys.platform != "win32":
        return ActionResult(ok=False, message=f"Recycle Bin delete runs on Windows 10/11 (current OS: {sys.platform}).")
    try:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", wintypes.LPVOID),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        FO_DELETE = 3
        FOF_ALLOWUNDO = 0x0040
        FOF_NOCONFIRMATION = 0x0010
        FOF_SILENT = 0x0004
        op = SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        op.pFrom = str(target) + "\0\0"
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))  # type: ignore[attr-defined]
        if rc == 0 and not op.fAnyOperationsAborted:
            return ActionResult(ok=True, message=f"Moved to Recycle Bin: {target}")
        return ActionResult(ok=False, message=f"Recycle Bin operation cancelled or failed (code {rc}).")
    except Exception as exc:
        return ActionResult(ok=False, message=f"Failed to send file to Recycle Bin: {exc}")


def read_screen_text(*, confirmed: bool = False, max_chars: int = 12_000) -> ActionResult:
    """OCR the current desktop in memory after explicit approval; never saves an image."""
    if not confirmed:
        return ActionResult(ok=False, message="Screen reading requires explicit approval.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message="Screen OCR is available on Windows only.")
    try:
        import pytesseract  # type: ignore[import-not-found]
        from PIL import ImageGrab  # type: ignore[import-not-found]
    except ImportError as exc:
        missing = "Pillow" if "PIL" in str(exc) else "pytesseract"
        return ActionResult(ok=False, message=f"Screen OCR needs optional package {missing} and a local Tesseract OCR installation.")
    try:
        with ImageGrab.grab() as image:
            if image.width * image.height > 40_000_000:
                image.thumbnail((6_000, 6_000))
            text = str(pytesseract.image_to_string(image, timeout=15) or "").strip()
        from .logger import redact_secrets

        text = redact_secrets(text)[:max(1, min(int(max_chars), 12_000))]
        if not text:
            return ActionResult(ok=True, message="No readable text was detected on screen.", data={"text": ""})
        return ActionResult(ok=True, message=f"OCR text from the current screen (redacted and bounded):\n{text}", data={"text": text})
    except Exception as exc:  # noqa: BLE001 - OCR engine errors are reported, not retried
        return ActionResult(ok=False, message=f"Screen OCR failed ({type(exc).__name__}). Verify Tesseract is installed and available locally.")


def clipboard_read(*, confirmed: bool = False, max_chars: int = 32_768) -> ActionResult:
    """Read bounded plain text from the Windows clipboard after explicit approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Clipboard reading requires explicit approval.")
    if sys.platform != "win32":
        return ActionResult(ok=False, message="Clipboard text reading is available on Windows only.")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    if not user32.OpenClipboard(None):
        return ActionResult(ok=False, message="Could not open the clipboard.")
    handle = None
    pointer = None
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return ActionResult(ok=False, message="Clipboard does not contain plain Unicode text.")
        size_bytes = int(kernel32.GlobalSize(handle))
        limit = max(1, min(int(max_chars), 32_768))
        char_count = max(0, min(size_bytes // 2, limit))
        pointer = kernel32.GlobalLock(handle)
        if not pointer or char_count == 0:
            return ActionResult(ok=False, message="Clipboard text is empty or unavailable.")
        text = ctypes.wstring_at(pointer, char_count).split("\0", 1)[0]
        from .logger import redact_secrets

        safe_text = redact_secrets(text)[:limit]
        truncation = " [truncated]" if len(text) > limit else ""
        return ActionResult(ok=True, message=f"Clipboard text{truncation}:\n{safe_text}", data={"text": safe_text})
    finally:
        if pointer:
            kernel32.GlobalUnlock(handle)
        user32.CloseClipboard()


def clipboard_copy(text: str) -> ActionResult:
    """Copy bounded, non-empty plain text to the Windows clipboard safely."""
    if not isinstance(text, str) or not text.strip():
        return ActionResult(ok=False, message="Clipboard copy requires non-empty literal text.")
    if len(text) > 32_768:
        return ActionResult(ok=False, message="Clipboard copy is limited to 32,768 characters.")
    content = text
    if sys.platform == "win32":
        try:
            subprocess.run(["clip.exe"], input=content, text=True, shell=False, check=True, timeout=5)
            return ActionResult(ok=True, message=f"Copied {len(content)} character(s) to clipboard.")
        except Exception as exc:
            return ActionResult(ok=False, message=f"Clipboard copy failed: {exc}")
    return ActionResult(ok=False, message="System clip.exe is available on Windows 10/11.")
