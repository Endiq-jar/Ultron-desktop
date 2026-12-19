"""SystemMonitor - deep system management (Part 7).

CPU / RAM / disk / processes / network / Windows version / hardware /
installed software / startup / services / event logs / bottlenecks.
Cross-platform where the OS exposes data; Windows-specific sources
(CIM, EventLog, registry) are used on Windows with real PowerShell/
winreg calls.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.pc.powershell import IS_WINDOWS, PowerShellExecutor


class SystemMonitor:
    def __init__(self):
        self.ps = PowerShellExecutor()

    # ---------------------------------------------------------------- cpu
    def cpu_percent(self, sample: float = 0.5) -> Optional[float]:
        if IS_WINDOWS:
            # GetSystemTimes: cumulative idle/kernel/user -> delta over sample
            try:
                import ctypes
                from ctypes import wintypes

                class FILETIME(ctypes.Structure):
                    _fields_ = [("dwLowDateTime", wintypes.DWORD),
                                ("dwHighDateTime", wintypes.DWORD)]

                k32 = ctypes.windll.kernel32  # type: ignore

                def read():
                    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
                    k32.GetSystemTimes(ctypes.byref(idle),
                                       ctypes.byref(kernel),
                                       ctypes.byref(user))
                    def ft(f):
                        return (f.dwHighDateTime << 32) | f.dwLowDateTime
                    return ft(idle), ft(kernel), ft(user)

                i1, k1, u1 = read()
                time.sleep(sample)
                i2, k2, u2 = read()
                total = (k2 - k1) + (u2 - u1)
                idle = i2 - i1
                if total <= 0:
                    return None
                return round(100.0 * (1 - idle / total), 1)
            except Exception:
                return None
        # Linux: /proc/stat deltas
        proc = Path("/proc/stat")
        if proc.is_file():
            def snap():
                line = proc.read_text().splitlines()[0].split()
                vals = [int(x) for x in line[1:]]
                idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                return sum(vals), idle
            t1, i1 = snap()
            time.sleep(sample)
            t2, i2 = snap()
            total, idle = t2 - t1, i2 - i1
            if total <= 0:
                return None
            return round(100.0 * (1 - idle / total), 1)
        # macOS
        try:
            out = subprocess.check_output(["ps", "-A", "-o", "%cpu"],
                                          text=True, timeout=5)
            vals = [float(v) for v in out.split()[1:] if v.replace('.', '', 1)
                    .replace('-', '').isdigit()]
            return round(min(100.0, sum(vals) / max(1, os.cpu_count() or 1)), 1)
        except Exception:
            return None

    # --------------------------------------------------------------- ram
    def memory(self) -> Dict[str, Any]:
        if IS_WINDOWS:
            r = self.ps.run(
                "$m=Get-CimInstance Win32_OperatingSystem;"
                "[math]::Round($m.TotalVisibleMemorySize/1MB,1).ToString()"
                "+','+[math]::Round($m.FreePhysicalMemory/1MB,1)")
            try:
                total, free = [float(x) for x in
                               r.get("stdout", "").strip().split(",")]
                return {"ok": True, "total_gb": total, "free_gb": free,
                        "used_gb": round(total - free, 1),
                        "used_percent": round(100 * (total - free) /
                                              max(total, 0.01), 1)}
            except Exception:
                pass
        page = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else None
        if page and hasattr(os, "sysconf"):
            try:
                total = page * os.sysconf("SC_PHYS_PAGES") / 2**30
                free = page * os.sysconf("SC_AVPHYS_PAGES") / 2**30
                return {"ok": True, "total_gb": round(total, 1),
                        "free_gb": round(free, 1),
                        "used_gb": round(total - free, 1),
                        "used_percent": round(100 * (total - free) /
                                              max(total, 0.01), 1)}
            except Exception:
                pass
        return {"ok": False, "error": "memory info unavailable"}

    # ------------------------------------------------------------- disks
    def disks(self) -> List[Dict[str, Any]]:
        out = []
        if IS_WINDOWS:
            for letter in "CDEFGH":
                d = f"{letter}:\\"
                if os.path.exists(d):
                    u = shutil.disk_usage(d)
                    out.append(_disk_row(d, u))
        else:
            u = shutil.disk_usage("/")
            out.append(_disk_row("/", u))
        return out

    # --------------------------------------------------------- processes
    def processes(self, limit: int = 25) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        if IS_WINDOWS:
            r = self.ps.run(
                "Get-Process | Sort-Object WS -Descending | "
                f"Select-Object -First {limit} ProcessName,Id,"
                "@{{n='WS_MB';e={{[math]::Round($_.WS/1MB)}}}},"
                "@{{n='CPU';e={{$_.CPU}}}} | ConvertTo-Json -Compress")
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    data = _json.loads(r["stdout"])
                    if isinstance(data, dict):
                        data = [data]
                    for p in data:
                        rows.append({"name": p.get("ProcessName"),
                                     "pid": p.get("Id"),
                                     "mem_mb": p.get("WS_MB"),
                                     "cpu_s": p.get("CPU")})
                    return rows
                except Exception:
                    pass
        # POSIX: /proc rss
        if Path("/proc").is_dir():
            for pid_dir in Path("/proc").iterdir():
                if not pid_dir.name.isdigit():
                    continue
                try:
                    statm = (pid_dir / "statm").read_text().split()
                    cmd = (pid_dir / "cmdline").read_bytes().split(b"\x00")
                    name = (cmd[0].decode("utf-8", "replace")
                            .rsplit("/", 1)[-1] if cmd else "?")
                    rows.append({"name": name[:50], "pid": int(pid_dir.name),
                                 "mem_mb": int(statm[1]) * 4 // 1024,
                                 "cpu_s": None})
                except Exception:
                    continue
            rows.sort(key=lambda r: r.get("mem_mb") or 0, reverse=True)
            return rows[:limit]
        return rows

    # ----------------------------------------------------------- network
    def network(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {"ok": True}
        # connectivity: real TCP connect attempt
        t0 = time.time()
        try:
            s = socket.create_connection(("1.1.1.1", 443), timeout=4)
            s.close()
            info["internet"] = True
            info["latency_ms"] = int((time.time() - t0) * 1000)
        except Exception as e:
            info["internet"] = False
            info["error"] = str(e)
        # interfaces
        if IS_WINDOWS:
            r = self.ps.run(
                "Get-NetIPAddress -AddressState Preferred | "
                "Where-Object {$_.IPAddress -notlike '169.*'} | "
                "Select-Object InterfaceAlias,IPAddress | "
                "ConvertTo-Json -Compress")
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    data = _json.loads(r["stdout"])
                    if isinstance(data, dict):
                        data = [data]
                    info["addresses"] = [
                        {"iface": d.get("InterfaceAlias"),
                         "ip": d.get("IPAddress")} for d in data]
                except Exception:
                    pass
            dns = self.ps.run(
                "Get-DnsClientServerAddress -AddressFamily IPv4 | "
                "Where-Object {$_.ServerAddresses} | "
                "Select-Object -First 5 InterfaceAlias,ServerAddresses | "
                "ConvertTo-Json -Compress")
            info["dns_raw"] = (dns.get("stdout") or "")[:300]
        else:
            try:
                out = subprocess.run(["hostname", "-I"], capture_output=True,
                                     text=True, timeout=5)
                info["addresses"] = [{"iface": "host",
                                      "ip": out.stdout.strip()}]
            except Exception:
                pass
            info["dns"] = _resolv_conf()
        return info

    # ------------------------------------------------------ windows info
    def windows_version(self) -> Dict[str, Any]:
        info = {"system": platform.system(), "release": platform.release(),
                "version": platform.version(),
                "machine": platform.machine(),
                "python": platform.python_version()}
        if IS_WINDOWS:
            r = self.ps.run(
                "Get-CimInstance Win32_OperatingSystem | "
                "Select-Object Caption,Version,BuildNumber,OSArchitecture | "
                "ConvertTo-Json -Compress")
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    info.update(_json.loads(r["stdout"]))
                except Exception:
                    pass
        return info

    def hardware(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {"cpu_count": os.cpu_count(),
                                "processor": platform.processor() or
                                platform.machine()}
        if IS_WINDOWS:
            r = self.ps.run(
                "$c=Get-CimInstance Win32_Processor | Select-Object -First 1;"
                "$b=Get-CimInstance Win32_BaseBoard;"
                "$cs=Get-CimInstance Win32_ComputerSystem;"
                "[pscustomobject]@{CPU=$c.Name;Cores=$c.NumberOfCores;"
                "Logical=$c.NumberOfLogicalProcessors;Board=$b.Product;"
                "Vendor=$cs.Manufacturer;Model=$cs.Model;"
                "RAM_GB=[math]::Round($cs.TotalPhysicalMemory/1GB,1)} | "
                "ConvertTo-Json -Compress")
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    info.update(_json.loads(r["stdout"]))
                except Exception:
                    pass
        else:
            info["mem_gb"] = self.memory().get("total_gb")
            try:
                with open("/proc/cpuinfo") as fh:
                    for line in fh:
                        if line.lower().startswith("model name"):
                            info["cpu_model"] = line.split(":", 1)[1].strip()
                            break
            except Exception:
                pass
        return info

    # --------------------------------------------------- installed apps
    def installed_software(self, filter_text: str = "",
                           limit: int = 60) -> List[Dict[str, Any]]:
        apps: List[Dict[str, Any]] = []
        if IS_WINDOWS:
            r = self.ps.run(
                "Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows"
                "\\CurrentVersion\\Uninstall\\*,"
                "HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows"
                "\\CurrentVersion\\Uninstall\\* -ErrorAction SilentlyContinue "
                "| Where-Object {$_.DisplayName} | "
                "Select-Object DisplayName,DisplayVersion,Publisher | "
                "ConvertTo-Json -Compress")
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    data = _json.loads(r["stdout"])
                    if isinstance(data, dict):
                        data = [data]
                    for a in data:
                        name = a.get("DisplayName") or ""
                        if filter_text and filter_text.lower() not in \
                                name.lower():
                            continue
                        apps.append({"name": name,
                                     "version": a.get("DisplayVersion", ""),
                                     "publisher": a.get("Publisher", "")})
                except Exception:
                    pass
        else:
            # dpkg / rpm / brew best effort
            for cmd, parse in (
                (["dpkg-query", "-W", "-f=${Package}\\t${Version}\\n"],
                 lambda l: l.split("\t")),
                (["rpm", "-qa", "--qf", "%{NAME}\\t%{VERSION}\\n"],
                 lambda l: l.split("\t")),
                (["brew", "list", "--versions"],
                 lambda l: l.split()[:2]),
            ):
                if shutil.which(cmd[0]):
                    try:
                        out = subprocess.run(cmd, capture_output=True,
                                             text=True, timeout=30)
                        for line in out.stdout.splitlines()[:500]:
                            parts = parse(line)
                            if len(parts) >= 1:
                                name = parts[0]
                                if filter_text and filter_text.lower() not in \
                                        name.lower():
                                    continue
                                apps.append({
                                    "name": name,
                                    "version": parts[1] if len(parts) > 1 else "",
                                    "publisher": ""})
                        break
                    except Exception:
                        continue
        return apps[:limit]

    # ----------------------------------------------------------- startup
    def startup(self) -> List[Dict[str, Any]]:
        from ultroncli.modules.system_fix import startup_items
        return startup_items()

    # ---------------------------------------------------------- services
    def services(self, filter_text: str = "",
                 limit: int = 40) -> List[Dict[str, Any]]:
        if IS_WINDOWS:
            r = self.ps.run(
                "Get-Service | "
                f"Select-Object -First 200 Name,Status,StartType | "
                "ConvertTo-Json -Compress")
            out = []
            if r.get("ok") and r.get("stdout"):
                import json as _json
                try:
                    data = _json.loads(r["stdout"])
                    if isinstance(data, dict):
                        data = [data]
                    for s in data:
                        name = s.get("Name", "")
                        if filter_text and filter_text.lower() not in \
                                name.lower():
                            continue
                        out.append({"name": name,
                                    "status": str(s.get("Status", "")),
                                    "start": str(s.get("StartType", ""))})
                except Exception:
                    pass
            return out[:limit]
        if shutil.which("systemctl"):
            try:
                out = subprocess.run(
                    ["systemctl", "list-units", "--type=service",
                     "--no-pager", "--no-legend"],
                    capture_output=True, text=True, timeout=15)
                rows = []
                for line in out.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 4:
                        name = parts[0]
                        if filter_text and filter_text.lower() not in \
                                name.lower():
                            continue
                        rows.append({"name": name, "status": parts[2],
                                    "start": ""})
                return rows[:limit]
            except Exception:
                return []
        return []

    def manage_service(self, name: str, action: str, confirm: bool = False
                       ) -> Dict[str, Any]:
        """start/stop/restart a service - Level 2 (needs approval)."""
        if action not in ("start", "stop", "restart"):
            return {"ok": False, "error": "action must be start/stop/restart"}
        if not confirm:
            return {"ok": False, "needs_approval": True,
                    "action": "pc_service_manage",
                    "error": (f"Service {action} on '{name}' can break "
                              f"system behaviour - ask the user, then "
                              f"re-run with confirm=true.")}
        if not IS_WINDOWS:
            return {"ok": False, "error": "service management uses "
                    "sc.exe/PowerShell (Windows) - not available here."}
        r = self.ps.run(
            f"if (Get-Service -Name '{name}' -ErrorAction SilentlyContinue) "
            f"{{ {action}-Service -Name '{name}' -Force; 'OK' }} "
            f"else {{ 'NOT_FOUND'; exit 1 }}", elevated=False)
        ok = r.get("ok") and "OK" in (r.get("stdout") or "")
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_service_manage",
                               {"service": name, "action": action},
                               "approved", (r.get("stdout") or "")[:200], ok)
        return {"ok": ok, "service": name, "action": action,
                "output": (r.get("stdout") or r.get("stderr") or "")[:500]}

    # ------------------------------------------------------------- logs
    def event_logs(self, limit: int = 20, level: str = "error"
                   ) -> Dict[str, Any]:
        if not IS_WINDOWS:
            # journalctl fallback
            if shutil.which("journalctl"):
                try:
                    out = subprocess.run(
                        ["journalctl", "-p", "err", "-n", str(limit),
                         "--no-pager"], capture_output=True, text=True,
                        timeout=15)
                    return {"ok": True, "source": "journalctl",
                            "entries": out.stdout.splitlines()[-limit:]}
                except Exception as e:
                    return {"ok": False, "error": str(e)}
            return {"ok": False, "error": "Windows Event Log unavailable "
                    "on this OS and journalctl not found."}
        lvl = {"error": 2, "warning": 3, "critical": 1}.get(level.lower(), 2)
        r = self.ps.run(
            f"Get-WinEvent -FilterHashtable @{{LogName='Application';"
            f"Level={lvl}}} -MaxEvents {limit} | "
            "ForEach-Object { $_.TimeCreated.ToString('s')+' | '+"
            "$_.ProviderName+' | '+$_.Message.Substring(0,"
            "[Math]::Min(160,$_.Message.Length)) }")
        entries = [l for l in (r.get("stdout") or "").splitlines() if l]
        return {"ok": r.get("ok", False), "source": "eventlog",
                "entries": entries[:limit],
                "error": r.get("stderr", "")[:200] if not r.get("ok") else ""}

    # ------------------------------------------------------- diagnostics
    def diagnose(self) -> Dict[str, Any]:
        """Bottleneck report: CPU, RAM, disk pressure, top consumers."""
        cpu = self.cpu_percent()
        mem = self.memory()
        disks = self.disks()
        procs = self.processes(12)
        issues: List[str] = []
        if cpu is not None and cpu > 90:
            issues.append(f"CPU pegged at {cpu}%")
        if mem.get("ok") and mem.get("used_percent", 0) > 90:
            issues.append(f"RAM {mem['used_percent']}% used "
                          f"({mem.get('free_gb')} GB free)")
        for d in disks:
            if d.get("free_percent", 100) < 10:
                issues.append(f"Low disk on {d['drive']}: "
                              f"{d['free_gb']} GB free")
        net = self.network()
        if not net.get("internet"):
            issues.append("No internet connectivity")
        top = procs[0] if procs else None
        if top and (top.get("mem_mb") or 0) > 1500:
            issues.append(f"Top memory consumer: {top['name']} "
                          f"({top['mem_mb']} MB)")
        return {"ok": True, "cpu_percent": cpu, "memory": mem,
                "disks": disks, "top_processes": procs[:8],
                "network": {"internet": net.get("internet"),
                            "latency_ms": net.get("latency_ms")},
                "issues": issues or ["No critical bottlenecks detected."],
                "healthy": not issues}

    def report(self) -> str:
        """Markdown system report (for the agent / user)."""
        d = self.diagnose()
        ver = self.windows_version()
        hw = self.hardware()
        lines = [f"# System report", "",
                 f"- OS: {ver.get('system')} {ver.get('release')} "
                 f"({ver.get('machine')})",
                 f"- CPU: {hw.get('cpu_model') or hw.get('processor')} "
                 f"x{hw.get('cpu_count')}",
                 f"- CPU usage: {d.get('cpu_percent')}%"]
        mem = d.get("memory") or {}
        if mem.get("ok"):
            lines.append(f"- RAM: {mem.get('used_gb')} / "
                         f"{mem.get('total_gb')} GB used "
                         f"({mem.get('used_percent')}%)")
        lines.append("")
        lines.append("## Disks")
        for disk in d.get("disks", []):
            lines.append(f"- {disk['drive']} {disk['free_gb']} GB free / "
                         f"{disk['total_gb']} GB ({disk['free_percent']}%)")
        lines.append("")
        lines.append("## Top processes")
        for p in d.get("top_processes", [])[:6]:
            lines.append(f"- {p['name']} (pid {p['pid']}) "
                         f"{p.get('mem_mb')} MB")
        lines.append("")
        lines.append("## Network")
        net = d.get("network", {})
        lines.append(f"- Internet: "
                     f"{'yes' if net.get('internet') else 'NO'} "
                     f"({net.get('latency_ms', '?')} ms to 1.1.1.1)")
        lines.append("")
        lines.append("## Issues")
        for i in d.get("issues", []):
            lines.append(f"- {i}")
        return "\n".join(lines)


def _disk_row(drive: str, u) -> Dict[str, Any]:
    return {"drive": drive,
            "total_gb": round(u.total / 2**30, 1),
            "used_gb": round(u.used / 2**30, 1),
            "free_gb": round(u.free / 2**30, 1),
            "free_percent": round(100 * u.free / u.total, 1)}


def _resolv_conf() -> List[str]:
    try:
        with open("/etc/resolv.conf") as fh:
            return [line.split()[1] for line in fh
                    if line.startswith("nameserver")]
    except Exception:
        return []
