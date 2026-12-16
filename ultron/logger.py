"""Application logging with automatic secret redaction."""

from __future__ import annotations

import logging
import re
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import LOGS_DIR

REDACTED = "[REDACTED]"

# Patterns matching API keys, bearer tokens, auth headers, and JSON secret fields
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Google AI / Gemini API keys (AIza...)
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    # Generic prefixed API keys (sk-..., ghp_..., etc.)
    re.compile(r"\bsk-[0-9A-Za-z_\-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b"),
    # HTTP header forms: x-goog-api-key: <value>, Authorization: Bearer <value>
    re.compile(
        r"(?i)\b(x-goog-api-key|authorization|api[-_]?key)\b(\s*[:=]\s*)(['\"]?)"
        r"(?:Bearer\s+)?([A-Za-z0-9_\-\.]{8,})\3"
    ),
    # Query string form: ?key=<value> or &api_key=<value>
    re.compile(r"(?i)([?&](?:key|api_key|token|access_token)=)([^&\s'\"]{6,})"),
    # JSON / dict fields holding secrets
    re.compile(
        r"(?i)(['\"]?(?:gemini_api_key|openrouter_api_key|online_api_key|openai_api_key|codex_api_key|anthropic_auth_token|api_key|"
        r"password|secret|access_token|credential)['\"]?\s*[:=]\s*['\"])"
        r"([^'\"]{4,})(['\"])"
    ),
)

_registered_secrets_lock = threading.Lock()
_registered_secrets: set[str] = set()


def register_secret_for_redaction(secret: str | None) -> None:
    """Register an active secret string so it is scrubbed from all log output."""
    if not secret:
        return
    cleaned = secret.strip()
    if len(cleaned) < 6:
        return
    with _registered_secrets_lock:
        _registered_secrets.add(cleaned)


def unregister_secret_for_redaction(secret: str | None) -> None:
    """Remove a previously registered secret (e.g., when cleared)."""
    if not secret:
        return
    with _registered_secrets_lock:
        _registered_secrets.discard(secret.strip())


def redact_secrets(text: str) -> str:
    """Scrub known registered secrets and common credential patterns from text."""
    if not text:
        return text

    sanitized = str(text)

    # First replace exact runtime secrets registered by CredentialStore
    with _registered_secrets_lock:
        secrets_snapshot = list(_registered_secrets)
    for secret in secrets_snapshot:
        if secret in sanitized:
            sanitized = sanitized.replace(secret, REDACTED)

    # Apply regex pattern scrubbing
    sanitized = _SECRET_PATTERNS[0].sub(REDACTED, sanitized)
    sanitized = _SECRET_PATTERNS[1].sub(REDACTED, sanitized)
    sanitized = _SECRET_PATTERNS[2].sub(REDACTED, sanitized)
    sanitized = _SECRET_PATTERNS[3].sub(rf"\1\2\3{REDACTED}\3", sanitized)
    sanitized = _SECRET_PATTERNS[4].sub(rf"\1{REDACTED}", sanitized)
    sanitized = _SECRET_PATTERNS[5].sub(rf"\1{REDACTED}\3", sanitized)
    return sanitized


def contains_potential_secret(text: str) -> bool:
    """Return True if text appears to contain an API key or similar secret token."""
    if not text:
        return False
    if _SECRET_PATTERNS[0].search(text) or _SECRET_PATTERNS[1].search(text) or _SECRET_PATTERNS[2].search(text):
        return True
    with _registered_secrets_lock:
        for secret in _registered_secrets:
            if secret in text:
                return True
    return False


class RedactingFormatter(logging.Formatter):
    """Logging formatter that strips sensitive data from every rendered log line."""

    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return redact_secrets(formatted)


class RedactingFilter(logging.Filter):
    """Logging filter that redacts record messages and args before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = redact_secrets(rendered)
            record.args = ()
        except Exception:
            record.msg = redact_secrets(str(record.msg))
            record.args = ()
        return True


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> logging.Logger:
    """Configure ULTRON's root logger with rotating redacted file logging."""
    logger = logging.getLogger("ultron")
    logger.setLevel(level)

    if getattr(logger, "_ultron_configured", False):
        return logger

    target_dir = log_dir or LOGS_DIR
    fmt = RedactingFormatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = RedactingFilter()

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        log_file = target_dir / "ultron.log"
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        file_handler.addFilter(redactor)
        logger.addHandler(file_handler)
    except OSError:
        # Proceed gracefully without file logging if filesystem is read-only
        pass

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    stream_handler.addFilter(redactor)
    logger.addHandler(stream_handler)

    logger.propagate = False
    logger._ultron_configured = True  # type: ignore[attr-defined]
    return logger


def get_logger(name: str = "ultron") -> logging.Logger:
    """Get a child logger under the 'ultron' namespace."""
    root = setup_logging()
    if name == "ultron" or name.startswith("ultron."):
        return logging.getLogger(name)
    return root.getChild(name)
