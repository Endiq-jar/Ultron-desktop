# ULTRONLLM

**Think. Learn. Create. Execute. Evolve.**

ULTRONLLM is the continued development of the existing ULTRON Windows desktop assistant, not a replacement project. It retains the `ultron` Python package for compatibility and keeps user data in the existing `data/` directory. Current application version remains **2.6.1** while the transformation is in progress.

## What works today

- Tkinter desktop UI with Home, Chat, PC Status, Applications, File Search, Command Center, AI Providers, Settings, and About views.
- Arena.ai, Gemini, Groq, OpenRouter, and Ollama clients with hybrid routing in the order Arena.ai account models → Gemini account models → active Groq chat models → OpenRouter account models → optional local Ollama. Paid model use may incur provider charges. Provider credentials are stored in secure credential storage; model availability and quotas follow each account. Paid Claude requests remain a separate coding route.
- Existing file attachments and downloads, conversation history, credential storage, command routing, and Windows action controls.
- Independent Windows permission tiers (`SAFE`, `CONFIRMATION_REQUIRED`, `DENIED`). Model responses do not bypass Python-side validation and consent cards.
- New provider/model registry primitives in `ultron.providers`: adapter-supplied model discovery and health, capability matching, and an explicit free-only default that excludes unknown/paid models.
- Eight bounded thinking-mode profiles (`ultron.core`) and agent primitives in `ultron.agents`: explicit agent/tool allowlists, step and tool-call budgets, task cancellation, checkpoints, and a bounded lazy worker queue. Profiles are currently library-level and not exposed in the legacy chat selector.
- New offline SQLite memory in `ultron.memory`, stored by default at `CDATA-AGI/memory.sqlite3`: the live Tkinter Memory Center supports saving notes, approval/revocation, search, inspection, and deletion. Only approved notes appear in search. This stores retrievable notes; it does not train model weights. Database and WAL files are Git-ignored.
- New metadata-first package catalog in `ultron.packages`: dependency checks, explicit permission review, deactivate/uninstall, and calls only to trusted application handlers. Package manifests and AI-generated code are never imported or executed by the manager.

The new provider registry, agent, and package APIs are foundations and are **not yet wired into the legacy screens or chat flow**. The SQLite store is connected to the Memory Center view but not automatically injected into chat prompts. The current UI is still the original nine-view application; the requested 27-view redesign, integration of the provider registry with live clients, semantic embeddings, browser research, and generated-package sandbox are not implemented in this milestone. No feature is described as complete merely because its directory or interface exists.

## Run on Windows

1. Install Python 3.11 or newer with Tcl/Tk enabled. The existing launcher supports 32-bit and 64-bit Python where the installed dependencies have compatible wheels.
2. Extract/clone the repository to a writable folder.
3. Run `run.bat`. It creates `.venv`, checks Tkinter and required packages, and starts the application.
4. Configure provider credentials in **Settings**. Credentials are handled by the existing credential store and must not be added to source files.

Manual setup:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

See [INSTALLATION.md](INSTALLATION.md) and [CONFIGURATION.md](CONFIGURATION.md).

## Existing user data and compatibility

The Python import path remains `ultron.*`; it has not been renamed. Source runs continue to use the historical local `data/` location. The packaged Windows app uses `%LOCALAPPDATA%\ULTRONLLM`; its first-start migration copies legacy configuration, conversations, and restricted fallback secrets only when no newer destination copy exists, and leaves the old files in place. The existing configuration manager performs legacy key migration and preserves custom system prompts. New repository checkouts do not contain runtime `data/` artifacts: `.gitignore` excludes them so local configuration, conversation history, and logs are not shipped with source. Back up the `data/` directory before manually replacing an existing installation.

## Automated Windows build

The GitHub Actions workflow `.github/workflows/autobuild.yml` builds unpack-and-run Windows x86 (32-bit) and x64 (64-bit) onedir bundles with PyInstaller. The bundles contain `portable.flag`, so no Python installation or setup wizard is needed: extract the zip to a writable folder and launch `ULTRONLLM.exe`. Config, conversations, logs, and fallback credential data stay in the bundle's `data/` folder; memory stays in `CDATA-AGI/` beside the executable. Copy the whole folder to move the portable profile. Credentials stored in Windows Credential Manager remain associated with the original Windows account. Successful builds are uploaded separately as `ULTRONLLM-Windows-x86` and `ULTRONLLM-Windows-x64` workflow artifacts. Builds without the portable marker default to `%LOCALAPPDATA%\ULTRONLLM` and safely migrate legacy data there. Source runs continue using repository-local `data/`.

## Development and tests

```powershell
python -m pip install -r requirements.txt
python -m pip install pytest
python -m pytest -q
```

The full Tkinter/UI suite requires a working Tcl/Tk installation and a display. The headless-safe test subset can be run in environments without Tkinter by excluding the UI-dependent test modules. The current platform's test outcome is recorded in the change summary, not assumed here.

See [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), [PACKAGE_DEVELOPMENT.md](PACKAGE_DEVELOPMENT.md), and [MEMORY_SYSTEM.md](MEMORY_SYSTEM.md) for the currently implemented foundations and their limits.
