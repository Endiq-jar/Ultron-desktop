"""Safe multi-action parser and validator for AI-proposed ``ultron-action`` blocks.

Supports:
- Single action JSON object: ``{"action": "open_settings_page", "page": "storage"}``
- Multi-action JSON array: ``[{"action": "play_video", ...}, {"action": "volume_control", ...}]``
- Multi-action wrapper object: ``{"steps": [{...}, {...}]}`` or ``{"actions": [{...}, {...}]}``
- Multiple sequential ```` ```ultron-action ``` ```` fenced blocks in a single reply.

CRITICAL SECURITY INVARIANT:
AI models are NEVER trusted as security authorities. Every parsed action object is
validated strictly in Python against :mod:`ultron.security` and typed allowlists:
- ``SAFE`` actions may execute immediately (with no approval button) when enabled.
- ``CONFIRMATION_REQUIRED`` actions ALWAYS require an explicit click on "Approve & Run".
- ``DENIED`` actions (sensitive paths, critical processes, destructive shell commands,
  disabling security tools, unknown actions) are blocked unconditionally.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .actions import (
    ActionResult,
    append_text_file,
    copy_file_safe,
    create_folder_safe,
    get_disk_space_report,
    get_known_folder,
    get_network_status_report,
    get_pc_status_report,
    launch_builtin_app,
    move_file_safe,
    open_file,
    open_folder,
    open_url,
    read_text_file,
    run_allowlisted_command,
    search_files,
    write_text_file,
)
from .consent_actions import (
    assess_consent_command,
    delete_file_consented,
    launch_any_target,
    run_shell_command,
    save_ai_file_artifact,
    write_any_text_file,
)
from .file_io import download_url_to_downloads
from .pc_power import (
    analyze_cleanup,
    cancel_shutdown,
    clean_temp_files,
    clipboard_copy,
    close_app,
    delete_to_recycle_bin,
    empty_recycle_bin,
    flush_dns,
    free_memory,
    list_folder,
    list_processes,
    lock_pc,
    media_control,
    minimize_all_windows,
    open_settings_page,
    play_video,
    power_action,
    resolve_settings_page,
    search_web,
    set_brightness,
    take_screenshot,
    volume_control,
)
from .security import (
    PermissionLevel,
    evaluate_builtin_app,
    evaluate_file_access,
    evaluate_file_transfer,
    evaluate_terminal_command,
    evaluate_text_for_denial,
    evaluate_text_read,
    evaluate_text_write,
    evaluate_url,
)
from .startup_apps import disable_all_startup_apps

# Match fenced blocks (``` or ~~~) labeled ultron-action / ultron_action (with or without newline),
# XML-style <ultron-action>...</ultron-action> / <ultron_action>...</ultron_action>,
# AND unclosed trailing <ultron-action> / ```ultron-action blocks emitted by some models.
_PROPOSAL_BLOCK_RE = re.compile(
    r"(?:```|~~~)\s*ultron[-_]action[ \t]*(?:\r?\n)?(.*?)(?:\r?\n)?(?:```|~~~)"
    r"|<ultron[-_]action\b[^>]*>\s*(.*?)\s*</ultron[-_]action>",
    re.DOTALL | re.IGNORECASE,
)

# Partial/unclosed opening tag or fence used while streaming OR when a model forgets the closing tag
_PARTIAL_PROPOSAL_START_RE = re.compile(
    r"(?:(?:```|~~~)\s*ultron[-_]action\b|<ultron[-_]action\b[^>]*>)",
    re.IGNORECASE,
)

_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")

# Maximum actions allowed in one AI reply (prevents runaway loops)
MAX_PROPOSALS_PER_REPLY = 12

# Typed catalog actions validated directly by dedicated Python handlers
# (exempt from blunt free-text keyword denial so words like "cleanup",
# "empty_recycle_bin", "shutdown", or "delete_to_recycle_bin" are not false-positived).
_TYPED_CATALOG_ACTIONS: frozenset[str] = frozenset({
    "open_app",
    "open_settings_page",
    "open_folder",
    "open_file",
    "pc_status",
    "disk_space",
    "network_status",
    "search_files",
    "read_text_file",
    "write_md_file",
    "append_md_file",
    "create_folder",
    "copy_file",
    "move_file",
    "volume_control",
    "media_control",
    "set_brightness",
    "take_screenshot",
    "minimize_all",
    "lock_pc",
    "cancel_shutdown",
    "power_action",
    "close_app",
    "analyze_cleanup",
    "clean_temp_files",
    "free_memory",
    "empty_recycle_bin",
    "flush_dns",
    "delete_to_recycle_bin",
    "play_video",
    "search_web",
    "disable_startup_apps",
    "list_folder",
    "list_processes",
    "clipboard_copy",
    "run_shell",
    "write_any_file",
    "delete_file",
    "launch_any_app",
    "download_url",
    "save_file",
})


@dataclass
class ActionProposal:
    """Validated AI-suggested PC action (safe instant or awaiting approval)."""

    action: str
    title: str
    permission: PermissionLevel
    reason: str
    preview: str
    raw_params: dict[str, Any] = field(default_factory=dict)
    executor: Callable[[bool], ActionResult] | None = None
    status: str = "pending"   # "pending" | "approved" | "declined" | "denied"
    result_text: str = ""


def _unpack_action_items(data: Any) -> list[dict[str, Any]]:
    """Unpack single dict, list of dicts, or ``{"steps": [...]}`` / ``{"actions": [...]}``."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict) and item.get("action")]
    if isinstance(data, dict):
        for wrapper_key in ("steps", "actions"):
            seq = data.get(wrapper_key)
            if isinstance(seq, list):
                return [item for item in seq if isinstance(item, dict) and item.get("action")]
        if data.get("action"):
            return [data]
    return []


def _parse_action_json(raw_json: str) -> Any:
    """Parse JSON safely, tolerating minor trailing commas emitted by some LLMs."""
    cleaned = (raw_json or "").strip()
    if not cleaned:
        raise json.JSONDecodeError("empty", cleaned, 0)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        fixed = _TRAILING_COMMA_RE.sub(r"\1", cleaned)
        return json.loads(fixed)


def strip_action_blocks_for_stream(partial_text: str) -> str:
    """Hide complete or in-progress ``ultron-action`` blocks while streaming tokens."""
    if not partial_text or "ultron" not in partial_text.lower():
        return partial_text
    had_block = bool(_PROPOSAL_BLOCK_RE.search(partial_text))
    cleaned = _PROPOSAL_BLOCK_RE.sub("", partial_text)
    m_open = _PARTIAL_PROPOSAL_START_RE.search(cleaned)
    if m_open is not None:
        cleaned = cleaned[: m_open.start()].rstrip()
        return (cleaned + "\n\nPreparing action...").strip() if cleaned else "Preparing action..."
    if had_block and not cleaned.strip():
        return "Preparing action..."
    return cleaned


def extract_proposals(
    markdown_text: str,
    *,
    allow_consented_commands: bool = True,
) -> tuple[str, list[ActionProposal]]:
    """Extract and validate one or many ``ultron-action`` proposals from an AI reply.

    Accepts fenced ```` ```ultron-action ```` / ``~~~ultron-action`` blocks, XML-style
    ``<ultron-action>...</ultron-action>`` tags, underscore variants (``ultron_action``),
    and unclosed trailing blocks that still contain valid JSON. Returns
    ``(clean_prose, proposals)``.
    """
    if not markdown_text:
        return markdown_text, []
    low = markdown_text.lower()
    if "ultron-action" not in low and "ultron_action" not in low:
        return markdown_text, []

    proposals: list[ActionProposal] = []

    def _replace(match: re.Match[str]) -> str:
        raw_json = (match.group(1) if match.group(1) is not None else match.group(2) or "").strip()
        try:
            data = _parse_action_json(raw_json)
        except json.JSONDecodeError:
            return match.group(0)
        items = _unpack_action_items(data)
        if not items:
            return match.group(0)
        remaining = max(0, MAX_PROPOSALS_PER_REPLY - len(proposals))
        for item in items[:remaining]:
            proposals.append(_build_proposal(item, allow_consented_commands=allow_consented_commands))
        return ""

    cleaned = _PROPOSAL_BLOCK_RE.sub(_replace, markdown_text)

    # Recover unclosed trailing <ultron-action> or ```ultron-action blocks if valid JSON sits inside
    m_open = _PARTIAL_PROPOSAL_START_RE.search(cleaned)
    if m_open is not None:
        tail = cleaned[m_open.end() :].strip()
        tail = re.sub(r"</ultron[-_]action>\s*$", "", tail, flags=re.IGNORECASE).strip()
        tail = re.sub(r"(?:```|~~~)\s*$", "", tail).strip()
        try:
            data = _parse_action_json(tail)
            items = _unpack_action_items(data)
            if items:
                remaining = max(0, MAX_PROPOSALS_PER_REPLY - len(proposals))
                for item in items[:remaining]:
                    proposals.append(_build_proposal(item, allow_consented_commands=allow_consented_commands))
                cleaned = cleaned[: m_open.start()]
        except json.JSONDecodeError:
            pass

    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\s*```", "", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, proposals


def _build_proposal(data: dict[str, Any], *, allow_consented_commands: bool = True) -> ActionProposal:
    action = str(data.get("action", "")).strip().lower()
    ai_reason = str(data.get("reason", "")).strip()

    # Keep strict global free-text denial on non-typed / command / URL / unknown payloads.
    if action not in _TYPED_CATALOG_ACTIONS:
        denied_global = evaluate_text_for_denial(json.dumps(data, ensure_ascii=False))
        if denied_global is not None:
            return ActionProposal(
                action=action,
                title=f"Blocked action: {action}",
                permission=PermissionLevel.DENIED,
                reason=denied_global.reason,
                preview=json.dumps(data, indent=2)[:400],
                raw_params=data,
                status="denied",
            )

    # ---- v2.5.0 Downloadable File Artifact from AI (never silently writes!) ----
    if action in ("save_file", "export_file", "create_download_file"):
        fname = str(data.get("filename") or data.get("name") or "ultron_output.txt").strip()
        content = str(data.get("content", ""))
        content_b64 = str(data.get("content_base64", "")).strip()
        folder = str(data.get("folder") or "downloads").strip()
        if not content and not content_b64:
            return ActionProposal(action="save_file", title="Empty download artifact", permission=PermissionLevel.DENIED, reason="No content provided for file download.", preview=fname, raw_params=data, status="denied")
        size_hint = f"{len(content_b64) * 3 // 4:,} bytes (binary)" if content_b64 else f"{len(content.encode('utf-8')):,} bytes"
        snippet = "(Binary file payload)" if content_b64 else (content if len(content) <= 360 else content[:360] + "\n... [truncated preview]")
        return ActionProposal(
            action="save_file",
            title=f"Download File: {fname} ({size_hint})",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or f"Ready to save '{fname}' to your {folder.title()} folder (or choose a custom location).",
            preview=snippet,
            raw_params={"filename": fname, "content": content, "content_base64": content_b64, "folder": folder},
            executor=lambda confirmed, fn=fname, c=content, b=content_b64, fl=folder: save_ai_file_artifact(fn, content=c, content_base64=b, folder=fl, confirmed=confirmed),
        )

    if action == "download_url":
        url = str(data.get("url", "")).strip()
        fname = str(data.get("filename", "")).strip()
        scan_virustotal = data.get("scan_virustotal") is True
        dec = evaluate_url(url)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action="download_url", title="Blocked download URL", permission=PermissionLevel.DENIED, reason=dec.reason, preview=url, raw_params=data, status="denied")
        return ActionProposal(
            action="download_url",
            title=f"{'Download + VirusTotal scan' if scan_virustotal else 'Download'} → CDATA-AGI/Downloads{f' ({fname})' if fname else ''}",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=(
                "Download and upload this file to VirusTotal for analysis. VirusTotal receives a copy; do not scan private/confidential files."
                if scan_virustotal else
                "Downloads file into CDATA-AGI/Downloads (100 MB cap); VirusTotal is off. "
                "It will not be executed. Verify source trust first."
            ),
            preview=url,
            raw_params={**data, "scan_virustotal": scan_virustotal},
            executor=lambda confirmed, u=url, fn=fname, scan=scan_virustotal: download_url_to_downloads(
                u, filename=fn, confirmed=confirmed, scan_virustotal=scan,
            ),
        )

    # ---- v2.5.0 Full Consent Mode Universal Actions (ALWAYS require approval!) ----
    if action in ("run_shell", "powershell", "cmd_shell", "bash"):
        if not allow_consented_commands:
            return ActionProposal(
                action="run_shell",
                title="Full Consent Mode Disabled",
                permission=PermissionLevel.DENIED,
                reason="Enable 'Full Consent Mode' in Settings to allow unrestricted commands with your approval.",
                preview=str(data.get("command", "")),
                raw_params=data,
                status="denied",
            )
        shell = str(data.get("shell") or ("powershell" if action in ("run_shell", "powershell") else ("cmd" if action == "cmd_shell" else "bash"))).strip().lower()
        cmd = str(data.get("command", "")).strip()
        level, risk_label, warning = assess_consent_command(cmd, shell=shell)
        if level == PermissionLevel.DENIED:
            return ActionProposal(
                action="run_shell",
                title=f"HARD BLOCKED ({risk_label})",
                permission=PermissionLevel.DENIED,
                reason=warning,
                preview=cmd,
                raw_params=data,
                status="denied",
            )
        return ActionProposal(
            action="run_shell",
            title=f"{shell.upper()} ({risk_label})",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or warning,
            preview=cmd,
            raw_params={**data, "shell": shell, "command": cmd, "risk_label": risk_label},
            executor=lambda confirmed, c=cmd, sh=shell, ac=allow_consented_commands: run_shell_command(
                c,
                shell=sh,
                confirmed=confirmed,
                allow_consented_commands=ac,
            ),
        )

    if action == "write_any_file":
        if not allow_consented_commands:
            return ActionProposal(action="write_any_file", title="Full Consent Mode Disabled", permission=PermissionLevel.DENIED, reason="Enable 'Full Consent Mode' in Settings to create/edit arbitrary files.", preview=str(data.get("path", "")), raw_params=data, status="denied")
        path = str(data.get("path", "")).strip()
        content = str(data.get("content", ""))
        mode = "append" if str(data.get("mode", "write")).strip().lower() == "append" else "write"
        if not path:
            return ActionProposal(action="write_any_file", title="Missing file path", permission=PermissionLevel.DENIED, reason="Path is required.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_access(path, action="open")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action="write_any_file", title="Blocked sensitive file", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        snippet = content if len(content) <= 500 else content[:500] + "\n... [truncated preview]"
        return ActionProposal(
            action="write_any_file",
            title=f"{'Append to' if mode == 'append' else 'Create / Edit'} File",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Creates or modifies this file on your PC only after your approval.",
            preview=f"Target: {path}\n\n{snippet}",
            raw_params=data,
            executor=lambda confirmed, p=path, c=content, md=mode: write_any_text_file(p, c, mode=md, confirmed=confirmed),
        )

    if action == "delete_file":
        if not allow_consented_commands:
            return ActionProposal(action="delete_file", title="Full Consent Mode Disabled", permission=PermissionLevel.DENIED, reason="Enable 'Full Consent Mode' in Settings to delete files with approval.", preview=str(data.get("path", "")), raw_params=data, status="denied")
        path = str(data.get("path", "")).strip()
        permanent = bool(data.get("permanent", False))
        if not path:
            return ActionProposal(action="delete_file", title="Missing file path", permission=PermissionLevel.DENIED, reason="Path is required.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_access(path, action="open")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action="delete_file", title="Blocked sensitive delete", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action="delete_file",
            title="DELETE PERMANENTLY" if permanent else "Delete File (Recycle Bin)",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or ("Permanently deletes this item (cannot be undone)." if permanent else "Moves this item to the Recycle Bin (recoverable)."),
            preview=path,
            raw_params=data,
            executor=lambda confirmed, p=path, pm=permanent: delete_file_consented(p, permanent=pm, confirmed=confirmed),
        )

    if action == "launch_any_app":
        if not allow_consented_commands:
            return ActionProposal(action="launch_any_app", title="Full Consent Mode Disabled", permission=PermissionLevel.DENIED, reason="Enable 'Full Consent Mode' in Settings to launch custom apps/paths.", preview=str(data.get("target", "")), raw_params=data, status="denied")
        target = str(data.get("target") or data.get("path") or data.get("app") or "").strip()
        if not target:
            return ActionProposal(action="launch_any_app", title="Missing target", permission=PermissionLevel.DENIED, reason="Target app/path is required.", preview="", raw_params=data, status="denied")
        return ActionProposal(
            action="launch_any_app",
            title=f"Launch: {Path(target).name or target[:36]}",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Launches this executable, file, or URI with your approval.",
            preview=target,
            raw_params=data,
            executor=lambda confirmed, t=target: launch_any_target(t, confirmed=confirmed),
        )

    # ---- Windows Settings deep pages (SAFE, instant) ----
    if action in ("open_settings_page", "open_settings", "settings_page"):
        page = str(data.get("page") or data.get("target") or "home").strip()
        resolved = resolve_settings_page(page)
        if resolved is None:
            return ActionProposal(
                action="open_settings_page",
                title=f"Unknown Settings page: {page}",
                permission=PermissionLevel.DENIED,
                reason=f"'{page}' is not in the allowed ms-settings: URI list.",
                preview=page,
                raw_params=data,
                status="denied",
            )
        label, uri = resolved
        return ActionProposal(
            action="open_settings_page",
            title=f"Open Settings → {label}",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or f"Open Windows Settings directly to {label}.",
            preview=uri,
            raw_params=data,
            executor=lambda _ok, pg=page: open_settings_page(pg),
        )

    # ---- Built-in & common Windows apps (SAFE, instant) ----
    if action == "open_app":
        app_key = str(data.get("app", "")).strip().lower()
        dec = evaluate_builtin_app(app_key)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(
                action=action,
                title=f"Blocked: Open '{app_key}'",
                permission=PermissionLevel.DENIED,
                reason=dec.reason,
                preview=app_key,
                raw_params=data,
                status="denied",
            )
        return ActionProposal(
            action=action,
            title=f"Open {app_key.replace('_', ' ').title()}",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or dec.reason,
            preview=f"Launch application: {app_key}",
            raw_params=data,
            executor=lambda _ok, k=app_key: launch_builtin_app(k),
        )

    # ---- Volume & media controls (SAFE, instant) ----
    if action == "volume_control":
        cmd = str(data.get("command") or data.get("mode") or "up").strip().lower()
        steps = data.get("steps", 5)
        level = data.get("level")
        try:
            steps_i = int(steps) if steps is not None else 5
        except (TypeError, ValueError):
            steps_i = 5
        try:
            level_i = int(level) if level is not None else None
        except (TypeError, ValueError):
            level_i = None
        if cmd not in ("up", "down", "mute", "unmute", "set"):
            return ActionProposal(action=action, title="Invalid volume command", permission=PermissionLevel.DENIED, reason=f"Unsupported volume command '{cmd}'.", preview=cmd, raw_params=data, status="denied")
        desc = f"Volume {cmd.upper()}" + (f" ({level_i}%)" if cmd == "set" and level_i is not None else "")
        return ActionProposal(
            action=action,
            title=desc,
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Adjust system speaker volume.",
            preview=desc,
            raw_params=data,
            executor=lambda _ok, c=cmd, lv=level_i, st=steps_i: volume_control(c, level=lv, steps=st),
        )

    if action == "media_control":
        cmd = str(data.get("command") or "play_pause").strip().lower()
        if cmd not in ("play_pause", "play", "pause", "next", "prev", "previous", "stop"):
            return ActionProposal(action=action, title="Invalid media command", permission=PermissionLevel.DENIED, reason=f"Unsupported media command '{cmd}'.", preview=cmd, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title=f"Media: {cmd.replace('_', ' ').title()}",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Send global media playback key.",
            preview=cmd,
            raw_params=data,
            executor=lambda _ok, c=cmd: media_control(c),
        )

    if action == "set_brightness":
        try:
            lvl = max(0, min(100, int(data.get("level", 70))))
        except (TypeError, ValueError):
            return ActionProposal(action=action, title="Invalid brightness value", permission=PermissionLevel.DENIED, reason="Brightness level must be 0–100.", preview=str(data.get("level")), raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title=f"Set Brightness → {lvl}%",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Adjust display brightness via Windows WMI.",
            preview=f"{lvl}%",
            raw_params=data,
            executor=lambda _ok, lv=lvl: set_brightness(lv),
        )

    # ---- Video playback & safe web search (SAFE, instant) ----
    if action == "play_video":
        path = str(data.get("path", "")).strip()
        query = str(data.get("query", "")).strip()
        if path:
            dec = evaluate_file_access(path, action="open")
            if dec.level == PermissionLevel.DENIED:
                return ActionProposal(action=action, title="Blocked video path", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title=f"Play Video{f': {query}' if query else ''}",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Open matching local video file (or search YouTube).",
            preview=path or query or "Most recent video in Videos/Downloads",
            raw_params=data,
            executor=lambda _ok, p=path, q=query: play_video(path=p, query=q),
        )

    if action == "search_web":
        query = str(data.get("query", "")).strip()
        engine = str(data.get("engine", "google")).strip().lower()
        if not query:
            return ActionProposal(action=action, title="Empty search query", permission=PermissionLevel.DENIED, reason="Missing search query.", preview="", raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title=f"Search {engine.title()}: {query[:36]}",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or f"Open safe {engine.title()} search results in browser.",
            preview=f"{engine}: {query}",
            raw_params=data,
            executor=lambda _ok, q=query, eng=engine: search_web(q, engine=eng),
        )

    if action == "disable_startup_apps":
        return ActionProposal(
            action=action,
            title="Disable all enabled Startup Apps",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=(
                "Changes Windows StartupApproved entries after you approve. Windows security/antivirus "
                "entries are protected; machine-wide entries may need administrator rights. "
                "Task Manager will open afterward for review."
            ),
            preview="Disable all currently enabled Task Manager Startup Apps entries",
            raw_params=data,
            executor=lambda confirmed: disable_all_startup_apps(confirmed=confirmed),
        )

    # ---- Desktop utilities (SAFE, instant) ----
    if action == "take_screenshot":
        return ActionProposal(
            action=action,
            title="Take Screenshot",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Capture screen into Pictures\\ULTRON_Screenshots.",
            preview="PNG screenshot saved locally",
            raw_params=data,
            executor=lambda _ok: take_screenshot(),
        )

    if action == "minimize_all":
        return ActionProposal(
            action=action,
            title="Show Desktop (Minimize All)",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Minimize open windows using Win+D.",
            preview="Win + D",
            raw_params=data,
            executor=lambda _ok: minimize_all_windows(),
        )

    if action == "lock_pc":
        return ActionProposal(
            action=action,
            title="Lock PC",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Lock Windows workstation immediately.",
            preview="LockWorkStation",
            raw_params=data,
            executor=lambda _ok: lock_pc(),
        )

    if action == "cancel_shutdown":
        return ActionProposal(
            action=action,
            title="Cancel Pending Shutdown",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Abort any scheduled shutdown or restart.",
            preview="shutdown /a",
            raw_params=data,
            executor=lambda _ok: cancel_shutdown(),
        )

    if action == "clipboard_copy":
        txt = str(data.get("text", ""))
        return ActionProposal(
            action=action,
            title="Copy Text to Clipboard",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Copy safe text into the Windows clipboard.",
            preview=txt[:120],
            raw_params=data,
            executor=lambda _ok, t=txt: clipboard_copy(t),
        )

    # ---- Read-only cleanup & system diagnostics (SAFE, instant) ----
    if action == "analyze_cleanup":
        return ActionProposal(
            action=action,
            title="Analyze PC Cleanup Space",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Read-only scan of Temp folders, Recycle Bin, and browser caches.",
            preview="Read-only junk/temp size scan",
            raw_params=data,
            executor=lambda _ok: analyze_cleanup(),
        )

    if action == "list_processes":
        try:
            top_n = max(3, min(30, int(data.get("top", 15))))
        except (TypeError, ValueError):
            top_n = 15
        return ActionProposal(
            action=action,
            title="List Top Running Processes",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Show running apps ranked by RAM usage.",
            preview=f"Top {top_n} processes (read-only)",
            raw_params=data,
            executor=lambda _ok, n=top_n: list_processes(top=n),
        )

    if action == "list_folder":
        path = str(data.get("path", "")).strip() or str(get_known_folder("downloads"))
        dec = evaluate_file_access(path, action="open")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked folder listing", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="List Folder Contents",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "List non-sensitive files and subfolders.",
            preview=path,
            raw_params=data,
            executor=lambda _ok, p=path: list_folder(p),
        )

    # ---- Cleanup, power & destructive-ish actions (CONFIRMATION_REQUIRED!) ----
    if action == "free_memory":
        return ActionProposal(
            action=action,
            title="Free RAM by Closing an App",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Requests Windows to close the largest eligible non-system app; unsaved work may be lost.",
            preview="Close the current largest eligible app to reclaim RAM",
            raw_params=data,
            executor=lambda confirmed: free_memory(confirmed=confirmed),
        )

    if action == "clean_temp_files":
        return ActionProposal(
            action=action,
            title="Clean Temporary Files (%TEMP%)",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Deletes unlocked temporary files strictly inside your user TEMP folder.",
            preview="Scope: %TEMP% only (skips locked/in-use files)",
            raw_params=data,
            executor=lambda confirmed: clean_temp_files(confirmed=confirmed),
        )

    if action == "empty_recycle_bin":
        return ActionProposal(
            action=action,
            title="Empty Recycle Bin",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Permanently removes items currently inside the Windows Recycle Bin.",
            preview="Windows Recycle Bin → Empty",
            raw_params=data,
            executor=lambda confirmed: empty_recycle_bin(confirmed=confirmed),
        )

    if action == "flush_dns":
        return ActionProposal(
            action=action,
            title="Flush DNS Cache",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Resets the Windows DNS resolver cache.",
            preview="ipconfig /flushdns",
            raw_params=data,
            executor=lambda confirmed: flush_dns(confirmed=confirmed),
        )

    if action == "delete_to_recycle_bin":
        path = str(data.get("path", "")).strip()
        if not path:
            return ActionProposal(action=action, title="Missing file path", permission=PermissionLevel.DENIED, reason="Path is required.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_access(path, action="open")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked sensitive deletion", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="Move to Recycle Bin",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Moves this item to the Recycle Bin (recoverable).",
            preview=path,
            raw_params=data,
            executor=lambda confirmed, p=path: delete_to_recycle_bin(p, confirmed=confirmed),
        )

    if action == "power_action":
        kind = str(data.get("kind") or data.get("mode") or "").strip().lower()
        if kind not in ("sleep", "restart", "shutdown"):
            return ActionProposal(action=action, title="Invalid power action", permission=PermissionLevel.DENIED, reason=f"Unsupported power action '{kind}'.", preview=kind, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title=f"PC Power: {kind.title()}",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or f"Requires approval before initiating Windows {kind}.",
            preview=f"Action: {kind.upper()} (shutdown/restart include abort grace period)",
            raw_params=data,
            executor=lambda confirmed, k=kind: power_action(k, confirmed=confirmed),
        )

    if action == "close_app":
        app_name = str(data.get("app") or data.get("name") or "").strip()
        if not app_name:
            return ActionProposal(action=action, title="Invalid close request", permission=PermissionLevel.DENIED, reason="Missing application name.", preview="", raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title=f"Close Application: {app_name}",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Sends taskkill close request (critical Windows processes are protected).",
            preview=f"taskkill /IM {app_name if app_name.lower().endswith('.exe') else app_name + '.exe'}",
            raw_params=data,
            executor=lambda confirmed, n=app_name: close_app(n, confirmed=confirmed),
        )

    # ---- Existing core actions ----
    if action == "open_folder":
        path = str(data.get("path", "")).strip()
        if not path:
            return ActionProposal(action=action, title="Invalid folder action", permission=PermissionLevel.DENIED, reason="Missing folder path.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_access(path, action="open")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked folder access", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="Open Folder",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Open folder in File Explorer.",
            preview=path,
            raw_params=data,
            executor=lambda _ok, p=path: open_folder(p),
        )

    if action == "open_file":
        path = str(data.get("path", "")).strip()
        if not path:
            return ActionProposal(action=action, title="Invalid file action", permission=PermissionLevel.DENIED, reason="Missing file path.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_access(path, action="open")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked file access", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="Open File",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Open file with its default application.",
            preview=path,
            raw_params=data,
            executor=lambda _ok, p=path: open_file(p),
        )

    if action == "open_url":
        url = str(data.get("url", "")).strip()
        dec = evaluate_url(url)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked URL", permission=PermissionLevel.DENIED, reason=dec.reason, preview=url, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="Open Web URL",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or dec.reason,
            preview=dec.exact_command,
            raw_params=data,
            executor=lambda confirmed, u=url: open_url(u, confirmed=confirmed),
        )

    if action == "pc_status":
        return ActionProposal(
            action=action,
            title="Check PC Status",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Collect CPU, RAM, disk, OS, network, and battery metrics.",
            preview="Read-only system health snapshot",
            raw_params=data,
            executor=lambda _ok: get_pc_status_report(),
        )

    if action == "disk_space":
        return ActionProposal(
            action=action,
            title="Check Disk Space",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Read available storage on local drives.",
            preview="Read-only drive capacity summary",
            raw_params=data,
            executor=lambda _ok: get_disk_space_report(),
        )

    if action == "network_status":
        return ActionProposal(
            action=action,
            title="Check Network Status",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Check local IP and connectivity status.",
            preview="Read-only network interface summary",
            raw_params=data,
            executor=lambda _ok: get_network_status_report(),
        )

    if action == "search_files":
        root = str(data.get("path", "")).strip() or str(get_known_folder("home"))
        query = str(data.get("query", "")).strip()
        ext = str(data.get("extension", "")).strip()
        return ActionProposal(
            action=action,
            title="Search Files",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or "Read-only filename / extension search.",
            preview=f"Folder: {root}\nName: {query or '*'}  |  Extension: {ext or '*'}",
            raw_params=data,
            executor=lambda _ok, r=root, q=query, e=ext: _summarize_search(search_files(r, query=q, extension=e, max_results=40)),
        )

    if action == "read_text_file":
        path = str(data.get("path", "")).strip()
        if not path:
            return ActionProposal(action=action, title="Invalid read request", permission=PermissionLevel.DENIED, reason="Missing file path.", preview="", raw_params=data, status="denied")
        dec = evaluate_text_read(path)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked file read", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="Read Markdown / Text File",
            permission=PermissionLevel.SAFE,
            reason=ai_reason or dec.reason,
            preview=path,
            raw_params=data,
            executor=lambda _ok, p=path: read_text_file(p),
        )

    if action in ("write_md_file", "append_md_file"):
        mode = "append" if action == "append_md_file" else "write"
        path = str(data.get("path", "")).strip()
        content = str(data.get("content", ""))
        if not path:
            return ActionProposal(action=action, title="Invalid write request", permission=PermissionLevel.DENIED, reason="Missing target file path.", preview="", raw_params=data, status="denied")
        dec = evaluate_text_write(path, mode=mode)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked file write", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        snippet = content if len(content) <= 500 else content[:500] + "\n... [truncated preview]"
        title = "Append to Markdown / Text File" if mode == "append" else "Create / Write Markdown / Text File"
        fn = append_text_file if mode == "append" else write_text_file
        return ActionProposal(
            action=action,
            title=title,
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or dec.reason,
            preview=f"Target: {path}\n\n{snippet}",
            raw_params=data,
            executor=lambda confirmed, p=path, c=content, f=fn: f(p, c, confirmed=confirmed),
        )

    if action == "create_folder":
        path = str(data.get("path", "")).strip()
        if not path:
            return ActionProposal(action=action, title="Invalid folder path", permission=PermissionLevel.DENIED, reason="Missing folder path.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_access(path, action="mkdir")
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked folder creation", permission=PermissionLevel.DENIED, reason=dec.reason, preview=path, raw_params=data, status="denied")
        return ActionProposal(
            action=action,
            title="Create Folder",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or "Create a new directory on your PC.",
            preview=path,
            raw_params=data,
            executor=lambda confirmed, p=path: create_folder_safe(p, confirmed=confirmed),
        )

    if action in ("copy_file", "move_file"):
        move = action == "move_file"
        src = str(data.get("source", "")).strip()
        dst = str(data.get("destination", "")).strip()
        if not src or not dst:
            return ActionProposal(action=action, title=f"Invalid {action}", permission=PermissionLevel.DENIED, reason="Both source and destination paths are required.", preview="", raw_params=data, status="denied")
        dec = evaluate_file_transfer(src, dst, move=move)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title=f"Blocked {action}", permission=PermissionLevel.DENIED, reason=dec.reason, preview=f"{src} -> {dst}", raw_params=data, status="denied")
        fn = move_file_safe if move else copy_file_safe
        return ActionProposal(
            action=action,
            title="Move File" if move else "Copy File",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or dec.reason,
            preview=f"From: {src}\nTo:   {dst}",
            raw_params=data,
            executor=lambda confirmed, s=src, d=dst, f=fn: f(s, d, confirmed=confirmed),
        )

    if action == "run_command":
        cmd = str(data.get("command", "")).strip()
        dec = evaluate_terminal_command(cmd)
        if dec.level == PermissionLevel.DENIED:
            return ActionProposal(action=action, title="Blocked terminal command", permission=PermissionLevel.DENIED, reason=dec.reason, preview=cmd, raw_params=data, status="denied")
        exact = dec.exact_command
        return ActionProposal(
            action=action,
            title="Run Allowlisted Command",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=ai_reason or dec.reason,
            preview=exact,
            raw_params=data,
            executor=lambda confirmed, c=exact: run_allowlisted_command(c, confirmed=confirmed),
        )

    return ActionProposal(
        action=action,
        title=f"Unsupported action: {action}",
        permission=PermissionLevel.DENIED,
        reason=f"Action '{action}' is not in ULTRON's permitted action catalog.",
        preview=json.dumps(data, indent=2)[:300],
        raw_params=data,
        status="denied",
    )


def _summarize_search(res: ActionResult) -> ActionResult:
    entries = res.data or []
    if not entries:
        return ActionResult(ok=res.ok, message=res.message, data=[])
    lines = [res.message, ""]
    for item in entries[:25]:
        lines.append(f"• {item.name} ({item.display_size}) — {item.folder}")
    if len(entries) > 25:
        lines.append(f"... and {len(entries) - 25} more.")
    return ActionResult(ok=True, message="\n".join(lines), data=entries)
