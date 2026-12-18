# API reference (implemented foundations)

This milestone adds these stable-in-repository Python entry points:

- `ultron.code_rendering`: non-executing language detection, lexical code highlighting spans, and static syntax validation for Python/JSON plus optional YAML and XML checks. `ultron.markdown_renderer` adds numbered, selectable, foldable code panels with copy/save/validate/wrap controls and a horizontal scrollbar when wrapping is off.
- `ultron.image_viewer.open_image_gallery(parent, paths, start_index=0)`: local-only Pillow-backed gallery with previous/next navigation, fit/zoom, rotation, fullscreen, metadata, and saving a copy. Pillow is optional; unsupported files report a graceful preview message.
- `ultron.archive_tools`: `create_zip_archive(paths, destination, confirmed=False)` and `extract_zip_archive(archive_path, destination_dir, confirmed=False)`. The chat action parser exposes these as `create_zip_archive` and `extract_zip_archive` approval cards; the helpers remain independently confirmation-gated.
- `ultron.runtime`: `migrate_legacy_data`, `runtime_data_location`.
- `ultron.core`: `ThinkingMode`, `ThinkingProfile`, `get_thinking_profile`, `thinking_modes`.
- `ultron.providers`: `CostPolicy`, `ModelInfo`, `NoEligibleModelError`, `ProviderAdapter`, `ProviderHealth`, `ProviderRegistry`.
- `ultron.agents`: `Agent`, `AgentContext`, `AgentJob`, `AgentOrchestrator`, `AgentRegistry`, `TaskResult`, `TaskStatus`, `TaskStep`, `Tool`, `ToolAuthorizationError`, `ToolHealthChecker`, plus `register_specialists`, `registered_specialists`, and `specialist_for_tool` for role profiles discovered only from tagged registered capabilities.
- `ultron.memory`: `MemoryRecord`, `MemoryStore`.
- `ultron.packages`: `PackageManager`, `PackageManifest`.

See [AGENTS.md](AGENTS.md), [MEMORY_SYSTEM.md](MEMORY_SYSTEM.md), and [PACKAGE_DEVELOPMENT.md](PACKAGE_DEVELOPMENT.md) for usage and security boundaries. Existing modules and provider clients retain their `ultron.*` import paths. This is not a complete HTTP/API service or a generated OpenAPI specification; no such server is implemented.
