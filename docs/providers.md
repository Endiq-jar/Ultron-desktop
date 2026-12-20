# Providers & intelligent routing

UltronCLI runs five providers behind one facade — `ultroncli.ai.manager.AIProviderManager`
(`get_manager()`). Providers are independent OpenAI-compatible clients; the
router decides which one answers each request.

| Provider | Role | Base URL | Default model |
|----------|------|----------|---------------|
| **Gemini** | primary intelligence: reasoning, planning, coding, vision, tool selection | `generativelanguage.googleapis.com/v1beta/openai` | `gemini-3.8-flash` |
| **Groq** | everyday low-latency chat, transcription | `api.groq.com/openai/v1` | `openai/gpt-oss-120b` |
| **OpenRouter** | alternative models + failover, free models preferred | `openrouter.ai/api/v1` | `z-ai/glm-5.3:free` |
| **NVIDIA NIM** | Nemotron / specialized / vision experiments, hosted or self-hosted (no local GPU needed) | `integrate.api.nvidia.com/v1` | `nvidia/nemotron-3-ultra-550b-a55b` |
| **Arena AI** | advanced coding, repo analysis, refactoring | `api.arena.ai/v1` | `arena-auto` |
| *mock* | offline tests / `ULTRON_MOCK=1` | — | `mock-1` |

## Routing

Automatic requests walk the provider **cascade** in this order:

```
gemini → groq → openrouter → nvidia → arena
```

Within a provider **all of its models** are tried (the configured model
first, then the capability registry list — `routing.
max_models_per_provider`, default 6) before moving to the next
provider. Unconfigured providers are skipped automatically; the
provider the user selected as default leads when it is configured.
Bounded attempts, never infinite retries.

The original per-task-type preference table is still available as an
opt-in (`routing.strategy = "task"`, preference table in
`routing.preferences` in config):

```
conversation, code_explanation, transcription → groq
reasoning, planning, debugging, vision, tool_selection, agent → gemini
coding, repo_analysis → arena
experiment → nvidia
alternative, fallback → openrouter
```

- **Manual override**: pass an explicit provider (Settings "default
  provider" is *not* a pin — it only seeds auto-routing; pinning happens
  when the user picks a provider per chat). An explicit pin never
  silently switches providers (but still tries that provider's models).
- **Failover** (`ai/failover.py`): on HTTP 5xx, rate limit, timeout,
  invalid/empty output or quota exhaustion the router tries the next
  model of the same provider; auth (401/403), no-credits (402) and
  connection/DNS failures skip straight to the next provider. The walk
  is bounded by `routing.max_failover_attempts` (default 5 providers) ×
  `max_models_per_provider` (0 = every model of the provider), never
  infinite retries, never drops the conversation context, and never
  switches to a paid model when `prefer_free_models` is on. Every
  model switch streams a `model_failover` event so the UI shows
  exactly which models were tried.
- **Full model lists** (`POST /api/providers/models/refresh`, UI
  button "↻ Refresh model list"): pulls the provider's complete live
  `/models` list on demand; the same fetch runs automatically at
  server start and after every API-key save, and the Providers page
  lists every known model as chips (the cascade walks them in order).
  Stale `fallback_order` values saved by older builds are migrated on
  load to the current chain.
- **Model testing** (`POST /api/providers/models/test`, UI button
  "Test all models"): refreshes the provider's live `/models` list,
  then sends a tiny prompt to each model (20 per run by default),
  stores ok/latency per model in `UData/cache/model_scores.json`, and
  returns a ranked table. Tested winners are attempted first by both
  routing and failover — this is how "the best result" is chosen.
- **Health & quota** (`ai/health.py`): per-provider latency, error
  counts, consecutive errors, circuit-breaker; daily token budget
  (`routing.daily_token_budget`, 0 = unlimited) and per-provider quota
  windows. Usage events (`usage`) stream to the UI.
- **Parallel compare** (`ai/parallel.py`, opt-in
  `routing.parallel_enabled`): two providers answer the same prompt, a
  validator + Jaccard comparison picks the better answer.
- **Validator** (`ai/validator.py`): tool-call schema check, JSON
  parse check for `json_mode`, non-empty text check — invalid output
  counts as a failure and triggers failover.
- **Model capability registry** (`ai/registry.py`): known static model
  list + live `/models` cache, streaming/tool/vision/free capability
  flags.

## UI — Providers page (⚙ Providers)

Connection status cards per provider, API key entry (masked), model +
base URL editor, default provider, test button, auto-routing /
failover / free-model toggles, budget, parallel options, health table
(latency, tokens, errors) and the provider error log.

## HTTP API

| Method | Path | Body | Purpose |
|--------|------|------|---------|
| GET | `/api/providers` | — | status payload: providers, routing, security |
| POST | `/api/providers/models/test` | `{name, limit?}` | ping every model of a provider, rank results |
| POST | `/api/providers/models/refresh` | `{name}` | pull the provider's complete live `/models` list |
| POST | `/api/providers/test` | `{name}` | live health check of one provider |
| POST | `/api/providers/config` | `{name, api_key?, model?, base_url?, default?, clear_key?}` | save one provider (key encrypted when `cryptography` present) |
| POST | `/api/routing/config` | routing fields | update routing prefs |

## Config keys (`UData/config.json`)

```jsonc
"provider": "gemini",              // default/auto seed
"providers": { "gemini": {"api_key","base_url","model"}, ... },
"routing": {
  "enabled": true, "strategy": "cascade",  // or "task" for the table below
  "auto_failover": true, "max_failover_attempts": 5,
  "max_models_per_provider": 0,        // 0 = every model of the provider
  "timeout_seconds": 90, "prefer_free_models": true,
  "daily_token_budget": 500000,    // 0 = unlimited
  "parallel_enabled": false, "parallel_providers": ["gemini","groq","openrouter"],
  "fallback_order": ["gemini","groq","openrouter","nvidia","arena"],
  "preferences": {}                // task table, strategy = "task"
}
```

Keys also come from env vars (see `.env.example`); values in
`UData/config.json` are stored 0600 and encrypted (`enc:v1:` Fernet) when
the `cryptography` package is installed — the UI never receives them,
only masks (`api_key_set`, `api_key_hint`).

## Errors are honest

No key → "No API key configured for groq." · no network → the real
URLError/timeout text · rate limited → the provider's own message.
Nothing is faked: a provider that is unavailable says so.
