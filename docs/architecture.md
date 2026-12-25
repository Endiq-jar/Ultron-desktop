# UltronCLI architecture

Inspired by [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (config
driven, skills, docs layout), [openclaw](https://github.com/openclaw/openclaw)
("the AI that really does things" - tool-first agent) and
[hermes-agent](https://github.com/NousResearch/hermes-agent) ("the agent that
grows with you" - learning loop).

```
                     ┌────────────────────────────────────────────┐
                     │                 UI (server/static)         │
                     │  chat + ⚙ Providers + 🖥 PC Control        │
                     │  + 📱 Phone (LAN URL + QR for mobile)      │
                     └───────────────┬────────────────────────────┘
                                     │  REST + SSE (stdlib HTTP)
                     ┌───────────────▼────────────────────────────┐
                     │            server/httpd.py                  │
                     │  /api/chat /api/providers* /api/pc* ...    │
                     │  /api/mobile (+ /qr.svg) = phone pairing   │
                     └───────────────┬────────────────────────────┘
                                     │
        ┌────────────────────────────▼─────────────────────────────┐
        │                    core/agent.py                          │
        │  ReAct loop: stream → tool calls → results → repeat      │
        │  + mid-run learning nudge + post-run reflection          │
        └───────┬──────────────────────────┬───────────────────────┘
                │                          │
    ┌───────────▼──────────┐   ┌───────────▼───────────────────────┐
    │   ai/ router layer   │   │         core/tools.py             │
    │ AIProviderManager    │   │  50 tools: shell, files, web,      │
    │ Gemini Groq OpenRouter│  │  browser, TaskBolt, slides,        │
    │ NVIDIA NIM mock      │   │  installs, code, docs, research,   │
    │ router failover      │   │  footprint, skills, memory,        │
    │ health/quota/validator│  │  + 16 pc_*/task_* (permission gate)│
    │ core/providers.py    │   └───────────┬───────────────────────┘
    │  = compat shim       │               │
    └──────────────────────┘   ┌──────────▼───────────────────────┐
                               │          pc/  (control layer)     │
                               │ controller permissions executor   │
                               │ planner files apps mouse/keys     │
                               │ windows powershell systemmon      │
                               │ ocr vision history tools(gate)    │
                               └──────────┬───────────────────────┘
                                          │
        ┌─────────────────────────────────▼────────────────────────┐
        │                  modules/  (capability layer)            │
        │  builder browser coder footprint installer reader       │
        │  research  slides  system_fix                            │
        └─────────────────────────────────┬────────────────────────┘
                                          │
   ┌───────────────────┬─────────────────▼─────────────────────────┐
   │ skills/ (store +  │              memory.py                    │
   │ learner reflect)  │        facts.jsonl + notes.md             │
   └─────────┬─────────┴─────────────────┬─────────────────────────┘
             │                           │
             └──────────►  UData/  ◄─────┘
              all runtime files, sorted folders
```

## Key flows

### Chat turn
1. `POST /api/chat` opens an SSE stream.
2. `Agent.run()` composes the system prompt (persona + skill index +
   memory digest) and streams from the provider.
3. Tool calls are executed by `core/tools.py` (with safety guards),
   results appended, loop repeats (max `agent.max_iterations`).
4. Events (`delta`, `tool`, `tool_result`, `nudge`, `done`, `error`)
   stream to the UI; conversation saved to `UData/chats/<id>.json`.

### Self-learning loop
1. During a run, after iteration 3, if nothing was persisted yet, a
   `nudge` system message reminds the model to save skills/facts.
2. After a substantive task, `skills/learner.reflect()` asks the same
   provider for a JSON extract: reusable skills + durable facts.
3. Skills land in `UData/skills/*.md` (created or **improved** if a
   similar skill exists), facts in `UData/memory/facts.jsonl`.
4. Next run's system prompt includes both indexes - the agent starts
   each task knowing what it already learned.

### Providers & routing
Four providers speak OpenAI-compatible chat completions with streaming +
tool calls (see [`docs/providers.md`](docs/providers.md)):

| Provider | Base URL | Default model |
|----------|----------|---------------|
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-3.8-flash` |
| Groq | `https://api.groq.com/openai/v1` | `openai/gpt-oss-120b` |
| OpenRouter | `https://openrouter.ai/api/v1` | `z-ai/glm-5.3:free` |
| NVIDIA NIM | `https://integrate.api.nvidia.com/v1` | `nvidia/nemotron-3-ultra-550b-a55b` |

`ai/manager.py` (`get_manager()`) routes each request by task type
(chat→Groq, reasoning/planning→Gemini, repo analysis→NIM, experiments→
NIM), monitors health/latency/tokens/quota, and fails over within a
bounded attempt count — context preserved, no silent paid switches.
`core/providers.py` stays as the backward-compatible facade
(`chat_stream`/`chat_once` signatures unchanged).

Keys are stored only in `UData/config.json` (or env vars); the UI only
ever receives masked values. A `mock` provider powers offline tests.

## Safety model
- Shell: destructive patterns blocked (`DANGEROUS_PATTERNS`) unless
  `safety.allow_dangerous_commands`.
- Writes: system dirs and `.git` protected unless
  `safety.allow_system_writes`.
- Installs: require `confirm=true` (the model must ask the user) unless
  `safety.auto_confirm_installs`.
- Digital footprint: scans are read-only; removals are prepared and only
  submitted after explicit confirmation.
- **PC actions**: three permission levels (automatic / approval /
  restricted) — level 3 (credentials, disabling security) always denied;
  every action recorded in `UData/logs/actions.jsonl` (redacted);
  emergency stop freezes `pc_*` instantly; elevation = real UAC only.
  See [`docs/pc-control.md`](docs/pc-control.md).
- **Secrets**: API keys optionally Fernet-encrypted on disk
  (`security.py`), 0600 config file, `redact()` in all logs; keys are
  only ever sent to their own provider endpoint.
- Everything logged under `UData/logs/`.
