from __future__ import annotations

import pytest

from ultron.packages import PackageManager, PackageManifest
from ultron.security import PermissionLevel


def test_package_install_is_metadata_only_and_requires_reviewed_handler(tmp_path) -> None:
    manager = PackageManager(tmp_path / "catalog.json")
    manifest = PackageManifest("writing.basic", "Basic Writer", "1.0.0", "Draft text", "writing",
                               capabilities=("draft",))
    manager.install(manifest)
    with pytest.raises(RuntimeError, match="trusted application handler"):
        manager.activate(manifest.package_id)
    manager.register_handler(manifest.package_id, lambda text: text.upper())
    manager.activate(manifest.package_id)
    assert manager.invoke(manifest.package_id, text="hello") == "HELLO"
    reopened = PackageManager(tmp_path / "catalog.json")
    assert reopened.list_packages()[0]["active"] is False
    # Restart drops activation; persisted metadata cannot execute plugin code.
    with pytest.raises(RuntimeError, match="not active"):
        reopened.invoke(manifest.package_id, text="no handler")


def test_sensitive_permissions_require_explicit_grant_and_confirmation(tmp_path) -> None:
    manager = PackageManager(tmp_path / "catalog.json")
    manifest = PackageManifest("windows.action", "Windows Action", "1.0.0", "Controlled action", "windows",
                               permissions=(PermissionLevel.CONFIRMATION_REQUIRED.value,))
    manager.install(manifest)
    manager.register_handler(manifest.package_id, lambda: "done")
    with pytest.raises(PermissionError, match="Explicit grants"):
        manager.activate(manifest.package_id)
    manager.activate(manifest.package_id, grants=(PermissionLevel.CONFIRMATION_REQUIRED.value,),
                     authorize=lambda _m, _g: True)
    with pytest.raises(PermissionError, match="confirmation"):
        manager.invoke(manifest.package_id, permission=PermissionLevel.CONFIRMATION_REQUIRED.value)
    assert manager.invoke(manifest.package_id, permission=PermissionLevel.CONFIRMATION_REQUIRED.value,
                          authorize=lambda _id: True) == "done"
    with pytest.raises(PermissionError, match="denied"):
        manager.invoke(manifest.package_id, permission=PermissionLevel.DENIED.value)


def test_dependency_validation_and_denied_permission_rejection(tmp_path) -> None:
    manager = PackageManager(tmp_path / "catalog.json")
    manifest = PackageManifest("feature.basic", "Feature", "1.0.0", "", "data", dependencies=("base.core",))
    with pytest.raises(ValueError, match="Missing dependencies"):
        manager.install(manifest)
    with pytest.raises(ValueError, match="cannot request denied"):
        PackageManifest("unsafe.tool", "Unsafe", "1.0.0", "", "tools",
                        permissions=(PermissionLevel.DENIED.value,)).validate()
