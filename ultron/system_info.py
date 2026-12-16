"""System metrics collector using psutil with full native Win32 ctypes fallbacks.

On Windows builds without a prebuilt ``psutil`` wheel (e.g., 32-bit Python 3.14),
ULTRON collects real CPU %, RAM, Battery, and Drive metrics directly through
``kernel32.dll`` with zero external dependencies or compilers required.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import string
import sys
import time
from dataclasses import dataclass, field

try:
    import psutil  # type: ignore[import-not-found]

    HAS_PSUTIL = True
except ImportError:
    psutil = None  # type: ignore[assignment]
    HAS_PSUTIL = False


@dataclass
class DiskMetric:
    mount: str
    total_gb: float
    used_gb: float
    free_gb: float
    percent: float


@dataclass
class SystemSnapshot:
    os_name: str
    os_version: str
    architecture: str
    hostname: str
    python_version: str
    cpu_percent: float | None
    cpu_count: int
    ram_total_gb: float | None
    ram_used_gb: float | None
    ram_available_gb: float | None
    ram_percent: float | None
    disks: list[DiskMetric] = field(default_factory=list)
    network_connected: bool = False
    local_ip: str = "Unavailable"
    battery_percent: float | None = None
    battery_plugged: bool | None = None
    using_psutil: bool = HAS_PSUTIL
    backend_label: str = "psutil (full)" if HAS_PSUTIL else "stdlib fallback"
    notes: list[str] = field(default_factory=list)


def _format_gb(num_bytes: int | float) -> float:
    return round(float(num_bytes) / (1024 ** 3), 2)


def _get_local_ip_and_network() -> tuple[bool, str]:
    """Check local interface IP cleanly without sending external payload data."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.8)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return True, ip
        finally:
            sock.close()
    except OSError:
        pass

    try:
        host_ip = socket.gethostbyname(socket.gethostname())
        if host_ip and not host_ip.startswith("127."):
            return True, host_ip
        return False, host_ip or "127.0.0.1"
    except OSError:
        return False, "Offline / Unavailable"


# ---------------------------------------------------------------------------
# Zero-dependency Native Win32 Fallbacks (works on 32-bit & 64-bit Windows)
# ---------------------------------------------------------------------------
def _win32_memory_fallback() -> tuple[float | None, float | None, float | None, float | None]:
    if sys.platform != "win32":
        return None, None, None, None
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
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
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None, None, None, None
        total = int(stat.ullTotalPhys)
        avail = int(stat.ullAvailPhys)
        used = max(0, total - avail)
        pct = float(stat.dwMemoryLoad)
        return _format_gb(total), _format_gb(used), _format_gb(avail), pct
    except Exception:
        return None, None, None, None


def _win32_cpu_percent_fallback(interval: float = 0.15) -> float | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        def _ft_to_int(ft: FILETIME) -> int:
            return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

        idle1, kernel1, user1 = FILETIME(), FILETIME(), FILETIME()
        idle2, kernel2, user2 = FILETIME(), FILETIME(), FILETIME()
        k32 = ctypes.windll.kernel32
        if not k32.GetSystemTimes(ctypes.byref(idle1), ctypes.byref(kernel1), ctypes.byref(user1)):
            return None
        time.sleep(interval)
        if not k32.GetSystemTimes(ctypes.byref(idle2), ctypes.byref(kernel2), ctypes.byref(user2)):
            return None

        idle_delta = _ft_to_int(idle2) - _ft_to_int(idle1)
        kernel_delta = _ft_to_int(kernel2) - _ft_to_int(kernel1)
        user_delta = _ft_to_int(user2) - _ft_to_int(user1)
        total_delta = kernel_delta + user_delta
        if total_delta <= 0:
            return 0.0
        # On Windows, kernel time includes idle time
        busy = max(0, total_delta - idle_delta)
        return round(min(100.0, (busy / total_delta) * 100.0), 1)
    except Exception:
        return None


def _win32_battery_fallback() -> tuple[float | None, bool | None]:
    if sys.platform != "win32":
        return None, None
    try:
        import ctypes
        from ctypes import wintypes

        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_ubyte),
                ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD),
            ]

        sps = SYSTEM_POWER_STATUS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
            return None, None
        # BatteryFlag 128 = no system battery; 255 = unknown
        if sps.BatteryFlag & 128 or sps.BatteryLifePercent == 255:
            return None, None
        plugged = True if sps.ACLineStatus == 1 else (False if sps.ACLineStatus == 0 else None)
        return round(float(sps.BatteryLifePercent), 1), plugged
    except Exception:
        return None, None


def _win32_drives_fallback() -> list[DiskMetric]:
    disks: list[DiskMetric] = []
    if sys.platform != "win32":
        return disks
    try:
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for idx, letter in enumerate(string.ascii_uppercase):
            if not (mask & (1 << idx)):
                continue
            mount = f"{letter}:\\"
            try:
                # Skip optical/empty removable drives (DRIVE_CDROM=5, DRIVE_UNKNOWN=0)
                drive_type = ctypes.windll.kernel32.GetDriveTypeW(mount)
                if drive_type in (0, 1, 5):
                    continue
                du = shutil.disk_usage(mount)
                if du.total <= 0:
                    continue
                pct = round((du.used / du.total) * 100.0, 1)
                disks.append(
                    DiskMetric(
                        mount=mount,
                        total_gb=_format_gb(du.total),
                        used_gb=_format_gb(du.used),
                        free_gb=_format_gb(du.free),
                        percent=pct,
                    )
                )
            except (PermissionError, OSError):
                continue
    except Exception:
        pass
    return disks


def _collect_disks(notes: list[str]) -> list[DiskMetric]:
    disks: list[DiskMetric] = []
    if HAS_PSUTIL and psutil is not None:
        seen_mounts: set[str] = set()
        try:
            for part in psutil.disk_partitions(all=False):
                if part.mountpoint in seen_mounts:
                    continue
                if sys.platform == "win32" and "cdrom" in (part.opts or "").lower():
                    continue
                if sys.platform != "win32" and (
                    part.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay")
                    or part.mountpoint.startswith(("/proc", "/sys", "/dev", "/run"))
                ):
                    continue
                try:
                    usage = psutil.disk_usage(part.mountpoint)
                    seen_mounts.add(part.mountpoint)
                    disks.append(
                        DiskMetric(
                            mount=part.mountpoint,
                            total_gb=_format_gb(usage.total),
                            used_gb=_format_gb(usage.used),
                            free_gb=_format_gb(usage.free),
                            percent=float(usage.percent),
                        )
                    )
                except (PermissionError, OSError):
                    continue
        except Exception as exc:
            notes.append(f"Disk partition enumeration partial: {exc}")

    if not disks and sys.platform == "win32":
        disks = _win32_drives_fallback()

    if not disks:
        fallback_mount = os.environ.get("SystemDrive", "C:\\") if sys.platform == "win32" else "/"
        if sys.platform == "win32" and not fallback_mount.endswith("\\"):
            fallback_mount += "\\"
        try:
            du = shutil.disk_usage(fallback_mount)
            pct = (du.used / du.total * 100.0) if du.total > 0 else 0.0
            disks.append(
                DiskMetric(
                    mount=fallback_mount,
                    total_gb=_format_gb(du.total),
                    used_gb=_format_gb(du.used),
                    free_gb=_format_gb(du.free),
                    percent=round(pct, 1),
                )
            )
        except OSError as exc:
            notes.append(f"Disk usage unavailable: {exc}")

    return disks


def _collect_memory_posix_fallback() -> tuple[float | None, float | None, float | None, float | None]:
    if sys.platform == "win32":
        return None, None, None, None
    try:
        meminfo: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                parts = line.split(":")
                if len(parts) == 2:
                    val_kb = int(parts[1].strip().split()[0])
                    meminfo[parts[0].strip()] = val_kb * 1024
        total = meminfo.get("MemTotal")
        avail = meminfo.get("MemAvailable", meminfo.get("MemFree"))
        if total and avail is not None:
            used = total - avail
            pct = round((used / total) * 100.0, 1)
            return _format_gb(total), _format_gb(used), _format_gb(avail), pct
    except (OSError, ValueError):
        pass
    return None, None, None, None


def collect_system_snapshot() -> SystemSnapshot:
    """Gather a complete point-in-time snapshot of system health and identity."""
    notes: list[str] = []

    if sys.platform == "win32":
        win_ver = platform.version()
        release = platform.release()
        try:
            build = int(win_ver.split(".")[-1])
            os_name = "Windows 11" if build >= 22000 else f"Windows {release}"
        except (ValueError, IndexError):
            os_name = f"Windows {release}"
        os_version = f"{os_name} (Build {win_ver})"
    else:
        os_name = platform.system()
        os_version = f"{platform.system()} {platform.release()}"

    hostname = socket.gethostname() or "Unknown"
    arch = platform.machine() or "Unknown"
    py_ver = platform.python_version()
    cpu_count = os.cpu_count() or 1

    cpu_percent: float | None = None
    ram_total = ram_used = ram_avail = ram_percent = None
    battery_percent: float | None = None
    battery_plugged: bool | None = None
    backend_label = "psutil (full)"

    if HAS_PSUTIL and psutil is not None:
        try:
            cpu_percent = float(psutil.cpu_percent(interval=0.15))
        except Exception as exc:
            notes.append(f"CPU usage unavailable: {exc}")

        try:
            vm = psutil.virtual_memory()
            ram_total = _format_gb(vm.total)
            ram_used = _format_gb(vm.used)
            ram_avail = _format_gb(vm.available)
            ram_percent = float(vm.percent)
        except Exception as exc:
            notes.append(f"RAM metrics unavailable: {exc}")

        try:
            batt = psutil.sensors_battery()
            if batt is not None:
                battery_percent = round(float(batt.percent), 1)
                battery_plugged = bool(batt.power_plugged)
        except Exception:
            pass
    elif sys.platform == "win32":
        backend_label = "Win32 native API (kernel32)"
        cpu_percent = _win32_cpu_percent_fallback()
        ram_total, ram_used, ram_avail, ram_percent = _win32_memory_fallback()
        battery_percent, battery_plugged = _win32_battery_fallback()
    else:
        backend_label = "stdlib fallback"
        notes.append("psutil is not installed; CPU and battery metrics use limited fallback mode.")
        ram_total, ram_used, ram_avail, ram_percent = _collect_memory_posix_fallback()

    disks = _collect_disks(notes)
    net_ok, local_ip = _get_local_ip_and_network()

    return SystemSnapshot(
        os_name=os_name,
        os_version=os_version,
        architecture=arch,
        hostname=hostname,
        python_version=py_ver,
        cpu_percent=cpu_percent,
        cpu_count=cpu_count,
        ram_total_gb=ram_total,
        ram_used_gb=ram_used,
        ram_available_gb=ram_avail,
        ram_percent=ram_percent,
        disks=disks,
        network_connected=net_ok,
        local_ip=local_ip,
        battery_percent=battery_percent,
        battery_plugged=battery_plugged,
        using_psutil=HAS_PSUTIL,
        backend_label=backend_label,
        notes=notes,
    )


def format_snapshot_summary(snap: SystemSnapshot) -> str:
    """Format a clean human-readable PC Status report."""
    lines = [
        f"OS: {snap.os_version} ({snap.architecture})",
        f"Hostname: {snap.hostname}",
        f"CPU Usage: {f'{snap.cpu_percent:.1f}%' if snap.cpu_percent is not None else 'Unavailable'} ({snap.cpu_count} logical cores)",
    ]
    if snap.ram_total_gb is not None and snap.ram_percent is not None:
        lines.append(
            f"RAM: {snap.ram_used_gb:.2f} GB / {snap.ram_total_gb:.2f} GB used "
            f"({snap.ram_percent:.1f}%) — {snap.ram_available_gb:.2f} GB available"
        )
    else:
        lines.append("RAM: Unavailable (install psutil for full metrics)")

    if snap.disks:
        for d in snap.disks:
            lines.append(
                f"Disk {d.mount}: {d.used_gb:.1f} GB / {d.total_gb:.1f} GB used "
                f"({d.percent:.1f}%) — {d.free_gb:.1f} GB free"
            )
    else:
        lines.append("Disk: Unavailable")

    net_status = "Connected" if snap.network_connected else "Offline / Limited"
    lines.append(f"Network: {net_status} (Local IP: {snap.local_ip})")

    if snap.battery_percent is not None:
        state = "Plugged in" if snap.battery_plugged else "On battery"
        lines.append(f"Battery: {snap.battery_percent:.0f}% ({state})")
    else:
        lines.append("Battery: Not detected (AC / Desktop)")

    return "\n".join(lines)
