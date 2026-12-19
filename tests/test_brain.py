"""Tests for Hybrid AI Brain routing, fallback guarantees, and context trimming."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ultron import (
    ACTION_RESULT_GUIDANCE,
    AI_MODE_GEMINI,
    AI_MODE_HYBRID,
    AI_MODE_OLLAMA,
    DEFAULT_SYSTEM_INSTRUCTION,
    PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS,
    TASK_COMPLETION_GUIDANCE,
)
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
    ProviderNotConfiguredError,
    RateLimitError,
    SecurityRefusalError,
    UserCancelledError,
)
from ultron.gemini_client import GeminiClient, GeminiResponse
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

    assert order == ["Gemini", "OpenRouter", "Groq", "Arena.ai"]
    assert response.text == "last cloud fallback"
    assert response.provider == "arena"
    assert response.fallback_used is True
    brain.close()


def test_gemini_test_connection_skips_paid_or_unknown_model() -> None:
    from unittest.mock import MagicMock

    client = GeminiClient()
    client._session = MagicMock()
    result = client.test_connection("test-key", model="gemini-4-pro")
    assert result.ok is False
    assert "Skipped" in result.message
    client._session.post.assert_not_called()
    with pytest.raises(ProviderNotConfiguredError):
        client.generate_chat(
            api_key="test-key",
            model="gemini-4-pro",
            messages=[{"role": "user", "content": "test"}],
        )
    client._session.post.assert_not_called()


def test_chat_model_notices_show_gemini_model_and_only_free_candidates(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_GEMINI)
    brain, gemini, _ollama = _build_brain(
        tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl"
    )
    gemini.get_cached_free_models.return_value = ["gemini-3.8-flash", "gemini-3.6-flash"]
    gemini.generate_chat.return_value = GeminiResponse(text="Hello", model="gemini-3.8-flash")
    notices: list[str] = []

    response = brain.ask(
        [{"role": "user", "content": "Hello"}],
        on_provider_notice=notices.append,
    )

    assert response.model == "gemini-3.8-flash"
    assert gemini.generate_chat.call_args.kwargs["model"] == "gemini-3.8-flash"
    assert gemini.generate_chat.call_args.kwargs["fallback_models"] == [
        "gemini-3.8-flash", "gemini-3.6-flash"
    ]
    assert any("Contacting Gemini" in notice and "gemini-3.8-flash" in notice for notice in notices)
    brain.close()


def test_gemini_hydrogen_is_preferred_and_all_discovered_free_models_are_fallbacks(tmp_path: Path) -> None:
    cfg = UltronConfig(ai_mode=AI_MODE_GEMINI)
    brain, gemini, _ollama = _build_brain(
        tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl"
    )
    discovered = ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash"]
    gemini.get_cached_free_models.return_value = discovered
    gemini.generate_chat.return_value = GeminiResponse(text="Hello", model="gemini-4-hydrogen")

    response = brain.ask([{"role": "user", "content": "Hello"}])

    assert response.model == "gemini-4-hydrogen"
    assert gemini.generate_chat.call_args.kwargs["model"] == "gemini-4-hydrogen"
    assert gemini.generate_chat.call_args.kwargs["fallback_models"] == discovered
    brain.close()


def test_openrouter_chat_selects_free_catalog_models_only_and_names_model(tmp_path: Path) -> None:
    from types import SimpleNamespace

    cfg = UltronConfig(ai_mode=AI_MODE_HYBRID, local_ai_enabled=False)
    brain, _gemini, _ollama = _build_brain(tmp_path, cfg)
    brain.config_manager.save(
        brain.config_manager.config,
        new_openrouter_api_key="sk-or-v1-test-key-12345678901234567890",
    )
    router = MagicMock()
    router.get_cached_catalog.return_value = []
    router.list_models.return_value = [
        {"id": "meta-llama/llama-3.3-70b-instruct:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "qwen/qwen3-32b:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "provider/paid-model", "pricing": {"prompt": "0.01", "completion": "0.02"}},
    ]
    router.generate_chat.return_value = SimpleNamespace(
        text="free response", model="meta-llama/llama-3.3-70b-instruct:free", fallback_note=""
    )
    brain.openrouter = router
    notices: list[str] = []

    result = brain._call_openrouter(
        brain.config_manager.config,
        [{"role": "user", "content": "Explain this"}],
        task_category="text",
        on_chunk=None,
        on_provider_notice=notices.append,
        cancel_event=None,
    )

    assert result.text == "free response"
    call = router.generate_chat.call_args.kwargs
    assert call["model"].endswith(":free")
    assert call["model"] != "provider/paid-model"
    assert "provider/paid-model" not in call["fallback_models"]
    assert "openrouter/free" in call["fallback_models"]
    assert any("Contacting OpenRouter" in notice and call["model"] in notice for notice in notices)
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


def test_completion_guidance_applies_to_default_and_custom_prompts(tmp_path: Path) -> None:
    assert TASK_COMPLETION_GUIDANCE in DEFAULT_SYSTEM_INSTRUCTION
    assert ACTION_RESULT_GUIDANCE in DEFAULT_SYSTEM_INSTRUCTION
    assert "does not retrieve or read search results" in DEFAULT_SYSTEM_INSTRUCTION
    assert "never emit an empty clipboard action" in DEFAULT_SYSTEM_INSTRUCTION
    assert "one ordered action array with `open_app` followed by one literal `type_text` action" in DEFAULT_SYSTEM_INSTRUCTION
    assert "current request explicitly names that target" in DEFAULT_SYSTEM_INSTRUCTION
    assert "[ULTRON_ACTION_FAILURE_RECOVERY]" in DEFAULT_SYSTEM_INSTRUCTION
    assert "do not blindly repeat" in DEFAULT_SYSTEM_INSTRUCTION
    assert DEFAULT_SYSTEM_INSTRUCTION.count("TASK UNDERSTANDING, COMPLETION & FOLLOW-THROUGH") == 1

    cfg = UltronConfig(ai_mode=AI_MODE_GEMINI, system_instruction="Custom ULTRON instructions.")
    brain, gemini, _ollama = _build_brain(
        tmp_path, cfg, gemini_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl"
    )
    gemini.generate_chat.return_value = GeminiResponse(text="Work completed.", model="gemini-4-hydrogen")

    brain.ask([{"role": "user", "content": "Please complete this small task."}])

    sent_instruction = gemini.generate_chat.call_args.kwargs["system_instruction"]
    assert "Custom ULTRON instructions." in sent_instruction
    assert TASK_COMPLETION_GUIDANCE in sent_instruction
    assert ACTION_RESULT_GUIDANCE in sent_instruction
    assert "observable completion criteria" in sent_instruction
    assert "Stop if the user cancels or asks you to stop" in sent_instruction
    assert sent_instruction.count("TASK UNDERSTANDING, COMPLETION & FOLLOW-THROUGH") == 1
    brain.close()


@pytest.mark.parametrize("saved_prompt", PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS[-3:])
def test_previous_builtin_prompt_migrates_to_completion_contract(tmp_path: Path, saved_prompt: str) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({
            "config_version": 2,
            "system_instruction": saved_prompt,
        }),
        encoding="utf-8",
    )

    manager = ConfigManager(data_dir=tmp_path)

    assert manager.config.system_instruction == DEFAULT_SYSTEM_INSTRUCTION
    assert TASK_COMPLETION_GUIDANCE in manager.config.system_instruction
    assert ACTION_RESULT_GUIDANCE in manager.config.system_instruction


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
