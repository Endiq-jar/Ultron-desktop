"""Write & debug code - run Python, scaffold projects, capture tracebacks.

Generated projects live in UData/code/. ``run_python`` returns stdout/stderr
with a trimmed traceback so the agent loop can fix errors itself.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import now_stamp, slugify, udata_path

PY_TIMEOUT = 120  # seconds


def project_dir(name: str) -> Path:
    d = udata_path("code", f"{slugify(name)}-{now_stamp()}")
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_project(name: str, files: Dict[str, str]) -> Dict[str, Any]:
    """Create/extend a code project: {relative_path: content}."""
    d = project_dir(name)
    written = []
    for rel, content in files.items():
        rel = rel.replace("\\", "/").lstrip("/")
        if ".." in rel.split("/"):
            continue
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        written.append(rel)
    return {"dir": str(d), "files": written,
            "message": f"Wrote {len(written)} file(s) to {d}"}


def run_python(code: Optional[str] = None, path: Optional[str] = None,
               args: Optional[List[str]] = None,
               cwd: Optional[str] = None, timeout: int = PY_TIMEOUT) -> Dict[str, Any]:
    """Run Python code or a file in a subprocess; capture output + traceback."""
    workdir = cwd or str(udata_path("code"))
    Path(workdir).mkdir(parents=True, exist_ok=True)

    if path:
        cmd = [sys.executable, path] + (args or [])
    elif code:
        tmp = Path(workdir) / f"_snippet_{int(time.time())}.py"
        tmp.write_text(code, encoding="utf-8")
        cmd = [sys.executable, str(tmp)] + (args or [])
    else:
        return {"ok": False, "error": "Provide code or path."}

    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=workdir, env=env, errors="replace")
        out = p.stdout or ""
        err = p.stderr or ""
        ok = p.returncode == 0
        return {
            "ok": ok, "exit_code": p.returncode,
            "stdout": out[-8000:], "stderr": _trim_traceback(err)[-8000:],
            "message": ("OK" if ok else f"Exited with code {p.returncode}"),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Timed out after {timeout}s",
                "stdout": "", "stderr": ""}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}",
                "stdout": "", "stderr": ""}


def _trim_traceback(err: str, max_frames: int = 15) -> str:
    """Keep the exception line + last N frames (the useful part for fixing)."""
    if "Traceback (most recent call last)" not in err:
        return err
    head, _, rest = err.partition("Traceback (most recent call last):")
    frames = [l for l in rest.splitlines()]
    # keep final exception lines (after the frames)
    exc_idx = None
    for i, l in enumerate(frames):
        if l and not l.startswith((" ", "\t")) and not l.startswith("File"):
            exc_idx = i
            break
    if exc_idx is None:
        return err[-4000:]
    tail = frames[exc_idx:]
    body = frames[:exc_idx]
    keep = body[-max_frames * 2:] if len(body) > max_frames * 2 else body
    trimmed = ("Traceback (most recent call last):\n" + "\n".join(keep)
               + ("\n... (frames trimmed) ...\n" if keep is not body else "")
               + "\n".join(tail))
    return head + trimmed


def debug(code: str) -> Dict[str, Any]:
    """Run code; on failure return a ready-to-fix diagnosis for the model."""
    r = run_python(code=code)
    if r.get("ok"):
        r["message"] = "Code ran successfully."
        return r
    tb = r.get("stderr") or r.get("error") or ""
    r["diagnosis"] = (
        "The code failed. Fix the error shown in stderr and run again. "
        f"Error tail:\n{tb[-1500:]}"
    )
    return r


def run_shell(command: str, cwd: Optional[str] = None,
              timeout: int = 120) -> Dict[str, Any]:
    """Run a shell command (guarded). Used for installs, git, compilers..."""
    from ultroncli.core.tools import guard_command  # deferred import
    blocked = guard_command(command)
    if blocked:
        return {"ok": False, "error": blocked, "stdout": "", "stderr": ""}
    try:
        p = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            timeout=timeout, cwd=cwd, errors="replace",
        )
        return {
            "ok": p.returncode == 0, "exit_code": p.returncode,
            "stdout": (p.stdout or "")[-8000:],
            "stderr": (p.stderr or "")[-4000:],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Command timed out after {timeout}s"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
