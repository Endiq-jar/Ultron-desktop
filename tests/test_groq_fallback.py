"""Groq discovery, model failover, and Gemini-to-Groq routing tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from ultron.brain import BADGE_HYBRID_FALLBACK, BrainResponse, UltronBrain
from ultron.config import ConfigManager, UltronConfig
from ultron.credentials import CredentialStore
from ultron.exceptions import ModelUnavailableError, ProviderError
from ultron.gemini_client import GeminiClient, GeminiResponse
from ultron.groq_client import GroqClient, GroqResponse
from ultron.openrouter_client import OpenRouterClient, OpenRouterResponse
from ultron.task_router import TASK_TEXT, select_free_openrouter_models


class FakeResponse:
    def __init__(self, status: int, data: dict) -> None:
        self.status_code = status
        self.ok = 200 <= status < 300
        self._data = data
        self.text = ""

    def json(self) -> dict:
        return self._data


def test_groq_model_discovery_filters_non_chat_and_inactive() -> None:
    client = GroqClient()
    client._session.get = MagicMock(
        return_value=FakeResponse(
            200,
            {
                "data": [
                    {"id": "zeta-chat", "active": True},
                    {"id": "whisper-large-v3", "active": True},
                    {"id": "inactive-chat", "active": False},
                    {"id": "llama-3.3-70b-versatile", "active": True},
                ]
            },
        )
    )
    assert client.list_models("test-secret") == ["llama-3.3-70b-versatile", "zeta-chat"]
    client.close()


def test_groq_tries_discovered_models_until_one_succeeds() -> None:
    client = GroqClient()
    client._cached_models = ["first", "second", "third"]
    client._session.post = MagicMock(
        side_effect=[
            FakeResponse(404, {"error": {"message": "model missing"}}),
            FakeResponse(200, {"choices": [{"message": {"content": "Groq reply"}}]}),
        ]
    )
    result = client.generate_chat(
        api_key="test-secret",
        model="first",
        fallback_models=["second", "third"],
        messages=[{"role": "user", "content": "hello"}],
    )
    assert result == GroqResponse(
        "Groq reply", "second", "Groq model 'first' failed; answered with 'second'."
    )
    assert [
        call.kwargs["json"]["model"] for call in client._session.post.call_args_list
    ] == ["first", "second"]
    client.close()


def test_hybrid_falls_back_gemini_to_groq_before_openrouter(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, use_system_store=False)
    manager = ConfigManager(tmp_path, credential_store=store)
    manager.save(
        UltronConfig(ai_mode="hybrid", local_ai_enabled=False),
        new_gemini_api_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl",
        new_groq_api_key="groq-test-secret",
        new_openrouter_api_key="sk-or-test-secret",
    )
    gemini = MagicMock()
    gemini.get_cached_free_models.return_value = ["gemini-2.5-flash"]
    gemini.generate_chat.side_effect = ProviderError(
        "Gemini unavailable", provider="gemini"
    )
    groq = MagicMock()
    groq.get_cached_models.return_value = ["llama-3.3-70b-versatile"]
    groq.generate_chat.return_value = GroqResponse(
        "Groq answered", "llama-3.3-70b-versatile"
    )
    openrouter = MagicMock()
    brain = UltronBrain(
        manager, gemini_client=gemini, groq_client=groq, openrouter_client=openrouter
    )

    result = brain.ask([{"role": "user", "content": "hello"}])

    assert result.text == "Groq answered"
    assert result.provider == "groq"
    assert result.provider_badge == BADGE_HYBRID_FALLBACK
    assert result.fallback_used
    gemini.generate_chat.assert_called_once()
    groq.generate_chat.assert_called_once()
    openrouter.generate_chat.assert_not_called()
    brain.close()


def test_hybrid_falls_from_groq_to_openrouter_in_order(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, use_system_store=False)
    manager = ConfigManager(tmp_path, credential_store=store)
    manager.save(
        UltronConfig(ai_mode="hybrid", local_ai_enabled=False),
        new_gemini_api_key="AIzaSyHYBRIDKEY1234567890abcdefghijkl",
        new_groq_api_key="groq-test-secret",
        new_openrouter_api_key="sk-or-test-secret",
    )
    gemini = MagicMock()
    gemini.get_cached_free_models.return_value = ["gemini-2.5-flash"]
    gemini.generate_chat.side_effect = ProviderError(
        "Gemini unavailable", provider="gemini"
    )
    groq = MagicMock()
    groq.get_cached_models.return_value = ["llama-3.3-70b-versatile"]
    groq.generate_chat.side_effect = ProviderError(
        "Groq quota exhausted", provider="groq"
    )
    brain = UltronBrain(
        manager, gemini_client=gemini, groq_client=groq, openrouter_client=MagicMock()
    )
    brain._call_openrouter = MagicMock(
        return_value=BrainResponse(
            text="OpenRouter answered",
            provider="openrouter",
            provider_badge="HYBRID FALLBACK",
            model="provider/model:free",
        )
    )

    result = brain.ask([{"role": "user", "content": "hello"}])

    assert result.text == "OpenRouter answered"
    assert result.provider == "openrouter"
    groq.generate_chat.assert_called_once()
    brain._call_openrouter.assert_called_once()
    brain.close()


def test_groq_key_is_saved_only_in_credential_store(tmp_path: Path) -> None:
    store = CredentialStore(tmp_path, use_system_store=False)
    manager = ConfigManager(tmp_path, credential_store=store)
    manager.save(UltronConfig(), new_groq_api_key="groq-private-key")
    serialized = json.dumps(manager.config.to_dict())
    assert "groq-private-key" not in serialized
    assert "groq-private-key" not in manager.config_path.read_text(encoding="utf-8")
    assert manager.get_groq_api_key() == "groq-private-key"


def test_groq_http_error_does_not_leak_key() -> None:
    client = GroqClient()
    client._session.post = MagicMock(
        side_effect=requests.Timeout("private-key-value timeout")
    )
    try:
        client.generate_chat(
            api_key="private-key-value",
            model="model-a",
            messages=[{"role": "user", "content": "hi"}],
        )
    except ProviderError as exc:
        assert "private-key-value" not in str(exc)
    else:
        raise AssertionError("Expected a provider timeout")
    finally:
        client.close()


def test_gemini_full_catalog_cache_is_not_limited_to_free_models() -> None:
    client = GeminiClient()
    client._session.get = MagicMock(return_value=FakeResponse(200, {"models": [
        {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-embed", "supportedGenerationMethods": ["embedContent"]},
    ]}))

    assert client.list_models("test-secret", free_only=False) == ["gemini-2.5-flash", "gemini-2.5-pro"]
    assert client.get_cached_models() == ["gemini-2.5-flash", "gemini-2.5-pro"]
    assert client.get_cached_free_models() == ["gemini-2.5-flash"]
    client.close()


def test_gemini_tries_discovered_models_after_primary_is_unavailable() -> None:
    client = GeminiClient()
    client._unary_generate = MagicMock(
        side_effect=[
            ModelUnavailableError("primary not available", provider="gemini"),
            GeminiResponse(text="Backup worked", model="gemini-3.8-flash"),
        ]
    )
    result = client.generate_chat(
        api_key="test-secret",
        model="gemini-2.5-flash",
        fallback_models=["gemini-2.5-flash", "gemini-3.8-flash", "gemini-3.6-flash"],
        messages=[{"role": "user", "content": "hello"}],
        retry_delay_s=0,
    )
    assert result.model == "gemini-3.8-flash"
    assert [
        call.kwargs["model_id"] for call in client._unary_generate.call_args_list
    ] == ["gemini-2.5-flash", "gemini-3.8-flash"]
    client.close()


def test_gemini_does_not_mix_partial_stream_before_model_fallback() -> None:
    client = GeminiClient()
    streamed: list[str] = []

    def partial_then_error(**kwargs):
        kwargs["on_chunk"]("partial")
        raise ProviderError("stream interrupted", provider="gemini", status_code=503)

    client._stream_generate = MagicMock(side_effect=partial_then_error)
    try:
        with pytest.raises(ProviderError, match="stream interrupted"):
            client.generate_chat(
                api_key="test-secret", model="primary", fallback_models=["backup"],
                messages=[{"role": "user", "content": "hello"}], stream=True,
                on_chunk=streamed.append, retry_delay_s=0,
            )
        assert streamed == ["partial"]
        client._stream_generate.assert_called_once()
    finally:
        client.close()


def test_openrouter_does_not_mix_partial_stream_before_model_fallback() -> None:
    client = OpenRouterClient()
    streamed: list[str] = []

    def partial_then_error(**kwargs):
        kwargs["on_chunk"]("partial")
        raise ProviderError("stream interrupted", provider="openrouter", status_code=503)

    client._stream_chat = MagicMock(side_effect=partial_then_error)
    try:
        with pytest.raises(ProviderError, match="stream interrupted"):
            client.generate_chat(
                api_key="test-secret", model="primary", fallback_models=["backup"],
                messages=[{"role": "user", "content": "hello"}], stream=True,
                on_chunk=streamed.append, retry_delay_s=0,
            )
        assert streamed == ["partial"]
        client._stream_chat.assert_called_once()
    finally:
        client.close()


def test_openrouter_free_picker_does_not_mark_account_catalog_complete() -> None:
    client = OpenRouterClient()
    model_response = FakeResponse(200, {"data": [
        {"id": "provider/free:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "provider/paid", "pricing": {"prompt": "0.01", "completion": "0.02"}},
    ]})
    client._session.get = MagicMock(return_value=model_response)

    client.list_free_models("test-secret")
    assert client.get_cached_catalog() == []

    client.list_models("test-secret")
    assert {entry["id"] for entry in client.get_cached_catalog()} == {
        "provider/free:free", "provider/paid"
    }
    client.close()


def test_openrouter_tries_next_account_model_after_billing_ineligible_primary() -> None:
    client = OpenRouterClient()
    client._unary_chat = MagicMock(side_effect=[
        ProviderError("model requires unavailable credits", provider="openrouter", status_code=402, recoverable=True),
        OpenRouterResponse(text="Backup reply", model="account/model-backup"),
    ])

    result = client.generate_chat(
        api_key="test-secret",
        model="account/model-primary",
        fallback_models=["account/model-backup"],
        messages=[{"role": "user", "content": "hello"}],
        retry_delay_s=0,
    )

    assert result.model == "account/model-backup"
    assert "account model" in result.fallback_note
    assert [call.kwargs["requested_model"] for call in client._unary_chat.call_args_list] == [
        "account/model-primary", "account/model-backup"
    ]
    client.close()


def test_openrouter_routes_through_every_discovered_free_model() -> None:
    catalog = [
        {
            "id": f"provider/model-{index}:free",
            "pricing": {"prompt": "0", "completion": "0"},
        }
        for index in range(6)
    ]
    primary, backups, _note = select_free_openrouter_models(TASK_TEXT, catalog=catalog)
    available = {entry["id"] for entry in catalog}
    assert primary in available
    assert set(backups) == (available - {primary}) | {"openrouter/free"}
    preferred, all_backups, _ = select_free_openrouter_models(
        TASK_TEXT, preferred="provider/model-0:free", catalog=catalog, auto_route=False
    )
    assert preferred == "provider/model-0:free"
    assert set(all_backups) == (available - {preferred}) | {"openrouter/free"}
