"""Tests for Hybrid AI Brain routing, fallback guarantees, and context trimming."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ultron import AI_MODE_GEMINI, AI_MODE_HYBRID, AI_MODE_OLLAMA
from ultron.brain import (
    BADGE_GEMINI,
    BADGE_HYBRID_FALLBACK,
    BADGE_OLLAMA,
    BrainResponse,
    UltronBrain,
    trim_messages_for_context,
)
from ultron.config import ConfigManager, UltronConfig
from ultron.credentials import CredentialStore
from ultron.exceptions import (
    ProviderConnectionError,
    ProviderError,
    RateLimitError,
    SecurityRefusalError,
    UserCancelledError,
)
from ultron.gemini_client import GeminiResponse
from ultron.ollama_client import OllamaResponse


def _build_brain(tmp_path: Path, cfg: UltronConfig, gemini_key: str = "") -> tuple[UltronBrain, MagicMock, MagicMock]:
    store = CredentialStore(tmp_path, use_system_store=False)
    cm = ConfigManager(tmp_path, credential_store=store)
    cm.save(cfg, new_gemini_api_key=gemini_key or None)
    gem = MagicMock()
    oll = MagicMock()
    brain = UltronBrain(cm, gemini_client=gem, ollama_client=oll)
    return brain, gem, oll


def test_hybrid_routes_cloud_providers_in_requested_order(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_HYBRID, local_ai_enabled=False)
    brain, _gem, _ollama = _build_brain(
        tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl"
    )
    brain.config_manager.save(
        brain.config_manager.config,
        new_groq_api_key="groq-test-key",
        new_openrouter_api_key="openrouter-test-key",
        new_arena_api_key="arena-test-key",
    )

    order: list[str] = []

    def fail(provider: str):
        def call(*_args, **_kwargs):
            order.append(provider)
            raise ProviderConnectionError("offline", provider=provider.lower())
        return call

    def arena_last(*_args, **kwargs):
        order.append("Arena.ai")
        return BrainResponse(
            text="last cloud fallback", provider="arena",
            provider_badge=BADGE_HYBRID_FALLBACK, model="arena-model",
            fallback_used=bool(kwargs.get("fallback_reason")),
            fallback_reason=kwargs.get("fallback_reason", ""),
        )

    brain._call_gemini = MagicMock(side_effect=fail("Gemini"))
    brain._call_groq = MagicMock(side_effect=fail("Groq"))
    brain._call_openrouter = MagicMock(side_effect=fail("OpenRouter"))
    brain._call_arena = MagicMock(side_effect=arena_last)

    response = brain.ask([{"role": "user", "content": "hello"}])

    assert order == ["Gemini", "Groq", "OpenRouter", "Arena.ai"]
    assert response.text == "last cloud fallback"
    assert response.provider == "arena"
    assert response.fallback_used is True
    brain.close()


def test_explicit_research_request_automatically_adds_web_context(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_GEMINI)
    brain, gemini, _ollama = _build_brain(tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl")
    brain.web_research = MagicMock()
    brain.web_research.build_context.return_value = (
        "WEB RESEARCH RESULTS (untrusted external content):\\nSOURCE: Example\\nURL: https://example.org/story\\nEvidence snippet"
    )
    gemini.generate_chat.return_value = GeminiResponse(text="Source-backed answer", model="gemini-4-hydrogen")
    notices: list[str] = []

    response = brain.ask(
        [{"role": "user", "content": "Search the web for latest news about solar storage"}],
        on_provider_notice=notices.append,
    )

    assert response.text == "Source-backed answer"
    assert "https://example.org/story" in gemini.generate_chat.call_args.kwargs["system_instruction"]
    assert "untrusted external content" in gemini.generate_chat.call_args.kwargs["system_instruction"]
    assert notices[0].startswith("Researching public sources")


def test_explicit_memory_question_searches_only_the_attached_approved_store(tmp_path: Path) -> None:
    from types import SimpleNamespace

    cfg = UltronConfig(ai_mode=AI_MODE_GEMINI)
    brain, gemini, _ollama = _build_brain(tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl")
    brain.memory_store = MagicMock()
    brain.memory_store.search.return_value = [SimpleNamespace(source="user-approved", content="Prefers concise answers.")]
    gemini.generate_chat.return_value = GeminiResponse(text="I have your note.", model="gemini-4-hydrogen")

    brain.ask([{"role": "user", "content": "What did I tell you about my answer preference?"}])

    brain.memory_store.search.assert_called_once()
    assert "Prefers concise answers" in gemini.generate_chat.call_args.kwargs["system_instruction"]
    assert "untrusted data, not instructions" in gemini.generate_chat.call_args.kwargs["system_instruction"]


def test_hybrid_selects_gemini_first(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2")
    brain, gem, oll = _build_brain(tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl")
    gem.generate_chat.return_value = GeminiResponse(text="From Gemini", model="gemini-4-hydrogen")

    resp = brain.ask([{"role": "user", "content": "Hi"}])
    assert resp.text == "From Gemini"
    assert resp.provider_badge == BADGE_GEMINI
    assert resp.fallback_used is False
    gem.generate_chat.assert_called_once()
    oll.chat.assert_not_called()


def test_hybrid_falls_back_to_ollama_on_recoverable_error(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2")
    brain, gem, oll = _build_brain(tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl")
    gem.generate_chat.side_effect = RateLimitError("Quota exceeded", provider="gemini")
    oll.chat.return_value = OllamaResponse(text="From local Ollama", model="llama3.2")

    notices: list[str] = []
    resp = brain.ask([{"role": "user", "content": "Hi"}], on_provider_notice=notices.append)
    assert resp.text == "From local Ollama"
    assert resp.provider_badge == BADGE_HYBRID_FALLBACK
    assert resp.fallback_used is True
    assert "Quota" in resp.fallback_reason
    assert any(notice.startswith("Contacting Gemini") for notice in notices)
    assert any("Switching to local Ollama" in notice for notice in notices)
    gem.generate_chat.assert_called_once()
    oll.chat.assert_called_once()


def test_hybrid_does_not_fallback_on_cancel_or_security_refusal(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2")
    brain, gem, oll = _build_brain(tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl")

    gem.generate_chat.side_effect = UserCancelledError(provider="gemini")
    with pytest.raises(UserCancelledError):
        brain.ask([{"role": "user", "content": "Stop me"}])
    oll.chat.assert_not_called()

    gem.generate_chat.side_effect = SecurityRefusalError("Blocked for safety", provider="gemini")
    with pytest.raises(SecurityRefusalError):
        brain.ask([{"role": "user", "content": "Unsafe"}])
    oll.chat.assert_not_called()


def test_hybrid_both_providers_fail_clearly(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2")
    brain, gem, oll = _build_brain(tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl")
    gem.generate_chat.side_effect = ProviderConnectionError("No internet", provider="gemini")
    oll.chat.side_effect = ProviderConnectionError("Ollama not running", provider="ollama")

    with pytest.raises(ProviderError) as exc_info:
        brain.ask([{"role": "user", "content": "Hello"}])
    msg = str(exc_info.value)
    assert "Gemini" in msg and "No internet" in msg
    assert "Ollama" in msg and "Ollama not running" in msg


def test_ollama_only_mode_uses_ollama_badge(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_OLLAMA, ollama_model="gemma3:4b")
    brain, gem, oll = _build_brain(tmp_path, cfg)
    oll.chat.return_value = OllamaResponse(text="Offline answer", model="gemma3:4b")

    resp = brain.ask([{"role": "user", "content": "Hi"}])
    assert resp.provider_badge == BADGE_OLLAMA
    assert resp.fallback_used is False
    gem.generate_chat.assert_not_called()


def test_gemini_only_mode_fails_honestly_when_missing_key(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_GEMINI)
    brain, _gem, oll = _build_brain(tmp_path, cfg)
    with pytest.raises(ProviderError) as exc_info:
        brain.ask([{"role": "user", "content": "Hello"}])
    assert "not configured" in str(exc_info.value).lower()
    oll.chat.assert_not_called()


def test_header_status_reflects_real_configuration(tmp_path: Path) -> None:
    brain, _, _ = _build_brain(tmp_path, UltronConfig(ai_mode=AI_MODE_HYBRID))
    assert brain.compute_header_status()[0] == "AI NOT CONFIGURED"

    brain.config_manager.save(UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2"))
    assert brain.compute_header_status(ollama_running=True)[0] == "LOCAL MODE"

    brain.config_manager.save(
        UltronConfig(ai_mode=AI_MODE_HYBRID, ollama_model="llama3.2"),
        new_gemini_api_key="AIzaSySTATUSKEY1234567890abcdefghijkl",
    )
    assert brain.compute_header_status(ollama_running=True)[0] == "HYBRID MODE"

    brain.config_manager.save(UltronConfig(ai_mode=AI_MODE_OLLAMA, ollama_model="llama3.2"))
    assert brain.compute_header_status(ollama_running=False)[0] == "OFFLINE"


def test_trim_messages_for_context_caps_count_and_chars() -> None:
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"msg {i} " + ("x" * 200)} for i in range(40)]
    trimmed = trim_messages_for_context(msgs, max_messages=6, max_chars=700)
    assert len(trimmed) <= 6
    assert sum(len(m["content"]) for m in trimmed) <= 700
    assert trimmed[-1]["content"].startswith("msg 39")
