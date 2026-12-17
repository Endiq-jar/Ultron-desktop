"""Image preview decoding enforces its memory budget before loading pixels."""

from __future__ import annotations

import importlib.util
import struct
import zlib
from pathlib import Path

import pytest

from ultron.image_processing import (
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
def test_oversized_png_is_rejected_before_pixel_decode(tmp_path: Path) -> None:
    path = tmp_path / "huge.png"
    path.write_bytes(_png_header(6000, 5000))

    with pytest.raises(ValueError, match="safe preview limit"):
        load_image_preview(path)
