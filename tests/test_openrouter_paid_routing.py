"""OpenRouter chat paths enforce free-model routing even for untrusted model IDs."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import requests

from ultron.openrouter_client import OpenRouterClient


def _response(body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(body).encode()
    response.headers["Content-Type"] = "application/json"
    return response


def test_paid_model_id_is_replaced_by_free_router() -> None:
    session = MagicMock()
    session.post.return_value = _response({"model": "provider/model-paid", "choices": [{"message": {"content": "ok"}}]})
    client = OpenRouterClient()
    client._session = session
    answer = client.generate_chat(api_key="test-secret", model="provider/model-paid", messages=[{"role": "user", "content": "Hi"}])
    assert answer.text == "ok"
    assert session.post.call_args.kwargs["json"]["model"] == "openrouter/free"


def test_free_model_connection_check_never_sends_paid_or_unverified_id() -> None:
    session = MagicMock()
    client = OpenRouterClient()
    client._session = session
    result = client.test_connection("test-secret", model="provider/model-paid")
    assert result.ok is False
    assert "Skipped" in result.message
    session.post.assert_not_called()


def test_full_account_catalog_includes_paid_models() -> None:
    session = MagicMock()
    session.get.return_value = _response({"data": [
        {"id": "provider/free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "provider/paid", "pricing": {"prompt": "0.01", "completion": "0.02"}},
    ]})
    client = OpenRouterClient()
    client._session = session
    models = client.list_models("test-secret")
    assert {item["id"] for item in models} >= {"provider/free", "provider/paid"}
