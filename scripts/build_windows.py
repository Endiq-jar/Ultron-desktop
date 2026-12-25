#!/usr/bin/env python3
"""Build UltronCLI Windows executables with PyInstaller.

  python scripts/build_windows.py --arch x64    # 64-bit single-file exe
  python scripts/build_windows.py --arch x86    # 32-bit single-file exe
  python scripts/build_windows.py --arch x32    # 32-bit portable (onefolder) zip
  python scripts/build_windows.py --arch arm64  # Windows on Arm single-file exe
  python scripts/build_windows.py --arch all    # x64 + x86 + x32

Artifact naming (what the CI uploads):
  dist/UltronCLI-x64.exe
  dist/UltronCLI-x86.exe
  dist/UltronCLI-arm64.exe
  dist/UltronCLI-x32-portable.zip   (folder build, no single-file unpack delay)

Run on Windows with the matching Python architecture:
  x64   -> x64 Python (64-bit)
  x86   -> x86 Python (32-bit)
  x32   -> x86 Python (32-bit)
  arm64 -> native ARM64 Python on a Snapdragon/ARM Windows machine
           (CI uses the windows-11-arm runner). PyInstaller cannot
           cross-compile, so arm64 is never part of --arch all.
"""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build" / "pyi"


def _arch_python_bits() -> int:
    return struct_calcsize()


def struct_calcsize() -> int:
    import struct
    return struct.calcsize("P") * 8


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("Installing pyinstaller...")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--upgrade", "pyinstaller"])


def expected_bits(arch: str) -> int:
    """Pointer width the target architecture needs."""
    return 64 if arch in ("x64", "arm64") else 32


def machine_is_arm() -> bool:
    machine = platform.machine().lower()
    return machine in ("arm64", "aarch64")


def build_one(arch: str, onefile: bool) -> Path:
    bits = struct_calcsize()
    want = expected_bits(arch)
    if bits != want:
        print(f"WARNING: running on {bits}-bit Python but arch={arch} wants "
              f"{want}-bit. Use the matching interpreter (CI does this via "
              f"actions/setup-python architecture).", file=sys.stderr)
    if arch == "arm64" and not machine_is_arm():
        print("WARNING: arch=arm64 but this machine is "
              f"{platform.machine()} - PyInstaller does not cross-compile, "
              "so the exe will be built for the host CPU instead.",
              file=sys.stderr)

    name = "UltronCLI"
    entry = ROOT / "ultroncli" / "__main__.py"
    if not entry.is_file():
        raise SystemExit(f"entry not found: {entry}")

    static = ROOT / "ultroncli" / "server" / "static"
    datas = []
    if static.is_dir():
        datas.append((str(static), "ultroncli/server/static"))
    # bundle repo config + personas so the exe behaves like the source app
    configs = ROOT / "configs" / "ultroncli"
    if configs.is_dir():
        datas.append((str(configs), "configs/ultroncli"))
    # bundle pre-learned skills so fresh installs already have them
    bundled_skills = ROOT / "ultroncli" / "skills" / "bundled"
    if bundled_skills.is_dir():
        datas.append((str(bundled_skills), "ultroncli/skills/bundled"))

    out_name = f"UltronCLI-{arch}" + ("" if onefile else "-portable")
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--name", out_name,
        "--paths", str(ROOT),
        "--distpath", str(DIST),
        "--workpath", str(BUILD),
        "--specpath", str(BUILD),
    ]
    # optional dependency: bundling it makes the frozen app drive Playwright
    # itself; when it is absent (or has no wheel for this CPU) we simply rely
    # on the browser Ultron already launches
    try:
        import playwright  # noqa: F401
        cmd += ["--collect-all", "playwright"]
    except Exception:
        print("  playwright not installed - building without it")
    # app/launcher icon (kawaii Ultron robot - see static/icons/CREDITS.md)
    icon = ROOT / "ultroncli" / "server" / "static" / "icons" / "logo.ico"
    if icon.is_file():
        cmd += ["--icon", str(icon)]
    if onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")
    if datas:
        for src, dst in datas:
            cmd += ["--add-data", f"{src}{_sep()}{dst}"]
    # hidden imports used lazily inside modules
    cmd += [
        "--hidden-import", "tomllib",
        "--hidden-import", "winreg",
        str(entry),
    ]

    print(f"\n=== Building {out_name} "
          f"({'onefile' if onefile else 'onedir'}) on "
          f"{platform.platform()} ({bits}-bit Python) ===")
    subprocess.check_call(cmd, cwd=str(ROOT))
    return DIST / out_name


def _sep() -> str:
    return ";" if platform.system() == "Windows" else ":"


def package(arch: str, onefile: bool) -> Path:
    if onefile:
        exe = DIST / f"UltronCLI-{arch}.exe"
        if not exe.is_file():
            raise SystemExit(f"expected artifact missing: {exe}")
        print(f"OK -> {exe} ({exe.stat().st_size // 1024} KB)")
        return exe
    folder = DIST / f"UltronCLI-{arch}-portable"
    if not folder.is_dir():
        raise SystemExit(f"expected folder missing: {folder}")
    # add a launcher bat for portable users
    exe_name = f"UltronCLI-{arch}-portable.exe"
    (folder / "UltronCLI.bat").write_text(
        "@echo off\r\n"
        "cd /d \"%~dp0\"\r\n"
        f"{exe_name} %*\r\n",
        encoding="utf-8")
    zpath = DIST / f"UltronCLI-{arch}-portable.zip"
    if zpath.exists():
        zpath.unlink()
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                zf.write(f, f.relative_to(folder))
    shutil.rmtree(folder, ignore_errors=True)
    print(f"OK -> {zpath} ({zpath.stat().st_size // 1024} KB)")
    return zpath


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arch",
                    choices=["x64", "x86", "x32", "arm64", "all"],
                    default="x64")
    ap.add_argument("--onefile", dest="onefile", action="store_true",
                    default=None, help="force single-file")
    ap.add_argument("--onedir", dest="onefile", action="store_false",
                    default=None, help="force folder build")
    ap.add_argument("--skip-package", action="store_true")
    args = ap.parse_args()

    ensure_pyinstaller()

    # arm64 is never part of "all": it needs native ARM hardware
    arches = ["x64", "x86", "x32"] if args.arch == "all" else [args.arch]
    artifacts = []
    for arch in arches:
        # default modes: x64/x86 single-file, x32 portable folder
        onefile = True if args.onefile is None else args.onefile
        if args.onefile is None and arch == "x32":
            onefile = False
        build_one(arch, onefile)
        if not args.skip_package:
            artifacts.append(package(arch, onefile))

    print("\nArtifacts:")
    for a in artifacts:
        print(f"  {a}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
