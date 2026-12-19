# ULTRONLLM

**Think. Learn. Create. Execute. Evolve.**

ULTRONLLM is a Windows desktop AI assistant built with Python and Tkinter. It combines cloud and local AI providers with chat, file attachments, conversation history, PC utilities, and approval-gated Windows actions. The compact interface is designed to stay usable on modest hardware, with lightweight page transitions and no heavy animation framework.

> **Project status:** The application is actively evolving. The desktop app and its safety controls are usable today; agent coordination covers validated SAFE action sequences and only discovers specialist roles for registered capabilities. The provider registry and package-management modules remain foundations outside normal chat. See [Current scope](#current-scope).

## Highlights

- **Compact desktop UI:** Home, Chat, PC Status, Applications, File Search, Command Center, AI Providers, Settings, Memory Center, and About. Chat history is collapsible; less-used screens are constructed when opened.
- **Hybrid provider fallback:** Gemini free-tier models → OpenRouter verified free models → Groq free-tier account models → Arena.ai free-tier account models. Each provider’s available models are tried before moving on; optional local Ollama is last. The chat status shows the provider and current model while connecting.
- **Intent-triggered web research:** On explicit requests for current information, news, images/videos, fact checks, sources, documentation, or URL summaries, ULTRON queries public search engines and adds bounded source excerpts to the provider prompt. Deep-research and fact-check requests also attempt to read a small number of result pages. An optional, approval-gated isolated browser can render public DOM text and follow a visible link. Page content is treated as untrusted; source links are included for attribution.
- **Completion-focused assistance:** ULTRON is instructed to carry clear requests through feasible, safe steps, verify the result, and state what remains if blocked. After an eligible action failure, it can send one redacted failure report to the selected AI route; a fresh screen is included only when screen sharing is enabled. Recovery actions still require fresh approval, denied actions stay blocked, and uncertain paste results are never blindly retried.
- **Bounded reasoning and memory:** Complex requests receive planning and self-review guidance without exposing private chain-of-thought. When asked about remembered context, ULTRON searches only user-approved local notes.
- **Local inference:** Select an installed Ollama model for local chat.
- **Attachments and conversation history:** Attach supported files, keep chat history locally, and manage conversations from the UI.
- **Windows actions with permission checks:** Actions are validated in Python and gated by their permission tier; model output does not authorize an action by itself. SAFE allowlisted actions and passive document/media opens run automatically by default; executables, scripts, shortcuts, unknown file types, shell commands, and other higher-impact actions still require explicit approval. Mouse clicks and Enter/Tab require fresh approval. Literal text can run automatically in any uniquely matched visible non-shell window only when the current user request explicitly names that target and asks to type or write there, and the permission setting allows it. Notepad targets are additionally verified as genuine Windows Notepad; unnamed or otherwise unrequested targets still require approval. Shell/terminal text entry, including integrated terminals inside other apps, is allowed only when the current request names that target and asks for typing; it always requires fresh approval, and ULTRON never sends Enter/Tab there. Session-only live screen sharing is off by default and, after explicit consent, sends up to one in-memory frame every two seconds to the selected AI route for read-only observation (up to 30 frames per minute); frames are not saved, and sharing stops when you turn it off or close ULTRON. Individual screenshot capture and OCR also require approval, while clipboard reads are bounded and secret-redacted.
- **Local reminders and public-page watches:** Explicitly approved reminders and periodic read-only checks of public pages create local notices. On Windows, fixed Task Scheduler entries can deliver them while you are logged in; no arbitrary scheduled commands or account interactions are supported.
- **Secure credential handling:** Provider keys are stored with the OS credential manager when available, with the application's restricted local secrets fallback. Keys are not settings-file values.

## Provider order and model costs

Hybrid mode follows this order:

| Order | Provider | Model behavior |
| --- | --- | --- |
| 1 | Gemini | Uses task-routed, verified free-tier chat models; cycles through free models before provider failover. |
| 2 | OpenRouter | Uses only catalog entries verified as free (`:free`/zero pricing) or the `openrouter/free` router; paid IDs are excluded from chat routing. |
| 3 | Groq | Tries active chat models available under the provider account's free-tier quota. |
| 4 | Arena.ai | Tries models available under the provider account's free-tier access. |
| 5 | Ollama (optional) | Used locally when configured and cloud providers are unavailable. |

Providers without a configured key or enabled setting are skipped. Provider/model errors can trigger failover. User cancellation and safety refusals do not. Cloud providers process prompts and attachments; Groq/Arena free-tier limits and billing terms depend on the account. ULTRON does not opt into paid tiers, but cannot guarantee a provider's billing behavior outside its model/pricing metadata. Review account limits before use. Choose Ollama when you want inference to remain local, subject to the selected model and local setup. Explicitly selected paid coding backends remain a separate user-configured feature.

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

Cloud requests are sent to the provider selected by the active mode and fallback chain. Explicit web-research requests also send the search query to public search services. When you ask about prior notes, matching user-approved memory text may be included in the selected model's prompt (ULTRON displays a notice). Use a local Ollama model if you do not want chat content or retrieved notes sent to a cloud model. Local storage is not a substitute for a device backup, and credential-manager protection depends on the host operating system and account.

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

The desktop app remains the primary application. Existing Windows actions are the tool boundary: safe, directly requested operations can run automatically when the Settings permission option allows it, while shell commands, downloads, and other higher-impact actions require the app's explicit approval. The tool set is broad but not unrestricted: OCR reads the current Windows screen only after approval and requires optional Pillow/pytesseract plus a locally installed Tesseract binary. In the chat composer, **Share Screen** is off by default and session-only. After explicit consent, ULTRON sends up to one current frame every two seconds as a separate read-only vision request through the selected AI route; configured fallback providers may also receive frames. This can send up to 30 frames per minute and use substantial data or API quota. Frames and observation replies are not saved to chat history; observation replies cannot trigger actions. Sampling pauses during user-initiated chat requests and provider latency may reduce the effective frame rate. Turning sharing off or closing ULTRON stops future captures; an already-sent frame cannot be recalled. Screen clicks and Enter/Tab require fresh approval. A literal single-line write into any uniquely matched visible non-shell window can run automatically after the current user request explicitly names the target and asks for text input, when Require Permission Always is off; otherwise a fresh approval is required. Notepad targets are additionally verified as genuine Windows Notepad. Shell/terminal text entry, including integrated terminals inside other apps, is allowed only when the current request names that target and asks for typing; it always requires fresh approval, and ULTRON never sends Enter/Tab there. A separate approved action can send one Enter or Tab to a visible non-shell window, with up to 30 action cards per reply and no cumulative click limit across turns. After a successful GUI action, **Continue from Updated Screen** sends a new frame for the next step. ULTRON does not send Enter to execute pasted terminal text or bypass Windows elevation/security boundaries. Public-page watches are read-only HTTP(S) text checks at a minimum 15-minute interval. Optional Playwright DOM reading renders public pages in a temporary browser context, blocks private/local destinations and downloads, and can follow a visible link or toggle a native non-form disclosure only after approval; it does not use the user's browser profile, authenticate, fill forms, or click submit controls. Install Playwright and use an already-installed Chrome, Edge, or Chromium browser; ULTRON does not download a browser automatically. One-time reminders and explicitly approved public-page watches may use narrowly scoped Windows Task Scheduler entries while the user is logged in; tasks invoke only ULTRON's fixed reminder or bounded page-check mode, never arbitrary commands. If task creation is unavailable, reminders and watches run only while ULTRON is open. Clipboard reading remains confirmation-gated, bounded plain text. YouTube transcripts and PDF extraction need optional packages in `requirements-optional.txt`. These limits are intentional; ULTRON does not silently grant itself unrestricted host access.

Not every library module is integrated into normal chat:

- `ultron.providers` contains provider/model registry primitives; live provider routing currently uses the established provider clients.
- `ultron.agents` coordinates validated SAFE multi-action sequences with step, call, and time budgets. Its specialized role catalog (research, browser, Windows, file, coding, writing, data, testing, DevOps, and others) exposes only roles backed by tagged, registered tools; `ToolHealthChecker` inspects registrations without running handlers. It is not an autonomous multi-agent planner, and confirmation-required actions remain separate approval cards.
- `ultron.packages` provides metadata-first package-management primitives; it does not execute manifests or generated code.
- The Memory Center stores user-approved retrievable notes locally. Matching notes are searched only when the user asks about remembered context; ULTRON displays a notice before relevant text is included in the provider prompt. It does not train model weights.
- Knowledge-graph traversal, persistent goal tracking, and automatic learning from user feedback are not implemented as standalone tools. Thinking profiles provide bounded answer-quality guidance, not a calibrated confidence score or proof system.

These limits are stated explicitly so a module or interface is not mistaken for a finished product feature.

## More documentation

- [Architecture](ARCHITECTURE.md)
- [Configuration](CONFIGURATION.md)
- [Installation](INSTALLATION.md)
- [Security](SECURITY.md)
- [Agent instructions and repository conventions](AGENTS.md)
- [Package development](PACKAGE_DEVELOPMENT.md)
- [Memory system](MEMORY_SYSTEM.md)
