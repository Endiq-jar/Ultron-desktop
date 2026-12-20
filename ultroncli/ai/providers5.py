"""The five concrete AI providers.

Each class performs real HTTP calls against the provider's actual API.
Endpoint + default model references (verify with /models once a key is
configured - the ModelCapabilityRegistry refreshes from live data):

  Gemini      https://generativelanguage.googleapis.com/v1beta/openai
  Groq        https://api.groq.com/openai/v1
  OpenRouter  https://openrouter.ai/api/v1
  NVIDIA NIM  https://integrate.api.nvidia.com/v1   (or self-hosted /v1)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ultroncli.ai.base import (CAP_FREE, CAP_STREAM, CAP_TOOLS,
                               CAP_TRANSCRIBE, CAP_VISION, CompletionResult,
                               OpenAICompatProvider, ProviderBase,
                               ProviderError, Usage)

# Models known to support speech transcription on Groq (whisper family).
_GROQ_TRANSCRIBE = {"whisper-large-v3", "whisper-large-v3-turbo",
                    "distil-whisper-large-v3-en"}


class GeminiProvider(OpenAICompatProvider):
    """Google Gemini - primary intelligence (reasoning, planning, vision,
    tool calling, document understanding) via the OpenAI-compat endpoint."""

    name = "gemini"
    label = "Google Gemini"
    default_base_url = ("https://generativelanguage.googleapis.com"
                        "/v1beta/openai")
    default_model = "gemini-3.8-flash"
    capabilities = {CAP_TOOLS, CAP_STREAM, CAP_VISION}

    def _reasoning_fields(self, model: str) -> Dict[str, Any]:
        # "high" is the documented deep level on every supported Gemini
        # line (3.x and 4.x map reasoning_effort -> thinking_level);
        # Gemini 3/4 cannot turn thinking off anyway
        return {"reasoning_effort": "high"}


class GroqProvider(OpenAICompatProvider):
    """Groq - fast intelligence: low-latency chat, summarisation, quick
    command interpretation, transcription models."""

    name = "groq"
    label = "Groq"
    default_base_url = "https://api.groq.com/openai/v1"
    default_model = "openai/gpt-oss-120b"
    capabilities = {CAP_TOOLS, CAP_STREAM, CAP_TRANSCRIBE}

    def _reasoning_fields(self, model: str) -> Dict[str, Any]:
        # Groq rejects reasoning_effort outside each model's supported
        # set with a 400 - gate per family (console.groq.com/docs/
        # reasoning): gpt-oss and qwen3.8 take low/medium/high; qwen3.6
        # takes only none|default (default = thinking enabled); every
        # other model (llama, whisper, minimax...) must not receive it
        m = (model or "").lower()
        if "gpt-oss" in m or "qwen3.8" in m:
            return {"reasoning_effort": "high"}
        if "qwen3.6" in m:
            return {"reasoning_effort": "default"}
        return {}

    def _payload(self, messages, tools, model, max_tokens, temperature,
                 stream: bool) -> Dict[str, Any]:
        payload = super()._payload(messages, tools, model, max_tokens,
                                   temperature, stream)
        # whisper models reject temperature != 1 and max_tokens
        m = payload.get("model", "")
        if m in _GROQ_TRANSCRIBE or "whisper" in m:
            payload.pop("temperature", None)
            payload.pop("max_tokens", None)
            payload.pop("tools", None)
            payload.pop("tool_choice", None)
        return payload


class OpenRouterProvider(OpenAICompatProvider):
    """OpenRouter - alternative models + primary automatic fallback.
    Free models are preferred: the default model is a ``:free`` endpoint so
    ULTRON never silently spends paid credits (set an explicit model in
    Settings to use a paid one)."""

    name = "openrouter"
    label = "OpenRouter"
    default_base_url = "https://openrouter.ai/api/v1"
    default_model = "z-ai/glm-5.3:free"
    capabilities = {CAP_TOOLS, CAP_STREAM, CAP_VISION, CAP_FREE}

    def _reasoning_fields(self, model: str) -> Dict[str, Any]:
        # router-native deep-thinking knob: OpenRouter maps it per
        # model and ignores it where the model has no reasoning mode
        return {"reasoning": {"effort": "high"}}

    def headers(self) -> Dict[str, str]:
        h = super().headers()
        h.setdefault("X-Title", "UltronCLI")
        return h

    @property
    def uses_free_model(self) -> bool:
        return self.model.endswith(":free") or "free" in self.model.split("/")[-1]


class NvidiaNimProvider(OpenAICompatProvider):
    """NVIDIA NIM - specialized intelligence: Nemotron reasoning, agentic
    and coding models, vision experiments. Works against NVIDIA's hosted
    endpoint or any self-hosted NIM microservice (set base_url to your
    host, e.g. http://localhost:8000/v1) - no local GPU required for
    hosted inference."""

    name = "nvidia"
    label = "NVIDIA NIM"
    default_base_url = "https://integrate.api.nvidia.com/v1"
    default_model = "nvidia/nemotron-3-ultra-550b-a55b"
    capabilities = {CAP_TOOLS, CAP_STREAM, CAP_VISION}

    def _reasoning_fields(self, model: str) -> Dict[str, Any]:
        # hosted NIM documents reasoning_effort (none|low|high, default
        # high) on the Nemotron family; other model families may reject
        # unknown fields, so only nemotron gets it (thinking is on by
        # default there regardless - this pins the DEEP level)
        if "nemotron" in (model or "").lower():
            return {"reasoning_effort": "high"}
        return {}

    @property
    def self_hosted(self) -> bool:
        return "integrate.api.nvidia.com" not in self.base_url


def _provider_classes():
    from ultroncli.ai.mock import MockProvider
    return {
        "gemini": GeminiProvider,
        "groq": GroqProvider,
        "openrouter": OpenRouterProvider,
        "nvidia": NvidiaNimProvider,
        "mock": MockProvider,
    }


PROVIDER_CLASSES = _provider_classes()
