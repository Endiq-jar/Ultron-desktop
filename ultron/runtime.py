"""Safe mutable runtime-data placement and one-way legacy data migration."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from . import DATA_DIR, LEGACY_DATA_DIR

# Only user state needed to continue a prior installation is migrated. Logs and
# arbitrary files are intentionally not copied into the new application profile.
_MIGRATABLE_FILES = ("config.json", "conversations.json", ".secrets.json")


def _copy_file_if_absent(destination: Path, temporary: Path) -> bool:
    """Publish a staged file without replacing state another launch created."""
    try:
        os.link(temporary, destination)
        return True
    except FileExistsError:
        return False
    except OSError:
        # Some filesystems disallow hardlinks. O_EXCL still prevents clobbering.
        try:
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        try:
            with os.fdopen(fd, "wb") as output, temporary.open("rb") as input_file:
                shutil.copyfileobj(input_file, output)
                output.flush()
                os.fsync(output.fileno())
            return True
        except Exception:
            try:
                destination.unlink()
            except OSError:
                pass
            raise


def migrate_legacy_data(
    source_dir: str | Path | None = None,
    target_dir: str | Path | None = None,
) -> tuple[str, ...]:
    """Copy legacy config/history/secrets only when target copies do not exist.

    Source installations and portable bundles resolve to the same data directory
    and perform no work. Non-portable frozen builds copy from the executable-adjacent
    ``data`` directory into the user's ULTRONLLM LocalAppData folder. Existing target state always wins.
    The legacy files are left untouched as a recovery copy.
    """
    source = Path(source_dir) if source_dir is not None else LEGACY_DATA_DIR
    target = Path(target_dir) if target_dir is not None else DATA_DIR
    try:
        if source.resolve() == target.resolve():
            return ()
    except OSError:
        if source == target:
            return ()
    if not source.is_dir():
        return ()

    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        try:
            os.chmod(target, 0o700)
        except OSError:
            pass

    migrated: list[str] = []
    for name in _MIGRATABLE_FILES:
        old_path, new_path = source / name, target / name
        if not old_path.is_file() or new_path.exists():
            continue
        fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".migrate", dir=target)
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            shutil.copyfile(old_path, temp_path)
            if os.name != "nt":
                os.chmod(temp_path, 0o600)
            # A second launch racing this migration must never overwrite new state.
            if _copy_file_if_absent(new_path, temp_path):
                migrated.append(name)
        finally:
            try:
                temp_path.unlink()
            except OSError:
                pass
    return tuple(migrated)


def runtime_data_location() -> Path:
    """Expose the selected mutable data path for diagnostics and packaging tests."""
    return DATA_DIR
