"""Untrusted OOXML attachment parsing is DTD-free and bounded."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from ultron.file_io import _MAX_OFFICE_XML_BYTES, _read_docx_text, _read_office_xml


def test_docx_dtd_and_external_entity_are_rejected(tmp_path: Path) -> None:
    document = tmp_path / "hostile.docx"
    with zipfile.ZipFile(document, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<!DOCTYPE w:document [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
            '<w:document xmlns:w="urn:test"><w:p>&secret;</w:p></w:document>',
        )

    with pytest.raises(ValueError, match="DTD and entity"):
        _read_docx_text(document)


def test_office_xml_member_decompression_is_bounded(tmp_path: Path) -> None:
    document = tmp_path / "oversized.docx"
    oversized_xml = b"<root>" + b"x" * _MAX_OFFICE_XML_BYTES + b"</root>"
    with zipfile.ZipFile(document, "w") as archive:
        archive.writestr("word/document.xml", oversized_xml)

    with zipfile.ZipFile(document) as archive, pytest.raises(
        ValueError, match="safe size limit"
    ):
        _read_office_xml(archive, "word/document.xml")
