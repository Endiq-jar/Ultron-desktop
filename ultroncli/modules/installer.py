"""Install any software - find, install and log via the native package manager.

Windows : winget (preferred), choco, scoop
Linux   : apt / dnf / pacman
macOS   : brew

Installs are logged to UData/installs/. By default the tool returns a
confirmation prompt; the agent must pass confirm=True (the UI surfaces it as
an approval chip) or config safety.auto_confirm_installs must be on.
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, now_stamp, udata_path

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"
IS_MAC = platform.system() == "Darwin"

_INSTALL_TIMEOUT = 900  # 15 min - big downloads happen


def available_managers() -> List[str]:
    found = []
    for m in (["winget", "choco", "scoop"] if IS_WINDOWS else
              ["brew"] if IS_MAC else
              ["apt-get", "dnf", "pacman", "zypper"]):
        exe = "apt-get" if m == "apt-get" else m
        if shutil.which(exe):
            found.append(m)
    return found


def _run(cmd: List[str], timeout: int = 120) -> Dict[str, Any]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           errors="replace")
        return {"code": p.returncode,
                "stdout": (p.stdout or "")[-4000:],
                "stderr": (p.stderr or "")[-4000:]}
    except FileNotFoundError:
        return {"code": 127, "stdout": "", "stderr": f"{cmd[0]} not found"}
    except subprocess.TimeoutExpired:
        return {"code": -1, "stdout": "", "stderr": f"timeout after {timeout}s"}


def search(query: str) -> Dict[str, Any]:
    """Search installed package sources for an application."""
    managers = available_managers()
    if not managers:
        return {"results": [], "message": "No package manager detected on this system."}

    m = managers[0]
    if m == "winget":
        r = _run(["winget", "search", "--query", query, "--disable-interactivity"])
        lines = [l for l in r["stdout"].splitlines() if l.strip()][3:15]
        results = [{"line": l} for l in lines]
    elif m == "choco":
        r = _run(["choco", "search", query, "--limit-output"])
        results = [{"line": l} for l in r["stdout"].splitlines()[:12]]
    elif m == "scoop":
        r = _run(["scoop", "search", query])
        results = [{"line": l} for l in r["stdout"].splitlines()[3:15]]
    elif m in ("apt-get", "apt"):
        r = _run(["apt-cache", "search", "--names-only", query])
        results = [{"line": l} for l in r["stdout"].splitlines()[:12]]
    elif m == "dnf":
        r = _run(["dnf", "search", query])
        results = [{"line": l.replace(":", "").strip()}
                   for l in r["stdout"].splitlines()
                   if l and not l.startswith(("-", "Last", "==", "Name"))][:12]
    elif m == "pacman":
        r = _run(["pacman", "-Ss", query])
        results = [{"line": l} for l in r["stdout"].splitlines()[:12]]
    elif m == "brew":
        r = _run(["brew", "search", query])
        results = [{"line": l} for l in r["stdout"].splitlines()[:12]]
    else:
        results = []
    return {"manager": m, "results": results,
            "message": f"Top hits from {m}:" if results else f"No hits from {m}."}


def install(name: str, confirm: bool = False,
            manager: Optional[str] = None) -> Dict[str, Any]:
    """Install an application by name or package id."""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "Empty package name."}
    if any(c in name for c in ";|&`$><"):
        return {"ok": False, "error": "Package name contains shell metacharacters."}

    cfg = get_config()
    auto = bool(cfg.get("safety", {}).get("auto_confirm_installs"))
    if not confirm and not auto:
        return {
            "ok": False,
            "needs_confirmation": True,
            "error": (f"Installing '{name}' changes this machine. "
                      "Tell the user what will be installed and get a yes, "
                      "then call install_software again with confirm=true."),
        }

    managers = available_managers()
    m = manager or (managers[0] if managers else None)
    if not m:
        return {"ok": False,
                "error": "No package manager found (winget/choco/scoop/apt/dnf/pacman/brew)."}

    if m == "winget":
        cmd = ["winget", "install", "--id", name, "-e",
               "--accept-package-agreements", "--accept-source-agreements",
               "--disable-interactivity"]
    elif m == "choco":
        cmd = ["choco", "install", "-y", name]
    elif m == "scoop":
        cmd = ["scoop", "install", name]
    elif m in ("apt-get", "apt"):
        cmd = ["sudo", "apt-get", "install", "-y", name]
    elif m == "dnf":
        cmd = ["sudo", "dnf", "install", "-y", name]
    elif m == "pacman":
        cmd = ["sudo", "pacman", "-S", "--noconfirm", name]
    elif m == "brew":
        cmd = ["brew", "install", name]
    else:
        return {"ok": False, "error": f"Unsupported manager {m}"}

    r = _run(cmd, timeout=_INSTALL_TIMEOUT)
    ok = r["code"] == 0
    log = {
        "time": now_stamp(), "package": name, "manager": m,
        "command": " ".join(cmd), "code": r["code"],
        "stdout": r["stdout"][-2000:], "stderr": r["stderr"][-2000:], "ok": ok,
    }
    try:
        path = udata_path("installs", f"{now_stamp()}-{name.replace('/', '_')}.json")
        path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    except Exception:
        pass
    return {
        "ok": ok,
        "manager": m,
        "command": " ".join(cmd),
        "output": (r["stdout"] or r["stderr"] or "")[-3000:],
        "message": (f"Installed {name} via {m}." if ok
                    else f"Install of {name} failed (exit {r['code']}): "
                         f"{(r['stderr'] or r['stdout'])[-400:]}"),
    }


def installed_version(name: str) -> Optional[str]:
    managers = available_managers()
    if not managers:
        return None
    m = managers[0]
    if m == "winget":
        r = _run(["winget", "list", "--id", name, "--disable-interactivity"])
        for l in r["stdout"].splitlines():
            if name.lower() in l.lower():
                return l.strip()
    elif m in ("apt-get", "apt"):
        r = _run(["dpkg", "-l", name])
        for l in r["stdout"].splitlines():
            if l.startswith("ii"):
                return " ".join(l.split()[1:3])
    elif m == "brew":
        r = _run(["brew", "list", "--versions", name])
        return r["stdout"].strip() or None
    return None
