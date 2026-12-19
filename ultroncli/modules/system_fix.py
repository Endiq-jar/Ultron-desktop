"""Fix & optimize your PC - diagnostics, junk cleanup, optimization.

Cross-platform (Windows first-class, Linux/macOS best-effort), stdlib only.
Reports are written to UData/system/. Everything destructive defaults to
dry-run: files are listed with sizes first, and only removed when
``apply=True`` (which the agent must justify to the user).
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ultroncli.config import now_stamp, udata_path

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"
IS_MAC = platform.system() == "Darwin"


# --------------------------------------------------------------------------
# Data collectors
# --------------------------------------------------------------------------

def _cpu_info() -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "processor": platform.processor() or platform.machine(),
        "cores": os.cpu_count(),
        "platform": platform.platform(),
    }
    if IS_LINUX:
        try:
            with open("/proc/cpuinfo") as fh:
                for line in fh:
                    if line.lower().startswith("model name"):
                        info["processor"] = line.split(":", 1)[1].strip()
                        break
        except Exception:
            pass
    return info


def _memory_info() -> Dict[str, Any]:
    if IS_LINUX:
        try:
            page = os.sysconf("SC_PAGE_SIZE")
            total = page * os.sysconf("SC_PHYS_PAGES")
            avail = page * os.sysconf("SC_AVPHYS_PAGES")
            return {"total_mb": total // 2**20, "available_mb": avail // 2**20}
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return {
                "total_mb": stat.ullTotalPhys // 2**20,
                "available_mb": stat.ullAvailPhys // 2**20,
                "load_percent": stat.dwMemoryLoad,
            }
        except Exception:
            pass
    if IS_MAC:
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True)
            return {"total_mb": int(out.strip()) // 2**20}
        except Exception:
            pass
    return {}


def _disk_info() -> List[Dict[str, Any]]:
    roots: List[str] = []
    if IS_WINDOWS:
        for letter in "CDEFGH":
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                roots.append(drive)
    else:
        roots = ["/"]
    out = []
    for r in roots:
        try:
            usage = shutil.disk_usage(r)
            out.append({
                "drive": r,
                "total_gb": round(usage.total / 2**30, 1),
                "used_gb": round(usage.used / 2**30, 1),
                "free_gb": round(usage.free / 2**30, 1),
                "free_percent": round(100 * usage.free / usage.total, 1),
            })
        except Exception:
            continue
    return out


def _uptime_seconds() -> Optional[float]:
    if IS_LINUX:
        try:
            with open("/proc/uptime") as fh:
                return float(fh.read().split()[0])
        except Exception:
            return None
    if IS_WINDOWS:
        try:
            import ctypes
            return ctypes.windll.kernel32.GetTickCount64() / 1000.0
        except Exception:
            return None
    return None


def _top_processes(limit: int = 8) -> List[Dict[str, Any]]:
    procs: List[Dict[str, Any]] = []
    try:
        if IS_WINDOWS:
            out = subprocess.check_output(
                ["tasklist", "/FO", "CSV", "/NH"], text=True,
                errors="replace", timeout=15)
            import csv as _csv
            for row in _csv.reader(out.splitlines()):
                if len(row) >= 5:
                    mem = re.sub(r"[^\d]", "", row[4]) or "0"
                    procs.append({"name": row[0], "pid": row[1], "mem_kb": int(mem)})
            procs.sort(key=lambda p: p["mem_kb"], reverse=True)
        elif IS_LINUX:
            for pid_dir in Path("/proc").iterdir():
                if not pid_dir.name.isdigit():
                    continue
                try:
                    statm = (pid_dir / "statm").read_text().split()
                    rss_pages = int(statm[1])
                    cmdline = (pid_dir / "cmdline").read_bytes().split(b"\x00")
                    name = (cmdline[0].decode("utf-8", "replace").rsplit("/", 1)[-1]
                            if cmdline else "?")
                    procs.append({"name": name[:60], "pid": pid_dir.name,
                                  "mem_kb": rss_pages * 4})
                except Exception:
                    continue
            procs.sort(key=lambda p: p["mem_kb"], reverse=True)
        else:
            out = subprocess.check_output(
                ["ps", "-A", "-o", "pid,rss,comm"], text=True, errors="replace",
                timeout=15)
            for line in out.splitlines()[1:]:
                parts = line.split(None, 2)
                if len(parts) == 3:
                    procs.append({"name": parts[2].rsplit("/", 1)[-1],
                                  "pid": parts[0], "mem_kb": int(parts[1])})
            procs.sort(key=lambda p: p["mem_kb"], reverse=True)
    except Exception:
        pass
    return procs[:limit]


def _dir_size(path: Path, cap_mb: int = 4096) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
                if total > cap_mb * 2**20:
                    return total
    except Exception:
        pass
    return total


def junk_candidates() -> List[Dict[str, Any]]:
    """Safe-to-clean locations (never user documents, never UData)."""
    home = Path.home()
    cands: List[Tuple[str, Path]] = []
    tmp = tempfile.gettempdir()
    cands.append(("System temp", Path(tmp)))
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "")
        for rel in (r"Temp", r"Microsoft\Windows\INetCache",
                    r"Microsoft\Windows\Explorer\Thumbcache"):
            if local:
                cands.append((f"Windows {rel.split(chr(92))[-1]}", Path(local) / rel))
        for browser in (r"Google\Chrome\User Data\Default\Cache",
                        r"Microsoft\Edge\User Data\Default\Cache",
                        r"Mozilla\Firefox\Profiles"):
            if local:
                cands.append((f"Browser cache ({browser.split(chr(92))[0]})",
                              Path(local) / browser))
    else:
        for rel in (".cache", ".npm/_cacache", ".cache/pip",
                    ".cache/thumbnails", ".local/share/Trash/files"):
            p = home / rel
            if p.exists():
                cands.append((rel, p))
    # build caches inside the repo
    repo = Path(__file__).resolve().parent.parent.parent
    for rel in ("build", "dist"):
        p = repo / rel
        if p.exists():
            cands.append((f"repo/{rel}", p))

    out = []
    seen = set()
    for name, p in cands:
        try:
            key = str(p).lower()
            if key in seen or not p.exists() or not p.is_dir():
                continue
            seen.add(key)
            size = _dir_size(p)
            if size > 0:
                out.append({"name": name, "path": str(p), "size_mb": round(size / 2**20, 1)})
        except Exception:
            continue
    out.sort(key=lambda c: c["size_mb"], reverse=True)
    return out


def _clean_path(path: Path) -> int:
    """Best-effort recursive delete; returns bytes freed."""
    freed = 0
    if not path.exists():
        return 0
    for root, dirs, files in os.walk(path, topdown=False):
        for f in files:
            fp = Path(root) / f
            try:
                size = fp.stat().st_size
                fp.unlink()
                freed += size
            except OSError:
                pass
        for d in dirs:
            try:
                (Path(root) / d).rmdir()
            except OSError:
                pass
    return freed


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def diagnose() -> Dict[str, Any]:
    """Deep system check - the 'diagnose' half of Fix & optimize."""
    disks = _disk_info()
    mem = _memory_info()
    uptime = _uptime_seconds()
    low_disk = [d for d in disks if d["free_percent"] < 15]
    low_mem = bool(mem and mem.get("available_mb", 9999) < 500)
    junk = junk_candidates()
    issues: List[str] = []
    if low_disk:
        issues.append(f"LOW DISK: {', '.join(d['drive'] for d in low_disk)} "
                      f"has <15% free space")
    if low_mem:
        issues.append(f"LOW MEMORY: only {mem.get('available_mb')} MB available")
    if junk and junk[0]["size_mb"] > 500:
        issues.append(f"JUNK FILES: {junk[0]['size_mb']} MB in {junk[0]['name']}")
    if not issues:
        issues.append("No critical issues found.")

    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "os": platform.platform(),
        "cpu": _cpu_info(),
        "memory": mem,
        "disks": disks,
        "uptime_hours": round(uptime / 3600, 1) if uptime else None,
        "top_processes": _top_processes(),
        "junk": junk[:8],
        "issues": issues,
        "healthy": not any(i.startswith(("LOW", "JUNK")) for i in issues),
    }
    path = udata_path("system", f"diagnose-{now_stamp()}.json")
    try:
        import json
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    except Exception:
        pass
    return report


def diagnose_markdown() -> str:
    r = diagnose()
    lines = [f"# System check - {r['time']}", "", f"- OS: {r['os']}"]
    cpu = r["cpu"]
    lines.append(f"- CPU: {cpu.get('processor')} ({cpu.get('cores')} cores)")
    mem = r["memory"]
    if mem:
        lines.append(f"- RAM: {mem.get('available_mb', '?')} MB free "
                     f"of {mem.get('total_mb', '?')} MB")
    if r["uptime_hours"] is not None:
        lines.append(f"- Uptime: {r['uptime_hours']} h")
    lines += ["", "## Disks"]
    for d in r["disks"]:
        lines.append(f"- {d['drive']} {d['free_gb']} GB free / {d['total_gb']} GB "
                     f"({d['free_percent']}%)")
    lines += ["", "## Top processes by memory"]
    for p in r["top_processes"]:
        lines.append(f"- {p['name']} (pid {p['pid']}) {p['mem_kb'] // 1024} MB")
    lines += ["", "## Junk candidates"]
    for c in r["junk"]:
        lines.append(f"- {c['name']}: {c['size_mb']} MB  ({c['path']})")
    lines += ["", "## Issues"]
    for i in r["issues"]:
        lines.append(f"- {i}")
    return "\n".join(lines)


def clean_junk(apply: bool = False, only: Optional[List[str]] = None) -> Dict[str, Any]:
    """List (default) or remove junk files. Dry-run unless apply=True."""
    cands = junk_candidates()
    if only:
        only_l = [o.lower() for o in only]
        cands = [c for c in cands
                 if any(o in c["name"].lower() or o in c["path"].lower()
                        for o in only_l)]
    if not apply:
        return {"applied": False,
                "message": "Dry run - nothing deleted. Re-run with apply=true to clean.",
                "candidates": cands,
                "total_mb": round(sum(c["size_mb"] for c in cands), 1)}

    freed_total = 0
    cleaned = []
    for c in cands:
        freed = _clean_path(Path(c["path"]))
        if freed:
            cleaned.append({"name": c["name"], "freed_mb": round(freed / 2**20, 1)})
            freed_total += freed
    result = {
        "applied": True,
        "freed_mb": round(freed_total / 2**20, 1),
        "cleaned": cleaned,
        "message": f"Freed {round(freed_total / 2**20, 1)} MB.",
    }
    import json
    path = udata_path("system", f"clean-{now_stamp()}.json")
    try:
        path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    except Exception:
        pass
    return result


def optimize_actions(apply: bool = False) -> Dict[str, Any]:
    """Performance optimizations. Reported by default; applied only with apply=True."""
    actions: List[Dict[str, Any]] = []

    def add(name: str, cmd: List[str], why: str):
        actions.append({"name": name, "cmd": " ".join(cmd), "why": why})

    if IS_WINDOWS:
        add("Set High Performance power plan",
            ["powercfg", "/setactive", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"],
            "Prevents CPU throttling on desktops")
        add("Clear DNS resolver cache",
            ["ipconfig", "/flushdns"], "Fixes slow/failed domain lookups")
        add("Compact the system file cache (RAM)",
            ["powershell", "-Command",
             "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
            "Reclaims disk from deleted files")
    elif IS_LINUX:
        add("Drop page cache (needs sudo)",
            ["sudo", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"],
            "Frees RAM used by page cache")
    if IS_MAC:
        add("Purge disk caches",
            ["sudo", "purge"], "Frees inactive file cache")

    results = []
    for a in actions:
        entry = dict(a)
        if apply:
            try:
                p = subprocess.run(a["cmd"].split() if IS_WINDOWS or True else a["cmd"],
                                   capture_output=True, text=True, timeout=60)
                entry["ok"] = p.returncode == 0
                entry["output"] = (p.stdout or p.stderr or "")[:500]
            except Exception as e:
                entry["ok"] = False
                entry["output"] = str(e)
        else:
            entry["ok"] = None
            entry["output"] = "not applied (dry run)"
        results.append(entry)
    return {"applied": apply, "actions": results,
            "message": ("Applied." if apply else
                        "Planned only - re-run with apply=true to execute.")}


def startup_items() -> List[Dict[str, str]]:
    """List programs that start with the machine (read-only)."""
    items: List[Dict[str, str]] = []
    if IS_WINDOWS:
        try:
            import winreg  # type: ignore
            roots = [
                (winreg.HKEY_CURRENT_USER,
                 r"Software\Microsoft\Windows\CurrentVersion\Run"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"Software\Microsoft\Windows\CurrentVersion\Run"),
            ]
            for hive, keypath in roots:
                try:
                    with winreg.OpenKey(hive, keypath) as key:
                        i = 0
                        while True:
                            try:
                                name, val, _ = winreg.EnumValue(key, i)
                                items.append({"name": name, "value": str(val)[:200]})
                                i += 1
                            except OSError:
                                break
                except OSError:
                    continue
        except Exception:
            pass
    elif IS_LINUX:
        for d in (Path.home() / ".config/autostart", Path("/etc/xdg/autostart")):
            if d.is_dir():
                for f in d.glob("*.desktop"):
                    items.append({"name": f.stem, "value": str(f)})
    return items[:30]
