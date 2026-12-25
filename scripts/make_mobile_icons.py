#!/usr/bin/env python3
"""Regenerate the mobile/PWA icons from ``logo.svg``.

The app itself only ships the generated PNGs (stdlib at runtime), so this
script is a development helper.  It renders the SVG with svglib +
pypdfium2 when those are installed (``pip install svglib pypdfium2``),
otherwise it falls back to upscaling the 256 px ``logo.png``.

  python scripts/make_mobile_icons.py
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "ultroncli" / "server" / "static" / "icons"
SVG = ICONS / "logo.svg"
FALLBACK = ICONS / "logo.png"

BG = (13, 17, 23, 255)        # --bg from the UI theme


def render_svg(size: int) -> Image.Image:
    """Render logo.svg at ``size`` px (transparent background)."""
    try:
        from svglib.svglib import svg2rlg
        from reportlab.graphics import renderPDF
        import pypdfium2 as pdfium

        drawing = svg2rlg(str(SVG))
        buf = io.BytesIO()
        renderPDF.drawToFile(drawing, buf, showBoundary=0)
        buf.seek(0)
        pdf = pdfium.PdfDocument(buf)
        page = pdf[0]
        scale = size / drawing.width * 3            # supersample, then shrink
        # transparent background (PDF pages default to white)
        bitmap = page.render(scale=scale, fill_color=(0, 0, 0, 0))
        return bitmap.to_pil().convert("RGBA").resize((size, size), Image.LANCZOS)
    except Exception as exc:                        # pragma: no cover
        print(f"  svg renderer unavailable ({exc.__class__.__name__}), "
              f"upscaling {FALLBACK.name}")
        return Image.open(FALLBACK).convert("RGBA").resize((size, size),
                                                           Image.LANCZOS)


def on_background(logo: Image.Image, canvas: int, fraction: float) -> Image.Image:
    """Place ``logo`` (scaled to ``fraction`` of the canvas) on a solid bg."""
    out = Image.new("RGBA", (canvas, canvas), BG)
    inner = max(1, int(canvas * fraction))
    small = logo.resize((inner, inner), Image.LANCZOS)
    offset = ((canvas - inner) // 2, (canvas - inner) // 2)
    out.paste(small, offset, small)
    return out


def main() -> int:
    if not SVG.is_file():
        raise SystemExit(f"missing {SVG}")
    big = render_svg(512)
    written = []

    def save(img: Image.Image, name: str) -> None:
        path = ICONS / name
        img.save(path, "PNG", optimize=True)
        written.append((name, path.stat().st_size, img.size))

    save(big, "icon-512.png")
    save(big.resize((192, 192), Image.LANCZOS), "icon-192.png")
    save(on_background(big, 512, 0.72), "icon-maskable-512.png")
    save(on_background(big, 180, 0.82), "apple-touch-icon.png")
    save(on_background(big, 64, 0.86), "favicon-64.png")

    for name, size, dims in written:
        print(f"  {name:28} {dims[0]}x{dims[1]}  {size // 1024} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
