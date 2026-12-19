"""UltronCLI multi-AI intelligence package.

Five real providers + intelligent routing + failover + parallel
execution + health/quota telemetry. See docs/multi-ai.md.
"""

from ultroncli.ai.base import (CompletionResult, ProviderBase,  # noqa: F401
                               ProviderError, Usage)
from ultroncli.ai.manager import AIProviderManager, get_manager  # noqa: F401
from ultroncli.ai.router import IntelligentRouter  # noqa: F401

PROVIDER_NAMES = ["gemini", "groq", "openrouter", "nvidia", "arena", "mock"]
