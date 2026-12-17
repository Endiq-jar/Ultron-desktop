#!/usr/bin/env python3
"""ULTRONLLM — An extensible AI desktop intelligence system for Windows.

Main entry point. Performs lightweight Python compatibility and dependency checks,
enables high-DPI scaling on Windows 10/11, configures redacted logging, and launches
the desktop application.
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

# Ensure package root is on sys.path regardless of invocation directory
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _check_python_version() -> None:
    if sys.version_info < (3, 11):
        print(
            f"[ULTRONLLM] Python 3.11+ is required (3.13+ recommended). "
            f"Detected Python {sys.version.split()[0]}.",
            file=sys.stderr,
        )
        sys.exit(1)


def _check_required_dependencies() -> None:
    missing: list[str] = []
    for mod, pkg in (("requests", "requests"), ("tkinter", "python-tk / tkinter")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        print(
            "[ULTRONLLM] Missing required dependencies: " + ", ".join(missing) + "\n"
            "Run 'run.bat' on Windows or 'pip install -r requirements.txt' to install them.",
            file=sys.stderr,
        )
        sys.exit(1)


def _enable_windows_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _load_dotenv_if_present() -> None:
    """Optionally load environment variables from .env or data/.env (without logging values)."""
    import os

    for env_path in (ROOT_DIR / ".env", ROOT_DIR / "data" / ".env"):
        if not env_path.is_file():
            continue
        try:
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        except OSError:
            pass


def main() -> int:
    _check_python_version()
    if sys.argv[1:2] in (["--notify-reminder"], ["--check-watch"]) and len(sys.argv) in (3, 5):
        if len(sys.argv) == 5 and sys.argv[3] != "--data-dir":
            return 2
        try:
            from ultron.productivity import (
                deliver_scheduled_reminder,
                deliver_scheduled_watch,
            )

            handler = deliver_scheduled_reminder if sys.argv[1] == "--notify-reminder" else deliver_scheduled_watch
            return 0 if handler(sys.argv[2], data_dir=sys.argv[4] if len(sys.argv) == 5 else None) else 1
        except Exception:
            return 1
    _check_required_dependencies()
    _enable_windows_dpi_awareness()
    _load_dotenv_if_present()

    from ultron.runtime import migrate_legacy_data

    migrate_legacy_data()

    from ultron.logger import get_logger, setup_logging

    setup_logging()
    logger = get_logger("main")

    try:
        from ultron.app import launch_app

        return launch_app()
    except KeyboardInterrupt:
        logger.info("ULTRONLLM interrupted by user.")
        return 0
    except Exception as exc:
        logger.exception("Fatal error launching ULTRONLLM.")
        try:
            import tkinter as tk
            from tkinter import messagebox

            tmp = tk.Tk()
            tmp.withdraw()
            messagebox.showerror(
                "ULTRONLLM Startup Error",
                f"ULTRONLLM failed to start:\n\n{exc}\n\nCheck data/logs/ultron.log for details.",
            )
            tmp.destroy()
        except Exception:
            print(f"[ULTRONLLM] Fatal startup error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
