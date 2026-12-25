<p align="center">
  <img src="ultroncli/server/static/icons/logo.svg" width="110" alt="UltronCLI logo">
</p>

# UltronCLI

**The AI that really does things — living on your computer.**

Tell it what you need in plain language, and it does it: installs things,
fixes problems, reads files, builds websites, browses the web, generates
presentations, writes and debugs code — all by itself, with a built-in
learning loop that makes it smarter every time you use it.

```
you:  "fix and speed up my PC"
ultron: [runs system_diagnose] → 2.1 GB junk found in temp caches.
        Clean it?  → yes → [runs system_clean] → Freed 2.1 GB. Done.
```

Built with inspiration from
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (config-driven
personal AI),
[openclaw](https://github.com/openclaw/openclaw) ("the AI that really does
things"), and
[hermes-agent](https://github.com/NousResearch/hermes-agent)
("the agent that grows with you").

---

## Features

| | Feature | What it does |
|---|---------|--------------|
| 🧠 | **Self-learning** | Built-in learning loop: creates skills from experience, improves them during use, nudges itself to persist knowledge. **118 skills ship in the repo** (relevance-ranked in the prompt, keyword-searchable with `skill_list query=`). Every file stored in `UData/`, sorted into folders. |
| 🌐 | **Build websites & apps** | **TaskBolt**: describe the idea, it plans the files, writes the code, finalizes and serves a running site in minutes — not months. |
| 🧹 | **Delete your digital footprint** | Scans data brokers & people-search sites for your data, builds a removal plan with pre-filled opt-out templates, tracks status. |
| 🖱️ | **Browse & fill forms** | Controls a real browser (Playwright): navigate, click, fill forms, take screenshots, automate repetitive web tasks. |
| 📊 | **Create presentations** | Tell the topic → structured, designed slides as a real `.pptx` **and** an HTML deck (arrow keys, print to PDF). |
| 🔧 | **Fix & optimize your PC** | Deep system checks (CPU/RAM/disks/processes/junk), dry-run cleanup, performance optimizations, startup audit. |
| 📦 | **Install any software** | Finds and installs via winget / choco / scoop / apt / dnf / pacman / brew — with logs in `UData/installs/`. |
| 💻 | **Write & debug code** | Generates code in any language, runs it, trims tracebacks, fixes and re-runs — projects land in `UData/code/`. |
| 📄 | **Read & analyze files** | Contracts, spreadsheets, reports, PDFs, DOCX, images — extracts what matters and answers questions. |
| 🔍 | **Search & research** | Web search (DuckDuckGo → Wikipedia fallback), reads pages, writes sourced reports to `UData/research/`. |
| 🗣️ | **Normal chat UI** | Plain, dark, fast chat UI built with vanilla HTML/CSS/JS — no frameworks, runs on a potato PC. |
| 🔑 | **Your keys, your machine** | All four providers — paste your keys in the **Providers** page; they never leave `UData/config.json` (UI shows masks only). |
| 🧭 | **4-provider AI router** | Gemini, Groq, OpenRouter and NVIDIA NIM behind one `AIProviderManager`: automatic cascade Gemini → Groq → OpenRouter → NVIDIA NIM — every single model of a provider (static catalog plus its full live `/models` list, refreshed at startup) is tried before switching, "Test all models" ranks each provider's models by real responses and the winners go first (opt-in `strategy = "task"` restores per-task preference routing), health monitoring, quota/token budgets, bounded failover, manual provider pinning, optional parallel compare. Never silently switches to paid models. |
| 🖥️ | **Real PC control** | Mouse, keyboard, clipboard, screenshots, window management, app open/close/install, file CRUD + search + zip, PowerShell/CMD with a command guard, system monitoring — every action permission-checked and logged. |
| 📋 | **Autonomous task planner** | Breaks instructions into verified steps with dependencies, risk levels, approval checkpoints, retries, progress and full history. Never claims success without verifying. |
| 🛡️ | **3-level security** | automatic / approval-required / restricted. Level-3 actions (credentials, disabling security) are always denied; privileged ops trigger a real UAC prompt; secrets are redacted from logs; API keys can be Fernet-encrypted on disk. |
| 🖼️ | **Screen vision** | Captures the desktop, OCRs it locally (tesseract/WinRT when present), asks Gemini/NIM for vision when configured, and verifies that actions actually changed the screen. |
| 📱 | **Phone / mobile** | The same chat UI is **responsive and installable** on a phone: scan the QR in the **Phone** panel, pick chats, run skills and watch deep thinking — the PC does the work, the keys stay on the PC. |
| 🏗️ | **Autobuild for every CPU** | GitHub Actions builds **x64, x86, arm64 (Windows on Arm) and x32** — single-file exes + portable zip, bundled into `UltronCLI-xdev`. |

---

## Quick start

```bash
git clone https://github.com/Endiq-jar/Ultron-desktop.git
cd Ultron-desktop

# no dependencies needed (Python 3.10+, stdlib only)
python -m ultroncli            # starts the chat UI at http://0.0.0.0:8787
```

Open the UI → **⚙ Providers** → pick a provider → paste your API key →
**Save** → start talking. **🖥 PC Control** shows permission levels,
pending approvals, action history and the emergency-stop button.

Optional extras:

```bash
pip install "ultroncli[browser]"   # real browser automation
playwright install chromium
# download blocked? put a chromium binary at UData/browser/chromium
# (libs in UData/browser/lib) or set ULTRON_CHROMIUM=<path> - auto-used
pip install "ultroncli[pdf]"       # PDF reading
pip install "ultroncli[build]"     # local Windows builds
```

### CLI

```bash
ultroncli                       # chat UI
ultroncli run "build me a landing page for a bakery"   # headless task
ultroncli doctor --clean        # diagnose + clean junk
ultroncli skills list           # what it has learned
ultroncli config list           # settings (keys masked)
ultroncli status                # environment overview
ultroncli build --arch all      # Windows: x64 + x86 + x32
```

### Providers

| Provider | Endpoint | Default model | Get a key |
|----------|----------|---------------|-----------|
| Google Gemini | `generativelanguage.googleapis.com/.../openai` | `gemini-3.8-flash` | [aistudio.google.com](https://aistudio.google.com/apikey) |
| Groq | `api.groq.com/openai/v1` | `openai/gpt-oss-120b` | [console.groq.com](https://console.groq.com/keys) |
| OpenRouter | `openrouter.ai/api/v1` | `z-ai/glm-5.3:free` | [openrouter.ai](https://openrouter.ai/keys) |
| NVIDIA NIM | `integrate.api.nvidia.com/v1` | `nvidia/nemotron-3-ultra-550b-a55b` | [build.nvidia.com](https://build.nvidia.com) (hosted; self-hosted endpoints supported) |

All four are OpenAI-compatible (streaming + tool calls). The built-in
**router** picks the provider per task type (chat→Groq, reasoning and
planning→Gemini, advanced coding/repo analysis→NIM, experiments→NIM,
failover→OpenRouter/Gemini), tracks health/latency/tokens/quota, and fails
over automatically on errors, rate limits, timeouts or invalid output —
never silently switching to a paid model. Manage everything in
**⚙ Providers** in the UI (status, keys, models, default provider,
routing toggles, health, error log). Details: [`docs/providers.md`](docs/providers.md).

---

## UData — everything lives here

All files UltronCLI creates are stored in **`UData/`** inside the repo,
sorted into purpose-built folders:

```
UData/
├── config.json        ← settings + API keys (local only, UI gets masks)
├── skills/            ← learned skills (markdown + frontmatter)
├── memory/            ← persisted facts (facts.jsonl, notes.md)
├── chats/             ← chat history (JSON per conversation)
├── builds/            ← TaskBolt websites & apps
├── browser/           ← screenshots & page snapshots
├── presentations/     ← .pptx + .html decks
├── system/            ← diagnostics & optimization reports
├── installs/          ← software install logs
├── code/              ← generated & debugged projects
├── research/          ← research reports
├── footprint/         ← digital footprint scans & removal tracker
├── inbox/             ← files you drop in to read
├── logs/              ← agent / shell / learning + action history (actions.jsonl)
├── system/            ← diagnostics, task plans & execution state (system/tasks/)
└── cache/             ← scratch, approvals queue, emergency-stop flag (delete any time)
```

Runtime content is git-ignored; only the structure README is committed.

> **Packaged Windows exe:** double-clicking it opens the chat in a
> **standalone app window** — no tabs, no address bar (Edge/Chrome app
> mode; falls back to the default browser if neither exists; use
> `--browser` to force the browser, `--no-browser` to open nothing).
> `UData` is created in the **same folder as
> the `.exe`** (never in the Windows temp directory), so your chats,
> skills and settings sit next to the app and survive restarts. If that
> folder is not writable (e.g. Program Files), it falls back to
> `%LOCALAPPDATA%\UltronCLI\UData`.
Back up the folder to keep your skills and memory; delete `cache/` freely.

---

## Self-learning loop

1. **Nudge** — mid-run, if it has done work without persisting anything,
   a reminder message tells it to save a skill or fact.
2. **Reflect** — after a task, the learner asks the model for a JSON
   extract: reusable skills + durable facts (max 2 + 3, quality first).
3. **Persist** — skills become `UData/skills/*.md`; similar skills are
   *improved* (version bump, merged triggers/steps) instead of duplicated;
   facts go to `UData/memory/facts.jsonl`.
4. **Feed back** — next run's system prompt includes the skill index and
   the newest facts, so it starts every task knowing what it already knows.

Details: [`docs/learning.md`](docs/learning.md) ·
[`docs/skills.md`](docs/skills.md) ·
[`docs/mobile.md`](docs/mobile.md) ·
[`docs/architecture.md`](docs/architecture.md)

---

## On your phone (no app store, no extra deps)

UltronCLI runs **on the PC** and serves its chat UI over HTTP, so a phone on
the same Wi-Fi gets the whole app: chats, skills, PC control, deep thinking.

1. Start it on the PC: `ultroncli chat` (it binds `0.0.0.0:8787` and prints
   the LAN address a phone can use).
2. Open **Phone** in the PC sidebar (or press ☰ on the phone) and scan the QR
   code with the phone camera.
3. Add it to the home screen — Chrome/Edge: *Install app*; iPhone Safari:
   *Share → Add to Home Screen*. It then opens full screen like a native app.

On the phone you get an off-canvas chat drawer, a safe-area aware composer,
16 px inputs (no iOS zoom), full-screen sheets instead of cramped modals,
touch-sized buttons, an installable web app (manifest + icons + service worker
shell cache), and a QR/URL panel with copy buttons plus a clear warning when
the server is bound to localhost only.

Details and troubleshooting: [`docs/mobile.md`](docs/mobile.md).

---

## Autobuild (x64 · x86 · arm64 · x32 · xdev)

CI workflow: [`.github/workflows/windows-build.yml`](.github/workflows/windows-build.yml)

| Target | Runner / Python | Output |
|--------|-----------------|--------|
| **x64** | `windows-latest`, 64-bit | `UltronCLI-x64.exe` (single file) |
| **x86** | `windows-latest`, 32-bit | `UltronCLI-x86.exe` (single file) |
| **arm64** | `windows-11-arm`, native ARM64 | `UltronCLI-arm64.exe` (single file — Windows on Arm / Snapdragon) |
| **x32** | `windows-latest`, 32-bit | `UltronCLI-x32-portable.zip` (folder build + `.bat`, no unpack delay) |
| **xdev** | all of the above | one bundle with **everything**: x64 + x86 + arm64 exes + the x32 portable zip |

Runs on every push touching the app, and on tags `v*` — which also creates
a GitHub Release with every executable attached. The `UltronCLI-xdev`
artifact is assembled after the per-arch jobs finish and contains the x64,
x86 and arm64 exes plus the x32 portable zip together. Manually: **Actions →
Windows Build → Run workflow** (choose `all` / `x64` / `x86` / `arm64` / `x32`).

`arm64` is built natively on the free `windows-11-arm` runner: PyInstaller
cannot cross-compile, so an ARM64 exe has to come from ARM64 hardware — the
job asserts `platform.machine()` is `ARM64` before it builds.

Locally: `ultroncli build --arch all` builds x64/x86/x32 on the host;
`python scripts/build_windows.py --arch arm64 --onefile` on an ARM machine.

---

## Configuration (OpenJarvis-style TOML)

Repo defaults: [`configs/ultroncli/config.toml`](configs/ultroncli/config.toml)
with profiles in [`configs/ultroncli/examples/`](configs/ultroncli/examples/)
(`chat-simple`, `code-assistant`, `deep-research`, `full-system-access`,
`website-builder`, `pc-doctor`) and personas in
[`configs/ultroncli/prompts/personas/`](configs/ultroncli/prompts/personas/).

Precedence: **defaults < TOML < `UData/config.json` (UI) < env vars**.

Safety switches (`safety.*`): dangerous-command guard, system-write
protection, install confirmation — all on by default.

---

## Development

```bash
python -m unittest discover -s tests -v   # offline tests, no network
python -m ultroncli chat                  # dev server (http://0.0.0.0:8787)
ULTRON_MOCK=1 python -m ultroncli run "test task"   # offline agent loop
```

Project layout:

```
ultroncli/
├── cli.py               # chat / run / doctor / skills / config / build
├── config.py            # UData layout + config precedence
├── security.py          # API-key encryption (Fernet) + secret redaction
├── core/                # agent loop, providers (compat shim), tools, prompts
├── ai/                  # AIProviderManager, 5 providers, router, failover,
│                        # health/quota/token trackers, validator, registry
├── pc/                  # controller, permissions, executor+approvals,
│                        # planner, files, apps, mouse/keyboard, windows,
│                        # powershell, system monitor, OCR/vision, history
├── skills/              # skill store + reflection learner
├── memory.py            # durable facts
├── modules/             # builder, browser, slides, system_fix,
│                        # installer, coder, reader, research, footprint
└── server/              # stdlib HTTP + SSE API, static chat UI
                         # (Providers / PC Control / Phone pages included;
                         #  mobile.py = LAN URLs, qr.py = QR encoder)
```

## License

MIT — see [LICENSE](LICENSE).

### Icon credits

UI icons come from **[With icons Kawaii Icons](https://icon-icons.com/pack/with-icons-kawaii-icons/10844) by Evergrow** (MIT, via icon-icons.com),
the **[Github git](https://icon-icons.com/icon/github-git/145985)** icon (Apache 2.0),
icon-icons.com brand logos, and [simple-icons](https://simpleicons.org) (CC0).
Full mapping: [`ultroncli/server/static/icons/CREDITS.md`](ultroncli/server/static/icons/CREDITS.md).
