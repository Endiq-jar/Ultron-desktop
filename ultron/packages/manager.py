"""Metadata-first package catalog; package files are never imported or executed.

Functionality is supplied only by explicitly registered in-process handlers. A
future package sandbox can replace this boundary without weakening policy here.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..security import PermissionLevel

_PACKAGE_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


@dataclass(frozen=True)
class PackageManifest:
    package_id: str
    name: str
    version: str
    description: str
    category: str
    capabilities: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    provenance: str = "built-in"
    entrypoint: str = ""

    def validate(self) -> None:
        if not _PACKAGE_ID.fullmatch(self.package_id):
            raise ValueError("Invalid package ID.")
        if not _VERSION.fullmatch(self.version):
            raise ValueError("Package version must use semantic version form (x.y.z).")
        if not self.name.strip() or len(self.name) > 120:
            raise ValueError("Package name must be 1-120 characters.")
        if len(self.description) > 2000 or len(self.capabilities) > 100:
            raise ValueError("Package metadata exceeds allowed limits.")
        if any(p not in {level.value for level in PermissionLevel} for p in self.permissions):
            raise ValueError("Package declares an unknown permission level.")
        if PermissionLevel.DENIED.value in self.permissions:
            raise ValueError("Packages cannot request denied capabilities.")
        if any(not _PACKAGE_ID.fullmatch(dep) for dep in self.dependencies):
            raise ValueError("Package dependency ID is invalid.")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PackageManifest:
        allowed = {"package_id", "name", "version", "description", "category", "capabilities",
                   "permissions", "dependencies", "provenance", "entrypoint"}
        unknown = set(data).difference(allowed)
        if unknown:
            raise ValueError("Unknown package manifest fields: " + ", ".join(sorted(unknown)))
        values = dict(data)
        for key in ("capabilities", "permissions", "dependencies"):
            values[key] = tuple(str(v) for v in values.get(key, ()))
        manifest = cls(**values)
        manifest.validate()
        return manifest


@dataclass
class _Record:
    manifest: PackageManifest
    active: bool = False
    grants: tuple[str, ...] = ()


class PackageManager:
    """Install catalog metadata, review permission grants, and dispatch trusted code."""

    def __init__(self, catalog_path: str | Path) -> None:
        self.path = Path(catalog_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._handlers: dict[str, Callable[..., Any]] = {}
        self._records: dict[str, _Record] = {}
        self._load()

    def register_handler(self, package_id: str, handler: Callable[..., Any]) -> None:
        """Register trusted application code. Manifest entrypoints are not imported."""
        if not _PACKAGE_ID.fullmatch(package_id):
            raise ValueError("Invalid package ID.")
        with self._lock:
            self._handlers[package_id] = handler

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise TypeError("catalog must be a list")
            records: dict[str, _Record] = {}
            for item in raw:
                manifest = PackageManifest.from_dict(item["manifest"])
                # A restarted process never restores package activation or grants.
                # Trusted handlers and fresh consent must be established in this session.
                records[manifest.package_id] = _Record(manifest, False, ())
            self._records = records
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            self._records = {}  # damaged catalogs fail closed

    def _save(self) -> None:
        data = [{"manifest": asdict(r.manifest), "active": r.active, "grants": list(r.grants)}
                for r in sorted(self._records.values(), key=lambda x: x.manifest.package_id)]
        fd, temp_name = tempfile.mkstemp(prefix=".packages-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def install(self, manifest: PackageManifest | Mapping[str, Any]) -> None:
        item = manifest if isinstance(manifest, PackageManifest) else PackageManifest.from_dict(manifest)
        item.validate()
        with self._lock:
            missing = set(item.dependencies).difference(self._records)
            if missing:
                raise ValueError("Missing dependencies: " + ", ".join(sorted(missing)))
            old = self._records.get(item.package_id)
            if old and old.active:
                raise RuntimeError("Deactivate a package before updating it.")
            self._records[item.package_id] = _Record(item)
            try:
                self._save()
            except Exception:
                if old:
                    self._records[item.package_id] = old
                else:
                    self._records.pop(item.package_id, None)
                raise

    def uninstall(self, package_id: str) -> bool:
        with self._lock:
            record = self._records.get(package_id)
            if record is None:
                return False
            if record.active:
                raise RuntimeError("Deactivate a package before uninstalling it.")
            dependents = [r.manifest.package_id for r in self._records.values()
                          if package_id in r.manifest.dependencies]
            if dependents:
                raise RuntimeError("Package is required by: " + ", ".join(sorted(dependents)))
            del self._records[package_id]
            self._save()
            return True

    def activate(self, package_id: str, *, grants: tuple[str, ...] = (),
                 authorize: Callable[[PackageManifest, tuple[str, ...]], bool] | None = None) -> None:
        with self._lock:
            record = self._records.get(package_id)
            if record is None:
                raise KeyError(package_id)
            requested = tuple(sorted(set(record.manifest.permissions)))
            explicit = tuple(sorted(set(grants)))
            if not set(requested).issubset(explicit):
                raise PermissionError("Explicit grants for every requested package permission are required.")
            if requested and (authorize is None or not authorize(record.manifest, requested)):
                raise PermissionError("Permission review was not approved.")
            if package_id not in self._handlers:
                raise RuntimeError("No trusted application handler is registered for this package.")
            record.grants, record.active = explicit, True
            try:
                self._save()
            except Exception:
                record.active, record.grants = False, ()
                raise

    def deactivate(self, package_id: str) -> bool:
        with self._lock:
            record = self._records.get(package_id)
            if record is None:
                return False
            record.active, record.grants = False, ()
            self._save()
            return True

    def invoke(self, package_id: str, *, permission: str = PermissionLevel.SAFE.value,
               authorize: Callable[[str], bool] | None = None, **arguments: Any) -> Any:
        with self._lock:
            record, handler = self._records.get(package_id), self._handlers.get(package_id)
            if record is None or not record.active or handler is None:
                raise RuntimeError("Package is not active and available.")
            if permission == PermissionLevel.DENIED.value:
                raise PermissionError("This capability is denied by policy.")
            if permission not in {level.value for level in PermissionLevel}:
                raise ValueError("Unknown permission level.")
            if permission not in record.grants and permission != PermissionLevel.SAFE.value:
                raise PermissionError("Package lacks a grant for this permission.")
            if permission == PermissionLevel.CONFIRMATION_REQUIRED.value and (authorize is None or not authorize(package_id)):
                raise PermissionError("Explicit user confirmation was not provided.")
        return handler(**arguments)

    def list_packages(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple({**asdict(r.manifest), "active": r.active, "grants": list(r.grants)}
                         for r in sorted(self._records.values(), key=lambda x: x.manifest.package_id))
