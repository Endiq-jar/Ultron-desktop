"""Tests for ULTRON v2.6.0: Claude Code (OpenRouter Anthropic API) coding routing."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ultron import APP_VERSION
from ultron.brain import BADGE_GEMINI, UltronBrain
from ultron.coding_agent import (
    BADGE_CLAUDE_CODE,
    CODING_BACKEND_CLAUDE,
    CODING_BACKEND_FREE,
    VALID_CODING_BACKENDS,
    build_claude_env,
    format_claude_export_snippets,
    normalize_claude_base_url,
    run_claude_code,
)
from ultron.config import ConfigManager
from ultron.exceptions import ProviderNotConfiguredError
from ultron.logger import redact_secrets


def test_version_v26_and_url_normalization() -> None:
    assert APP_VERSION == "2.6.1"
    assert VALID_CODING_BACKENDS == (CODING_BACKEND_FREE, CODING_BACKEND_CLAUDE)
    assert normalize_claude_base_url("https://openrouter.ai/api/v1") == "https://openrouter.ai/api"
    assert normalize_claude_base_url("https://openrouter.ai/api/") == "https://openrouter.ai/api"
    assert normalize_claude_base_url("https://openrouter.ai/api") == "https://openrouter.ai/api"


def test_claude_env_and_safe_snippets() -> None:
    env = build_claude_env(
        "sk-or-v1-secret-test-key",
        base_url="https://openrouter.ai/api/v1",
        sonnet_model="anthropic/claude-sonnet-4.6",
        haiku_model="anthropic/claude-haiku-4.5",
        inherit_os_env=False,
    )
    assert env["OPENROUTER_API_KEY"] == "sk-or-v1-secret-test-key"
    assert env["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-or-v1-secret-test-key"
    assert env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "anthropic/claude-sonnet-4.6"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "anthropic/claude-haiku-4.5"

    cl_snip = format_claude_export_snippets()
    assert "<your-openrouter-api-key>" in cl_snip
    assert 'export ANTHROPIC_API_KEY=""' in cl_snip
    assert 'https://openrouter.ai/api"' in cl_snip


def test_run_claude_http_and_cli() -> None:
    # Missing key fails honestly
    with pytest.raises(ProviderNotConfiguredError):
        run_claude_code(openrouter_api_key="", messages=[{"role": "user", "content": "Write sort"}])

    # Direct HTTP fallback hits /api/v1/messages (NOT /api/v1/v1/messages)
    captured: dict = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        r = MagicMock()
        r.ok = True
        r.status_code = 200
        r.encoding = "utf-8"
        r.json.return_value = {"model": "anthropic/claude-sonnet-4.6", "content": [{"type": "text", "text": "def f(): pass"}]}
        return r

    with patch("ultron.coding_agent.shutil.which", return_value=None), patch("ultron.coding_agent.requests.post", side_effect=fake_post):
        res = run_claude_code(
            openrouter_api_key="sk-or-test123456",
            base_url="https://openrouter.ai/api/v1",
            messages=[{"role": "user", "content": "Write Python stub"}],
        )
    assert res.badge == BADGE_CLAUDE_CODE
    assert captured["url"] == "https://openrouter.ai/api/v1/messages"
    assert captured["headers"]["Authorization"] == "Bearer sk-or-test123456"
    assert "def f(): pass" in res.text

    # CLI path passes isolated env with ANTHROPIC_API_KEY=""
    cli_env: dict = {}

    def fake_run(argv, shell=False, env=None, **kw):
        cli_env["argv"] = argv
        cli_env["env"] = env
        out = MagicMock()
        out.returncode = 0
        out.stdout = "CLI answer"
        out.stderr = ""
        return out

    with patch("ultron.coding_agent.shutil.which", return_value="/usr/bin/claude"), patch("ultron.coding_agent.subprocess.run", side_effect=fake_run):
        res2 = run_claude_code(openrouter_api_key="sk-or-test123456", messages=[{"role": "user", "content": "Fix bug"}])
    assert res2.via_cli is True and res2.text == "CLI answer"
    assert cli_env["env"]["ANTHROPIC_API_KEY"] == ""
    assert cli_env["env"]["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api"


def test_brain_routes_coding_only_when_selected_and_redacts_secrets(tmp_path: Path) -> None:
    mgr = ConfigManager(data_dir=tmp_path)
    cfg = mgr.config
    cfg.coding_backend = CODING_BACKEND_CLAUDE
    cfg.stream_responses = False
    mgr.save(cfg, new_gemini_api_key="AIzaSyDummyGeminiKey1234567890123456", new_openrouter_api_key="sk-or-dummy-1234567890")

    # Zero keys inside plain config.json
    raw_cfg = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert "sk-or-dummy" not in raw_cfg
    assert "codex" not in raw_cfg.lower()
    assert "REDACTED" in redact_secrets('{"anthropic_auth_token": "tok_secret_value_123"}')

    fake_gemini = MagicMock()
    fake_gemini.get_cached_free_models.return_value = []
    fake_gemini.generate_chat.return_value = MagicMock(text="General chat answer", model="gemini-4-hydrogen", fallback_note="")

    brain = UltronBrain(mgr, gemini_client=fake_gemini, ollama_client=MagicMock(), openrouter_client=MagicMock())

    # 1. Non-coding chat stays strictly on FREE provider (Gemini Free)
    r_gen = brain.ask([{"role": "user", "content": "What is the capital of France?"}])
    assert r_gen.provider_badge == BADGE_GEMINI

    # 2. Coding request routes to Claude Code
    with patch("ultron.brain.run_claude_code") as mock_cc:
        mock_cc.return_value = MagicMock(text="```python\npass\n```", model="anthropic/claude-sonnet-4.6", note="Claude OK")
        r_code = brain.ask([{"role": "user", "content": "Write a Python function to reverse a linked list"}])
    assert r_code.provider_badge == BADGE_CLAUDE_CODE

    # 3. Free default never calls Claude Code
    mgr.update(coding_backend=CODING_BACKEND_FREE)
    r_free = brain.ask([{"role": "user", "content": "Debug this Python traceback"}], task_override="coding")
    assert r_free.provider_badge == BADGE_GEMINI

    # 4. Unknown/removed backend value (e.g. old 'codex' in config) falls back safely to 'free'
    mgr.update(coding_backend="codex")
    assert mgr.config.coding_backend == CODING_BACKEND_FREE


def test_ui_v26_coding_config_card(tmp_path: Path) -> None:
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        from ultron.app import UltronApp

        app = UltronApp(root, data_dir=tmp_path)
        app.show_page("settings")
        root.update_idletasks()
        assert app._var_claude_base_url.get() == "https://openrouter.ai/api"
        assert app._var_claude_sonnet_model.get() == "anthropic/claude-sonnet-4.6"
        assert not hasattr(app, "_var_codex_base_url")
        assert not hasattr(app, "_lbl_openai_key_status")
    finally:
        root.destroy()
