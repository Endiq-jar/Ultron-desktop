# Configuration

The existing application reads non-secret settings from the local `data/config.json` through `ConfigManager`. `config.example.json` contains non-secret defaults. The existing schema migrates legacy inline API key fields into the credential store and migrates known default prompts without overwriting custom prompts. Keep the historical `data/` folder when upgrading so existing configuration, conversations, and history are preserved.

Configure provider credentials in the Settings screen; Arena.ai, Gemini, Groq, and OpenRouter keys are kept out of `config.json` in the credential store. Do not commit `.env`, `.secrets.json`, `data/config.json`, conversations, logs, or SQLite databases. Hybrid routing tries Gemini verified free-tier models, then OpenRouter verified free models (or `openrouter/free`), then Groq and Arena.ai models available under the configured accounts' free-tier access; optional local Ollama runs after cloud providers fail. Paid Gemini/OpenRouter model IDs are excluded from ordinary chat routing. Groq/Arena.ai quotas and billing terms vary by account; review provider limits before enabling fallback. Claude coding routing is separately configurable and may use paid Anthropic models.

The new agent/memory/package foundations currently have constructor-level configuration and are not yet exposed in Settings.
