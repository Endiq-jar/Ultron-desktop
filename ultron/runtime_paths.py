"""Resolve application resources and persistent-data folders for source/frozen runs."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RuntimePaths:
    project_root: Path
    data_dir: Path
    assets_dir: Path
    legacy_data_dir: Path
    frozen: bool
    portable: bool


def resolve_runtime_paths(
    *,
    frozen: bool,
    package_file: str | Path,
    executable: str | Path,
    environment: Mapping[str, str] | None = None,
    extraction_dir: str | Path | None = None,
) -> RuntimePaths:
    """Use source-local data in development, LocalAppData by default when frozen,
    or an executable-adjacent data folder for a marked portable distribution.
    """
    env = environment if environment is not None else os.environ
    if not frozen:
        root = Path(package_file).resolve().parent.parent
        return RuntimePaths(root, root / "data", root / "assets", root / "data", False, False)

    root = Path(executable).resolve().parent
    marker = root / "portable.flag"
    portable = marker.is_file() or str(env.get("ULTRONLLM_PORTABLE", "")).strip().lower() in {"1", "true", "yes"}
    if portable:
        data = root / "data"
    else:
        local = str(env.get("LOCALAPPDATA", "")).strip()
        local_root = Path(local).expanduser() if local else Path.home() / "AppData" / "Local"
        data = local_root / "ULTRONLLM"
    resources = Path(extraction_dir).resolve() if extraction_dir else root
    return RuntimePaths(root, data, resources / "assets", root / "data", True, portable)
