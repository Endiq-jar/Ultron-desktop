"""Confirmation-gated ZIP creation and safe, bounded extraction."""
from __future__ import annotations

import os
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from .actions import ActionResult
from .security import _is_sensitive_path

MAX_ARCHIVE_ENTRIES = 2_000
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_COMPRESSION_RATIO = 250
_COPY_CHUNK = 1024 * 1024


def _require_confirmation(confirmed: bool) -> None:
    if not confirmed:
        raise PermissionError("Explicit user confirmation is required for archive file operations.")


def _source_files(paths: Iterable[str | Path]) -> tuple[list[tuple[Path, str]], int]:
    resolved: list[Path] = []
    for raw in paths:
        untrusted_path = Path(raw).expanduser()
        if untrusted_path.is_symlink():
            raise PermissionError("Symbolic-link archive sources are not followed.")
        path = untrusted_path.resolve(strict=True)
        if _is_sensitive_path(path):
            raise PermissionError(f"Sensitive path is blocked: {path.name}.")
        if not path.exists() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Unsupported archive source: {path.name}.")
        resolved.append(path)
    if not resolved:
        raise ValueError("Select at least one file or folder to archive.")

    roots = [path if path.is_dir() else path.parent for path in resolved]
    common = Path(os.path.commonpath([str(root) for root in roots]))
    files: dict[str, Path] = {}
    total = 0
    for source in resolved:
        candidates: Iterable[Path]
        if source.is_file():
            candidates = (source,)
        else:
            collected: list[Path] = []
            for current, dirs, names in os.walk(source, followlinks=False):
                current_path = Path(current)
                dirs[:] = [name for name in dirs if not (current_path / name).is_symlink()]
                collected.extend(current_path / name for name in names)
            candidates = collected
        for candidate in candidates:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            candidate = candidate.resolve(strict=True)
            if _is_sensitive_path(candidate):
                raise PermissionError(f"Sensitive file is blocked: {candidate.name}.")
            arcname = candidate.relative_to(common).as_posix()
            if not arcname or arcname.startswith("/") or ".." in PurePosixPath(arcname).parts:
                raise ValueError("Archive source path could not be represented safely.")
            if arcname.casefold() in {name.casefold() for name in files}:
                raise ValueError("Selected sources contain duplicate archive paths.")
            files[arcname] = candidate
            total += candidate.stat().st_size
            if len(files) > MAX_ARCHIVE_ENTRIES:
                raise ValueError(f"Archives are limited to {MAX_ARCHIVE_ENTRIES} files.")
            if total > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("Selected files exceed the 512 MiB archive limit.")
    if not files:
        raise ValueError("No regular files were found in the selected sources.")
    return sorted(files.items()), total


def _publish_no_overwrite(temporary: Path, target: Path) -> None:
    """Atomically publish a file without replacing an existing destination."""
    try:
        os.link(temporary, target)
    except FileExistsError as exc:
        raise FileExistsError(f"Destination already exists: {target.name}.") from exc
    except OSError:
        # Fallback for filesystems without hard-link support. O_EXCL reserves the name.
        try:
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise FileExistsError(f"Destination already exists: {target.name}.") from exc
        try:
            with os.fdopen(fd, "wb") as output, temporary.open("rb") as source:
                shutil.copyfileobj(source, output, _COPY_CHUNK)
                output.flush()
                os.fsync(output.fileno())
        except Exception:
            target.unlink(missing_ok=True)
            raise
    temporary.unlink(missing_ok=True)


def create_zip_archive(
    paths: Iterable[str | Path],
    destination: str | Path,
    *,
    confirmed: bool = False,
) -> ActionResult:
    """Create a bounded ZIP after confirmation; never overwrite a destination."""
    _require_confirmation(confirmed)
    requested_target = Path(destination).expanduser()
    if requested_target.is_symlink():
        raise PermissionError("Symbolic-link archive destinations are not followed.")
    target = requested_target.resolve()
    if target.suffix.lower() != ".zip":
        raise ValueError("Archive destination must have a .zip extension.")
    if _is_sensitive_path(target):
        raise PermissionError("Sensitive destination paths are blocked.")
    entries, total = _source_files(paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Destination already exists: {target.name}.")
    fd, temp_name = tempfile.mkstemp(prefix=".ultron-archive-", suffix=".tmp", dir=target.parent)
    os.close(fd)
    temporary = Path(temp_name)
    try:
        actual_total = 0
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for arcname, source in entries:
                # Refuse a symlink swap and re-check the opened descriptor to avoid
                # following a source replaced after the initial directory scan.
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                source_fd = os.open(source, flags)
                try:
                    source_stat = os.fstat(source_fd)
                    if not stat.S_ISREG(source_stat.st_mode):
                        raise PermissionError("Archive source changed to a non-regular file.")
                    current_stat = source.stat(follow_symlinks=False)
                    if (source_stat.st_dev, source_stat.st_ino) != (current_stat.st_dev, current_stat.st_ino):
                        raise PermissionError("Archive source changed while the archive was being prepared.")
                    info = zipfile.ZipInfo(arcname)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | (source_stat.st_mode & 0o777)) << 16
                    info.file_size = source_stat.st_size
                    with os.fdopen(source_fd, "rb") as source_file, archive.open(info, "w", force_zip64=True) as output:
                        source_fd = -1
                        while chunk := source_file.read(_COPY_CHUNK):
                            actual_total += len(chunk)
                            if actual_total > MAX_UNCOMPRESSED_BYTES:
                                raise ValueError("Selected files grew beyond the 512 MiB archive limit.")
                            output.write(chunk)
                finally:
                    if source_fd >= 0:
                        os.close(source_fd)
        total = actual_total
        _publish_no_overwrite(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return ActionResult(
        True,
        f"Created ZIP archive {target.name} with {len(entries)} file(s) ({total:,} bytes).",
        {"path": str(target), "entries": len(entries), "bytes": total},
    )


def _validated_entries(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, PurePosixPath]]:
    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise ValueError(f"Archive contains more than {MAX_ARCHIVE_ENTRIES} entries.")
    validated: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
    seen: set[str] = set()
    total = 0
    for info in infos:
        raw_name = info.filename
        if not raw_name or "\x00" in raw_name:
            raise ValueError("Archive contains an invalid entry name.")
        normalized = raw_name.replace("\\", "/")
        parts = normalized.split("/")
        if normalized.startswith("/") or any(part in {"..", ""} for part in parts[:-1]):
            raise ValueError("Archive contains an absolute or traversal path.")
        reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
        if any(
            any(char in part for char in '<>:"|?*')
            or part.endswith((" ", "."))
            or part.split(".", 1)[0].upper() in reserved
            for part in parts if part
        ):
            raise ValueError("Archive contains a filename that is unsafe on Windows.")
        relative = PurePosixPath(normalized)
        if relative.is_absolute() or any(part in {".", ".."} for part in relative.parts):
            raise ValueError("Archive contains an unsafe entry path.")
        key = relative.as_posix().casefold().rstrip("/")
        if not key or key in seen:
            raise ValueError("Archive contains duplicate or empty entry paths.")
        seen.add(key)

        mode = (info.external_attr >> 16) & 0xFFFF
        file_type = stat.S_IFMT(mode)
        if file_type == stat.S_IFLNK:
            raise ValueError("Archive symlinks are not extracted.")
        # Some common ZIP writers store permissions without a POSIX file type.
        if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError("Archive contains a special file type that is not extracted.")
        if file_type == stat.S_IFDIR and not info.is_dir():
            raise ValueError("Archive directory metadata does not match its entry name.")
        if file_type == stat.S_IFREG and info.is_dir():
            raise ValueError("Archive file metadata does not match its entry name.")
        if info.flag_bits & 0x1:
            raise ValueError("Encrypted ZIP entries are not supported.")
        total += info.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("Archive exceeds the 512 MiB uncompressed size limit.")
        if info.file_size and info.file_size / max(1, info.compress_size) > MAX_COMPRESSION_RATIO:
            raise ValueError("Archive entry exceeds the allowed compression ratio.")
        validated.append((info, relative))
    return validated


def extract_zip_archive(
    archive_path: str | Path,
    destination_dir: str | Path,
    *,
    confirmed: bool = False,
) -> ActionResult:
    """Extract a ZIP into a new directory after confirmation, with rollback on error."""
    _require_confirmation(confirmed)
    requested_archive = Path(archive_path).expanduser()
    if requested_archive.is_symlink():
        raise PermissionError("Symbolic-link archive inputs are not followed.")
    archive_path = requested_archive.resolve(strict=True)
    if _is_sensitive_path(archive_path):
        raise PermissionError("Sensitive archive paths are blocked.")
    if not archive_path.is_file() or archive_path.suffix.lower() != ".zip":
        raise ValueError("A regular .zip file is required.")
    requested_destination = Path(destination_dir).expanduser()
    if requested_destination.is_symlink():
        raise PermissionError("Symbolic-link extraction destinations are not followed.")
    destination = requested_destination.resolve()
    if _is_sensitive_path(destination):
        raise PermissionError("Sensitive destination paths are blocked.")
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    destination.mkdir(mode=0o700)  # exclusive creation: never merge with or replace an existing folder
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            entries = _validated_entries(archive)
            root = destination.resolve()
            for info, relative in entries:
                target = destination.joinpath(*relative.parts)
                if _is_sensitive_path(target):
                    raise PermissionError(f"Archive entry targets a sensitive filename: {target.name}.")
                resolved_target = target.resolve()
                if os.path.commonpath((str(root), str(resolved_target))) != str(root):
                    raise ValueError("Archive entry escaped the extraction directory.")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as source, target.open("xb") as output:
                    copied = 0
                    while chunk := source.read(_COPY_CHUNK):
                        copied += len(chunk)
                        if copied > info.file_size or copied > MAX_UNCOMPRESSED_BYTES:
                            raise ValueError("Archive entry exceeded its declared size.")
                        output.write(chunk)
                    if copied != info.file_size:
                        raise ValueError("Archive entry size did not match its header.")
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise

    file_count = sum(not info.is_dir() for info, _relative in entries)
    total = sum(info.file_size for info, _relative in entries)
    return ActionResult(
        True,
        f"Extracted {file_count} file(s) to {destination.name} ({total:,} bytes).",
        {"path": str(destination), "entries": file_count, "bytes": total},
    )
