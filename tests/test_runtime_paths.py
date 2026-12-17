from __future__ import annotations

from ultron.runtime_paths import resolve_runtime_paths


def test_source_run_keeps_repository_local_data(tmp_path) -> None:
    package = tmp_path / "checkout" / "ultron" / "__init__.py"
    package.parent.mkdir(parents=True)
    package.touch()
    paths = resolve_runtime_paths(
        frozen=False, package_file=package, executable=tmp_path / "python.exe", environment={},
    )
    root = package.parent.parent
    assert paths.project_root == root
    assert paths.data_dir == root / "data"
    assert paths.assets_dir == root / "assets"
    assert paths.portable is False


def test_frozen_default_uses_localappdata_and_bundle_assets(tmp_path) -> None:
    exe = tmp_path / "bundle" / "ULTRONLLM.exe"
    package = tmp_path / "bundle" / "_internal" / "ultron" / "__init__.py"
    extract = package.parent.parent.parent
    paths = resolve_runtime_paths(
        frozen=True, package_file=package, executable=exe,
        environment={"LOCALAPPDATA": str(tmp_path / "appdata")}, extraction_dir=extract,
    )
    assert paths.project_root == exe.parent
    assert paths.data_dir == tmp_path / "appdata" / "ULTRONLLM"
    assert paths.assets_dir == extract / "assets"
    assert paths.legacy_data_dir == exe.parent / "data"
    assert paths.portable is False


def test_portable_marker_keeps_all_mutable_data_beside_executable(tmp_path) -> None:
    exe_dir = tmp_path / "portable"
    exe_dir.mkdir()
    (exe_dir / "portable.flag").touch()
    paths = resolve_runtime_paths(
        frozen=True, package_file=exe_dir / "_internal" / "ultron" / "__init__.py",
        executable=exe_dir / "ULTRONLLM.exe", environment={"LOCALAPPDATA": str(tmp_path / "appdata")},
    )
    assert paths.portable is True
    assert paths.data_dir == exe_dir / "data"


def test_portable_environment_override_is_explicit_and_case_insensitive(tmp_path) -> None:
    exe_dir = tmp_path / "bundle"
    paths = resolve_runtime_paths(
        frozen=True, package_file=exe_dir / "_internal" / "ultron" / "__init__.py",
        executable=exe_dir / "ULTRONLLM.exe", environment={"ULTRONLLM_PORTABLE": "YeS"},
    )
    assert paths.portable is True
    assert paths.data_dir == exe_dir / "data"
