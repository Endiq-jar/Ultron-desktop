"""Modular Windows PC control actions, file search, and allowlisted diagnostics."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .exceptions import ActionSecurityError
from .logger import get_logger, redact_secrets
from .security import (
    PermissionLevel,
    evaluate_builtin_app,
    evaluate_file_access,
    evaluate_file_open,
    evaluate_file_transfer,
    evaluate_terminal_command,
    evaluate_text_read,
    evaluate_text_write,
    evaluate_url,
)
from .system_info import collect_system_snapshot, format_snapshot_summary

logger = get_logger("actions")
MAX_TEXT_READ_BYTES = 128 * 1024
MAX_TEXT_WRITE_BYTES = 256 * 1024


@dataclass
class ActionResult:
    """Standardized response returned by every PC action."""

    ok: bool
    message: str
    data: Any = None


@dataclass
class FileSearchEntry:
    """Metadata row produced by read-only file search."""

    name: str
    path: str
    folder: str
    size_bytes: int
    modified: str
    extension: str

    @property
    def display_size(self) -> str:
        if self.size_bytes < 1024:
            return f"{self.size_bytes} B"
        if self.size_bytes < 1024 ** 2:
            return f"{self.size_bytes / 1024:.1f} KB"
        if self.size_bytes < 1024 ** 3:
            return f"{self.size_bytes / (1024 ** 2):.1f} MB"
        return f"{self.size_bytes / (1024 ** 3):.2f} GB"


# Built-in Windows safe utility definitions
BUILTIN_APP_CATALOG: tuple[tuple[str, str, str], ...] = (
    ("notepad", "Notepad", "Plain text editor"),
    ("calculator", "Calculator", "Standard calculator"),
    ("paint", "Paint", "Drawing and image viewer"),
    ("explorer", "File Explorer", "Browse local drives and folders"),
    ("task_manager", "Task Manager", "Monitor running apps and CPU"),
    ("settings", "Windows Settings", "System settings app"),
    ("control_panel", "Control Panel", "Classic Windows configuration"),
    ("browser", "Default Browser", "Launch default web browser"),
    ("disk_cleanup", "Disk Cleanup", "Windows Drive Cleanup utility"),
    ("device_manager", "Device Manager", "Hardware and drivers"),
    ("resource_monitor", "Resource Monitor", "CPU, disk, memory, network monitor"),
    ("snipping_tool", "Snipping Tool", "Screen capture utility"),
    ("system_info", "System Information", "Detailed PC hardware info"),
    ("media_player", "Media Player", "Audio & video playback"),
    ("chrome", "Google Chrome", "Web browser"),
    ("edge", "Microsoft Edge", "Web browser"),
    ("vscode", "VS Code", "Code editor"),
    ("vlc", "VLC Media Player", "Video & audio player"),
    ("spotify", "Spotify", "Music streaming"),
)


def get_known_folder(name: str) -> Path:
    """Resolve common user folders cleanly across Windows and POSIX."""
    home = Path.home()
    key = name.strip().lower()
    mapping = {
        "home": home,
        "downloads": home / "Downloads",
        "documents": home / "Documents",
        "desktop": home / "Desktop",
        "pictures": home / "Pictures",
        "music": home / "Music",
        "videos": home / "Videos",
    }
    return mapping.get(key, home)


_APP_EXECUTABLES: dict[str, tuple[str, tuple[Path, ...]]] = {
    "chrome": ("chrome.exe", (Path("Google/Chrome/Application/chrome.exe"),)),
    "edge": ("msedge.exe", (Path("Microsoft/Edge/Application/msedge.exe"),)),
    "firefox": ("firefox.exe", (Path("Mozilla Firefox/firefox.exe"),)),
    "vscode": ("Code.exe", (Path("Programs/Microsoft VS Code/Code.exe"), Path("Microsoft VS Code/Code.exe"))),
    "vlc": ("vlc.exe", (Path("VideoLAN/VLC/vlc.exe"),)),
    "spotify": ("Spotify.exe", (Path("Spotify/Spotify.exe"),)),
    "steam": ("steam.exe", (Path("Steam/steam.exe"),)),
    "word": ("WINWORD.EXE", (Path("Microsoft Office/root/Office16/WINWORD.EXE"),)),
    "excel": ("EXCEL.EXE", (Path("Microsoft Office/root/Office16/EXCEL.EXE"),)),
    "powerpoint": ("POWERPNT.EXE", (Path("Microsoft Office/root/Office16/POWERPNT.EXE"),)),
}


def _find_app_executable(app_key: str) -> str | None:
    """Resolve a supported desktop app from PATH or conventional install locations."""
    definition = _APP_EXECUTABLES.get(app_key)
    if definition is None:
        return None
    executable, relative_paths = definition
    from_path = shutil.which(executable)
    if from_path:
        return from_path

    roots = (
        os.environ.get("PROGRAMFILES(X86)"),
        os.environ.get("PROGRAMFILES"),
        os.environ.get("LOCALAPPDATA"),
        os.environ.get("APPDATA"),
    )
    seen: set[str] = set()
    for root in roots:
        if not root:
            continue
        for relative in relative_paths:
            candidate = Path(root) / relative
            key = str(candidate).casefold()
            if key not in seen and candidate.is_file():
                return str(candidate)
            seen.add(key)
    return None


def _find_edge_executable() -> str | None:
    """Compatibility helper for locating Microsoft Edge."""
    return _find_app_executable("edge")


def launch_browser_url(
    app_key: str,
    url: str,
    *,
    confirmed: bool = False,
    executable_path: str | Path | None = None,
) -> ActionResult:
    """Open an HTTP(S) URL in a supported browser after explicit confirmation."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required before opening a URL in a browser.")
    if app_key not in {"edge", "chrome", "firefox"}:
        raise ActionSecurityError("Only allowlisted browser applications may open a URL.")
    app_decision = evaluate_builtin_app(app_key)
    if app_decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(app_decision.reason)
    url_decision = evaluate_url(url)
    if url_decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(url_decision.reason)
    if sys.platform != "win32":
        return ActionResult(
            ok=False,
            message=f"Launching {app_key.title()} with a URL requires Windows 10/11 (current OS: {sys.platform}).",
        )

    app_exe = str(Path(executable_path).expanduser().resolve(strict=False)) if executable_path else _find_app_executable(app_key)
    if not app_exe:
        return ActionResult(ok=False, message=f"Could not find an installed executable for '{app_key}'.")
    from .file_io import get_downloads_directory

    executable_decision = evaluate_file_open(
        app_exe,
        downloads_directory=get_downloads_directory(),
    )
    if executable_decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(executable_decision.reason)

    try:
        subprocess.Popen([app_exe, url_decision.exact_command], shell=False)
        logger.info("Launched confirmed browser URL in %s.", app_key)
        return ActionResult(ok=True, message=f"Launched {app_key.title()} with the approved URL.")
    except (OSError, FileNotFoundError) as exc:
        return ActionResult(ok=False, message=f"Could not launch {app_key.title()} with the approved URL: {exc}")


def launch_builtin_app(app_key: str, *, url: str | None = None) -> ActionResult:
    """Launch an allowlisted Windows utility safely (never invokes a shell).

    ``url`` is intentionally limited to a Google search URL and supported browsers;
    callers cannot turn this safe launcher into an arbitrary URL-opening shortcut.
    """
    decision = evaluate_builtin_app(app_key)
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if url is not None:
        parsed = urllib.parse.urlparse(url)
        if (
            app_key not in {"edge", "chrome"}
            or parsed.scheme != "https"
            or parsed.netloc != "www.google.com"
            or parsed.path != "/search"
            or parsed.fragment
            or not parsed.query.startswith("q=")
            or len(parsed.query) <= 2
        ):
            raise ActionSecurityError("Only Google search URLs may be opened in Edge or Chrome by this safe launcher.")
        return launch_browser_url(app_key, url, confirmed=True)

    try:
        if app_key == "browser":
            opened = webbrowser.open("about:blank")
            return ActionResult(
                ok=True,
                message="Opened default web browser." if opened else "Browser launch requested.",
            )

        if sys.platform == "win32":
            uri_apps = {
                "settings": ("ms-settings:", "Windows Settings"),
                "photos": ("ms-photos:", "Photos"),
                "clock": ("ms-clock:", "Clock"),
                "calendar": ("outlookcal:", "Calendar"),
                "store": ("ms-windows-store:", "Microsoft Store"),
            }
            if app_key in uri_apps:
                uri, label = uri_apps[app_key]
                os.startfile(uri)  # type: ignore[attr-defined]
                return ActionResult(ok=True, message=f"Opened {label}.")

            if app_key in _APP_EXECUTABLES:
                app_exe = _find_edge_executable() if app_key == "edge" else _find_app_executable(app_key)
                if not app_exe:
                    app_name = app_key.replace("_", " ").title()
                    return ActionResult(
                        ok=False,
                        message=f"{app_name} is allowlisted but was not found in PATH or standard install locations. Check that it is installed.",
                    )
                cmd = [app_exe]
            else:
                win_cmds: dict[str, list[str]] = {
                    "notepad": ["notepad.exe"],
                    "calculator": ["calc.exe"],
                    "paint": ["mspaint.exe"],
                    "explorer": ["explorer.exe"],
                    "task_manager": ["taskmgr.exe"],
                    "control_panel": ["control.exe"],
                    "disk_cleanup": ["cleanmgr.exe"],
                    "device_manager": ["mmc.exe", "devmgmt.msc"],
                    "resource_monitor": ["resmon.exe"],
                    "snipping_tool": ["SnippingTool.exe"],
                    "system_info": ["msinfo32.exe"],
                    "media_player": ["wmplayer.exe"],
                    "services": ["mmc.exe", "services.msc"],
                    "event_viewer": ["mmc.exe", "eventvwr.msc"],
                    "magnifier": ["magnify.exe"],
                    "osk": ["osk.exe"],
                    "character_map": ["charmap.exe"],
                }
                cmd = win_cmds.get(app_key)
                if cmd is None:
                    return ActionResult(
                        ok=False,
                        message=f"'{app_key.replace('_', ' ').title()}' is allowlisted but has no Windows launcher configured.",
                    )
            subprocess.Popen(cmd, shell=False)
            logger.info("Launched safe built-in utility: %s", app_key)
            return ActionResult(ok=True, message=f"Launched {app_key.replace('_', ' ').title()}.")

        # Graceful non-Windows behavior for testing/cross-platform inspection
        return ActionResult(
            ok=False,
            message=(
                f"'{app_key.replace('_', ' ').title()}' is a Windows built-in utility. "
                f"Current platform is {sys.platform}; run ULTRON on Windows 10/11 to launch it directly."
            ),
        )
    except FileNotFoundError:
        return ActionResult(ok=False, message=f"Could not find system executable for '{app_key}'.")
    except OSError as exc:
        if app_key == "task_manager" and getattr(exc, "winerror", None) == 740:
            return ActionResult(
                ok=False,
                message=(
                    "Windows requires elevation to launch Task Manager in this session. "
                    "ULTRON will not bypass the Windows elevation prompt; launch Task Manager manually "
                    "with the required privileges, then retry."
                ),
            )
        if isinstance(exc, PermissionError):
            return ActionResult(ok=False, message=f"Windows denied permission to launch '{app_key}'.")
        return ActionResult(ok=False, message=f"Failed to launch '{app_key}': {exc}")


def open_folder(folder_path: str | Path) -> ActionResult:
    """Open an existing folder in File Explorer (or OS file manager)."""
    decision = evaluate_file_access(folder_path, action="open")
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)

    target = Path(folder_path).expanduser().resolve()
    if not target.exists():
        return ActionResult(ok=False, message=f"Folder does not exist: {target}")
    if not target.is_dir():
        return ActionResult(ok=False, message=f"Path is not a folder: {target}")

    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(target)], shell=False)
        logger.info("Opened folder: %s", target)
        return ActionResult(ok=True, message=f"Opened folder: {target}")
    except (OSError, FileNotFoundError) as exc:
        return ActionResult(ok=False, message=f"Could not open folder '{target}': {exc}")


def open_file(file_path: str | Path, *, confirmed: bool = False) -> ActionResult:
    """Open a supported file instantly; require approval for active or unknown types."""
    from .file_io import get_downloads_directory

    decision = evaluate_file_open(file_path, downloads_directory=get_downloads_directory())
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if decision.level == PermissionLevel.CONFIRMATION_REQUIRED and not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required before opening this active or unknown file type.")

    target = Path(file_path).expanduser().resolve()
    if not target.exists():
        return ActionResult(ok=False, message=f"File does not exist: {target}")
    if not target.is_file():
        return ActionResult(ok=False, message=f"Path is not a file: {target}")

    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(target)], shell=False)
        logger.info("Opened file: %s", target.name)
        return ActionResult(ok=True, message=f"Opened file: {target.name}")
    except (OSError, FileNotFoundError) as exc:
        return ActionResult(ok=False, message=f"Could not open file '{target}': {exc}")


def launch_custom_app(app_path: str | Path, *, confirmed: bool = False) -> ActionResult:
    """Launch a user-selected application executable ONLY after confirmation."""
    decision = evaluate_file_access(app_path, action="launch_custom")
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if decision.level == PermissionLevel.CONFIRMATION_REQUIRED and not confirmed:
        return ActionResult(ok=False, message="Confirmation required before launching custom application.")

    target = Path(app_path).expanduser().resolve()
    if not target.exists() or not target.is_file():
        return ActionResult(ok=False, message=f"Application file not found: {target}")

    try:
        subprocess.Popen([str(target)], shell=False)
        logger.info("Launched user-confirmed custom app: %s", target.name)
        return ActionResult(ok=True, message=f"Launched '{target.name}'.")
    except (PermissionError, OSError) as exc:
        return ActionResult(ok=False, message=f"Failed to launch '{target.name}': {exc}")


def open_url(url: str, *, confirmed: bool = False) -> ActionResult:
    """Open an HTTP/HTTPS URL ONLY after security check and confirmation."""
    decision = evaluate_url(url)
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if decision.level == PermissionLevel.CONFIRMATION_REQUIRED and not confirmed:
        return ActionResult(ok=False, message="Confirmation required before opening external URL.")

    webbrowser.open(decision.exact_command)
    logger.info("Opened confirmed URL host.")
    return ActionResult(ok=True, message=f"Opened URL: {decision.exact_command}")


def get_file_metadata(file_path: str | Path) -> ActionResult:
    """Return read-only metadata dictionary for a file or folder."""
    decision = evaluate_file_access(file_path, action="open")
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)

    target = Path(file_path).expanduser()
    if not target.exists():
        return ActionResult(ok=False, message=f"File not found: {target}")
    try:
        st = target.stat()
        info = {
            "Name": target.name,
            "Full Path": str(target.resolve()),
            "Type": "Folder" if target.is_dir() else (target.suffix.upper().lstrip(".") + " File" if target.suffix else "File"),
            "Size": f"{st.st_size:,} bytes ({st.st_size / 1024:.1f} KB)",
            "Modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "Created": datetime.fromtimestamp(st.st_ctime).strftime("%Y-%m-%d %H:%M:%S"),
        }
        return ActionResult(ok=True, message="Metadata retrieved.", data=info)
    except (PermissionError, OSError) as exc:
        return ActionResult(ok=False, message=f"Could not read metadata: {exc}")


def search_files(
    root_dir: str | Path,
    *,
    query: str = "",
    extension: str = "",
    max_results: int = 200,
    max_depth: int = 6,
    cancel_event: threading.Event | None = None,
) -> ActionResult:
    """Search filenames and/or extensions read-only beneath ``root_dir``."""
    base = Path(root_dir).expanduser()
    if not base.exists() or not base.is_dir():
        return ActionResult(ok=False, message=f"Search directory does not exist: {base}", data=[])

    q = (query or "").strip().lower()
    ext = (extension or "").strip().lower()
    if ext and not ext.startswith("."):
        ext = "." + ext

    # Skip heavy/noisy system and cache directories
    skip_dirs = frozenset({
        ".git", "node_modules", "__pycache__", ".venv", "venv",
        "$recycle.bin", "system volume information", "windows",
    })

    results: list[FileSearchEntry] = []
    base_parts = len(base.resolve().parts)

    try:
        for current_root, dirs, files in os.walk(base, topdown=True):
            if cancel_event and cancel_event.is_set():
                return ActionResult(
                    ok=True,
                    message=f"Search cancelled ({len(results)} result(s) found so far).",
                    data=results,
                )

            cur_path = Path(current_root)
            depth = len(cur_path.resolve().parts) - base_parts
            if depth >= max_depth:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if d.lower() not in skip_dirs]

            for fname in files:
                if cancel_event and cancel_event.is_set():
                    break
                f_low = fname.lower()
                if q and q not in f_low:
                    continue
                if ext and not f_low.endswith(ext):
                    continue

                full_path = cur_path / fname
                try:
                    st = full_path.stat()
                    mod = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                    size = int(st.st_size)
                except OSError:
                    mod = "—"
                    size = 0

                results.append(
                    FileSearchEntry(
                        name=fname,
                        path=str(full_path),
                        folder=str(cur_path),
                        size_bytes=size,
                        modified=mod,
                        extension=full_path.suffix.lower() or "—",
                    )
                )
                if len(results) >= max_results:
                    return ActionResult(
                        ok=True,
                        message=f"Showing first {max_results} matching file(s). Refine your filter to narrow results.",
                        data=results,
                    )
    except PermissionError as exc:
        return ActionResult(
            ok=True,
            message=f"Found {len(results)} file(s) (some protected folders skipped: {exc}).",
            data=results,
        )

    return ActionResult(
        ok=True,
        message=f"Found {len(results)} matching file(s) in {base}.",
        data=results,
    )


def get_pc_status_report() -> ActionResult:
    """Return formatted PC status text alongside the raw SystemSnapshot."""
    snap = collect_system_snapshot()
    return ActionResult(ok=True, message=format_snapshot_summary(snap), data=snap)


def get_disk_space_report() -> ActionResult:
    """Return formatted available storage summary."""
    snap = collect_system_snapshot()
    if not snap.disks:
        return ActionResult(ok=False, message="Could not retrieve disk storage information.", data=snap)
    lines = [
        f"Drive {d.mount}: {d.free_gb:.1f} GB available of {d.total_gb:.1f} GB total ({d.percent:.1f}% used)"
        for d in snap.disks
    ]
    return ActionResult(ok=True, message="\n".join(lines), data=snap)


def get_network_status_report() -> ActionResult:
    """Return formatted network connectivity summary."""
    snap = collect_system_snapshot()
    status = "Connected" if snap.network_connected else "Offline / No active external route"
    return ActionResult(ok=True, message=f"Network Status: {status}\nHostname: {snap.hostname}\nLocal IP: {snap.local_ip}", data=snap)


def run_allowlisted_command(raw_command: str, *, confirmed: bool = False, timeout: int = 20) -> ActionResult:
    """Run an allowlisted diagnostic terminal command with shell=False ONLY after confirmation."""
    decision = evaluate_terminal_command(raw_command)
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if decision.level == PermissionLevel.CONFIRMATION_REQUIRED and not confirmed:
        return ActionResult(
            ok=False,
            message=f"Confirmation required before executing: {decision.exact_command}",
        )

    tokens = shlex.split(decision.exact_command, posix=False)
    try:
        completed = subprocess.run(
            tokens,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = (completed.stdout or "").strip()
        err = (completed.stderr or "").strip()
        combined = out if not err else (f"{out}\n[stderr]\n{err}" if out else err)
        if len(combined) > 12000:
            combined = combined[:12000] + "\n... [output truncated]"
        logger.info("Executed confirmed diagnostic command '%s' (rc=%d).", tokens[0], completed.returncode)
        return ActionResult(
            ok=(completed.returncode == 0),
            message=combined or f"Command completed (exit code {completed.returncode}).",
            data={"returncode": completed.returncode, "command": decision.exact_command},
        )
    except FileNotFoundError:
        return ActionResult(ok=False, message=f"Command '{tokens[0]}' is not installed on this operating system.")
    except subprocess.TimeoutExpired:
        return ActionResult(ok=False, message=f"Command timed out after {timeout}s.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to execute command: {exc}")


# ---------------------------------------------------------------------------
# Markdown (.md) & Text File Access + Permission-Gated File Operations
# ---------------------------------------------------------------------------
def read_text_file(file_path: str | Path, *, max_bytes: int = MAX_TEXT_READ_BYTES) -> ActionResult:
    """Read a non-sensitive Markdown or plain-text file (read-only, size-capped, redacted)."""
    decision = evaluate_text_read(file_path)
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)

    target = Path(file_path).expanduser()
    if not target.exists():
        return ActionResult(ok=False, message=f"File does not exist: {target}")
    if not target.is_file():
        return ActionResult(ok=False, message=f"Path is not a file: {target}")

    try:
        raw = target.read_bytes()
        truncated = False
        if len(raw) > max_bytes:
            raw = raw[:max_bytes]
            truncated = True
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")

        safe_text = redact_secrets(text)
        note = f"\n\n[Truncated at {max_bytes // 1024} KB]" if truncated else ""
        logger.info("Read text/markdown file '%s' (%d bytes).", target.name, len(raw))
        return ActionResult(
            ok=True,
            message=f"{safe_text}{note}",
            data={
                "name": target.name,
                "path": str(target.resolve()),
                "size_bytes": target.stat().st_size,
                "truncated": truncated,
                "content": safe_text,
            },
        )
    except PermissionError:
        return ActionResult(ok=False, message=f"Permission denied reading '{target}'.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Could not read file '{target}': {exc}")


def write_text_file(file_path: str | Path, content: str, *, confirmed: bool = False) -> ActionResult:
    """Create or overwrite a Markdown (.md) or plain-text (.txt) file ONLY after confirmation."""
    decision = evaluate_text_write(file_path, mode="write")
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if not confirmed:
        return ActionResult(ok=False, message="Explicit user confirmation is required before writing files.")

    encoded = (content or "").encode("utf-8")
    if len(encoded) > MAX_TEXT_WRITE_BYTES:
        return ActionResult(ok=False, message=f"Content exceeds safe write limit ({MAX_TEXT_WRITE_BYTES // 1024} KB).")

    target = Path(file_path).expanduser().resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        target.write_text(content, encoding="utf-8")
        verb = "Updated" if existed else "Created"
        logger.info("%s user-confirmed file '%s' (%d bytes).", verb, target.name, len(encoded))
        return ActionResult(
            ok=True,
            message=f"{verb} '{target}' ({len(encoded):,} bytes).",
            data={"path": str(target), "bytes": len(encoded)},
        )
    except PermissionError:
        return ActionResult(ok=False, message=f"Permission denied writing '{target}'.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to write '{target}': {exc}")


def append_text_file(file_path: str | Path, content: str, *, confirmed: bool = False) -> ActionResult:
    """Append text to a Markdown (.md) or plain-text (.txt) file ONLY after confirmation."""
    decision = evaluate_text_write(file_path, mode="append")
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if not confirmed:
        return ActionResult(ok=False, message="Explicit user confirmation is required before appending to files.")

    encoded = (content or "").encode("utf-8")
    if len(encoded) > MAX_TEXT_WRITE_BYTES:
        return ActionResult(ok=False, message=f"Content exceeds safe append limit ({MAX_TEXT_WRITE_BYTES // 1024} KB).")

    target = Path(file_path).expanduser().resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        prefix = ""
        if target.exists() and target.stat().st_size > 0:
            existing_tail = target.read_text(encoding="utf-8", errors="ignore")
            if existing_tail and not existing_tail.endswith("\n"):
                prefix = "\n"
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(prefix + content)
        logger.info("Appended %d bytes to user-confirmed file '%s'.", len(encoded), target.name)
        return ActionResult(
            ok=True,
            message=f"Appended {len(encoded):,} bytes to '{target}'.",
            data={"path": str(target), "bytes": len(encoded)},
        )
    except PermissionError:
        return ActionResult(ok=False, message=f"Permission denied appending to '{target}'.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to append to '{target}': {exc}")


def create_folder_safe(folder_path: str | Path, *, confirmed: bool = False) -> ActionResult:
    """Create a folder on disk ONLY after explicit user confirmation."""
    decision = evaluate_file_access(folder_path, action="mkdir")
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if not confirmed:
        return ActionResult(ok=False, message="Explicit user confirmation is required before creating folders.")

    target = Path(folder_path).expanduser().resolve()
    try:
        target.mkdir(parents=True, exist_ok=True)
        logger.info("Created user-confirmed folder '%s'.", target)
        return ActionResult(ok=True, message=f"Folder ready: {target}", data={"path": str(target)})
    except PermissionError:
        return ActionResult(ok=False, message=f"Permission denied creating folder '{target}'.")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to create folder '{target}': {exc}")


def copy_file_safe(source: str | Path, destination: str | Path, *, confirmed: bool = False) -> ActionResult:
    """Copy a non-sensitive file without overwriting existing files, after confirmation."""
    import shutil

    decision = evaluate_file_transfer(source, destination, move=False)
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if not confirmed:
        return ActionResult(ok=False, message="Explicit user confirmation is required before copying files.")

    src = Path(source).expanduser().resolve()
    dst = Path(destination).expanduser().resolve()
    if not src.exists() or not src.is_file():
        return ActionResult(ok=False, message=f"Source file does not exist: {src}")
    if dst.exists() and dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        return ActionResult(ok=False, message=f"Destination already exists (refusing silent overwrite): {dst}")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dst))
        logger.info("Copied user-confirmed file '%s' -> '%s'.", src.name, dst.name)
        return ActionResult(ok=True, message=f"Copied '{src.name}' to '{dst}'.", data={"source": str(src), "destination": str(dst)})
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to copy file: {exc}")


def move_file_safe(source: str | Path, destination: str | Path, *, confirmed: bool = False) -> ActionResult:
    """Move/rename a non-sensitive file without overwriting existing files, after confirmation."""
    import shutil

    decision = evaluate_file_transfer(source, destination, move=True)
    if decision.level == PermissionLevel.DENIED:
        raise ActionSecurityError(decision.reason)
    if not confirmed:
        return ActionResult(ok=False, message="Explicit user confirmation is required before moving files.")

    src = Path(source).expanduser().resolve()
    dst = Path(destination).expanduser().resolve()
    if not src.exists():
        return ActionResult(ok=False, message=f"Source path does not exist: {src}")
    if dst.exists() and dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        return ActionResult(ok=False, message=f"Destination already exists (refusing silent overwrite): {dst}")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        logger.info("Moved user-confirmed path '%s' -> '%s'.", src.name, dst.name)
        return ActionResult(ok=True, message=f"Moved '{src.name}' to '{dst}'.", data={"source": str(src), "destination": str(dst)})
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to move file: {exc}")
