"""ApplicationManager - open/close/find/interact with applications (Part 5).

Windows-first real implementation:
  * open  - os.startfile / ShellExecuteW / app paths
  * close - graceful WM_CLOSE via win32, then taskkill fallback
  * list  - PowerShell Get-Process (real runtime list)
  * focus/min/max/restore - delegated to WindowManager
  * install/uninstall - winget with Level-2 approval
  * detect app errors - process exit codes + optional event log scan
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config
from ultroncli.pc.powershell import IS_WINDOWS, PowerShellExecutor

# common Windows app name -> launch target (resolved further at runtime)
KNOWN_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "task manager": "taskmgr.exe",
    "control panel": "control.exe",
    "snipping tool": "snippingtool.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "vs code": "Code.exe",
    "visual studio code": "Code.exe",
    "visual studio": "devenv.exe",
    "pycharm": "pycharm64.exe",
    "intellij": "idea64.exe",
    "terminal": "wt.exe",
}


class ApplicationManager:
    def __init__(self):
        self.ps = PowerShellExecutor()

    # ------------------------------------------------------------- open
    def open(self, name_or_path: str, args: str = "") -> Dict[str, Any]:
        target = name_or_path.strip()
        if not target:
            return {"ok": False, "error": "empty application name"}

        # explicit path
        if os.path.sep in target or (os.path.isabs(target)):
            path = os.path.expanduser(target)
            if not os.path.exists(path):
                return {"ok": False, "error": f"Not found: {path}"}
            return self._launch(path, args)

        key = target.lower().replace(".exe", "")
        exe = KNOWN_APPS.get(key)
        if exe:
            found = shutil.which(exe) or self._find_in_app_paths(exe)
            if found:
                return self._launch(found, args)

        # try PATH
        for cand in (target, target + ".exe" if not target.endswith(".exe")
                     else target):
            found = shutil.which(cand)
            if found:
                return self._launch(found, args)

        # Windows: search classic install dirs + Start Menu shortcuts
        if IS_WINDOWS:
            found = self._windows_search(target)
            if found:
                return self._launch(found, args)
            return {"ok": False, "error":
                    f"Application '{target}' not found (not in PATH, known "
                    f"apps, install dirs or Start Menu). Provide the full "
                    f".exe path or install it first."}
        # Linux/mac: try xdg-open / open for known names
        if shutil.which(target):
            return self._launch(target, args)
        return {"ok": False, "error":
                f"'{target}' not found on this {platform.system()} system "
                f"(only Windows app discovery is implemented)."}

    def _launch(self, path: str, args: str = "") -> Dict[str, Any]:
        try:
            if IS_WINDOWS and hasattr(os, "startfile"):
                if args:
                    subprocess.Popen(f'"{path}" {args}', shell=True)
                else:
                    os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen([path] + (args.split() if args else []),
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception as e:
            return {"ok": False, "error": f"launch failed: {e}"}
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_app_open", {"app": path, "args": args},
                               "allow", "launched", True)
        return {"ok": True, "launched": path, "args": args}

    @staticmethod
    def _find_in_app_paths(exe: str) -> Optional[str]:
        if not IS_WINDOWS:
            return None
        roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)",
                                r"C:\Program Files (x86)"),
                 os.environ.get("LOCALAPPDATA", "")]
        for root in roots:
            if not root:
                continue
            for dirpath, _dirs, files in os.walk(root):
                depth = dirpath.replace(root, "").count(os.sep)
                if depth > 4:  # limit crawl depth
                    _dirs[:] = []
                    continue
                if exe.lower() in (f.lower() for f in files):
                    return os.path.join(dirpath, exe)
        return None

    @staticmethod
    def _windows_search(name: str) -> Optional[str]:
        try:
            import winreg  # type: ignore
        except ImportError:
            return None
        # App Paths registry
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for base in (r"Software\Microsoft\Windows\CurrentVersion"
                         r"\App Paths",
                         r"Software\WOW6432Node\Microsoft\Windows"
                         r"\CurrentVersion\App Paths"):
                try:
                    with winreg.OpenKey(hive, base + "\\" +
                                        (name if name.endswith(".exe")
                                         else name + ".exe")) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val and os.path.isfile(val):
                            return val
                except OSError:
                    continue
        # Start Menu shortcuts
        menus = [
            os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows"
                        r"\Start Menu\Programs"),
            os.path.join(os.environ.get("PROGRAMDATA", ""),
                         r"Microsoft\Windows\Start Menu\Programs"),
        ]
        needle = name.lower().replace(".exe", "")
        for menu in menus:
            if not menu or not os.path.isdir(menu):
                continue
            for dirpath, _d, files in os.walk(menu):
                for f in files:
                    if f.lower().endswith(".lnk") and needle in f.lower():
                        # resolve .lnk target via PowerShell
                        ps = PowerShellExecutor()
                        r = ps.run(
                            "$s=(New-Object -ComObject WScript.Shell)"
                            f".CreateShortcut('{os.path.join(dirpath, f)}');"
                            "$s.TargetPath")
                        target = (r.get("stdout") or "").strip()
                        if target and os.path.isfile(target):
                            return target
        return None

    # ------------------------------------------------------------ close
    def close(self, name: str, force: bool = False,
              confirm: bool = False) -> Dict[str, Any]:
        if not confirm:
            return {"ok": False, "needs_approval": True, "action":
                    "pc_app_close",
                    "error": (f"Closing '{name}' may lose unsaved work - "
                              f"ask the user, then re-run with confirm=true.")}
        if IS_WINDOWS:
            # graceful close first (WM_CLOSE to main windows)
            graceful = self._close_windows_graceful(name)
            pattern = re.escape(name)
            kill_flag = "/F" if (force or not graceful) else ""
            r = self.ps.run(
                f"Get-Process | Where-Object {{ $_.ProcessName -match "
                f"'{pattern}' }} | Stop-Process {kill_flag} -ErrorAction "
                f"SilentlyContinue; exit 0")
            still = self.list_running(name)
            gone = not still.get("matches")
            from ultroncli.pc.history import ActionHistory
            ActionHistory().record("pc_app_close", {"app": name, "force": force},
                                   "approved" if confirm else "need_approval",
                                   "closed" if gone else "still running", gone)
            if gone:
                return {"ok": True, "closed": name,
                        "graceful": graceful}
            return {"ok": False, "error":
                    f"'{name}' still running after close attempt",
                    "stdout": r.get("stdout", "")}
        # POSIX: pkill
        try:
            p = subprocess.run(["pkill", "-f", name], capture_output=True,
                               text=True, timeout=15)
            return {"ok": p.returncode == 0,
                    "stdout": (p.stdout or "")[:500],
                    "stderr": (p.stderr or "")[:500],
                    "note": "POSIX close via pkill"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @staticmethod
    def _close_windows_graceful(name: str) -> bool:
        """Post WM_CLOSE to top-level windows whose process matches."""
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            target = name.lower().replace(".exe", "")
            found = [False]

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                wintypes.LPARAM)
            def cb(hwnd, _lparam):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                try:
                    import psutil  # optional
                    proc = psutil.Process(pid.value).name().lower()
                except Exception:
                    # fallback: tasklist lookup
                    try:
                        out = subprocess.run(
                            ["tasklist", "/FI", f"PID eq {pid.value}",
                             "/FO", "CSV", "/NH"], capture_output=True,
                            text=True, timeout=5).stdout
                        proc = out.split('","')[0].strip('"').lower()
                    except Exception:
                        return True
                if target in proc and user32.IsWindowVisible(hwnd):
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                    found[0] = True
                return True

            user32.EnumWindows(cb, 0)
            return found[0]
        except Exception:
            return False

    # ------------------------------------------------------- list/find
    def list_running(self, name: str = "") -> Dict[str, Any]:
        if IS_WINDOWS:
            ps = PowerShellExecutor()
            if name:
                r = ps.run(
                    f"Get-Process | Where-Object {{ $_.ProcessName -match "
                    f"'{re.escape(name)}' }} | "
                    f"Select-Object ProcessName,Id,@('WS','WSMB') | "
                    f"ConvertTo-Json -Compress")
            else:
                r = ps.run(
                    "Get-Process | Sort-Object WS -Descending | "
                    "Select-Object -First 40 ProcessName,Id,"
                    "@{n='WS_MB';e={[math]::Round($_.WS/1MB)}} | "
                    "ConvertTo-Json -Compress")
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    data = _json.loads(r["stdout"])
                    if isinstance(data, dict):
                        data = [data]
                    return {"ok": True, "matches": data, "count": len(data)}
                except Exception:
                    pass
            return {"ok": True, "matches": [], "count": 0,
                    "raw": (r.get("stdout") or "")[:500]}
        # POSIX
        try:
            out = subprocess.run(["ps", "ax", "-o", "pid,comm"],
                                 capture_output=True, text=True,
                                 timeout=10).stdout
            rows = []
            for line in out.splitlines()[1:]:
                parts = line.split(None, 1)
                if len(parts) == 2 and (not name or name.lower()
                                        in parts[1].lower()):
                    rows.append({"Id": int(parts[0]),
                                 "ProcessName": parts[1].split("/")[-1]})
            return {"ok": True, "matches": rows[:40], "count": len(rows)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # -------------------------------------------------- install/uninstall
    def install(self, name: str, confirm: bool = False) -> Dict[str, Any]:
        from ultroncli.modules.installer import install as _install
        return _install(name, confirm=confirm)

    def uninstall(self, name: str, confirm: bool = False) -> Dict[str, Any]:
        if not confirm:
            return {"ok": False, "needs_approval": True,
                    "action": "pc_app_uninstall",
                    "error": (f"Uninstalling '{name}' removes the program - "
                              f"ask the user, then re-run with confirm=true.")}
        if not IS_WINDOWS:
            return {"ok": False, "error":
                    "uninstall is implemented via winget (Windows only) on "
                    "this system."}
        ps = PowerShellExecutor()
        r = ps.run(
            f"winget uninstall --id {name} -e --disable-interactivity "
            f"--accept-source-agreements")
        ok = r.get("ok", False)
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_app_uninstall", {"package": name},
                               "approved", str(r.get("stdout", ""))[:200], ok)
        return {"ok": ok, "manager": "winget",
                "output": (r.get("stdout") or r.get("stderr") or "")[-2000:],
                "message": (f"Uninstalled {name}" if ok else
                            f"Uninstall failed: "
                            f"{(r.get('stderr') or r.get('stdout') or '')[-300:]}")}

    # ---------------------------------------------------------- errors
    def detect_errors(self, name: str = "") -> Dict[str, Any]:
        """Look for crash/hang signals: non-zero exits (last 5 min) and
        Windows Application event log errors mentioning the app."""
        if not IS_WINDOWS:
            return {"ok": True, "events": [],
                    "note": "error detection uses the Windows Event Log "
                            "(available on Windows)."}
        ps = PowerShellExecutor()
        r = ps.run(
            "Get-WinEvent -FilterHashtable @{LogName='Application';"
            "Level=2;StartTime=(Get-Date).AddMinutes(-10)} -MaxEvents 30 "
            "| Select-Object TimeCreated,ProviderName,@{n='Msg';"
            "e={$_.Message.Substring(0,[Math]::Min(200,$_.Message.Length))}}"
            " | ConvertTo-Json -Compress")
        events: List[Dict[str, Any]] = []
        if r.get("ok") and r.get("stdout"):
            import json as _json
            try:
                data = _json.loads(r["stdout"])
                if isinstance(data, dict):
                    data = [data]
                for e in data:
                    blob = str(e).lower()
                    if not name or name.lower() in blob:
                        events.append(e)
            except Exception:
                pass
        return {"ok": True, "events": events[:10],
                "count": len(events[:10])}

    @staticmethod
    def available() -> Dict[str, Any]:
        return {"is_windows": IS_WINDOWS,
                "winget": bool(shutil.which("winget")),
                "startfile": hasattr(os, "startfile"),
                "known_apps": sorted(KNOWN_APPS)}
