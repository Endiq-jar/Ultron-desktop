"""Unit tests for Gemini and Ollama REST clients using mocked HTTP responses."""

from __future__ import annotations

import json
import threading
from unittest.mock import MagicMock

import pytest
import requests

from ultron.exceptions import (
    AuthenticationError,
    ModelUnavailableError,
    ProviderConnectionError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitError,
    SecurityRefusalError,
    UserCancelledError,
)
from ultron.gemini_client import GeminiClient, format_gemini_contents
from ultron.ollama_client import OllamaClient


def _mock_response(status_code: int = 200, json_data=None, text: str = "", lines=None) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.text = text or (json.dumps(json_data) if json_data is not None else "")
    resp.json.return_value = json_data if json_data is not None else {}
    resp.iter_lines.return_value = iter(lines or [])
    resp.close.return_value = None
    return resp


# ---------------------------------------------------------------------------
# Gemini client tests
# ---------------------------------------------------------------------------
def test_format_gemini_contents_normalizes_roles_and_merges() -> None:
    msgs = [
        {"role": "system", "content": "Be helpful."},
        {"role": "assistant", "content": "Leading model turn skipped"},
        {"role": "user", "content": "Hi"},
        {"role": "user", "content": "How are you?"},
        {"role": "assistant", "content": "Doing great!"},
    ]
    out = format_gemini_contents(msgs)
    assert len(out) == 2
    assert out[0]["role"] == "user"
    assert "Hi\n\nHow are you?" == out[0]["parts"][0]["text"]
    assert out[1]["role"] == "model"


def test_gemini_uses_header_auth_and_omits_temperature_for_gemini_4() -> None:
    client = GeminiClient()
    fake_key = "AIzaSyMOCKTESTKEY1234567890abcdefghijk"
    captured: dict = {}

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _mock_response(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal thought", "thought": True},
                                {"text": "Hello from Gemini 4!"},
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    client._session.post = fake_post  # type: ignore[method-assign]
    res = client.generate_chat(
        api_key=fake_key,
        model="gemini-4-hydrogen",
        messages=[{"role": "user", "content": "Hello"}],
        system_instruction="You are ULTRON.",
        temperature=0.7,
    )
    assert res.text == "Hello from Gemini 4!"
    assert "key=" not in captured["url"]
    assert captured["url"].endswith("/models/gemini-4-hydrogen:generateContent")
    assert captured["headers"]["x-goog-api-key"] == fake_key
    assert "system_instruction" in captured["json"]
    # Gemini 4 must NOT receive legacy temperature field
    assert "generationConfig" not in captured["json"]


def test_gemini_includes_temperature_for_legacy_model() -> None:
    client = GeminiClient()
    captured: dict = {}

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        captured["json"] = json
        return _mock_response(200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]})

    client._session.post = fake_post  # type: ignore[method-assign]
    client.generate_chat(
        api_key="AIzaSyMOCKLEGACY1234567890abcdefghijkl",
        model="gemini-3.8-flash",
        messages=[{"role": "user", "content": "Ping"}],
        temperature=0.4,
    )
    assert captured["json"]["generationConfig"]["temperature"] == 0.4


@pytest.mark.parametrize(
    "status,payload,expected_exc",
    [
        (401, {"error": {"status": "UNAUTHENTICATED", "message": "Invalid API key"}}, AuthenticationError),
        (400, {"error": {"status": "INVALID_ARGUMENT", "message": "API_KEY_INVALID"}}, AuthenticationError),
        (404, {"error": {"status": "NOT_FOUND", "message": "Model not found"}}, ModelUnavailableError),
        (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded"}}, RateLimitError),
        (503, {"error": {"status": "UNAVAILABLE", "message": "Overloaded"}}, ProviderError),
    ],
)
def test_gemini_error_mapping(status: int, payload: dict, expected_exc: type[Exception]) -> None:
    client = GeminiClient()
    client._session.post = lambda *a, **kw: _mock_response(status, payload)  # type: ignore[method-assign]
    with pytest.raises(expected_exc):
        client.generate_chat(
            api_key="AIzaSyERRTEST1234567890abcdefghijklmn",
            model="gemini-4-hydrogen",
            messages=[{"role": "user", "content": "Test"}],
            auto_fallback_models=False,
            retry_delay_s=0.0,
        )


def test_gemini_503_retries_and_falls_over_to_backup_model() -> None:
    client = GeminiClient()
    called_urls: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        called_urls.append(url)
        if "gemini-4-hydrogen" in url:
            return _mock_response(
                503,
                {"error": {"status": "UNAVAILABLE", "message": "This model is currently experiencing high demand."}},
            )
        return _mock_response(
            200,
            {"candidates": [{"content": {"parts": [{"text": "Recovered on 3.8 Flash!"}]}, "finishReason": "STOP"}]},
        )

    client._session.post = fake_post  # type: ignore[method-assign]
    notices: list[str] = []
    res = client.generate_chat(
        api_key="AIzaSyOVERLOAD1234567890abcdefghijklm",
        model="gemini-4-hydrogen",
        messages=[{"role": "user", "content": "Hi"}],
        on_notice=notices.append,
        retry_delay_s=0.0,
        auto_fallback_models=True,
    )
    assert res.text == "Recovered on 3.8 Flash!"
    assert res.model == "gemini-3.8-flash"
    assert "gemini-4-hydrogen" in res.fallback_note
    assert "503" in res.fallback_note
    # Primary tried twice (initial + 1 retry), then backup gemini-3.8-flash
    assert len(called_urls) == 3
    assert "gemini-4-hydrogen" in called_urls[0]
    assert "gemini-4-hydrogen" in called_urls[1]
    assert "gemini-3.8-flash" in called_urls[2]
    assert len(notices) >= 1


def test_gemini_503_message_has_no_double_period_and_401_does_not_retry() -> None:
    client = GeminiClient()
    calls = 0

    def fake_503(*args, **kwargs):
        nonlocal calls
        calls += 1
        return _mock_response(
            503,
            {"error": {"status": "UNAVAILABLE", "message": "Please try again later."}},
        )

    client._session.post = fake_503  # type: ignore[method-assign]
    with pytest.raises(ProviderError) as exc_info:
        client.generate_chat(
            api_key="AIzaSyDOUBLEPERIOD1234567890abcdefghi",
            model="gemini-4-hydrogen",
            messages=[{"role": "user", "content": "Hi"}],
            auto_fallback_models=False,
            retry_delay_s=0.0,
        )
    assert ".." not in str(exc_info.value)
    assert calls == 2

    calls_401 = 0

    def fake_401(*args, **kwargs):
        nonlocal calls_401
        calls_401 += 1
        return _mock_response(401, {"error": {"status": "UNAUTHENTICATED", "message": "Invalid key"}})

    client._session.post = fake_401  # type: ignore[method-assign]
    with pytest.raises(AuthenticationError):
        client.generate_chat(
            api_key="AIzaSyNO401RETRY1234567890abcdefghijk",
            model="gemini-4-hydrogen",
            messages=[{"role": "user", "content": "Hi"}],
            auto_fallback_models=True,
            retry_delay_s=0.0,
        )
    assert calls_401 == 1


def test_gemini_timeout_and_connection_errors() -> None:
    client = GeminiClient()
    client._session.post = MagicMock(side_effect=requests.Timeout("slow"))  # type: ignore[method-assign]
    with pytest.raises(ProviderTimeoutError):
        client.generate_chat(
            api_key="AIzaSyTIMEOUTTEST1234567890abcdefghij",
            messages=[{"role": "user", "content": "Hi"}],
        )

    client._session.post = MagicMock(side_effect=requests.ConnectionError("offline"))  # type: ignore[method-assign]
    with pytest.raises(ProviderConnectionError):
        client.generate_chat(
            api_key="AIzaSyOFFLINETEST1234567890abcdefghij",
            messages=[{"role": "user", "content": "Hi"}],
        )


def test_gemini_safety_block_raises_security_refusal() -> None:
    client = GeminiClient()
    client._session.post = lambda *a, **kw: _mock_response(  # type: ignore[method-assign]
        200, {"promptFeedback": {"blockReason": "SAFETY"}}
    )
    with pytest.raises(SecurityRefusalError):
        client.generate_chat(
            api_key="AIzaSySAFETYTEST1234567890abcdefghijk",
            messages=[{"role": "user", "content": "Blocked prompt"}],
        )


def test_gemini_list_models_and_test_connection() -> None:
    client = GeminiClient()
    client._session.get = lambda *a, **kw: _mock_response(  # type: ignore[method-assign]
        200,
        {
            "models": [
                {"name": "models/gemini-4-hydrogen", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            ]
        },
    )
    models = client.list_models("AIzaSyLISTMODELS1234567890abcdefghijk")
    assert models == ["gemini-4-hydrogen"]

    client._session.post = lambda *a, **kw: _mock_response(  # type: ignore[method-assign]
        200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]}
    )
    res = client.test_connection("AIzaSyLISTMODELS1234567890abcdefghijk", model="gemini-4-hydrogen")
    assert res.ok is True
    assert "gemini-4-hydrogen" in res.message


def test_gemini_streaming_sse_and_cancel() -> None:
    client = GeminiClient()
    sse_lines = [
        'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"world!"}]},"finishReason":"STOP"}]}',
    ]
    client._session.post = lambda *a, **kw: _mock_response(200, lines=sse_lines)  # type: ignore[method-assign]
    chunks: list[str] = []
    res = client.generate_chat(
        api_key="AIzaSySTREAMTEST1234567890abcdefghijk",
        messages=[{"role": "user", "content": "Greet"}],
        stream=True,
        on_chunk=chunks.append,
    )
    assert res.text == "Hello world!"
    assert chunks == ["Hello ", "world!"]

    ev = threading.Event()
    ev.set()
    with pytest.raises(UserCancelledError):
        client.generate_chat(
            api_key="AIzaSySTREAMTEST1234567890abcdefghijk",
            messages=[{"role": "user", "content": "Greet"}],
            cancel_event=ev,
        )


# ---------------------------------------------------------------------------
# Ollama client tests
# ---------------------------------------------------------------------------
def test_ollama_list_models_and_chat() -> None:
    client = OllamaClient()
    client._session.get = lambda *a, **kw: _mock_response(  # type: ignore[method-assign]
        200,
        {
            "version": "0.12.0",
            "models": [
                {
                    "name": "llama3.2:latest",
                    "size": 2_019_393_189,
                    "details": {"parameter_size": "3.2B", "quantization_level": "Q4_K_M", "family": "llama"},
                }
            ],
        },
    )
    models = client.list_models("http://localhost:11434")
    assert len(models) == 1
    assert models[0].name == "llama3.2:latest"
    assert models[0].parameter_size == "3.2B"

    captured: dict = {}

    def fake_post(url, json=None, timeout=None, stream=False):
        captured["url"] = url
        captured["json"] = json
        return _mock_response(200, {"message": {"role": "assistant", "content": "Hi from local Ollama!"}, "done_reason": "stop"})

    client._session.post = fake_post  # type: ignore[method-assign]
    res = client.chat(
        base_url="http://localhost:11434",
        model="llama3.2:latest",
        messages=[{"role": "user", "content": "Hello"}],
        system_instruction="Be concise.",
    )
    assert res.text == "Hi from local Ollama!"
    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["json"]["messages"][0]["role"] == "system"
    assert captured["json"]["messages"][1]["role"] == "user"


def test_ollama_streaming_and_errors() -> None:
    client = OllamaClient()
    ndjson = [
        json.dumps({"message": {"content": "Local "}, "done": False}),
        json.dumps({"message": {"content": "reply."}, "done": True, "done_reason": "stop"}),
    ]
    client._session.post = lambda *a, **kw: _mock_response(200, lines=ndjson)  # type: ignore[method-assign]
    chunks: list[str] = []
    res = client.chat(
        model="llama3.2",
        messages=[{"role": "user", "content": "Test"}],
        stream=True,
        on_chunk=chunks.append,
    )
    assert res.text == "Local reply."
    assert chunks == ["Local ", "reply."]

    client._session.post = lambda *a, **kw: _mock_response(404, {"error": "model 'missing' not found"})  # type: ignore[method-assign]
    with pytest.raises(ModelUnavailableError):
        client.chat(model="missing", messages=[{"role": "user", "content": "Test"}])

    client._session.post = MagicMock(side_effect=requests.ConnectionError("refused"))  # type: ignore[method-assign]
    with pytest.raises(ProviderConnectionError):
        client.chat(model="llama3.2", messages=[{"role": "user", "content": "Test"}])
