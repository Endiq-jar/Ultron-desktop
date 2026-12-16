# ULTRON — Your Intelligent Windows Companion

**ULTRON** (v2.6.1 — **Created by Endiq**) is a modular, security-first Windows desktop AI assistant built with Python and Tkinter. It combines **Google Gemini Free**, **OpenRouter Free (`:free` / `openrouter/free` only)**, **Ollama Local**, and **automatic Hybrid fallback**, plus **optional dedicated coding routing for Claude Code (OpenRouter Anthropic API)**, **multi-file upload & download**, **Full Consent Mode**, **multi-action PC execution**, and **expanded Windows power controls & cleanup**.

## What's New in v2.6.1 (Bugfix Release)

- **Fixed `<ultron-action>` raw output bug**: Parser now handles XML-style `<ultron-action>...</ultron-action>`, tilde fences (`~~~ultron-action`), `ultron_action` variants, trailing commas, unclosed trailing blocks, and empty dangling code fences left around action tags — so actions like `pc_status` execute immediately and show the live report card instead of printing raw tags.
- **Clean streaming action hiding**: In-progress and finished `ultron-action` blocks are hidden while tokens stream (replaced with `"Preparing action..."`), then auto-run cleanly on completion.
- **Additional fixes**: Prevented `ultron-action` blocks from appearing as downloadable files, added tilde code fence support in the Markdown renderer, normalized list-structured OpenRouter text content/deltas, added empty-message/invalid-JSON/cancel guards in `coding_agent.py`, and guarded UI widget existence during streaming errors.

## What's New in v2.6.0

- **Dedicated Coding Config (`ULTRON/ultron/coding_agent.py`)**: General chat (`text`, `reasoning`, `image`, `video`, `audio`, `other`) stays strictly **FREE-only**. For **coding requests** (`task == coding`), you can optionally switch in **Settings → Coding Config — Claude Code** to:
  - **Claude Code (OpenRouter Anthropic-compatible API — PAID Anthropic models)**: Sets `OPENROUTER_API_KEY`, `ANTHROPIC_BASE_URL=https://openrouter.ai/api` (strips accidental `/v1` so paths never double to `/api/v1/v1/messages`), `ANTHROPIC_AUTH_TOKEN=$OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY=""` (explicitly empty), plus optional `ANTHROPIC_DEFAULT_SONNET_MODEL` (`anthropic/claude-sonnet-4.6`) and `ANTHROPIC_DEFAULT_HAIKU_MODEL` (`anthropic/claude-haiku-4.5`). Runs local `claude -p` when installed, or calls OpenRouter's `POST /api/v1/messages` directly.
  - **Copy Claude Config button**: Copies ready-to-paste Bash/Zsh & Windows PowerShell export blocks using safe `<your-openrouter-api-key>` placeholders (never exposes raw keys).

## What's New in v2.5.0

- **Upload Multiple Files to AI (`+ Attach File(s)`)**: Stage up to 6 files per message with removable chips — text, Markdown, code, JSON/CSV, **images** (PNG/JPG/WEBP/GIF sent inline to Gemini, OpenRouter, and Ollama vision models), **PDFs** (inline binary + optional text extraction), **audio/video** (inline multimodal), **Office OOXML** (`.docx`, `.xlsx`, `.pptx`), and **ZIP manifests** (stdlib only, zero extra deps; credentials like `.env`/`.secrets.json` blocked).
- **Download Files from AI**:
  - **`Download` button** on every assistant reply header (Save As `.md`, `.txt`, `.html`, `.json`, etc.).
  - **Automatic code-block downloads** (`↓ filename.ext` strip under any reply with fenced code blocks; honors `# filename.py` hints).
  - **`save_file` artifact cards**: AI can generate downloadable files directly with **`Save to Downloads`** (non-overwrite numbering) and **`Save As...`** buttons — zero silent disk writes.
  - **`download_url`**: Consent-gated HTTP/HTTPS streaming downloader to `Downloads` (100 MB safety cap).
- **Full Consent Mode ("Do Anything With Consent")**:
  - Toggleable in **Settings → Security & Behavior** (ON by default).
  - Unlocks **`run_shell`** (any PowerShell/CMD/Bash command), **`write_any_file`** (create/edit any non-credential `.py`, `.html`, `.js`, `.json`, `.csv`, `.ps1`, `.bat`, etc.), **`delete_file`** (Recycle Bin by default), **`launch_any_app`** (any app path/URI), and **`download_url`**.
  - **Strict safety invariant**: Every universal action ALWAYS displays the exact command/path, risk badge, and **`I Understand — Approve & Run` / `Decline`** button — never runs silently. Hard safety floor permanently blocks credential-theft malware (`mimikatz`/`sekurlsa`), reverse shells, disk formatting (`format C:`/`diskpart`), and tampering with `.secrets.json`/`.ssh`/SAM hives.

## What's New in v2.4.0

- **Multi-Action Execution in One Turn**: AI replies can propose multiple steps in a single JSON array (`[{"action": ...}, {"action": ...}]`), `{"steps": [...]}`, or sequential ```` ```ultron-action ``` ```` blocks. Live `SAFE` tasks run **sequentially in order** with no buttons (e.g., *"open a video and increase volume"*), while risky steps display individual **`Approve & Run` / `Decline`** buttons right alongside.
- **40+ Deep Windows Settings Pages (`open_settings_page`)**: Jump straight to `storage` / Storage Sense (`ms-settings:storagesense`), `storage_recommendations`, `display`, `night_light`, `sound`, `volume`, `wifi`, `bluetooth`, `power`, `battery`, `startup`, `apps`, `defender`, `windows_update`, `privacy`, `microphone`, `camera`, `taskbar`, `about`, and more.
- **PC Cleanup & Maintenance**:
  - `analyze_cleanup` (**SAFE, instant**): Read-only scan of `%TEMP%`, `C:\Windows\Temp`, Recycle Bin, and Chrome/Edge cache sizes.
  - `clean_temp_files` (**Risky — button required**): Removes unlocked temp files strictly inside `%TEMP%`.
  - `empty_recycle_bin` (**Risky — button required**): Empties Windows Recycle Bin via `SHEmptyRecycleBinW`.
  - `delete_to_recycle_bin` (**Risky — button required**): Moves a single non-sensitive file/folder to the Recycle Bin (recoverable).
  - `flush_dns` (**Risky — button required**): Runs `ipconfig /flushdns`.
- **Audio, Media, Video & Desktop Controls**: `volume_control` (`up`/`down`/`mute`/`set`), `media_control` (`play_pause`/`next`/`prev`/`stop`), `set_brightness` (`0–100%` WMI), `play_video` (local file in Videos/Downloads/Desktop or YouTube search fallback), `search_web` (`google`/`youtube`/`bing`/`duckduckgo`/`github`/`reddit`), `take_screenshot`, `minimize_all` (Win+D), `lock_pc`, `cancel_shutdown`, `list_processes`, `list_folder`, `clipboard_copy`.
- **Power & App Lifecycle (Approval Protected)**: `power_action` (`sleep`/`restart`/`shutdown` with abort grace period) and `close_app` (`taskkill /IM` with critical Windows process blocklist).
- **Expanded Apps**: `disk_cleanup`, `device_manager`, `resource_monitor`, `services`, `event_viewer`, `snipping_tool`, `system_info`, `media_player`, `photos`, `clock`, `calendar`, `store`, `chrome`, `edge`, `firefox`, `vscode`, `word`, `excel`, `powerpoint`, `spotify`, `discord`, `vlc`, `steam` (arbitrary shell windows `cmd`/`powershell` remain blocked by security policy).
- **Automatic Prompt Migration**: Existing v2.1–v2.3 default system instructions auto-upgrade to v2.4.0 while preserving custom user-edited prompts.

---

## Key Features

- **Multi-Provider Free-Only Smart Routing (`ultron/task_router.py`)**:
  - Auto-detects the task category from your prompt or attached file extension (or use the **Task** dropdown in AI Chat: `Auto Detect`, `Text`, `Reasoning`, `Coding`, `Image`, `Video`, `Audio`, `Other`).
  - **Gemini Free**: Filters strictly to free-tier models (`gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemma-4-31b-it`, `gemma-4-26b-a4b-it`) and excludes paid-only models (`gemini-4-carbon`, `gemini-4-neon`, `gemini-3.1-pro-preview`, Nano Banana, Veo, Imagen, Omni).
  - **OpenRouter Free (`ultron/openrouter_client.py`)**: Add your OpenRouter API key in **Settings** (isolated securely via keyring / Win32 CredMan / `0600` `.secrets.json`). Only **`openrouter/free`** or verified **`$0` `:free`** models are ever listed or called — never paid models.
  - **3-Provider Hybrid Failover**: `Gemini Free → OpenRouter Free → Ollama Local`, skipping unconfigured providers cleanly.
  - *Note*: Native Gemini image/video generation models are paid-only, so ULTRON stays on free models and notifies you honestly rather than triggering charges.

- **Creator Identity**: Built by **Endiq** — reflected in ULTRON's system prompt (auto-migrated cleanly from earlier default installs without overwriting custom prompts), sidebar subtitle, and About ULTRON view.
- **Markdown (`.md`) & Text File Access**:
  - Click **`+ Attach .md / Text`** in AI Chat to attach Markdown, plain text, JSON, CSV, logs, or code files (128 KB cap, automatic secret redaction, sensitive files like `.env`/`.pem`/`.pfx`/`.kdbx`/SSH keys blocked unconditionally).
  - Assistant responses render formatted Markdown natively (`# Headings`, `**bold**`, `*italic*`, `` `code` ``, fenced code blocks, bullet/numbered lists, blockquotes) with strict UTF-8 streaming decoding and flicker-free delta updates.
  - File Search includes **`Read / Preview`** (dark Markdown/text viewer with **`Send to AI Chat`**) and **`Attach to Chat`**.
  - Command Center supports natural-language reads such as `read README.md`.
- **Instant Safe Tasks + Button Only for Risky Tasks (`ultron-action`)**:
  - **`SAFE` tasks run instantly with no button or popup**: opening built-in apps, opening folders/files, checking PC/disk/network status, searching files, and reading `.md`/text files.
  - **Risky (`CONFIRMATION_REQUIRED`) tasks show an inline `Approve & Run` / `Decline` button card**: creating/appending `.md` or `.txt` files, creating folders, copying/moving files (no silent overwrite), opening external URLs, and running allowlisted diagnostic commands.
  - **`DENIED` actions are blocked unconditionally** in Python (`ultron/security.py`).
  - Optional toggle in Settings (*"Ask permission even for SAFE tasks"*, off by default) lets you require confirmation even for safe tasks whenever you prefer.

- **Hybrid AI Architecture**:
  - **Gemini Online**: Connects directly to the official Google Gemini Developer REST API (`generateContent` / `streamGenerateContent?alt=sse`) using the `x-goog-api-key` HTTP header. Supports dynamic model fetching and Gemini 4 parameter compatibility (`gemini-4-hydrogen` default).
  - **Ollama Local**: Detects local Ollama installation and running service, lists installed models via `/api/tags`, supports custom endpoints, live model switching without restart, and multi-turn chat via `/api/chat`.
  - **Hybrid Automatic**: Attempts Gemini Online first; on recoverable provider or network errors (missing key, invalid key, timeout, offline network, rate limit, 5xx outage, unavailable model), automatically falls back to Ollama Local and explicitly displays **`HYBRID FALLBACK`** plus the failure reason. Never falls back after user cancellation or safety/security refusals.
- **Secure Credential Storage**:
  - API keys are never stored inside `config.json`, source code, example configs, chat history, or logs.
  - Uses `keyring` (Windows Credential Manager on Windows 10/11), with a built-in native Win32 `advapi32.dll` Credential Manager fallback via `ctypes` and an owner-only (`0600` on POSIX) local `.secrets.json` fallback when no OS keyring is active.
  - Automatically migrates legacy inline config keys (`online_api_key`, `gemini_api_key`) into the credential store and strips them from `config.json`.
  - Automatic secret redaction across logs and saved conversations.
- **Three-Tier Windows PC Control & Command Center**:
  - **SAFE**: Open Notepad, Calculator, Paint, File Explorer, Task Manager, Windows Settings, Control Panel, Default Browser, user folders, read PC status / disk / network metrics, search files by name/extension.
  - **CONFIRMATION REQUIRED**: Run allowlisted diagnostic commands (`whoami`, `hostname`, `ver`, `systeminfo`, `ipconfig`, `tasklist`, `netstat`, bounded `ping`, etc.), launch user-added custom executables, or open external URLs. Always displays the exact action/command before approval.
  - **DENIED BY DEFAULT**: Blocks credential theft, browser password extraction, disabling Windows Defender/firewall/UAC, destructive commands, silent installs, surveillance, exfiltration, and shell injection operators (`&&`, `||`, `;`, `|`, `` ` ``, `$(`, `>`, `<`).
  - The AI model is **never** trusted as a security authority; AI responses are never executed automatically as shell commands.
- **Dark Obsidian & Crimson Desktop UI**:
  - 9 integrated views: **Home**, **AI Chat**, **PC Status**, **Applications**, **File Search**, **Command Center**, **AI Providers**, **Settings**, and **About ULTRON**.
  - Responsive background threading via a thread-safe UI queue — zero UI freezing during network requests or file searches.
  - Real header status indicator: `ONLINE`, `LOCAL MODE`, `HYBRID MODE`, `AI NOT CONFIGURED`, `OFFLINE`, or `ERROR`.
- **Persistent Conversation Management**:
  - Create, switch, title, clear, and delete conversations.
  - Message timestamps, explicit provider badges (`GEMINI ONLINE`, `OLLAMA LOCAL`, `HYBRID FALLBACK`), copy response button, Enter to send / Shift+Enter for newline.
  - Configurable history retention (days) and bounded context window trimming.

---

## Gemini Online vs. Ollama Local vs. Hybrid Mode

| Feature | Gemini Online | Ollama Local | Hybrid Automatic |
| :--- | :--- | :--- | :--- |
| **Internet Required** | Yes | No (100% offline) | Optional (falls back offline) |
| **Privacy** | Prompts sent to Google API | Prompts never leave your PC | Gemini first; local on fallback |
| **PC Hardware Load** | Minimal local RAM/CPU | Uses local RAM / GPU | Fast cloud with local safety net |
| **Cost** | Free tier & paid tiers | Free (local hardware) | Best of both |
| **Setup** | Google AI Studio API key | Install Ollama + pull a model | Configure either or both |

---

## Supported Platforms & Requirements

- **Operating System**: Windows 10 / Windows 11 (64-bit recommended)
- **Python**: Python 3.13+ 64-bit recommended (compatible with Python 3.11–3.14+, both 32-bit and 64-bit)
- **Core Packages** (`requirements.txt` — pure-Python wheels, no C compiler required):
  - `requests` — REST API client for Gemini and Ollama
  - `keyring` — OS Credential Manager integration (native Win32 fallback included on Windows)
- **Optional Package** (`requirements-optional.txt` — installed by `run.bat` only when a prebuilt wheel exists via `--only-binary=:all:`):
  - `psutil` — Extended system metrics. On Windows builds without a prebuilt `psutil` wheel (e.g., 32-bit Python 3.14), ULTRON automatically collects real CPU %, RAM, Drives, Network, and Battery metrics via native Win32 `kernel32.dll` APIs without needing Visual C++ Build Tools.

---

## Installation & Startup (Windows)

1. Extract `ULTRON-Windows-Assistant-Final.zip` to a folder such as `C:\Tools\ULTRON`.
2. Double-click **`run.bat`**.
3. `run.bat` automatically:
   - Verifies Python 3.13+ (or Python 3.11+).
   - Creates a virtual environment in `.venv\`.
   - Installs dependencies from `requirements.txt`.
   - Validates Tkinter availability.
   - Initializes `data\config.json` from `config.example.json` (without any secrets).
   - Launches ULTRON.

### Manual Startup (Cross-Platform / Developers)

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

pip install -r requirements.txt
python main.py
```

---

## Google Gemini API Setup

1. Sign in to [Google AI Studio](https://aistudio.google.com/).
2. Create an API key (free tier available for `gemini-4-hydrogen` and `gemini-3.1-flash-lite`).
3. Open ULTRON → **Settings** → **Google Gemini — Online AI**.
4. Paste your key into **Gemini API Key** (it is masked automatically; use **Show** to double-check).
5. Select a Gemini model (default: `gemini-4-hydrogen`; or click **Fetch Models** after entering your key).
6. Click **Save Settings** — ULTRON stores the key in Windows Credential Manager (never in `config.json`).
7. Click **Test Gemini Connection** to send a real verification request using the `x-goog-api-key` header.

> **Note on Gemini 4 models**: Per Google's Gemini 4 API specification, `gemini-4-*` models manage sampling internally and ignore/reject legacy custom sampling parameters. ULTRON automatically omits `temperature` for Gemini 4 models while continuing to pass `temperature` to Ollama and earlier Gemini models.

---

## Ollama Local AI Setup

1. Download and install Ollama for Windows from [https://ollama.com/download](https://ollama.com/download).
2. Confirm Ollama is running (by default it listens on `http://localhost:11434`).
3. Open **Command Prompt** or **PowerShell** and pull a local model, for example:

```powershell
# Lightweight & fast (recommended for 8 GB RAM PCs)
ollama pull llama3.2

# Alternative compact models
ollama pull gemma3:4b
ollama pull qwen2.5:7b
```

4. In ULTRON, open **Settings** (or **AI Providers**).
5. Confirm **Ollama URL** is `http://localhost:11434` (or enter a custom endpoint).
6. Click **Detect Ollama** to verify the service and populate the installed model dropdown.
7. Pick a model, click **Save Settings**, and click **Test Ollama Connection**.

You can switch between Ollama models anytime without restarting ULTRON.

---

## Configuring AI Modes

Open **Settings** → **AI Mode & Routing**:

- **Hybrid Automatic** *(recommended)*: Tries Gemini first, automatically falling back to Ollama on recoverable errors or outages.
- **Gemini Online**: Uses Gemini exclusively and reports Gemini errors clearly.
- **Ollama Local**: Uses local Ollama exclusively for 100% offline/private chat.

Leaving the **Gemini API Key** input blank when saving **never** overwrites your already-stored key. To remove a stored key explicitly, click **Clear Key**.

---

## Running Automated Tests

Automated tests use mocked HTTP responses for Gemini and Ollama so the entire suite runs deterministically without external credentials or a live Ollama server:

```bash
pip install pytest
pytest -v
```

> **Transparency note**: In headless/CI environments without real Gemini API credentials or an installed Ollama binary, provider HTTP calls are verified via mocked unit tests and the GUI is smoke-tested under Xvfb. Real live API calls require your own Gemini API key and/or local Ollama installation.

---

## Troubleshooting

- **"AI NOT CONFIGURED" in Header**: Add a Gemini API key (for Gemini/Hybrid) and/or detect and select an installed Ollama model (for Ollama/Hybrid) in **Settings**.
- **Gemini HTTP 401 / 403**: Your API key is invalid, revoked, or restricted. Generate a fresh key in Google AI Studio and update it in **Settings**.
- **Gemini HTTP 404 (Model unavailable)**: Click **Fetch Models** in **Settings** or switch to `gemini-4-hydrogen` / `gemini-3.8-flash`.
- **Gemini HTTP 429**: Free-tier rate limit or quota reached. Wait briefly or switch to **Hybrid Automatic** / **Ollama Local**.
- **Ollama "service is not reachable"**: Start the Ollama desktop app or run `ollama serve`, then verify the URL (`http://localhost:11434`).
- **Ollama "model not found"**: Pull the model via `ollama pull <model_name>` and click **Detect Ollama** again.
- **Log Inspection**: Check `data/logs/ultron.log` (secrets are automatically redacted).
- **Tkinter missing on Linux**: Install `python3-tk` (e.g., `sudo apt install python3-tk`). On Windows, re-run the Python installer with **"tcl/tk and IDLE"** checked.

---

## Security Information

- **Zero hardcoded secrets** anywhere in source code, `config.example.json`, or `.env.example`.
- **Strict secret separation**: Ordinary settings live in `data/config.json`; API keys live in Windows Credential Manager (or restricted `data/.secrets.json` fallback, excluded from Git).
- **Header-only auth**: Gemini requests send `x-goog-api-key` in HTTP headers, never in URL query strings.
- **Redacted logging & history**: API keys, bearer tokens, and auth headers are replaced with `[REDACTED]` before hitting logs or chat history.
- **Independent Python security enforcement**: `ultron/security.py` enforces `SAFE`, `CONFIRMATION_REQUIRED`, and `DENIED` permissions regardless of model output.
- **No silent file mutation**: File Search is strictly read-only. ULTRON never silently deletes, overwrites, moves, or renames user files.
- **No `shell=True`**: Approved diagnostic commands execute tokenized via `subprocess.run(..., shell=False)` strictly after user confirmation.

---

## Project Structure

```text
ULTRON/
├── main.py                  # Entry point, DPI awareness, dependency checks
├── requirements.txt         # Minimal Python 3.13+ dependencies
├── run.bat                  # Windows setup & launcher script
├── config.example.json      # Safe default config template (no secrets)
├── .env.example             # Optional env var template (no secrets)
├── .gitignore               # Excludes .venv, __pycache__, secrets, data/
├── README.md                # Full documentation
│
├── assets/
│   ├── ultron_icon.ico      # Multi-resolution Windows app icon
│   ├── ultron_icon.png      # Full-size emblem
│   └── ultron_mark.png      # Sidebar header mark
│
├── ultron/
│   ├── __init__.py          # Version, constants, supported model defaults
│   ├── app.py               # Complete 9-view Tkinter desktop UI
│   ├── ui_theme.py          # Obsidian/charcoal + crimson design system
│   ├── config.py            # Unified config, validation, legacy migration
│   ├── credentials.py       # OS Credential Manager + Win32 ctypes + 0600 fallback
│   ├── exceptions.py        # Typed exception hierarchy
│   ├── logger.py            # Rotating logger with secret redaction
│   ├── gemini_client.py     # Real Gemini REST client (generateContent + SSE)
│   ├── ollama_client.py     # Real Ollama REST client (/api/tags + /api/chat)
│   ├── brain.py             # Hybrid AI engine & fallback orchestrator
│   ├── security.py          # 3-tier permission engine & allowlists
│   ├── system_info.py       # System metrics (psutil + graceful fallbacks)
│   ├── actions.py           # Windows utilities, file search, safe commands
│   ├── command_router.py    # Natural-language command parser
│   └── history.py           # Persistent conversation history manager
│
├── tests/
│   ├── test_config.py
│   ├── test_logger.py
│   ├── test_providers.py
│   ├── test_brain.py
│   ├── test_security.py
│   ├── test_actions.py
│   ├── test_history.py
│   └── test_app_smoke.py
│
└── data/                    # Runtime data (gitignored)
    └── .gitkeep
```
