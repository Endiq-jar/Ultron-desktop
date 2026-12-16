# Configuration

The existing application reads non-secret settings from the local `data/config.json` through `ConfigManager`. `config.example.json` contains non-secret defaults. The existing schema migrates legacy inline API key fields into the credential store and migrates known default prompts without overwriting custom prompts. Keep the historical `data/` folder when upgrading so existing configuration, conversations, and history are preserved.

Configure provider credentials in the Settings screen. Do not commit `.env`, `.secrets.json`, `data/config.json`, conversations, logs, or SQLite databases. OpenRouter free-only selection is enforced by the existing configuration/router code; Claude coding routing is separately configurable and may incur charges. The product does not silently turn a free request into a paid Claude request.

The new agent/memory/package foundations currently have constructor-level configuration and are not yet exposed in Settings.
