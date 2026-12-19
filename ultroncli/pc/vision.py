"""ScreenVision - capture the desktop, understand it, verify actions
(Part 10).

Capture engines:
  * mss (fast, cross-platform) when installed
  * PIL ImageGrab (Windows built-in)
  * Windows: PowerShell .NET CopyFromScreen (zero extra deps)

Understanding:
  * local OCR (OCRManager) for straightforward text reads - no API cost
  * Gemini vision (or any CAP_VISION model) for "what's on screen",
    button recognition, success verification - via AIProviderManager
    multimodal messages (base64 data URL).
"""

from __future__ import annotations

import base64
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, now_stamp, udata_path
from ultroncli.pc import PlatformError, is_windows
from ultroncli.pc.ocr import OCRManager

IS_WINDOWS = is_windows()

try:
    import mss  # type: ignore
    HAVE_MSS = True
except Exception:
    mss = None  # type: ignore
    HAVE_MSS = False

try:
    from PIL import ImageGrab, Image  # type: ignore
    HAVE_PIL = True
except Exception:
    ImageGrab = None  # type: ignore
    Image = None  # type: ignore
    HAVE_PIL = False


class ScreenVision:
    def __init__(self):
        self.ocr = OCRManager()

    # ------------------------------------------------------------ capture
    def engine(self) -> str:
        cfg_engine = get_config().get("pc", {}).get("vision", {}) \
            .get("capture_engine", "auto")
        if cfg_engine in ("mss", "pil"):
            return cfg_engine
        if HAVE_MSS:
            return "mss"
        if HAVE_PIL and IS_WINDOWS:
            return "pil"
        if IS_WINDOWS:
            return "powershell"
        return "none"

    def available(self) -> Dict[str, Any]:
        eng = self.engine()
        return {
            "capture_engine": eng,
            "available": eng != "none",
            "mss": HAVE_MSS, "pillow": HAVE_PIL,
            "ocr": self.ocr.available(),
            "note": ("" if eng != "none" else
                     "Screen capture needs: pip install mss  (or Pillow "
                     "on Windows; PowerShell fallback ships with Windows)"),
        }

    def capture(self, region: Optional[List[int]] = None,
                tag: str = "shot") -> Dict[str, Any]:
        """Capture the desktop (or [x,y,w,h] region) -> PNG in UData/."""
        eng = self.engine()
        if eng == "none":
            return {"ok": False, "error": self.available()["note"]}
        out = udata_path("browser", f"{tag}-{now_stamp()}.png")
        try:
            if eng == "mss":
                with mss.mss() as sct:
                    if region:
                        mon = {"left": int(region[0]), "top": int(region[1]),
                               "width": int(region[2]), "height": int(region[3])}
                    else:
                        mon = sct.monitors[0]
                    img = sct.grab(mon)
                    mss.tools.to_png(img.rgb, img.size, output=str(out))
            elif eng == "pil":
                if region:
                    bbox = (int(region[0]), int(region[1]),
                            int(region[0] + region[2]),
                            int(region[1] + region[3]))
                    img = ImageGrab.grab(bbox=bbox, all_screens=True)
                else:
                    img = ImageGrab.grab(all_screens=True)
                img.save(str(out))
            elif eng == "powershell":
                return self._ps_capture(region, out)
            else:
                return {"ok": False, "error": "no capture engine"}
        except Exception as e:
            return {"ok": False, "error":
                    f"capture failed ({eng}): {e}. On headless systems a "
                    f"display is required."}
        from ultroncli.pc.history import ActionHistory
        ActionHistory().record("pc_screenshot", {"region": region,
                                                 "engine": eng},
                               "allow", str(out), True)
        return {"ok": True, "path": str(out), "engine": eng,
                "bytes": out.stat().st_size if out.exists() else 0}

    @staticmethod
    def _ps_capture(region: Optional[List[int]], out: Path) -> Dict[str, Any]:
        from ultroncli.pc.powershell import PowerShellExecutor
        ps = PowerShellExecutor()
        r = ps.run(
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
            f"$bmp=New-Object System.Drawing.Bitmap($b.Width,$b.Height);"
            "$g=[System.Drawing.Graphics]::FromImage($bmp);"
            "$g.CopyFromScreen($b.X,$b.Y,0,0,$bmp.Size);"
            f"$bmp.Save('{str(out).replace(chr(92), '/')}');"
            "$g.Dispose();$bmp.Dispose();'OK'", timeout=30)
        if r.get("ok") and out.exists():
            return {"ok": True, "path": str(out), "engine": "powershell",
                    "bytes": out.stat().st_size}
        return {"ok": False, "error":
                (r.get("stderr") or r.get("error") or "capture failed")[:300]}

    # -------------------------------------------------------- understand
    def read_text(self, path: Optional[str] = None,
                  region: Optional[List[int]] = None) -> Dict[str, Any]:
        """OCR the screen (or an image file) - local, no API cost."""
        if path is None:
            cap = self.capture(region, tag="ocr")
            if not cap.get("ok"):
                return cap
            path = cap["path"]
        return self.ocr.image_to_text(path)

    def describe(self, query: str = "Describe this screen. List visible "
                 "windows, buttons and text fields.",
                 path: Optional[str] = None,
                 region: Optional[List[int]] = None,
                 provider: str = "") -> Dict[str, Any]:
        """Send the screenshot to a vision-capable model (Gemini default).

        Falls back to local OCR text if no vision provider is configured,
        with an explicit note - never invents screen content.
        """
        if not get_config().get("pc", {}).get("vision", {}).get("enabled", True):
            return {"ok": False, "error": "Screen vision disabled in PC settings."}
        if path is None:
            cap = self.capture(region, tag="vision")
            if not cap.get("ok"):
                return cap
            path = cap["path"]
        try:
            with open(path, "rb") as fh:
                b64 = base64.b64encode(fh.read()).decode("ascii")
        except Exception as e:
            return {"ok": False, "error": f"cannot read image: {e}"}

        from ultroncli.ai.manager import get_manager
        from ultroncli.ai.base import ProviderError
        mgr = get_manager()
        # pick a vision-capable configured provider
        chosen = provider
        if not chosen:
            for name in mgr.provider_names():
                if "vision" in mgr.get(name).capabilities:
                    chosen = name
                    break
        if not chosen:
            ocr = self.read_text(path)
            return {"ok": False, "error":
                    "No vision-capable provider configured (Gemini "
                    "recommended). Local OCR result instead:",
                    "ocr_fallback": ocr}
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": query},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ],
        }]
        try:
            r = mgr.complete(messages, provider=chosen, capability="vision",
                             max_tokens=1500, timeout=60)
            from ultroncli.pc.history import ActionHistory
            ActionHistory().record("pc_vision", {"query": query[:100],
                                                 "provider": chosen},
                                   "allow", r.text[:200], True)
            return {"ok": True, "provider": chosen, "model": r.model,
                    "image": path, "description": r.text,
                    "latency_ms": r.latency_ms}
        except ProviderError as e:
            # vision provider failed -> local OCR so the agent still gets
            # real screen content
            ocr = self.read_text(path)
            return {"ok": False, "error": f"vision model failed: {e}",
                    "ocr_fallback": ocr}

    # ------------------------------------------------------ verify action
    def verify_changed(self, before_path: str, after_path: str
                       ) -> Dict[str, Any]:
        """Did the screen change after an action? (pixel diff, local)"""
        if not (HAVE_PIL or HAVE_MSS):
            return {"ok": False, "error": "pixel diff needs Pillow or mss"}
        try:
            if HAVE_PIL:
                a = Image.open(before_path).convert("L").resize((160, 90))
                b = Image.open(after_path).convert("L").resize((160, 90))
                pa, pb = list(a.getdata()), list(b.getdata())
                diff = sum(1 for x, y in zip(pa, pb) if abs(x - y) > 18)
                ratio = diff / len(pa)
            else:
                # crude byte-level compare as fallback
                da = Path(before_path).read_bytes()
                db = Path(after_path).read_bytes()
                ratio = 0.0 if da == db else 1.0
            return {"ok": True, "changed": ratio > 0.01,
                    "change_ratio": round(ratio, 4),
                    "interpretation": ("screen changed - action likely had "
                                       "an effect" if ratio > 0.01 else
                                       "screen looks identical - action may "
                                       "have had no visible effect")}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ----------------------------------------------------- locate target
    def find_on_screen(self, image_template: str,
                       region: Optional[List[int]] = None,
                       threshold: float = 0.85) -> Dict[str, Any]:
        """Template match via OpenCV when installed (real computer vision)."""
        try:
            import cv2  # type: ignore
            import numpy as np  # type: ignore
        except Exception:
            return {"ok": False, "error":
                    "Template matching needs OpenCV: "
                    "pip install opencv-python-headless"}
        cap = self.capture(region, tag="match")
        if not cap.get("ok"):
            return cap
        try:
            hay = cv2.imread(cap["path"])
            needle = cv2.imread(image_template)
            if hay is None or needle is None:
                return {"ok": False, "error": "could not load images"}
            res = cv2.matchTemplate(hay, needle, cv2.TM_CCOEFF_NORMED)
            _min, maxv, _minloc, maxloc = cv2.minMaxLoc(res)
            if maxv >= threshold:
                h, w = needle.shape[:2]
                x, y = maxloc
                return {"ok": True, "found": True, "confidence": round(float(maxv), 3),
                        "center": [x + w // 2, y + h // 2],
                        "box": [x, y, w, h], "screenshot": cap["path"]}
            return {"ok": True, "found": False,
                    "confidence": round(float(maxv), 3),
                    "threshold": threshold, "screenshot": cap["path"]}
        except Exception as e:
            return {"ok": False, "error": str(e)}
