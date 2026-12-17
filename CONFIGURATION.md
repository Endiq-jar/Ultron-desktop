# Configuration

The existing application reads non-secret settings from the local `data/config.json` through `ConfigManager`. `config.example.json` contains non-secret defaults. The existing schema migrates legacy inline API key fields into the credential store and migrates known default prompts without overwriting custom prompts. Keep the historical `data/` folder when upgrading so existing configuration, conversations, and history are preserved.

Configure provider credentials in the Settings screen; Arena.ai, Gemini, Groq, and OpenRouter keys are kept out of `config.json` in the credential store. Do not commit `.env`, `.secrets.json`, `data/config.json`, conversations, logs, or SQLite databases. Hybrid routing tries Gemini, then Groq, OpenRouter, and Arena.ai, walking each provider's discovered account models before moving on; optional local Ollama runs after cloud providers fail. Account access, quotas, and pricing differ: Gemini, OpenRouter, and Arena.ai account models can incur charges, and Groq usage follows its account limits. Review each provider's pricing and limits before enabling cloud fallback. Claude coding routing is separately configurable and may also incur charges.

The new agent/memory/package foundations currently have constructor-level configuration and are not yet exposed in Settings.
