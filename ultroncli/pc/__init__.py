"""UltronCLI PC automation package (Windows-first, honest elsewhere).

Real implementations only: Windows code uses ctypes/PowerShell/Win32 APIs;
cross-platform parts (files, planner, permissions, history, monitors)
work everywhere. Every non-Windows call raises ``PlatformError`` with an
actual explanation - never a fake success.
"""

from ultroncli.pc.permissions import PermissionManager  # noqa: F401
from ultroncli.pc.history import ActionHistory  # noqa: F401


class PlatformError(RuntimeError):
    """Feature requires another OS / missing optional dependency."""


def is_windows() -> bool:
    import platform
    return platform.system() == "Windows"
