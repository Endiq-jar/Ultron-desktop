"""Tests for OpenRouter Free client, Gemini free-tier filter, and smart task routing."""

from __future__ import annotations

import json
import threading
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ultron import AI_MODE_HYBRID, AI_MODE_OPENROUTER, APP_VERSION
from ultron.app import UltronApp
from ultron.brain import (
    BADGE_GEMINI,
    BADGE_HYBRID_FALLBACK,
    BADGE_OPENROUTER,
    UltronBrain,
)
from ultron.config import ConfigManager, UltronConfig
from ultron.credentials import CredentialStore
from ultron.exceptions import (
    AuthenticationError,
    ProviderConnectionError,
    RateLimitError,
    SecurityRefusalError,
    UserCancelledError,
)
from ultron.gemini_client import GeminiClient, GeminiResponse
from ultron.logger import redact_secrets
from ultron.ollama_client import OllamaResponse
from ultron.openrouter_client import OpenRouterClient, OpenRouterResponse
from ultron.task_router import (
    TASK_AUDIO,
    TASK_CODING,
    TASK_IMAGE,
    TASK_OTHER,
    TASK_REASONING,
    TASK_TEXT,
    TASK_VIDEO,
    detect_task_category,
    is_free_gemini_model,
    is_free_openrouter_pricing,
    select_free_gemini_model,
    select_free_openrouter_models,
)


def test_app_version_v23() -> None:
    assert APP_VERSION == "2.6.1"


def test_detect_task_categories_keywords_extensions_and_override() -> None:
    assert detect_task_category([{"role": "user", "content": "Hello, how are you?"}]) == TASK_TEXT
    assert detect_task_category([{"role": "user", "content": "Debug this Python traceback exception"}]) == TASK_CODING
    assert detect_task_category([{"role": "user", "content": "Prove this math theorem step-by-step"}]) == TASK_REASONING
    assert detect_task_category([{"role": "user", "content": "Analyze this screenshot image"}]) == TASK_IMAGE
    assert detect_task_category([{"role": "user", "content": "Summarize this mp4 video clip"}]) == TASK_VIDEO
    assert detect_task_category([{"role": "user", "content": "Transcribe this wav audio file"}]) == TASK_AUDIO
    assert detect_task_category([{"role": "user", "content": "Summarize"}], attached_extension=".py") == TASK_CODING
    assert detect_task_category([{"role": "user", "content": "Hi"}], override=TASK_OTHER) == TASK_OTHER


def test_gemini_free_only_filter_excludes_paid_models() -> None:
    for free_id in (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
    ):
        assert is_free_gemini_model(free_id) is True

    for paid_id in (
        "gemini-4-carbon",
        "gemini-4-neon",
        "gemini-4-argon",
        "gemini-3.1-pro-preview",
        "gemini-nano-banana-2.1",
        "gemini-3-pro-image",
        "gemini-omni-1.1-flash",
        "veo-3.0-generate",
        "imagen-4.0-fast",
        "gemini-embedding-2",
        "gemini-3.8-flash-tts",
    ):
        assert is_free_gemini_model(paid_id) is False

    # Paid preferred model must be replaced with free model
    sel = select_free_gemini_model(TASK_CODING, preferred="gemini-4-carbon", auto_route=False)
    assert is_free_gemini_model(sel.model)
    assert "paid-only" in sel.note.lower()

    # Media generation request gets honest free-only note
    gen_sel = select_free_gemini_model(
        TASK_IMAGE,
        messages=[{"role": "user", "content": "Generate an image of a red dragon"}],
    )
    assert is_free_gemini_model(gen_sel.model)
    assert "paid-only" in gen_sel.note.lower()


def test_openrouter_free_pricing_filter_and_task_routing() -> None:
    catalog = [
        {"id": "openai/gpt-5", "pricing": {"prompt": "0.00001", "completion": "0.00002"}, "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}},
        {"id": "openrouter/free", "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}},
        {"id": "fake/scam:free", "pricing": {"prompt": "0.001", "completion": "0"}, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}},
        {"id": "nvidia/nemotron-3.5-super-vl-120b-a12b:free", "pricing": {"prompt": "0", "completion": "0"}, "context_length": 1000000, "architecture": {"input_modalities": ["text", "image", "video"], "output_modalities": ["text"]}},
        {"id": "meta/muse-coder:free", "pricing": {"prompt": "0", "completion": "0"}, "context_length": 200000, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}},
        {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "pricing": {"prompt": "0", "completion": "0"}, "context_length": 1000000, "supported_parameters": ["reasoning"], "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}},
        {"id": "google/gemma-4-31b-it:free", "pricing": {"prompt": "0", "completion": "0"}, "context_length": 262000, "architecture": {"input_modalities": ["text", "image", "audio"], "output_modalities": ["text"]}},
    ]

    assert is_free_openrouter_pricing(catalog[0]) is False
    assert is_free_openrouter_pricing(catalog[1]) is True
    assert is_free_openrouter_pricing(catalog[2]) is False

    p_code, fb_code, _ = select_free_openrouter_models(TASK_CODING, catalog=catalog)
    assert p_code == "meta/muse-coder:free"
    assert "openai/gpt-5" not in fb_code
    assert "fake/scam:free" not in fb_code
    assert "openrouter/free" in fb_code

    p_vid, _, _ = select_free_openrouter_models(TASK_VIDEO, catalog=catalog)
    assert p_vid == "nvidia/nemotron-3.5-super-vl-120b-a12b:free"

    p_aud, _, _ = select_free_openrouter_models(TASK_AUDIO, catalog=catalog)
    assert p_aud == "google/gemma-4-31b-it:free"

    p_reas, _, _ = select_free_openrouter_models(TASK_REASONING, catalog=catalog)
    assert p_reas == "nvidia/nemotron-3-ultra-550b-a55b:free"


def test_openrouter_client_list_free_failover_auth_and_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    client = OpenRouterClient()

    class MockResp:
        def __init__(self, status_code=200, json_data=None, lines=None, headers=None, text=""):
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self._json = json_data
            self._lines = lines or []
            self.headers = headers or {}
            self.text = text
            self.encoding = "ISO-8859-1"

        def json(self):
            return self._json

        def iter_lines(self, decode_unicode=False):
            assert decode_unicode is False
            return iter(self._lines)

        def close(self):
            pass

    # 1. list_free_models excludes paid entries
    monkeypatch.setattr(
        client._session,
        "get",
        lambda *a, **k: MockResp(json_data={
            "data": [
                {"id": "paid/model", "pricing": {"prompt": "0.01", "completion": "0.02"}},
                {"id": "google/gemma-4-31b-it:free", "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"input_modalities": ["text", "image"]}},
            ]
        }),
    )
    free_list = client.list_free_models("sk-or-v1-testkey1234567890abcdef")
    ids = [m.id for m in free_list]
    assert "paid/model" not in ids
    assert "openrouter/free" in ids
    assert "google/gemma-4-31b-it:free" in ids

    # 2. Paid model passed to generate_chat is stripped; 429 fails over to openrouter/free
    requested: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        requested.append(json["model"])
        if len(requested) == 1:
            return MockResp(status_code=429, json_data={"error": {"message": "Rate limited"}}, headers={"X-RateLimit-Remaining": "0"})
        return MockResp(
            status_code=200,
            json_data={"model": "nvidia/nemotron-3-ultra-550b-a55b:free", "choices": [{"message": {"content": "Free OK — Endiq"}}]},
        )

    monkeypatch.setattr(client._session, "post", fake_post)
    res = client.generate_chat(
        api_key="sk-or-v1-testkey1234567890abcdef",
        model="openai/gpt-5",  # paid — must be blocked!
        fallback_models=["google/gemma-4-31b-it:free", "openrouter/free"],
        messages=[{"role": "user", "content": "Hi"}],
        retry_delay_s=0.0,
    )
    assert "openai/gpt-5" not in requested
    assert res.model == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert res.fallback_note != ""

    # 3. 401 fails fast without failover
    calls_401 = []
    def fake_401(*a, **k):
        calls_401.append(1)
        return MockResp(status_code=401, json_data={"error": {"message": "Invalid key"}})
    monkeypatch.setattr(client._session, "post", fake_401)
    with pytest.raises(AuthenticationError):
        client.generate_chat(
            api_key="sk-or-v1-badkey1234567890abcdef",
            model="google/gemma-4-31b-it:free",
            fallback_models=["openrouter/free"],
            messages=[{"role": "user", "content": "Hi"}],
            retry_delay_s=0.0,
        )
    assert len(calls_401) == 1

    # 4. UTF-8 SSE streaming decodes em-dash cleanly
    sse_line = json.dumps({"model": "openrouter/free", "choices": [{"delta": {"content": "Stream — works!"}}]}).encode("utf-8")
    monkeypatch.setattr(client._session, "post", lambda *a, **k: MockResp(lines=[b": OPENROUTER PROCESSING", b"data: " + sse_line, b"data: [DONE]"]))
    chunks: list[str] = []
    sres = client.generate_chat(
        api_key="sk-or-v1-testkey1234567890abcdef",
        model="openrouter/free",
        messages=[{"role": "user", "content": "Test"}],
        stream=True,
        on_chunk=chunks.append,
    )
    assert sres.text == "Stream — works!"
    assert "â€”" not in sres.text


def test_openrouter_credentials_config_sanitization_and_redaction(tmp_path: Path) -> None:
    secret = "sk-or-v1-1234567890abcdefghijklmnop"
    assert secret not in redact_secrets(f"Authorization: Bearer {secret}")
    assert secret not in redact_secrets(f'{{"openrouter_api_key": "{secret}"}}')

    store = CredentialStore(tmp_path, use_system_store=False)
    cm = ConfigManager(tmp_path, credential_store=store)
    cfg = UltronConfig(openrouter_model="openai/gpt-5")  # paid model!
    cm.save(cfg, new_openrouter_api_key=secret)
    assert cm.config.openrouter_model == "openrouter/free"  # sanitized to free-only!
    assert cm.get_openrouter_api_key() == secret
    raw_cfg = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert secret not in raw_cfg
    # Empty value never overwrites valid OpenRouter key
    cm.save(cm.config, new_openrouter_api_key="   ")
    assert cm.get_openrouter_api_key() == secret


def test_brain_3provider_hybrid_gemini_to_openrouter_to_ollama(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, use_system_store=False)
    cm = ConfigManager(tmp_path, credential_store=store)
    cm.save(
        UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2"),
        new_gemini_api_key="AIzaSyGEMINIFREE1234567890abcdefghijkl",
        new_openrouter_api_key="sk-or-v1-OPENROUTER1234567890abcdef",
    )
    gem = MagicMock()
    gem.get_cached_free_models.return_value = []
    orr = MagicMock()
    orr.get_cached_catalog.return_value = []
    oll = MagicMock()

    brain = UltronBrain(cm, gemini_client=gem, ollama_client=oll, openrouter_client=orr)

    # 1. Gemini 429 -> OpenRouter Free succeeds!
    gem.generate_chat.side_effect = RateLimitError("Quota hit", provider="gemini")
    orr.generate_chat.return_value = OpenRouterResponse(text="From OpenRouter Free", model="nvidia/nemotron-3-ultra-550b-a55b:free")
    r1 = brain.ask([{"role": "user", "content": "Debug this Python function"}])
    assert r1.text == "From OpenRouter Free"
    assert r1.provider_badge == BADGE_HYBRID_FALLBACK
    assert r1.task_category == TASK_CODING
    oll.chat.assert_not_called()

    # 2. Both Gemini and OpenRouter fail -> Ollama local fallback!
    orr.generate_chat.side_effect = ProviderConnectionError("OR offline", provider="openrouter")
    oll.chat.return_value = OllamaResponse(text="From local Ollama", model="llama3.2")
    r2 = brain.ask([{"role": "user", "content": "Hello"}])
    assert r2.text == "From local Ollama"
    assert r2.provider == "ollama"
    assert r2.provider_badge == BADGE_HYBRID_FALLBACK

    # 3. Direct OpenRouter Free mode
    cm.update(ai_mode=AI_MODE_OPENROUTER)
    orr.generate_chat.side_effect = None
    orr.generate_chat.return_value = OpenRouterResponse(text="Direct OR Free", model="openrouter/free")
    r3 = brain.ask([{"role": "user", "content": "Explain logic proof"}])
    assert r3.provider_badge == BADGE_OPENROUTER
    assert r3.task_category == TASK_REASONING

    # 4. Cancellation never falls back
    cm.update(ai_mode=AI_MODE_HYBRID)
    gem.generate_chat.side_effect = UserCancelledError(provider="gemini")
    with pytest.raises(UserCancelledError):
        brain.ask([{"role": "user", "content": "Cancel"}])

    gem.generate_chat.side_effect = SecurityRefusalError("Safety block", provider="gemini")
    with pytest.raises(SecurityRefusalError):
        brain.ask([{"role": "user", "content": "Blocked"}])


def test_ui_v23_openrouter_and_task_selector(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    root = tk.Tk()
    root.withdraw()
    app = UltronApp(root, data_dir=data_dir)
    try:
        assert hasattr(app, "_cb_chat_task")
        assert hasattr(app, "_entry_or_key")
        assert hasattr(app, "_cb_openrouter_model")
        assert hasattr(app, "_prov_or_badge")
        assert app._var_auto_route.get() is True
        app.show_page("providers")
        app.show_page("settings")
        app.show_page("chat")
        root.update_idletasks()
    finally:
        app.shutdown()
