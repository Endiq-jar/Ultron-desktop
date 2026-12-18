"""Security and behavior tests for bounded ZIP helpers."""
from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from ultron.archive_tools import create_zip_archive, extract_zip_archive


def _make_zip(path: Path, entries: list[tuple[str, bytes]]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return path


def test_archive_operations_require_explicit_confirmation(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("private? no, ordinary content", encoding="utf-8")
    with pytest.raises(PermissionError):
        create_zip_archive([source], tmp_path / "out.zip")

    archive = _make_zip(tmp_path / "in.zip", [("file.txt", b"content")])
    with pytest.raises(PermissionError):
        extract_zip_archive(archive, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_zip_round_trip_and_existing_destination_is_preserved(tmp_path: Path) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "nested").mkdir()
    (source_dir / "nested" / "file.txt").write_text("hello", encoding="utf-8")
    archive_path = tmp_path / "bundle.zip"

    created = create_zip_archive([source_dir], archive_path, confirmed=True)
    assert created.ok
    assert created.data["entries"] == 1
    with pytest.raises(FileExistsError):
        create_zip_archive([source_dir], archive_path, confirmed=True)

    destination = tmp_path / "extracted"
    extracted = extract_zip_archive(archive_path, destination, confirmed=True)
    assert extracted.ok
    assert (destination / "nested" / "file.txt").read_text(encoding="utf-8") == "hello"
    assert extracted.data["entries"] == 1

    with pytest.raises(FileExistsError):
        extract_zip_archive(archive_path, destination, confirmed=True)
    assert (destination / "nested" / "file.txt").read_text(encoding="utf-8") == "hello"


def test_traversal_archive_is_rejected_and_destination_rolled_back(tmp_path: Path) -> None:
    archive = _make_zip(tmp_path / "bad.zip", [("../outside.txt", b"bad")])
    destination = tmp_path / "extracted"
    with pytest.raises(ValueError, match="traversal"):
        extract_zip_archive(archive, destination, confirmed=True)
    assert not destination.exists()
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.parametrize("name", ["C:/outside.txt", "folder/../outside.txt", "folder\\..\\outside.txt", "CON.txt"])
def test_unsafe_or_windows_special_archive_names_are_rejected(tmp_path: Path, name: str) -> None:
    archive = _make_zip(tmp_path / "bad.zip", [(name, b"bad")])
    with pytest.raises(ValueError):
        extract_zip_archive(archive, tmp_path / "out", confirmed=True)
    assert not (tmp_path / "out").exists()


def test_duplicate_case_insensitive_entries_are_rejected(tmp_path: Path) -> None:
    archive = _make_zip(tmp_path / "duplicate.zip", [("Folder/a.txt", b"one"), ("folder/A.txt", b"two")])
    with pytest.raises(ValueError, match="duplicate"):
        extract_zip_archive(archive, tmp_path / "out", confirmed=True)
    assert not (tmp_path / "out").exists()


def test_symlink_entries_are_rejected(tmp_path: Path) -> None:
    archive_path = tmp_path / "symlink.zip"
    info = zipfile.ZipInfo("link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(info, "target")
    with pytest.raises(ValueError, match="symlinks"):
        extract_zip_archive(archive_path, tmp_path / "out", confirmed=True)
    assert not (tmp_path / "out").exists()


def test_sensitive_files_are_neither_archived_nor_extracted(tmp_path: Path) -> None:
    secrets = tmp_path / ".env"
    secrets.write_text("TOKEN=secret", encoding="utf-8")
    with pytest.raises(PermissionError, match="Sensitive"):
        create_zip_archive([secrets], tmp_path / "secrets.zip", confirmed=True)

    archive = _make_zip(tmp_path / "secrets.zip", [("nested/.env", b"TOKEN=secret")])
    with pytest.raises(PermissionError, match="sensitive"):
        extract_zip_archive(archive, tmp_path / "out", confirmed=True)
    assert not (tmp_path / "out").exists()


def test_source_symlink_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("data", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are not available on this platform")
    with pytest.raises(PermissionError, match="Symbolic-link"):
        create_zip_archive([link], tmp_path / "out.zip", confirmed=True)
