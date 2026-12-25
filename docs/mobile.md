# UltronCLI on your phone

UltronCLI is a PC agent: it opens apps, moves the mouse, installs software,
reads your files and runs PowerShell. None of that can happen on a phone, so
the phone is not a second app — it is the **screen** for the app running on
the PC. The same zero-dependency chat UI is served over Wi-Fi, made
responsive, and installable to the home screen.

```
phone (any browser / installed web app)
        │  Wi-Fi, plain HTTP, same network
        ▼
PC ── ultroncli chat  ──►  stdlib HTTP + SSE  ──►  agent, tools, PC control
                                    │
                                    └── UData/ (keys, chats, skills, files)
```

Your API keys never leave the PC: the phone gets the UI, the PC keeps
`UData/config.json` and does all provider calls.

---

## Pair a phone in 30 seconds

1. On the PC: `ultroncli chat` (or just double-click the exe).
   It binds `0.0.0.0:8787` by default and prints:

   ```
   UltronCLI 1.x - chat UI at http://localhost:8787/
   Phone (same Wi-Fi): http://192.168.1.20:8787/
   ```

2. On the PC, open **Phone** in the sidebar. The panel shows a QR code and
   every address the PC answers on, with a *Copy* button per address.

3. Point the phone camera at the QR code (or type the address). The chat UI
   opens. Optional: *Add to Home screen* / *Install app*.

The panel is honest about failures: if the server is bound to localhost only
it says so and tells you to start with `--host 0.0.0.0`; if the PC has no
LAN address it says that too, instead of showing a dead link.

---

## What works on the phone

| Area | Behaviour |
|------|-----------|
| Chat | Same conversations (`/api/chats/*`), streaming answers over SSE, stop button, attachments (file picker → `UData/inbox/`) |
| Deep thinking | The always-on reasoning box renders in a collapsible `<details>` on the phone too |
| Drawer | Sidebar becomes an off-canvas drawer with a tap-outside backdrop; it closes when you pick a chat, and `Esc` closes the top-most sheet |
| Composer | Safe-area aware (`env(safe-area-inset-*)`), 44 px send button, 16 px input font so iOS does not zoom on focus |
| Sheets | Modals (Settings / Providers / PC Control / Skills / Phone) become full-screen sheets on small screens |
| Long content | Code blocks and tables scroll horizontally instead of blowing out the page |
| Install | Web app manifest (name, icons, standalone display, shortcut for a new chat) + service-worker shell cache |
| Offline | The shell loads from cache; every `/api/` call always hits the PC, so you never see stale chats or fake answers |

Tests for all of this live in [`tests/test_mobile.py`](../tests/test_mobile.py)
(QR matrices, LAN detection, endpoints, manifest/service worker, CSS/JS hooks,
arm64 build wiring).

---

## Install it like an app

* **Android / Chrome / Edge** — open the address, menu → *Install app* (or
  *Add to Home screen*). Chrome only offers the full installable-PWA path on
  secure origins; over plain `http://192.168.x.x` it installs a shortcut that
  opens the same UI.
* **iPhone / Safari** — *Share → Add to Home Screen*. It launches full screen
  with the dark status bar; no service worker is required for that on iOS.
* **Desktop** — the exe already opens a Chromium app window; installing is
  optional.

Want HTTPS on your LAN (needed for a full PWA install over the network)? Put
a reverse proxy with a trusted certificate in front of
`http://127.0.0.1:8787` and open the proxy address on the phone. UltronCLI
itself stays stdlib-only and plain HTTP on purpose.

---

## Why there is no APK / IPA

An Android or iOS binary would have to re-implement the Windows-only engine
(`winreg`, PowerShell, mouse/keyboard, app installers) or ship a hollow shell
around the same web UI. The browser already gives us that shell for free —
with instant updates, no signing keys, no store review, and no second
codebase to keep in sync. If a native wrapper ever makes sense, the endpoints
it needs (`/api/*`, SSE) are stable and documented in
[`docs/architecture.md`](architecture.md).

---

## Architectures

The PC side ships as native executables for every CPU Windows runs on:

| Build | Where it runs |
|-------|---------------|
| `UltronCLI-x64.exe` | normal 64-bit PCs |
| `UltronCLI-x86.exe` | old 32-bit PCs and thin clients |
| `UltronCLI-arm64.exe` | Windows on Arm (Snapdragon X, Surface Pro X, ARM VMs) |
| `UltronCLI-x32-portable.zip` | 32-bit portable folder, no single-file unpack delay |

`arm64` is built on GitHub's `windows-11-arm` runner because PyInstaller
cannot cross-compile. The job asserts it is on real ARM64 hardware before it
starts, so an x64 binary can never be uploaded under an arm64 name.

> A phone can also *drive* a 32-bit PC: the phone is architecture-agnostic,
> it only needs the browser.

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| Phone shows "site can't be reached" | PC and phone must be on the same network (not guest Wi-Fi / VPN split), and the PC firewall must allow the port. Windows will normally prompt on first run — allow *Private* networks. |
| Panel says "listens on localhost only" | Start with `ultroncli chat --host 0.0.0.0` (or remove `server.host` from `UData/config.json`). |
| QR scans but nothing opens | The phone is on cellular only, or on a different subnet. Use the LAN address, not `localhost`. |
| Install button missing | Chrome needs HTTPS for the full PWA flow; iOS gets standalone via *Add to Home Screen* regardless. |
| Answers stop halfway on a lock screen | Mobile browsers throttle background tabs — keep the tab open while a long task runs. |
