"""Image preview decoding enforces its memory budget before loading pixels."""

from __future__ import annotations

import importlib.util
import struct
import zlib
from pathlib import Path

import pytest

from ultron.image_processing import (
    MAX_FRAME_DURATION_MS,
    MAX_PREVIEW_FRAMES,
    MAX_PREVIEW_PIXELS,
    load_image_preview,
    validate_preview_dimensions,
)


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _png_header(width: int, height: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _png_chunk(b"IDAT", b"")
        + _png_chunk(b"IEND", b"")
    )


def test_preview_dimensions_reject_invalid_or_excessive_pixels() -> None:
    validate_preview_dimensions(1000, 1000)
    with pytest.raises(ValueError, match="safe preview limit"):
        validate_preview_dimensions(MAX_PREVIEW_PIXELS + 1, 1)
    with pytest.raises(ValueError, match="safe preview limit"):
        validate_preview_dimensions(0, 100)


@pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="Pillow is optional")
def test_animated_gif_frames_can_be_loaded_with_bounded_durations(tmp_path: Path) -> None:
    from PIL import Image

    path = tmp_path / "two-frame.gif"
    first = Image.new("RGB", (4, 4), "red")
    second = Image.new("RGB", (4, 4), "blue")
    first.save(path, save_all=True, append_images=[second], duration=[50, 30_000], loop=0)

    preview0 = load_image_preview(path)
    preview1 = load_image_preview(path, frame_index=1)
    try:
        assert preview0.frame_count == 2
        assert preview0.duration_ms == 50
        assert preview1.duration_ms == MAX_FRAME_DURATION_MS
        assert preview0.image.getpixel((0, 0)) != preview1.image.getpixel((0, 0))
        with pytest.raises(ValueError, match="outside"):
            load_image_preview(path, frame_index=2)
    finally:
        preview0.image.close()
        preview1.image.close()


@pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="Pillow is optional")
def test_animations_over_frame_limit_are_rejected(tmp_path: Path) -> None:
    from PIL import Image

    path = tmp_path / "too-many-frames.gif"
    frames = [Image.new("RGB", (2, 2), (index % 255, 0, 0)) for index in range(MAX_PREVIEW_FRAMES + 1)]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=20, loop=0)
    for frame in frames:
        frame.close()

    with pytest.raises(ValueError, match=f"capped at {MAX_PREVIEW_FRAMES}"):
        load_image_preview(path)


@pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="Pillow is optional")
def test_oversized_png_is_rejected_before_pixel_decode(tmp_path: Path) -> None:
    path = tmp_path / "huge.png"
    path.write_bytes(_png_header(6000, 5000))

    with pytest.raises(ValueError, match="safe preview limit"):
        load_image_preview(path)
