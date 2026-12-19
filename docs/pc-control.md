# PC automation & security

`ultroncli/pc/` is the Windows control layer (Parts 4–12). Every action
goes through **PermissionManager → command guard → ActionHistory →
verification**. On non-Windows systems the modules report real platform
limitations (`PlatformError` / `ok:false`) — they never fake success.

## Modules

| Module | What it does |
|--------|--------------|
| `controller.py` | `get_controller()` facade: status, capability snapshot, emergency stop |
| `mouse_keyboard.py` | move/click/right/double/scroll/drag, type, hotkeys, clipboard read/write, alt-tab — ctypes engine on Windows, PyAutoGUI when installed |
| `windowmgr.py` | EnumWindows list, focus (restore + AttachThreadInput), min/max/restore/close, window rect |
| `apps.py` | open (startfile → PATH → App Paths → Start Menu `.lnk`), close (confirm → WM_CLOSE → Stop-Process + verify), list running, winget install/uninstall (approval), app crash detection via `Get-WinEvent` |
| `files.py` | create/read/edit/rename/copy/move/delete/search/mkdir/zip/unzip/metadata/organize — system-dir guard, `.bak` before overwrite, delete/move/rename need `confirm=true`, zip-slip blocked |
| `powershell.py` | find PowerShell → `run()` with destructive-command guard + timeout + redacted log, `_run_elevated()` (temp `.ps1` + `ShellExecuteW runas` = **real UAC prompt**), `run_cmd()` |
| `systemmon.py` | CPU/RAM/disks/processes/network/version/hardware/software/startup/services/logs, `diagnose()`, markdown `report()`; service start/stop/restart approval-gated |
| `ocr.py` | pytesseract → WinRT OCR → none (with an honest install hint) |
| `vision.py` | screenshot (mss → PIL → PowerShell fallback), describe via Gemini/NIM vision with OCR fallback, `verify_changed()` pixel diff, `find_on_screen()` template match |
| `planner.py` | `TaskPlanner` — LLM plan (JSON: steps, `depends_on`, `verify`, `risk_level`) validated against the real tool registry; offline fallback only when no provider is configured |
| `executor.py` | `ActionExecutor` — topological execution, per-step permission gate, approval wait (`ApprovalHub`), verification read-back, retries (2), cancellation, progress events, history. `ActionVerifier` never trusts a step's own claim |
| `permissions.py` | three-level model (below), restricted patterns, emergency-stop flag file |
| `history.py` | `ActionHistory` — JSONL at `UData/logs/actions.jsonl`, redacted, with stats |
| `tools.py` | 16 agent tools (`pc_*`, `task_*`) — every call wrapped by the permission gate |

## Permission levels (`pc.require_approval_level`)

| Level | Name | Behavior |
|-------|------|----------|
| 1 | **Automatic** | mouse/keyboard/screenshot/window focus/file read-create-edit/system views — run immediately |
| 2 | **Approval** | delete/move files, close apps, elevated PowerShell, installs, service changes, `task_run` — return `APPROVAL_REQUIRED` until the user approves (UI queue or `confirm=true` after asking) |
| 3 | **Restricted** | credentials, disabling Defender/firewall/UAC, disk format/wipe, destructive registry — **always denied**, no config can enable them |

Additional guards:

- **Command guard** (`powershell.py`): destructive patterns blocked even
  for approved commands; restricted patterns (`RESTRICTED_PATTERNS`)
  denied at the permission layer regardless of level.
- **Emergency stop**: flag file `UData/cache/EMERGENCY_STOP` freezes all
  `pc_*` + `task_run` instantly (`pc_control`/`pc_status` stay reachable
  so it can be cleared). Button: **🖥 PC Control → Emergency stop**.
- **PC master switch**: `pc.enabled=false` denies all `pc_*` tools.
- **Never**: bypass OS security, disable protections, expose
  passwords/cookies/tokens to providers (`security.redact` scrubs logs).

## Task planner / executor

1. `task_plan` → `TaskPlanner.create()` — plan JSON validated (only
   registered tools, risk ≤ 2) and stored at `UData/system/tasks/<id>.json`.
2. `task_run` → `ActionExecutor.run()` — steps in dependency order;
   each step: permission gate → (level 2: approval filed in
   `UData/cache/approvals.json`, executor waits for the UI/CLI decision)
   → execute → **verify** (read-back / tool ok) → retry ×2 → progress
   event.
3. Denial/timeout marks the step `skipped`; a failed critical step
   aborts; emergency stop cancels; everything lands in the plan file +
   action history.

## HTTP API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/pc/status` | platform, capabilities, permissions, approvals, history stats |
| GET | `/api/pc/history?limit&view` | action tail (`view=stats` for counters) |
| GET | `/api/pc/approvals` | pending approval queue |
| POST | `/api/pc/config` | `{enabled, require_approval_level, ...}` |
| POST | `/api/pc/stop` | `{action: "set"\|"clear"}` emergency stop |
| POST | `/api/pc/approve` | `{id, approve}` decide an approval |

## UI — PC Control page (🖥 PC Control)

Status (platform/emergency/master switch), capability grid with honest
available/missing markers, permission-level selector, approval queue
with Approve/Deny, action history, emergency stop.

## Known platform limitations (reported, not hidden)

- Linux/macOS: mouse/keyboard/window/UIA unavailable (real
  `PlatformError` messages); OCR needs `tesseract` (`pip install
  pytesseract` + binary); vision describe needs a vision-capable provider
  key; screen capture needs `mss`/Pillow (PowerShell fallback is
  Windows-only).
- winget/software installs and `Get-WinEvent` logs are Windows-only.
- Elevation always goes through the real Windows UAC dialog — UltronCLI
  cannot and will not elevate silently.
