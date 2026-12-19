# UData - UltronCLI storage

Everything UltronCLI creates lives here, sorted by purpose. This folder is
created automatically on first run (`ensure_udata()`), and only this README
is tracked in git - runtime files, chats and API keys stay local.

| Folder | What goes here |
|--------|----------------|
| `skills/` | Self-learning skills created from experience (markdown + frontmatter) |
| `memory/` | Durable knowledge the assistant persisted (`facts.jsonl`, `notes.md`) |
| `chats/` | Chat history (one JSON file per conversation) |
| `builds/` | TaskBolt websites & applications |
| `browser/` | Browser automation artifacts (screenshots, page snapshots) |
| `presentations/` | Generated slide decks (`.html` + `.pptx`) |
| `system/` | PC diagnostics & optimization reports |
| `installs/` | Software installation logs |
| `code/` | Generated, debugged and refactored code projects |
| `research/` | Web search & research reports |
| `footprint/` | Digital footprint scans, removal templates, status tracker |
| `inbox/` | Files you drop in for the assistant to read |
| `logs/` | Runtime logs (agent, shell, learning) |
| `cache/` | Scratch space - safe to delete any time |
| `config.json` | Your settings + API keys (never leaves this machine) |

Back up this whole folder to keep your skills, memory and chats.
Delete `cache/` any time; delete everything to reset UltronCLI.
