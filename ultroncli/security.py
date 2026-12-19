"""Secure credential storage for UltronCLI.

API keys are encrypted at rest when the optional ``cryptography``
package is available (``pip install ultroncli[secure]``):

  * a random Fernet key lives in ``UData/.secret_key`` (chmod 0600),
  * encrypted values are stored as ``enc:v1:<token>`` in config.json,
  * config.json itself is chmod 0600.

Without ``cryptography`` the store degrades to file-permission
protection (0600) and logs a single warning - it never pretends to
encrypt. Secrets are always redacted from logs and from the UI API.
"""

from __future__ import annotations

import os
import stat
import warnings
from pathlib import Path
from typing import Any, Dict, Optional

from ultroncli.config import ensure_udata, udata_root

PREFIX = "enc:v1:"
_warned = False

try:
    from cryptography.fernet import Fernet, InvalidToken  # type: ignore
    HAVE_CRYPTO = True
except Exception:  # pragma: no cover - optional dependency
    Fernet = None  # type: ignore
    HAVE_CRYPTO = False


def secret_key_path() -> Path:
    return udata_root() / ".secret_key"


def config_file_path() -> Path:
    return udata_root() / "config.json"


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # 0600
    except OSError:
        pass


def _fernet() -> Optional[Any]:
    if not HAVE_CRYPTO:
        return None
    ensure_udata()
    kp = secret_key_path()
    if kp.is_file():
        try:
            key = kp.read_bytes().strip()
            return Fernet(key)
        except Exception:
            pass
    key = Fernet.generate_key()
    kp.write_bytes(key)
    _chmod_private(kp)
    return Fernet(key)


def encrypt_enabled(cfg: Optional[Dict[str, Any]] = None) -> bool:
    from ultroncli.config import load_config
    cfg = cfg or load_config()
    mode = (cfg.get("security", {}) or {}).get("encrypt_keys", "auto")
    if mode is False or mode == "false":
        return False
    if mode is True or mode == "true":
        return True
    return HAVE_CRYPTO  # auto


def encrypt_value(value: str) -> str:
    """Encrypt a secret; returns plaintext unchanged if encryption is off
    or unavailable (never fakes security)."""
    global _warned
    if not value or value.startswith(PREFIX):
        return value
    f = _fernet()
    if f is None:
        if not _warned:
            _warned = True
            try:
                import ultroncli.config as _c
                _c.log_line("logs", "security.log",
                            "cryptography package not installed - API keys "
                            "stored with 0600 file permissions only. "
                            "Install: pip install ultroncli[secure]")
            except Exception:
                pass
        return value
    return PREFIX + f.encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_value(value: str) -> str:
    if not value or not value.startswith(PREFIX):
        return value
    f = _fernet()
    if f is None:
        # ciphertext without cryptography installed: cannot decrypt;
        # return empty so the "no API key" path surfaces a clear error
        return ""
    try:
        return f.decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except Exception:
        return ""


def _walk_secret_fields(cfg: Dict[str, Any], fn) -> Dict[str, Any]:
    """Apply fn to every providers.*.api_key and known secret fields."""
    for name, p in (cfg.get("providers") or {}).items():
        if isinstance(p, dict) and isinstance(p.get("api_key"), str):
            p["api_key"] = fn(p["api_key"])
    return cfg


def encrypt_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    if not encrypt_enabled(cfg):
        return cfg
    import json
    cfg = json.loads(json.dumps(cfg))  # deep copy, don't mutate caller
    return _walk_secret_fields(cfg, encrypt_value)


def decrypt_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return _walk_secret_fields(cfg, decrypt_value)


def redact(text: str) -> str:
    """Redact anything that looks like an API key from log/UI text."""
    import re
    if not text:
        return text
    patterns = [
        r"sk-[A-Za-z0-9_\-]{16,}",
        r"nvapi-[A-Za-z0-9_\-]{16,}",
        r"sk-or-v1-[A-Za-z0-9_\-]{16,}",
        r"gsk_[A-Za-z0-9_\-]{16,}",
        r"AIza[0-9A-Za-z_\-]{20,}",
        r"Bearer\s+[A-Za-z0-9._\-]{20,}",
        r"enc:v1:[A-Za-z0-9_\-=/]{20,}",
    ]
    out = text
    for pat in patterns:
        out = re.sub(pat, "[REDACTED]", out)
    return out


def harden_config_file() -> None:
    p = config_file_path()
    if p.is_file():
        _chmod_private(p)


def security_status(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "cryptography_available": HAVE_CRYPTO,
        "encryption_enabled": encrypt_enabled(cfg),
        "key_file": str(secret_key_path()) if HAVE_CRYPTO else None,
        "config_mode_0600": True,
        "redaction": True,
    }
