"""Natural-language Command Center parser backed strictly by security allowlists.

ULTRON never sends raw natural language to a shell and never automatically executes
AI-generated shell commands. Every recognized request maps to an explicit typed
:class:`CommandPlan` carrying its enforced :class:`PermissionLevel`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .actions import (
    ActionResult,
    get_disk_space_report,
    get_known_folder,
    get_network_status_report,
    get_pc_status_report,
    launch_builtin_app,
    open_folder,
    read_text_file,
    run_allowlisted_command,
    search_files,
)
from .pc_power import (
    analyze_cleanup,
    cancel_shutdown,
    clean_temp_files,
    close_app,
    empty_recycle_bin,
    flush_dns,
    free_memory,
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
    evaluate_terminal_command,
    evaluate_text_for_denial,
    evaluate_text_read,
)
from .startup_apps import disable_all_startup_apps


@dataclass
class CommandPlan:
    """Structured interpretation and security classification of a user command."""

    raw_input: str
    intent: str
    permission: PermissionLevel
    summary: str
    exact_command: str = ""
    executor: Callable[[bool], ActionResult] | None = None


def parse_command(raw_text: str) -> CommandPlan:
    """Parse a natural-language request into a safe, confirmable, or denied CommandPlan."""
    text = (raw_text or "").strip()
    if not text:
        return CommandPlan(
            raw_input="",
            intent="empty",
            permission=PermissionLevel.DENIED,
            summary="Please enter a command.",
        )

    # 1. Check strict denial rules FIRST — regardless of phrasing
    denied = evaluate_text_for_denial(text)
    if denied is not None:
        return CommandPlan(
            raw_input=text,
            intent="blocked",
            permission=PermissionLevel.DENIED,
            summary=denied.reason,
            exact_command=text,
        )

    low = text.lower().rstrip(".!?").strip()

    # 2. Explicit terminal command prefix: "run: ipconfig" or "cmd: whoami"
    m_run = re.match(r"^(?:run|exec|execute|cmd|terminal)\s*[:]\s*(.+)$", text, re.IGNORECASE)
    if m_run:
        cmd_str = m_run.group(1).strip()
        decision = evaluate_terminal_command(cmd_str)
        if decision.level == PermissionLevel.DENIED:
            return CommandPlan(
                raw_input=text,
                intent="terminal_denied",
                permission=PermissionLevel.DENIED,
                summary=decision.reason,
                exact_command=decision.exact_command or cmd_str,
            )
        exact = decision.exact_command
        return CommandPlan(
            raw_input=text,
            intent="terminal_command",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary=decision.reason,
            exact_command=exact,
            executor=lambda confirmed, c=exact: run_allowlisted_command(c, confirmed=confirmed),
        )

    # Bulk disable requests get a high-impact approval card and then update the
    # Windows StartupApproved states; ordinary navigation requests stay read-only.
    mentions_startup = bool(re.search(r"\b(startup|start-up)\b", low))
    requests_disable = bool(re.search(r"\b(disable|turn\s+off|deactivate)\b", low))
    requests_all = bool(re.search(r"\b(all|every|everything|each)\b", low))
    if mentions_startup and requests_disable and requests_all:
        return CommandPlan(
            raw_input=text,
            intent="disable_all_startup_apps",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary=(
                "Disable all currently enabled Windows Startup Apps entries in Task Manager. "
                "Windows security/antivirus entries are protected. Review the count and confirm; "
                "some machine-wide items may require administrator rights."
            ),
            exact_command="Disable enabled Task Manager StartupApproved entries (with confirmation)",
            executor=lambda confirmed: disable_all_startup_apps(confirmed=confirmed),
        )
    if mentions_startup and re.search(r"\b(open|go|show|manage|disable|turn\s+off)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="open_startup_apps",
            permission=PermissionLevel.SAFE,
            summary="Open Windows Startup Apps for review; no entries will be changed.",
            exact_command="ms-settings:startupapps",
            executor=lambda _confirmed: open_settings_page("startup"),
        )

    # Compound browser tasks are resolved locally so an AI refusal or omitted
    # action block cannot prevent this explicitly allowlisted, non-destructive task.
    m_app_search = re.match(
        r"^(?:please\s+)?(?:open|launch|start)\s+(?:microsoft\s+)?(edge|chrome)"
        r"\s+(?:and|then)\s+search\s+(?:(?:google|bing|duckduckgo)\s+)?(?:for\s+)?(.+?)\s*[.!?]*$",
        text,
        re.IGNORECASE,
    )
    if m_app_search:
        app_key = m_app_search.group(1).lower()
        query = m_app_search.group(2).strip().strip("\"'").rstrip(" .!?")
        if query:
            return CommandPlan(
                raw_input=text,
                intent="search_in_app",
                permission=PermissionLevel.SAFE,
                summary=(
                    f"Open {app_key.title()} and enter '{query}' in its address/search field using the browser's configured search engine."
                ),
                exact_command=(
                    f"Open {app_key.title()}, then use visible UI input to search for: {query} "
                    "(using the browser's configured search engine; no direct search URL)."
                ),
                executor=lambda _confirmed, app=app_key: launch_builtin_app(app),
            )

    # 2.9 Power Actions: Settings deep pages, volume, media, cleanup, video, web search, desktop tools
    m_settings = re.search(
        r"\b(?:open|go\s+to|show)\s+(?:windows\s+)?settings?\s+(?:to|page|for|->|—)?\s*(?:the\s+)?(.+?)(?:\s+page|\s+settings?)?$",
        low,
    )
    if m_settings:
        raw_pg = m_settings.group(1).strip()
        resolved_pg = resolve_settings_page(raw_pg)
        if resolved_pg is not None:
            label_pg, uri_pg = resolved_pg
            return CommandPlan(
                raw_input=text,
                intent="open_settings_page",
                permission=PermissionLevel.SAFE,
                summary=f"Safe action: Open Windows Settings → {label_pg}.",
                exact_command=uri_pg,
                executor=lambda _confirmed, p=raw_pg: open_settings_page(p),
            )

    if re.search(r"\b(storage\s+sense|cleanup\s+options|pc\s+cleanup\s+settings|storage\s+settings)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="open_settings_storage",
            permission=PermissionLevel.SAFE,
            summary="Safe action: Open Windows Settings → Storage Sense & cleanup options.",
            exact_command="ms-settings:storagesense",
            executor=lambda _confirmed: open_settings_page("storage"),
        )

    if re.search(r"\b(?:free|release|reclaim)\s+(?:up\s+)?(?:some\s+)?(?:my\s+)?(?:pc\s+)?(?:ram|memory)\b|\b(?:optimize|improve)\s+(?:my\s+)?(?:ram|memory)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="free_memory",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary=("To free RAM, ULTRON will ask Windows to close the largest eligible non-system app. "
                     "This can lose unsaved work; the target is chosen from current RAM usage when approved."),
            exact_command="Close largest eligible user app to free RAM",
            executor=lambda confirmed: free_memory(confirmed=confirmed),
        )

    if re.search(r"\b(analyze|scan|check)\s+(?:pc\s+)?(?:cleanup|junk|temp(?:\s+files)?)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="analyze_cleanup",
            permission=PermissionLevel.SAFE,
            summary="Safe read-only scan: Measure temp files, Recycle Bin, and browser cache.",
            executor=lambda _confirmed: analyze_cleanup(),
        )

    if re.search(r"\b(clean|clear|delete)\s+(?:up\s+)?temp(?:\s+files)?\b", low):
        return CommandPlan(
            raw_input=text,
            intent="clean_temp_files",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary="Clears unlocked temporary files inside your user TEMP folder. Requires approval.",
            exact_command="clean_temp_files",
            executor=lambda confirmed: clean_temp_files(confirmed=confirmed),
        )

    if re.search(r"\b(empty|clear)\s+(?:the\s+)?recycle\s*bin\b", low):
        return CommandPlan(
            raw_input=text,
            intent="empty_recycle_bin",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary="Permanently empties the Windows Recycle Bin. Requires approval.",
            exact_command="empty_recycle_bin",
            executor=lambda confirmed: empty_recycle_bin(confirmed=confirmed),
        )

    if re.search(r"\bflush\s+dns\b", low):
        return CommandPlan(
            raw_input=text,
            intent="flush_dns",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary="Flushes Windows DNS resolver cache (ipconfig /flushdns).",
            exact_command="ipconfig /flushdns",
            executor=lambda confirmed: flush_dns(confirmed=confirmed),
        )

    m_vol_set = re.search(r"\b(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?\b", low)
    if m_vol_set:
        lvl = max(0, min(100, int(m_vol_set.group(1))))
        return CommandPlan(
            raw_input=text,
            intent="volume_set",
            permission=PermissionLevel.SAFE,
            summary=f"Safe action: Set system volume to ~{lvl}%.",
            exact_command=f"volume set {lvl}",
            executor=lambda _confirmed, v=lvl: volume_control("set", level=v),
        )
    if re.search(r"\b(increase|raise|turn\s+up|volume\s+up|louder)\b", low) and "brightness" not in low:
        return CommandPlan(
            raw_input=text,
            intent="volume_up",
            permission=PermissionLevel.SAFE,
            summary="Safe action: Increase system volume.",
            executor=lambda _confirmed: volume_control("up", steps=5),
        )
    if re.search(r"\b(decrease|lower|turn\s+down|volume\s+down|quieter)\b", low) and "brightness" not in low:
        return CommandPlan(
            raw_input=text,
            intent="volume_down",
            permission=PermissionLevel.SAFE,
            summary="Safe action: Decrease system volume.",
            executor=lambda _confirmed: volume_control("down", steps=5),
        )
    if re.search(r"\b(mute|unmute)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="volume_mute",
            permission=PermissionLevel.SAFE,
            summary="Safe action: Toggle system audio mute.",
            executor=lambda _confirmed: volume_control("mute"),
        )

    if re.search(r"\b(play\s*/\s*pause|pause\s+music|resume\s+music|pause\s+video)\b", low):
        return CommandPlan(raw_input=text, intent="media_play_pause", permission=PermissionLevel.SAFE, summary="Safe action: Toggle media Play/Pause.", executor=lambda _c: media_control("play_pause"))
    if re.search(r"\bnext\s+(track|song|video)\b", low):
        return CommandPlan(raw_input=text, intent="media_next", permission=PermissionLevel.SAFE, summary="Safe action: Next media track.", executor=lambda _c: media_control("next"))
    if re.search(r"\bprev(?:ious)?\s+(track|song|video)\b", low):
        return CommandPlan(raw_input=text, intent="media_prev", permission=PermissionLevel.SAFE, summary="Safe action: Previous media track.", executor=lambda _c: media_control("prev"))

    m_bright = re.search(r"\bbrightness\s+(?:to\s+)?(\d{1,3})\s*%?\b", low)
    if m_bright:
        bl = max(0, min(100, int(m_bright.group(1))))
        return CommandPlan(raw_input=text, intent="set_brightness", permission=PermissionLevel.SAFE, summary=f"Safe action: Set display brightness to {bl}%.", executor=lambda _c, v=bl: set_brightness(v))

    if re.search(r"\b(take\s+(?:a\s+)?screenshot|screenshot|capture\s+screen)\b", low):
        return CommandPlan(raw_input=text, intent="take_screenshot", permission=PermissionLevel.CONFIRMATION_REQUIRED, summary="Capture the visible desktop to a local PNG; the image may contain private information.", executor=lambda confirmed: take_screenshot(confirmed=confirmed))
    if re.search(r"\b(minimize\s+all|show\s+desktop)\b", low):
        return CommandPlan(raw_input=text, intent="minimize_all", permission=PermissionLevel.SAFE, summary="Safe action: Minimize all windows (Win+D).", executor=lambda _c: minimize_all_windows())
    if re.search(r"\block\s+(?:my\s+)?(?:pc|computer|screen|workstation)\b", low):
        return CommandPlan(raw_input=text, intent="lock_pc", permission=PermissionLevel.SAFE, summary="Safe action: Lock Windows workstation.", executor=lambda _c: lock_pc())
    if re.search(r"\b(cancel|abort)\s+(?:the\s+)?(?:shutdown|restart)\b", low):
        return CommandPlan(raw_input=text, intent="cancel_shutdown", permission=PermissionLevel.SAFE, summary="Safe action: Cancel pending shutdown/restart.", executor=lambda _c: cancel_shutdown())
    if re.search(r"\b(list|show|top)\s+(?:running\s+)?(?:processes|apps|tasks)\b", low):
        return CommandPlan(raw_input=text, intent="list_processes", permission=PermissionLevel.SAFE, summary="Safe read-only action: List top running processes by RAM.", executor=lambda _c: list_processes(15))

    m_vid = re.match(r"^(?:open|play)\s+(?:a\s+)?video(?:\s+of|\s+named|\s+called|\s+for|\s+about)?\s*(.*)$", text, re.IGNORECASE)
    if m_vid:
        q = m_vid.group(1).strip()
        return CommandPlan(raw_input=text, intent="play_video", permission=PermissionLevel.SAFE, summary=f"Safe action: Play video ({q or 'local Videos/Downloads'}).", executor=lambda _c, k=q: play_video(query=k))

    m_web = re.match(r"^(?:search\s+(youtube|google|bing|duckduckgo|github|reddit)\s+(?:for\s+)?|youtube\s+)(.+)$", text, re.IGNORECASE)
    if m_web:
        eng = (m_web.group(1) or "youtube").lower()
        q = m_web.group(2).strip()
        return CommandPlan(raw_input=text, intent=f"search_{eng}", permission=PermissionLevel.SAFE, summary=f"Safe action: Search {eng.title()} for '{q}'.", executor=lambda _c, k=q, e=eng: search_web(k, engine=e))

    m_pwr = re.match(r"^(sleep|restart|reboot|shut\s*down)(?:\s+(?:my\s+)?(?:pc|computer))?$", low)
    if m_pwr:
        pk = m_pwr.group(1).replace(" ", "")
        kind = "restart" if pk in ("restart", "reboot") else pk
        return CommandPlan(raw_input=text, intent=f"power_{kind}", permission=PermissionLevel.CONFIRMATION_REQUIRED, summary=f"Power action '{kind}' requires approval before running.", exact_command=kind, executor=lambda confirmed, k=kind: power_action(k, confirmed=confirmed))

    m_close = re.match(r"^close\s+([a-z0-9._-]+)$", low)
    if m_close and m_close.group(1) not in ("this", "window", "tab", "app"):
        aname = m_close.group(1)
        return CommandPlan(raw_input=text, intent="close_app", permission=PermissionLevel.CONFIRMATION_REQUIRED, summary=f"Close '{aname}' via taskkill (critical Windows processes are protected).", exact_command=f"taskkill /IM {aname}", executor=lambda confirmed, n=aname: close_app(n, confirmed=confirmed))

    # 3. Direct built-in & common Windows app requests
    app_patterns: tuple[tuple[str, str, re.Pattern[str]], ...] = (
        ("disk_cleanup", "Open Disk Cleanup", re.compile(r"\b(open|launch|start|run)\s+disk\s+cleanup\b")),
        ("device_manager", "Open Device Manager", re.compile(r"\b(open|launch|start)\s+device\s+manager\b")),
        ("resource_monitor", "Open Resource Monitor", re.compile(r"\b(open|launch|start)\s+resource\s+monitor\b")),
        ("snipping_tool", "Open Snipping Tool", re.compile(r"\b(open|launch|start)\s+snipping\s+tool\b")),
        ("system_info", "Open System Information", re.compile(r"\b(open|launch|start)\s+system\s+info(?:rmation)?\b")),
        ("chrome", "Open Google Chrome", re.compile(r"\b(open|launch|start)\s+(google\s+)?chrome\b")),
        ("edge", "Open Microsoft Edge", re.compile(r"\b(open|launch|start)\s+(microsoft\s+)?edge\b")),
        ("vscode", "Open VS Code", re.compile(r"\b(open|launch|start)\s+vs\s*code\b")),
        ("vlc", "Open VLC", re.compile(r"\b(open|launch|start)\s+vlc\b")),
        ("spotify", "Open Spotify", re.compile(r"\b(open|launch|start)\s+spotify\b")),
        ("notepad", "Open Notepad", re.compile(r"\b(open|launch|start)\s+(notepad|text editor)\b")),
        ("calculator", "Open Calculator", re.compile(r"\b(open|launch|start)\s+(calculator|calc)\b")),
        ("paint", "Open Paint", re.compile(r"\b(open|launch|start)\s+(ms\s*paint|paint)\b")),
        ("explorer", "Open File Explorer", re.compile(r"\b(open|launch|start)\s+(file\s+explorer|explorer|files)\b")),
        ("task_manager", "Open Task Manager", re.compile(r"\b(open|launch|start)\s+(task\s*manager|taskmgr)\b")),
        ("settings", "Open Windows Settings", re.compile(r"\b(open|launch|start)\s+(windows\s+)?settings\b")),
        ("control_panel", "Open Control Panel", re.compile(r"\b(open|launch|start)\s+control\s+panel\b")),
        ("browser", "Open Default Browser", re.compile(r"\b(open|launch|start)\s+(web\s+|default\s+)?browser\b")),
    )
    for app_key, label, pattern in app_patterns:
        if pattern.search(low):
            return CommandPlan(
                raw_input=text,
                intent=f"launch_{app_key}",
                permission=PermissionLevel.SAFE,
                summary=f"Safe action: {label}.",
                exact_command=app_key,
                executor=lambda _confirmed, k=app_key: launch_builtin_app(k),
            )

    # 4. Known user folder navigation
    folder_patterns: tuple[tuple[str, str, re.Pattern[str]], ...] = (
        ("downloads", "Downloads", re.compile(r"\b(open|show|go to)\s+(my\s+)?downloads(\s+folder)?\b")),
        ("documents", "Documents", re.compile(r"\b(open|show|go to)\s+(my\s+)?documents(\s+folder)?\b")),
        ("desktop", "Desktop", re.compile(r"\b(open|show|go to)\s+(my\s+)?desktop(\s+folder)?\b")),
        ("pictures", "Pictures", re.compile(r"\b(open|show|go to)\s+(my\s+)?pictures(\s+folder)?\b")),
        ("home", "Home Folder", re.compile(r"\b(open|show|go to)\s+(my\s+)?home(\s+folder)?\b")),
    )
    for folder_key, label, pattern in folder_patterns:
        if pattern.search(low):
            target = get_known_folder(folder_key)
            return CommandPlan(
                raw_input=text,
                intent=f"open_folder_{folder_key}",
                permission=PermissionLevel.SAFE,
                summary=f"Safe action: Open {label} folder ({target}).",
                exact_command=str(target),
                executor=lambda _confirmed, p=target: open_folder(p),
            )

    # 5. System status / disk / network queries
    if re.search(r"\b(disk\s+space|available\s+storage|free\s+space|storage\s+status|disk\s+usage)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="disk_space",
            permission=PermissionLevel.SAFE,
            summary="Safe read-only action: Check available disk space.",
            executor=lambda _confirmed: get_disk_space_report(),
        )

    if re.search(r"\b(network\s+status|internet\s+status|ip\s+address|am\s+i\s+online)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="network_status",
            permission=PermissionLevel.SAFE,
            summary="Safe read-only action: Check local network status.",
            executor=lambda _confirmed: get_network_status_report(),
        )

    if re.search(r"\b(pc\s+status|system\s+status|system\s+info|cpu\s+usage|ram\s+usage|battery\s+status|computer\s+status)\b", low):
        return CommandPlan(
            raw_input=text,
            intent="pc_status",
            permission=PermissionLevel.SAFE,
            summary="Safe read-only action: Collect CPU, RAM, disk, OS, network, and battery status.",
            executor=lambda _confirmed: get_pc_status_report(),
        )

    # 6. File search by extension: "search for PDF files", "find .docx files"
    m_ext = re.search(r"\b(?:search|find|list)\s+(?:for\s+)?\.?([a-z0-9]{1,8})\s+files?\b", low)
    if m_ext:
        ext = "." + m_ext.group(1).lower()
        root = get_known_folder("home")
        return CommandPlan(
            raw_input=text,
            intent="search_extension",
            permission=PermissionLevel.SAFE,
            summary=f"Safe read-only search: Find '{ext}' files under {root}.",
            exact_command=f"search *{ext} in {root}",
            executor=lambda _confirmed, r=root, e=ext: _format_search_result(search_files(r, extension=e, max_results=50)),
        )

    # 7. Generic filename search: "search files named report", "find file invoice"
    m_name = re.search(r"\b(?:search|find)\s+(?:for\s+)?files?\s+(?:named|called|matching)\s+['\"]?([^'\"]+)['\"]?$", text, re.IGNORECASE)
    if m_name:
        query = m_name.group(1).strip()
        root = get_known_folder("home")
        return CommandPlan(
            raw_input=text,
            intent="search_filename",
            permission=PermissionLevel.SAFE,
            summary=f"Safe read-only search: Find files matching '{query}' under {root}.",
            exact_command=f"search *{query}* in {root}",
            executor=lambda _confirmed, r=root, q=query: _format_search_result(search_files(r, query=q, max_results=50)),
        )

    # 7.5. Read Markdown or text file: "read README.md", "show text of C:\notes\todo.md"
    m_read = re.match(
        r"^(?:read|view|show(?:\s+text\s+of)?|cat)\s+(?:file\s+)?['\"]?(.+?\.[a-z0-9]{1,10})['\"]?$",
        text,
        re.IGNORECASE,
    )
    if m_read:
        target = m_read.group(1).strip()
        dec = evaluate_text_read(target)
        if dec.level == PermissionLevel.DENIED:
            return CommandPlan(
                raw_input=text,
                intent="read_text_denied",
                permission=PermissionLevel.DENIED,
                summary=dec.reason,
                exact_command=target,
            )
        return CommandPlan(
            raw_input=text,
            intent="read_text_file",
            permission=PermissionLevel.SAFE,
            summary=f"Read Markdown/text file: {target}",
            exact_command=f"read {target}",
            executor=lambda _confirmed, p=target: read_text_file(p),
        )

    # 8. Check if user typed a bare allowlisted diagnostic command directly (e.g., "whoami", "ipconfig /all")
    first_word = low.split()[0].removesuffix(".exe") if low.split() else ""
    if first_word in {
        "whoami", "hostname", "ver", "systeminfo", "ipconfig",
        "tasklist", "netstat", "ping", "uname", "uptime", "df", "free",
    }:
        decision = evaluate_terminal_command(text)
        if decision.level == PermissionLevel.CONFIRMATION_REQUIRED:
            exact = decision.exact_command
            return CommandPlan(
                raw_input=text,
                intent="terminal_command",
                permission=PermissionLevel.CONFIRMATION_REQUIRED,
                summary=decision.reason,
                exact_command=exact,
                executor=lambda confirmed, c=exact: run_allowlisted_command(c, confirmed=confirmed),
            )
        return CommandPlan(
            raw_input=text,
            intent="terminal_denied",
            permission=PermissionLevel.DENIED,
            summary=decision.reason,
            exact_command=text,
        )

    # 9. File modification / rename / move / install hints require denial or explicit guidance
    if re.search(r"\b(modify|rename|move|edit)\s+.*file", low):
        return CommandPlan(
            raw_input=text,
            intent="file_change_unscoped",
            permission=PermissionLevel.CONFIRMATION_REQUIRED,
            summary="Modifying, moving, or renaming files is not executed automatically from natural language. Use File Explorer or specify an approved action explicitly.",
        )

    return CommandPlan(
        raw_input=text,
        intent="unrecognized",
        permission=PermissionLevel.DENIED,
        summary=(
            "This request does not match ULTRON's safe command allowlist. "
            "Try: 'Open Notepad', 'Show my PC status', 'Open Downloads', 'Search for PDF files', "
            "'Show available disk space', or 'run: ipconfig'. For open-ended questions, use AI Chat."
        ),
    )


def _format_search_result(res: ActionResult) -> ActionResult:
    entries = res.data or []
    if not entries:
        return ActionResult(ok=res.ok, message=res.message, data=[])
    lines = [res.message, ""]
    for item in entries[:25]:
        lines.append(f"• {item.name}  ({item.display_size})  —  {item.folder}")
    if len(entries) > 25:
        lines.append(f"... and {len(entries) - 25} more (use File Search page to browse all).")
    return ActionResult(ok=True, message="\n".join(lines), data=entries)
