# ULTRONLLM

**Think. Learn. Create. Execute. Evolve.**

ULTRONLLM is a Windows desktop AI assistant built with Python and Tkinter. It combines cloud and local AI providers with chat, file attachments, conversation history, PC utilities, and approval-gated Windows actions. The compact interface is designed to stay usable on modest hardware, with lightweight page transitions and no heavy animation framework.

> **Project status:** The application is actively evolving. The desktop app and its safety controls are usable today; some newer agent, provider-registry, and package-management modules are still foundations rather than features connected to the main chat flow. See [Current scope](#current-scope).

## Highlights

- **Compact desktop UI:** Home, Chat, PC Status, Applications, File Search, Command Center, AI Providers, Settings, Memory Center, and About. Chat history is collapsible; less-used screens are constructed when opened.
- **Hybrid provider fallback:** Arena.ai → Gemini → Groq → OpenRouter, trying account-available models before moving to the next provider. Local Ollama can be used after cloud providers fail.
- **Local inference:** Select an installed Ollama model for local chat.
- **Attachments and conversation history:** Attach supported files, keep chat history locally, and manage conversations from the UI.
- **Windows actions with permission checks:** Actions are validated in Python and gated by their permission tier; model output does not authorize an action by itself.
- **Secure credential handling:** Provider keys are stored with the OS credential manager when available, with the application's restricted local secrets fallback. Keys are not settings-file values.

## Provider order and model costs

Hybrid mode follows this order:

| Order | Provider | Model behavior |
| --- | --- | --- |
| 1 | Arena.ai | Discovers models available to the configured key and tries them before moving on. |
| 2 | Gemini | Discovers account models that support chat generation and falls back across them. |
| 3 | Groq | Uses active chat models available to the account. |
| 4 | OpenRouter | Tries catalog models; actual availability and billing depend on your account. |
| 5 | Ollama (optional) | Used locally when configured and cloud providers are unavailable. |

Providers without a configured key or enabled setting are skipped. Provider/model errors can trigger failover. User cancellation and safety refusals do not. Cloud providers may process prompts and attachments, and **some models may incur charges**. Review each provider's pricing and account limits before use. ULTRON does not provide a cost cap for provider billing. Choose Ollama when you want inference to remain local, subject to the selected model and local setup.

Add keys in **Settings**. Supported environment-variable fallbacks are `ARENA_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY`. Never put keys in source code, `config.json`, issue reports, or commits.

## Install and run on Windows

### Use the launcher

1. Install Python 3.11 or newer with Tcl/Tk enabled.
2. Clone or extract this repository to a writable directory.
3. Run `run.bat`. It creates a virtual environment, checks the runtime and dependencies, then launches ULTRONLLM.
4. Open **Settings** to add provider keys and configure the desired AI mode. To use local inference, install Ollama separately and select a model available on your machine.

### Set up manually

From PowerShell in the repository directory:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

For installation details, see [INSTALLATION.md](INSTALLATION.md). For configuration and data locations, see [CONFIGURATION.md](CONFIGURATION.md).

## Security and privacy

ULTRON separates actions into `SAFE`, `CONFIRMATION_REQUIRED`, and `DENIED` permission levels. Confirmation-required actions need an explicit approval in the application; denied actions remain unavailable. A model response, prompt, or generated manifest cannot bypass these checks.

Cloud requests are sent to the provider selected by the active mode and fallback chain. Use a local Ollama model if you do not want chat content sent to a cloud provider. Local storage is not a substitute for a device backup, and credential-manager protection depends on the host operating system and account.

Read [SECURITY.md](SECURITY.md) for details on consent, downloads, command safeguards, local memory, and known limitations. ULTRON is not an operating-system sandbox and cannot guarantee protection from every malicious file, command, or action a user independently chooses to run.

## User data and upgrades

Source runs use the repository's local runtime data area. Packaged Windows builds normally use `%LOCALAPPDATA%\ULTRONLLM`; portable builds keep their profile beside the executable. The application can migrate legacy configuration, conversations, and fallback secrets when moving to a packaged installation. Migration leaves the original files in place.

Back up your existing `data/` folder before replacing or upgrading an installation. Runtime configuration, logs, conversations, credential data, and SQLite databases are excluded from Git; do not add them to commits.

## Windows build artifacts

The GitHub Actions workflow at `.github/workflows/autobuild.yml` builds portable onedir bundles for Windows x86 and x64. It adds a `portable.flag` file and uploads each ZIP as a workflow artifact. To move a portable profile, copy the whole extracted application folder. Credentials held in Windows Credential Manager remain tied to the Windows account that saved them.

## Development and tests

Install the application and development dependencies, then run the tests:

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

The full UI suite requires Tcl/Tk and a usable display. In headless environments, the UI-dependent modules must be excluded; the workflow configuration shows the current headless-compatible test selection. Basic static checks include:

```powershell
ruff check ultron/core ultron/providers ultron/agents ultron/memory ultron/packages ultron/runtime.py ultron/runtime_paths.py
python -m compileall -q main.py ultron
```

## Current scope

The desktop app remains the primary application, and not every library module is integrated into normal chat:

- `ultron.providers` contains provider/model registry primitives; live provider routing currently uses the established provider clients.
- `ultron.agents` contains bounded agent/tool orchestration primitives; the legacy chat flow does not use them as an autonomous agent runtime.
- `ultron.packages` provides metadata-first package-management primitives; it does not execute manifests or generated code.
- The Memory Center stores user-approved retrievable notes locally. It does not train model weights, and notes are not automatically injected into chat prompts.

These limits are stated explicitly so a module or interface is not mistaken for a finished product feature.

## More documentation

- [Architecture](ARCHITECTURE.md)
- [Configuration](CONFIGURATION.md)
- [Installation](INSTALLATION.md)
- [Security](SECURITY.md)
- [Agent instructions and repository conventions](AGENTS.md)
- [Package development](PACKAGE_DEVELOPMENT.md)
- [Memory system](MEMORY_SYSTEM.md)
