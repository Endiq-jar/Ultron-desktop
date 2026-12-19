"""OCRManager - local screen-text recognition (Part 10).

Backends (tried in order, honest errors when none available):
  1. pytesseract + tesseract binary   (pip install pytesseract; needs tesseract-ocr)
  2. Windows: PowerShell + System.Windows.Media OCR (WinRT) - no extra install
  3. none -> clear install instructions (never fake text)
"""

from __future__ import annotations

import platform
import shutil
from typing import Any, Dict, List, Optional

from ultroncli.pc import PlatformError, is_windows

IS_WINDOWS = is_windows()

try:
    import pytesseract  # type: ignore
    from PIL import Image  # type: ignore
    HAVE_TESSERACT = True
except Exception:
    pytesseract = None  # type: ignore
    Image = None  # type: ignore
    HAVE_TESSERACT = False


class OCRManager:
    def backend(self) -> str:
        if HAVE_TESSERACT and (shutil.which("tesseract") or
                               _tesseract_on_windows()):
            return "pytesseract"
        if IS_WINDOWS and _winrt_ocr_available():
            return "windows-ocr"
        return "none"

    def available(self) -> Dict[str, Any]:
        b = self.backend()
        return {
            "backend": b,
            "available": b != "none",
            "pytesseract_installed": HAVE_TESSERACT,
            "tesseract_binary": bool(shutil.which("tesseract") or
                                     _tesseract_on_windows()),
            "note": ("" if b != "none" else
                     "OCR unavailable. Install one of: "
                     "(1) pip install pytesseract + install Tesseract-OCR "
                     "(https://github.com/tesseract-ocr/tesseract), "
                     "(2) on Windows the built-in OCR engine is used when "
                     "PowerShell WinRT bindings work."),
        }

    def image_to_text(self, image_path: str) -> Dict[str, Any]:
        b = self.backend()
        if b == "pytesseract":
            try:
                img = Image.open(image_path)
                text = pytesseract.image_to_string(img)
                return {"ok": True, "backend": "pytesseract",
                        "text": text.strip(), "chars": len(text.strip())}
            except Exception as e:
                return {"ok": False, "backend": "pytesseract",
                        "error": f"OCR failed: {e}"}
        if b == "windows-ocr":
            return _winrt_ocr(image_path)
        return {"ok": False, "error":
                self.available()["note"]}

    def screen_text(self, image_path: str) -> Dict[str, Any]:
        """Convenience: OCR a screenshot file."""
        return self.image_to_text(image_path)


def _tesseract_on_windows() -> bool:
    if not IS_WINDOWS:
        return False
    import os
    for root in (r"C:\Program Files\Tesseract-OCR",
                 r"C:\Program Files (x86)\Tesseract-OCR"):
        if os.path.isfile(os.path.join(root, "tesseract.exe")):
            return True
    return False


def _winrt_ocr_available() -> bool:
    if not IS_WINDOWS:
        return False
    from ultroncli.pc.powershell import find_powershell
    return find_powershell() is not None


def _winrt_ocr(image_path: str) -> Dict[str, Any]:
    """Windows built-in OCR through PowerShell WinRT bindings."""
    import base64
    import json as _json
    from ultroncli.pc.powershell import PowerShellExecutor

    # PowerShell script: load image via WinRT OCR on the file bytes
    script = f"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$path = '{image_path.replace("'", "''")}'
$bytes = [IO.File]::ReadAllBytes($path)
$stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
$writer = [Windows.Storage.Streams.DataWriter]::new($stream)
$writer.WriteBytes($bytes)
$writer.StoreAsync().Wait()
$stream.Seek(0)
$decoder = [Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream).GetAwaiter().GetResult()
$bitmap = $decoder.GetSoftwareBitmapAsync().GetAwaiter().GetResult()
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {{ Write-Output 'OCR_ENGINE_NULL'; exit 1 }}
$result = $engine.RecognizeAsync($bitmap).GetAwaiter().GetResult()
Write-Output $result.Text
"""
    ps = PowerShellExecutor()
    r = ps.run(script, timeout=60)
    if r.get("ok") and r.get("stdout") and "OCR_ENGINE_NULL" not in r["stdout"]:
        text = r["stdout"].strip()
        return {"ok": True, "backend": "windows-ocr", "text": text,
                "chars": len(text)}
    return {"ok": False, "backend": "windows-ocr",
            "error": "Windows OCR engine unavailable: " +
                     (r.get("stderr") or r.get("error") or "unknown")[:300]}
