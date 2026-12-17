"""Arena.ai API model discovery and failover coverage."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
import requests

from ultron.arena_client import ArenaClient
from ultron.config import ConfigManager, UltronConfig
from ultron.credentials import CredentialStore
from ultron.exceptions import (
    AuthenticationError,
    ProviderTimeoutError,
    SecurityRefusalError,
)


def _response(status: int, body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    response.headers["Content-Type"] = "application/json"
    return response


def test_lists_all_models_and_caches_them() -> None:
    session = MagicMock()
    session.get.return_value = _response(200, {"data": [{"id": "model-b"}, {"id": "model-a"}, {"id": "model-a"}]})
    client = ArenaClient(session=session)
    assert client.list_models("secret-key") == ["model-a", "model-b"]
    assert client.get_cached_models() == ["model-a", "model-b"]
    assert session.get.call_args.kwargs["headers"]["Authorization"] == "Bearer secret-key"


def test_chat_advances_to_next_account_model_if_unavailable() -> None:
    session = MagicMock()
    session.post.side_effect = [
        _response(404, {"error": {"message": "model unavailable"}}),
        _response(200, {"choices": [{"message": {"content": "ready"}}]}),
    ]
    client = ArenaClient(session=session)
    result = client.generate_chat(api_key="secret-key", model="first", fallback_models=["second"], messages=[{"role": "user", "content": "Hi"}])
    assert result.text == "ready"
    assert result.model == "second"
    assert "second" in result.fallback_note
    assert [call.kwargs["json"]["model"] for call in session.post.call_args_list] == ["first", "second"]


def test_billing_error_on_one_model_advances_to_next_account_model() -> None:
    session = MagicMock()
    session.post.side_effect = [
        _response(402, {"error": {"message": "model billing unavailable"}}),
        _response(200, {"choices": [{"message": {"content": "backup ready"}}]}),
    ]
    client = ArenaClient(session=session)

    result = client.generate_chat(
        api_key="secret-key", model="paid-model", fallback_models=["backup-model"],
        messages=[{"role": "user", "content": "Hi"}],
    )

    assert result.text == "backup ready"
    assert result.model == "backup-model"
    assert [call.kwargs["json"]["model"] for call in session.post.call_args_list] == [
        "paid-model", "backup-model"
    ]


def test_partial_stream_error_does_not_mix_the_next_model_response() -> None:
    streamed: list[str] = []
    response = _response(200, {})

    def lines(decode_unicode=False):
        assert decode_unicode is True
        yield 'data: {"choices":[{"delta":{"content":"partial"}}]}'
        raise requests.Timeout("stream ended")

    response.iter_lines = lines
    session = MagicMock()
    session.post.return_value = response
    client = ArenaClient(session=session)

    with pytest.raises(ProviderTimeoutError, match="timed out"):
        client.generate_chat(
            api_key="secret-key", model="primary", fallback_models=["backup"],
            messages=[{"role": "user", "content": "Hi"}], stream=True,
            on_chunk=streamed.append,
        )

    assert streamed == ["partial"]
    session.post.assert_called_once()


def test_auth_failure_does_not_leak_or_retry_api_key() -> None:
    session = MagicMock()
    session.get.return_value = _response(401, {"error": {"message": "invalid key"}})
    client = ArenaClient(session=session)
    with pytest.raises(AuthenticationError) as error:
        client.list_models("highly-private-key")
    assert "highly-private-key" not in str(error.value)
    session.get.assert_called_once()


def test_safety_refusal_does_not_advance_to_another_model() -> None:
    session = MagicMock()
    session.post.return_value = _response(200, {"choices": [{"finish_reason": "content_filter", "message": {"content": "", "refusal": "blocked"}}]})
    client = ArenaClient(session=session)
    with pytest.raises(SecurityRefusalError):
        client.generate_chat(api_key="secret-key", model="first", fallback_models=["second"], messages=[{"role": "user", "content": "unsafe"}])
    session.post.assert_called_once()


def test_arena_key_is_saved_outside_plain_config(tmp_path) -> None:
    secret = "arena-test-key-never-in-json"
    manager = ConfigManager(tmp_path, credential_store=CredentialStore(tmp_path, use_system_store=False))
    manager.save(UltronConfig(), new_arena_api_key=secret)
    assert manager.get_arena_api_key() == secret
    assert secret not in (tmp_path / "config.json").read_text(encoding="utf-8")


def test_models_endpoint_requires_key() -> None:
    with pytest.raises(Exception, match="API key"):
        ArenaClient(session=MagicMock()).list_models("")
