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
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def repo_root() -> Path:
    """Repository root (parent of the ultroncli package)."""
    return Path(__file__).resolve().parent.parent


# frozen (PyInstaller) UData location, computed once
_frozen_udata: Optional[Path] = None


def _frozen_udata_dir() -> Path:
    """UData for a packaged exe: next to the .exe, not in the temp
    _MEIPASS extract dir (which is wiped when the app closes).
    Falls back to the user profile if the exe folder is not writable
    (e.g. Program Files)."""
    exe_dir = Path(sys.executable).resolve().parent
    candidate = exe_dir / "UData"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return candidate
    except OSError:
        if os.name == "nt":
            appdata = os.environ.get("LOCALAPPDATA")
            base = Path(appdata or Path.home()) / "UltronCLI"
        else:
            base = Path.home() / ".ultroncli"
        alt = base / "UData"
        alt.mkdir(parents=True, exist_ok=True)
        return alt


def udata_root() -> Path:
    """Root of UData - all runtime files are stored here.

    Precedence: ULTRON_UDATA env > packaged exe folder (frozen) > repo.
    """
    env = os.environ.get("ULTRON_UDATA")
    if env:
        return Path(env).expanduser().resolve()
    if getattr(sys, "frozen", False):
        global _frozen_udata
        if _frozen_udata is None:
            _frozen_udata = _frozen_udata_dir()
        return _frozen_udata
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
    "NVIDIA_NIM_API_KEY": ("nvidia", "api_key"),
    "NVIDIA_API_KEY": ("nvidia", "api_key"),
    "ULTRON_PROVIDER": (None, "provider"),
}

DEFAULTS: Dict[str, Any] = {
    "provider": "gemini",          # gemini | groq | openrouter | nvidia | mock
    "providers": {
        "gemini": {
            "label": "Google Gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "api_key": "",
            "model": "gemini-3.8-flash",
        },
        "groq": {
            "label": "Groq",
            "base_url": "https://api.groq.com/openai/v1",
            "api_key": "",
            "model": "openai/gpt-oss-120b",
        },
        "openrouter": {
            "label": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": "",
            "model": "z-ai/glm-5.3:free",
        },
        "nvidia": {
            "label": "NVIDIA NIM",
            "base_url": "https://integrate.api.nvidia.com/v1",
            "api_key": "",
            "model": "nvidia/nemotron-3-ultra-550b-a55b",
        },
        "mock": {
            "label": "Mock (offline testing)",
            "base_url": "",
            "api_key": "mock",
            "model": "mock-1",
        },
    },
    # ---- intelligent routing (Part 2) ----
    "routing": {
        "enabled": True,              # automatic provider selection
        "strategy": "cascade",        # cascade = user's provider chain;
                                      # task = per-task-type preferences
        "auto_failover": True,        # switch provider on error/timeout
        "max_failover_attempts": 4,   # distinct providers per request
        "max_models_per_provider": 0, # 0 = every model before switching
        "timeout_seconds": 90,
        "prefer_free_models": True,   # OpenRouter free models only when auto
        "daily_token_budget": 500000, # cost protection (0 = unlimited)
        "parallel_enabled": False,    # optional multi-provider comparison
        "parallel_providers": ["gemini", "groq", "openrouter"],
        # the cascade: ALL Gemini models, then ALL Groq models, then
        # OpenRouter, then NVIDIA NIM - skip unconfigured providers
        "fallback_order": ["gemini", "groq", "openrouter", "nvidia"],
        "preferences": {},            # override DEFAULT_PREFERENCES per type
                                      # (used when strategy = "task")
    },
    # ---- Windows PC control (Parts 3-12) ----
    "pc": {
        "enabled": True,              # master switch for PC automation
        "require_approval_level": 2,  # actions >= this level need confirm
        "auto_approve_level1": True,
        "emergency_stop": False,      # UI can flip this instantly
        "browser_enabled": True,
        "vision": {"enabled": True, "ocr": "auto",   # auto|pytesseract|none
                    "capture_engine": "auto"},        # auto|mss|pil
        "allow_app_close": True,
        "powershell_timeout": 120,
    },
    # ---- security (Part 12) ----
    "security": {
        "encrypt_keys": "auto",       # auto | true | false (Fernet if available)
        "log_commands": True,
        "redact_secrets_in_logs": True,
    },
    "server": {"host": "0.0.0.0", "port": 8787, "open_browser": False},
    "agent": {
        "max_iterations": 25,
        # output budget: deep thinking shares this cap with the visible
        # answer (reasoning tokens count against it), so it stays generous
        "max_tokens": 8192,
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
    # the Arena provider was removed from the product: drop its saved
    # provider block (deep-merge would re-add it over the defaults)
    provs = cfg.get("providers")
    if isinstance(provs, dict) and "arena" in provs:
        provs.pop("arena", None)
    # the old default output budget (4096) is too small for always-on
    # deep thinking - reasoning tokens share the cap with the answer
    # and a high-effort thought process can consume it all; lift the
    # stale default (explicit user values other than 4096 are respected)
    agent = cfg.get("agent")
    if isinstance(agent, dict) and int(agent.get("max_tokens") or 0) == 4096:
        agent["max_tokens"] = 8192
    # migrate stale SAVED cascade orders: any config written by an
    # older build keeps its old fallback_order forever (saved values
    # override these defaults) - upgrade the known old chains to the
    # current one: gemini -> groq -> openrouter -> nvidia
    routing = cfg.get("routing")
    if isinstance(routing, dict):
        saved = list(routing.get("fallback_order") or ())
        # the Arena provider was removed from the product: strip it
        # from any saved chain (including custom user chains)
        cleaned = [p for p in saved if p != "arena"]
        if cleaned != saved:
            routing["fallback_order"] = cleaned
            saved = cleaned
        # ...and from saved per-task preferences (falls back to the
        # built-in table for that task type)
        prefs = routing.get("preferences")
        if isinstance(prefs, dict) and any(v == "arena"
                                          for v in prefs.values()):
            try:
                from ultroncli.ai.router import DEFAULT_PREFERENCES as _dp
            except Exception:
                _dp = {}
            for k in list(prefs):
                if prefs[k] == "arena":
                    prefs[k] = _dp.get(k, "gemini")
        saved_order = tuple(saved)
        if saved_order in (
            ("openrouter", "gemini"),
            ("gemini", "nvidia", "groq", "openrouter"),
        ):
            routing["fallback_order"] = list(
                DEFAULTS["routing"]["fallback_order"])
            # those builds also saved the old 3-provider cap, which
            # would never reach nvidia in the new chain
            if int(routing.get("max_failover_attempts") or 0) < 4:
                routing["max_failover_attempts"] = 4
    # environment key fallbacks
    for env, (prov, field) in ENV_KEY_MAP.items():
        val = os.environ.get(env, "")
        if not val:
            continue
        if prov is None:
            cfg[field] = val
        else:
            cfg.setdefault("providers", {}).setdefault(prov, {})[field] = val
    # decrypt secrets stored at rest (security.py)
    try:
        from ultroncli.security import decrypt_config
        cfg = decrypt_config(cfg)
    except Exception:
        pass
    _cache = cfg
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    """Persist user settings to UData/config.json (API keys stay local,
    encrypted at rest when `cryptography` is available)."""
    global _cache
    ensure_udata()
    # in-memory cache keeps plaintext for runtime use
    _cache = cfg
    try:
        from ultroncli.security import encrypt_config, harden_config_file
        to_disk = encrypt_config(cfg)
    except Exception:
        to_disk, harden_config_file = cfg, (lambda: None)
    cpath = config_path()
    tmp = cpath.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(to_disk, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, cpath)
    try:
        harden_config_file()
    except Exception:
        pass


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
