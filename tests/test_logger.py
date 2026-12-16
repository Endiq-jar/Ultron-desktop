"""Tests verifying API keys and credentials are redacted from logs."""

from __future__ import annotations

import logging
from pathlib import Path

from ultron.logger import (
    REDACTED,
    RedactingFilter,
    RedactingFormatter,
    contains_potential_secret,
    redact_secrets,
    register_secret_for_redaction,
    unregister_secret_for_redaction,
)


def test_redacts_gemini_key_patterns() -> None:
    fake_key = "AIzaSyFAKEKEY998877665544332211abcdefg"
    text = f"Request failed with header x-goog-api-key: {fake_key}"
    out = redact_secrets(text)
    assert fake_key not in out
    assert REDACTED in out


def test_redacts_query_param_and_json_secret() -> None:
    s1 = "https://example.com/api?key=SUPERSECRETTOKEN12345&foo=bar"
    assert "SUPERSECRETTOKEN12345" not in redact_secrets(s1)

    s2 = '{"gemini_api_key": "my_private_test_value_999", "mode": "hybrid"}'
    out2 = redact_secrets(s2)
    assert "my_private_test_value_999" not in out2
    assert '"mode": "hybrid"' in out2


def test_redacts_registered_custom_secret() -> None:
    custom = "ultron-custom-secret-token-xyz-987654"
    register_secret_for_redaction(custom)
    try:
        assert contains_potential_secret(f"Here is {custom}")
        assert custom not in redact_secrets(f"Debug output: {custom}")
    finally:
        unregister_secret_for_redaction(custom)


def test_log_formatter_and_filter_never_emit_secrets(tmp_path: Path) -> None:
    fake_key = "AIzaSyLOGLEAKTEST1234567890abcdefghijk"
    log_file = tmp_path / "test_redaction.log"
    logger = logging.getLogger("ultron_test_redact")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(RedactingFormatter("%(levelname)s %(message)s"))
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)

    logger.info("Sending key=%s via x-goog-api-key: %s", fake_key, fake_key)
    handler.flush()
    handler.close()

    content = log_file.read_text(encoding="utf-8")
    assert fake_key not in content
    assert REDACTED in content
