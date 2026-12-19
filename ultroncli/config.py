"""Configuration + UData storage layout for UltronCLI.

Everything UltronCLI produces lives under one folder named ``UData`` inside
the repository (override with the ``ULTRON_UDATA`` environment variable).
UData is kept sorted into purpose-built subfolders so files never scatter.

Precedence (later wins):
  1. built-in defaults
  2. configs/ultroncli/config.toml   (repo defaults, OpenJarvis-style)
  3. UData/config.json               (user settings edited in the app UI)
  4. environment variables           (GEMINI_API_KEY, GROQ_API_KEY, ...)
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def repo_root() -> Path:
    """Repository root (parent of the ultroncli package)."""
    return Path(__file__).resolve().parent.parent


def udata_root() -> Path:
    """Root of UData - all runtime files are stored here."""
    env = os.environ.get("ULTRON_UDATA")
    if env:
        return Path(env).expanduser().resolve()
    return repo_root() / "UData"


# folder -> human description (also written into UData/README.md)
FOLDERS: Dict[str, str] = {
    "skills": "Self-learning skills created from experience",
    "memory": "Durable knowledge the assistant persisted",
    "chats": "Chat history (one JSON file per conversation)",
    "builds": "TaskBolt websites & applications",
    "browser": "Browser automation artifacts (screenshots, snapshots)",
    "presentations": "Generated slide decks (.html + .pptx)",
    "system": "PC diagnostics & optimization reports",
    "installs": "Software installation logs",
    "code": "Generated, debugged and refactored code projects",
    "research": "Web search & research reports",
    "footprint": "Digital footprint scans and removal tracking",
    "inbox": "Files you drop in for the assistant to read",
    "logs": "Runtime logs (agent, shell, learning)",
    "cache": "Scratch space - safe to delete anytime",
}

# The OpenJarvis-style repo config (TOML), read when tomllib is available.
TOML_CONFIG = repo_root() / "configs" / "ultroncli" / "config.toml"

ENV_KEY_MAP = {
    "GEMINI_API_KEY": ("gemini", "api_key"),
    "GROQ_API_KEY": ("groq", "api_key"),
    "OPENROUTER_API_KEY": ("openrouter", "api_key"),
    "ARENA_API_KEY": ("arena", "api_key"),
    "ULTRON_PROVIDER": (None, "provider"),
}

DEFAULTS: Dict[str, Any] = {
    "provider": "gemini",          # gemini | groq | openrouter | arena | mock
    "providers": {
        "gemini": {
            "label": "Google Gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "api_key": "",
            "model": "gemini-2.5-flash",
        },
        "groq": {
            "label": "Groq",
            "base_url": "https://api.groq.com/openai/v1",
            "api_key": "",
            "model": "llama-3.3-70b-versatile",
        },
        "openrouter": {
            "label": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": "",
            "model": "openrouter/auto",
        },
        "arena": {
            "label": "Arena AI",
            "base_url": "https://api.arena.ai/v1",
            "api_key": "",
            "model": "arena-auto",
        },
        "mock": {
            "label": "Mock (offline testing)",
            "base_url": "",
            "api_key": "mock",
            "model": "mock-1",
        },
    },
    "server": {"host": "0.0.0.0", "port": 8787, "open_browser": False},
    "agent": {
        "max_iterations": 25,
        "max_tokens": 4096,
        "system_prompt": "",       # optional extra appended to the persona
        "persona": "ultron",       # ultron | neutral | path to .md file
    },
    "learning": {
        "enabled": True,           # self-learning loop (skills from experience)
        "reflect": True,           # reflect after tasks and persist skills/facts
        "nudge": True,             # remind itself mid-run to persist knowledge
        "max_skills_in_prompt": 40,
        "max_facts_in_prompt": 25,
    },
    "safety": {
        "allow_dangerous_commands": False,
        "allow_system_writes": False,   # writes into /etc, C:\Windows, .git
        "auto_confirm_installs": False, # auto-approve package installs in headless runs
    },
    "features": {
        "browser": "auto",         # auto | playwright | none
        "taskbolt_default_kind": "website",
    },
}


# --------------------------------------------------------------------------
# Config load / save
# --------------------------------------------------------------------------

_cache: Optional[Dict[str, Any]] = None


def _deep_merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load_toml_defaults() -> Dict[str, Any]:
    if not TOML_CONFIG.is_file():
        return {}
    try:
        import tomllib  # py3.11+
    except ImportError:  # pragma: no cover - py3.10
        return {}
    try:
        with open(TOML_CONFIG, "rb") as fh:
            data = tomllib.load(fh)
        # accept either top-level keys or an [ultroncli] table
        return data.get("ultroncli", data)
    except Exception:
        return {}


def config_path() -> Path:
    return udata_root() / "config.json"


def load_config() -> Dict[str, Any]:
    """Merged configuration: defaults < TOML < UData/config.json < env."""
    global _cache
    cfg = dict(DEFAULTS)
    cfg = _deep_merge(cfg, _load_toml_defaults())
    cpath = config_path()
    if cpath.is_file():
        try:
            with open(cpath, "r", encoding="utf-8") as fh:
                cfg = _deep_merge(cfg, json.load(fh))
        except Exception:
            pass
    # environment key fallbacks
    for env, (prov, field) in ENV_KEY_MAP.items():
        val = os.environ.get(env, "")
        if not val:
            continue
        if prov is None:
            cfg[field] = val
        else:
            cfg.setdefault("providers", {}).setdefault(prov, {})[field] = val
    _cache = cfg
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    """Persist user settings to UData/config.json (API keys stay local)."""
    global _cache
    ensure_udata()
    cpath = config_path()
    tmp = cpath.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, cpath)
    _cache = cfg


def get_config() -> Dict[str, Any]:
    global _cache
    if _cache is None:
        return load_config()
    return _cache


def invalidate_cache() -> None:
    global _cache
    _cache = None


def masked_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Config copy with API keys masked - safe to send to the browser UI."""
    cfg = cfg or load_config()
    out = json.loads(json.dumps(cfg))
    for prov, p in out.get("providers", {}).items():
        key = p.get("api_key", "")
        if key:
            p["api_key_set"] = True
            p["api_key"] = ""
            p["api_key_hint"] = ("*" * 4) + key[-4:] if len(key) > 4 else "****"
        else:
            p["api_key_set"] = False
    return out


# --------------------------------------------------------------------------
# UData
# --------------------------------------------------------------------------

def ensure_udata() -> Path:
    """Create UData and every sorted subfolder; write the index README once."""
    root = udata_root()
    root.mkdir(parents=True, exist_ok=True)
    for name in FOLDERS:
        (root / name).mkdir(exist_ok=True)
    readme = root / "README.md"
    if not readme.exists():
        try:
            readme.write_text(_udata_readme(), encoding="utf-8")
        except Exception:
            pass
    return root


def udata_path(*parts: str, create_parent: bool = True) -> Path:
    """Resolve a path inside UData (auto-creates the parent folder)."""
    ensure_udata()
    p = udata_root().joinpath(*parts)
    if create_parent:
        p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _udata_readme() -> str:
    lines = [
        "# UData - UltronCLI storage",
        "",
        "Every file UltronCLI creates lives here, sorted by purpose.",
        "Generated automatically on first run. Safe to back up; safe to delete",
        "`cache/` any time. API keys live in `config.json` and never leave this",
        "machine (the UI only ever receives masked keys).",
        "",
        "| Folder | What goes here |",
        "|--------|----------------|",
    ]
    for name, desc in FOLDERS.items():
        lines.append(f"| `{name}/` | {desc} |")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def slugify(text: str, max_len: int = 48) -> str:
    text = (text or "untitled").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return (text[:max_len].rstrip("-")) or "untitled"


def now_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def log_line(folder: str, name: str, text: str) -> Path:
    """Append a line to a log file inside UData/<folder>/."""
    path = udata_path(folder, name)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(text.rstrip() + "\n")
    return path


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
