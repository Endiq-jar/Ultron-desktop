"""PowerShellExecutor - real Windows command execution (Part 7).

Runs Windows PowerShell (or pwsh on any OS when installed) with:
  * output capture + timeouts
  * the shared command guard (destructive patterns blocked)
  * optional elevation via a *separate* elevated process (Level 2 -
    never auto-elevates; caller must have user approval)
  * secret redaction in logs
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, log_line
from ultroncli.security import redact

IS_WINDOWS = platform.system() == "Windows"
PS_WRAPPER = (
    "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command"
)


def find_powershell() -> Optional[str]:
    """Prefer Windows PowerShell, then pwsh (cross-platform)."""
    if IS_WINDOWS:
        for env in ("SystemRoot", "windir"):
            root = os.environ.get(env, r"C:\Windows")
            ps = os.path.join(root, "System32", "WindowsPowerShell",
                              "v1.0", "powershell.exe")
            if os.path.isfile(ps):
                return ps
    for cand in ("powershell", "pwsh", "powershell.exe", "pwsh.exe"):
        found = shutil.which(cand)
        if found:
            return found
    return None


class PowerShellExecutor:
    def __init__(self, timeout: Optional[int] = None):
        self.timeout = int(timeout or get_config().get("pc", {})
                           .get("powershell_timeout", 120))

    # ------------------------------------------------------------- run
    def run(self, command: str, timeout: Optional[int] = None,
            elevated: bool = False, confirm: bool = False
            ) -> Dict[str, Any]:
        from ultroncli.core.tools import guard_command

        if elevated and not confirm:
            return {"ok": False, "needs_approval": True,
                    "error": "Elevated (admin) PowerShell requires user "
                             "approval - ask, then re-run with confirm=true."}

        blocked = guard_command(command)
        if blocked:
            return {"ok": False, "error": blocked}

        ps = find_powershell()
        if not ps:
            return {"ok": False, "error":
                    f"PowerShell not found on this {platform.system()} "
                    f"system. Windows PowerShell ships with Windows 10/11; "
                    f"or install PowerShell 7 (https://aka.ms/pwsh)."}

        if elevated:
            if not IS_WINDOWS:
                return {"ok": False, "error":
                        "Elevation only exists on Windows (UAC)."}
            return self._run_elevated(ps, command, timeout or self.timeout)

        return self._run_plain(ps, command, timeout or self.timeout)

    def _run_plain(self, ps: str, command: str, timeout: int) -> Dict[str, Any]:
        t0 = time.time()
        cmd = [ps, PS_WRAPPER, command]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=timeout, errors="replace",
                               env=_clean_env())
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"PowerShell timed out after {timeout}s",
                    "stdout": "", "stderr": ""}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}",
                    "stdout": "", "stderr": ""}
        out, err = p.stdout or "", p.stderr or ""
        self._log(command, p.returncode, out, err)
        return {"ok": p.returncode == 0, "exit_code": p.returncode,
                "stdout": redact(out)[-8000:],
                "stderr": redact(err)[-4000:],
                "duration_ms": int((time.time() - t0) * 1000),
                "shell": "powershell"}

    def _run_elevated(self, ps: str, command: str, timeout: int) -> Dict[str, Any]:
        """Launch an elevated PowerShell via ShellExecute 'runas'.
        The UAC prompt is shown to the *user* - we never bypass it."""
        import ctypes
        t0 = time.time()
        # write command to a temp script so quoting survives elevation
        script = os.path.join(os.environ.get("TEMP", "/tmp"),
                              f"ultron_elev_{int(time.time())}.ps1")
        try:
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(command)
        except Exception as e:
            return {"ok": False, "error": f"cannot write temp script: {e}"}
        params = f'-NoProfile -ExecutionPolicy Bypass -File "{script}"'
        SEE_MASK_NOCLOSEPROCESS = 0x00000040
        try:
            shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
            rc = shell32.ShellExecuteW(None, "runas", ps, params, None, 1)
            if rc <= 32:
                return {"ok": False, "error":
                        f"UAC elevation refused or failed (code {rc}). "
                        f"The user must accept the UAC prompt."}
            # we do not hold the elevated process handle here; report launch
            return {"ok": True, "elevated": True, "script": script,
                    "stdout": "(elevated process launched - check the app "
                              "output or event log for results)",
                    "stderr": "", "exit_code": 0,
                    "duration_ms": int((time.time() - t0) * 1000),
                    "note": "Elevation requires interactive UAC acceptance."}
        except Exception as e:
            return {"ok": False, "error": f"elevation failed: {e}"}
        finally:
            try:
                os.unlink(script)
            except OSError:
                pass

    # ------------------------------------------------------------ helpers
    def _log(self, command: str, code: int, out: str, err: str) -> None:
        if get_config().get("security", {}).get("log_commands", True):
            log_line("logs", "powershell.log",
                     f"{time.strftime('%F %T')} | exit={code} | "
                     f"{redact(command)[:300]} | "
                     f"out={redact(out)[:200]!r} err={redact(err)[:200]!r}")

    # ------------------------------------------------------- cmd (approved)
    def run_cmd(self, command: str, timeout: Optional[int] = None
                ) -> Dict[str, Any]:
        """Approved CMD commands (via cmd.exe /c) - same guard applies."""
        from ultroncli.core.tools import guard_command
        blocked = guard_command(command)
        if blocked:
            return {"ok": False, "error": blocked}
        try:
            p = subprocess.run(["cmd", "/c", command] if IS_WINDOWS
                               else ["/bin/sh", "-c", command],
                               capture_output=True, text=True,
                               timeout=timeout or self.timeout,
                               errors="replace")
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "command timed out"}
        except FileNotFoundError as e:
            return {"ok": False, "error": str(e)}
        self._log(command, p.returncode, p.stdout or "", p.stderr or "")
        return {"ok": p.returncode == 0, "exit_code": p.returncode,
                "stdout": redact(p.stdout or "")[-8000:],
                "stderr": redact(p.stderr or "")[-4000:]}

    # ------------------------------------------------------- capabilities
    @staticmethod
    def available() -> Dict[str, Any]:
        ps = find_powershell()
        return {"powershell": ps or None, "is_windows": IS_WINDOWS,
                "cmd": bool(shutil.which("cmd") or shutil.which("cmd.exe"))}


def _clean_env() -> Dict[str, str]:
    env = dict(os.environ)
    env.pop("PSModulePath", None)  # avoid profile module interference
    return env
