# UltronCLI architecture

Inspired by [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (config
driven, skills, docs layout), [openclaw](https://github.com/openclaw/openclaw)
("the AI that really does things" - tool-first agent) and
[hermes-agent](https://github.com/NousResearch/hermes-agent) ("the agent that
grows with you" - learning loop).

```
                     ┌────────────────────────────────────────────┐
                     │                 UI (server/static)         │
                     │  vanilla HTML/CSS/JS chat - potato-PC safe  │
                     └───────────────┬────────────────────────────┘
                                     │  REST + SSE (stdlib HTTP)
                     ┌───────────────▼────────────────────────────┐
                     │            server/httpd.py                  │
                     │  /api/chat /api/config /api/skills ...      │
                     └───────────────┬────────────────────────────┘
                                     │
        ┌────────────────────────────▼─────────────────────────────┐
        │                    core/agent.py                          │
        │  ReAct loop: stream → tool calls → results → repeat      │
        │  + mid-run learning nudge + post-run reflection          │
        └───────┬──────────────────────────┬───────────────────────┘
                │                          │
    ┌───────────▼──────────┐   ┌───────────▼───────────────────────┐
    │  core/providers.py   │   │         core/tools.py             │
    │ Gemini Groq OpenRouter│   │  35+ tools: shell, files, web,    │
    │ Arena AI (+ mock)    │   │  browser, TaskBolt, slides, PC,   │
    │ OpenAI-compat SSE    │   │  installs, code, docs, research,  │
    └──────────────────────┘   │  footprint, skills, memory        │
                               └───────────┬───────────────────────┘
                                           │
        ┌──────────────────────────────────▼───────────────────────┐
        │                  modules/  (capability layer)            │
        │  builder browser coder footprint installer reader       │
        │  research  slides  system_fix                            │
        └──────────────────────────────────┬───────────────────────┘
                                           │
   ┌───────────────────┬───────────────────▼───────────────────────┐
   │ skills/ (store +  │              memory.py                    │
   │ learner reflect)  │        facts.jsonl + notes.md             │
   └─────────┬─────────┴───────────────────┬───────────────────────┘
             │                             │
             └──────────►  UData/  ◄───────┘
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

### Providers
All four providers speak OpenAI-compatible chat completions with
streaming + tool calls:

| Provider | Base URL | Default model |
|----------|----------|---------------|
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-flash` |
| Groq | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` |
| OpenRouter | `https://openrouter.ai/api/v1` | `openrouter/auto` |
| Arena AI | `https://api.arena.ai/v1` | `arena-auto` |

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
- Everything logged under `UData/logs/`.
