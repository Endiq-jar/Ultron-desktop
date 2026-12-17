# Configuration

The existing application reads non-secret settings from the local `data/config.json` through `ConfigManager`. `config.example.json` contains non-secret defaults. The existing schema migrates legacy inline API key fields into the credential store and migrates known default prompts without overwriting custom prompts. Keep the historical `data/` folder when upgrading so existing configuration, conversations, and history are preserved.

Configure provider credentials in the Settings screen; Arena.ai, Gemini, Groq, and OpenRouter keys are kept out of `config.json` in the credential store. Do not commit `.env`, `.secrets.json`, `data/config.json`, conversations, logs, or SQLite databases. Hybrid routing can try paid Gemini/OpenRouter account models, so provider usage may incur charges. Claude coding routing is separately configurable and may also incur charges. Review your provider pricing and account limits before enabling paid models.

The new agent/memory/package foundations currently have constructor-level configuration and are not yet exposed in Settings.
