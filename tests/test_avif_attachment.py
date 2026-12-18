"""AVIF attachment decoding is bounded and normalized for provider compatibility."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from ultron.file_io import load_attachment, validate_image_preview_path

PILImage = pytest.importorskip("PIL.Image", reason="Pillow is optional")
features = pytest.importorskip("PIL.features", reason="Pillow is optional")


def test_avif_attachment_is_bounded_and_normalized_to_png(tmp_path: Path) -> None:
    if not features.check("avif"):
        pytest.skip("Pillow was built without AVIF codec support")

    source = tmp_path / "diagram.avif"
    image = PILImage.new("RGB", (16, 12), "purple")
    try:
        image.save(source, format="AVIF")
    except (OSError, ValueError) as exc:
        pytest.skip(f"AVIF encoder unavailable: {exc}")
    finally:
        image.close()

    attachment = load_attachment(source)
    assert attachment.kind == "image"
    assert attachment.mime_type == "image/png"
    assert "converted to PNG" in attachment.note
    assert base64.b64decode(attachment.base64_data or "").startswith(b"\x89PNG\r\n\x1a\n")
    assert validate_image_preview_path(source) == str(source.resolve())
