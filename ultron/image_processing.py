"""Bounded, local-only Pillow image decoding helpers independent of Tk."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_PREVIEW_PIXELS = 24_000_000
MAX_PREVIEW_FRAMES = 500
MAX_FRAME_DURATION_MS = 10_000


@dataclass
class PreviewImage:
    """Decoded frame and basic metadata for the local gallery."""

    image: Any
    width: int
    height: int
    image_format: str
    frame_count: int
    duration_ms: int


def validate_preview_dimensions(width: int, height: int) -> None:
    """Reject invalid or memory-exhausting image dimensions before pixel decoding."""
    if width <= 0 or height <= 0 or width * height > MAX_PREVIEW_PIXELS:
        raise ValueError(
            f"Image dimensions {width} × {height} exceed the safe preview limit "
            f"of {MAX_PREVIEW_PIXELS:,} pixels."
        )


def load_image_preview(path: str | Path, frame_index: int = 0) -> PreviewImage:
    """Decode one local image frame with a strict pixel and frame budget."""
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
                frame_count = int(getattr(opened, "n_frames", 1))
                if frame_count > MAX_PREVIEW_FRAMES:
                    raise ValueError(
                        f"Image has {frame_count} frames; preview is capped at {MAX_PREVIEW_FRAMES}."
                    )
                if not 0 <= frame_index < frame_count:
                    raise ValueError(f"Frame {frame_index} is outside 0..{frame_count - 1}.")
                opened.seek(frame_index)
                width, height = opened.size
                validate_preview_dimensions(width, height)
                duration_ms = min(
                    MAX_FRAME_DURATION_MS,
                    max(20, int(opened.info.get("duration", 100) or 100)),
                )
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
        duration_ms=duration_ms,
    )
