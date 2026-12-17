"""Bounded, local-only Pillow image decoding helpers independent of Tk."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_PREVIEW_PIXELS = 24_000_000


@dataclass
class PreviewImage:
    """Decoded frame and basic metadata for the local gallery."""

    image: Any
    width: int
    height: int
    image_format: str
    frame_count: int


def validate_preview_dimensions(width: int, height: int) -> None:
    """Reject invalid or memory-exhausting image dimensions before pixel decoding."""
    if width <= 0 or height <= 0 or width * height > MAX_PREVIEW_PIXELS:
        raise ValueError(
            f"Image dimensions {width} × {height} exceed the safe preview limit "
            f"of {MAX_PREVIEW_PIXELS:,} pixels."
        )


def load_image_preview(path: str | Path) -> PreviewImage:
    """Decode a single local image frame with a strict pixel budget."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Install Pillow to preview images.") from exc

    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError(source)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as opened:
                width, height = opened.size
                validate_preview_dimensions(width, height)
                image_format = opened.format or source.suffix.upper().lstrip(".")
                frame_count = getattr(opened, "n_frames", 1)
                image = opened.convert("RGBA") if opened.mode in ("P", "LA") else opened.copy()
    except Image.DecompressionBombWarning as exc:
        raise ValueError("Image exceeds Pillow's safe decompression threshold.") from exc
    except Image.DecompressionBombError as exc:
        raise ValueError("Image exceeds Pillow's safe decompression threshold.") from exc

    return PreviewImage(
        image=image,
        width=width,
        height=height,
        image_format=image_format,
        frame_count=frame_count,
    )
