# API reference (implemented foundations)

This milestone adds these stable-in-repository Python entry points:

- `ultron.runtime`: `migrate_legacy_data`, `runtime_data_location`.
- `ultron.core`: `ThinkingMode`, `ThinkingProfile`, `get_thinking_profile`, `thinking_modes`.
- `ultron.providers`: `CostPolicy`, `ModelInfo`, `NoEligibleModelError`, `ProviderAdapter`, `ProviderHealth`, `ProviderRegistry`.
- `ultron.agents`: `Agent`, `AgentContext`, `AgentJob`, `AgentOrchestrator`, `AgentRegistry`, `TaskResult`, `TaskStatus`, `TaskStep`, `Tool`, `ToolAuthorizationError`.
- `ultron.memory`: `MemoryRecord`, `MemoryStore`.
- `ultron.packages`: `PackageManager`, `PackageManifest`.

See [AGENTS.md](AGENTS.md), [MEMORY_SYSTEM.md](MEMORY_SYSTEM.md), and [PACKAGE_DEVELOPMENT.md](PACKAGE_DEVELOPMENT.md) for usage and security boundaries. Existing modules and provider clients retain their `ultron.*` import paths. This is not a complete HTTP/API service or a generated OpenAPI specification; no such server is implemented.
