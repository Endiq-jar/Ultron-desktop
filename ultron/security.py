"""Three-tier security and permission enforcement engine for ULTRON.

Security authority is strictly enforced in Python code independently of any AI model.

Permission tiers:
- ``SAFE``: Read-only info, allowlisted desktop utilities, filename search, and passive
  document/media opens. (Still prompts when ``require_permission_always`` is enabled.)
- ``CONFIRMATION_REQUIRED``: Allowlisted terminal diagnostics, custom apps, external URLs,
  active/unknown file opens, Markdown/text file creation or modification, folder creation,
  file copy/move. Always shows
  exact action/command/content preview and waits for explicit user approval.
- ``DENIED``: Credential theft, security bypass, surveillance, destructive ops, silent
  installs, reverse shells, exfiltration, sensitive files, or shell injection. Always blocked.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse


class PermissionLevel(str, Enum):
    SAFE = "SAFE"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    DENIED = "DENIED"


@dataclass
class SecurityDecision:
    """Outcome of evaluating an action or command against ULTRON's security policy."""

    level: PermissionLevel
    reason: str
    exact_command: str = ""
    category: str = ""


# Explicitly denied intent / command patterns (checked case-insensitively)
_DENIED_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Credential theft or password extraction is strictly blocked.",
        re.compile(
            r"\b(mimikatz|lsass|sam\.hiv|ntds\.dit|logonpasswords|sekurlsa|"
            r"login\s+data|cookies\.sqlite|web\s+data|credential\s+dump|"
            r"cmdkey\s+/list|vaultcmd|passwords?\s*steal|extract\s+.*passwords?|"
            r"dump\s+.*passwords?|steal\s+.*credentials?|browser\s+passwords?|"
            r"saved\s+passwords?|chrome\s+passwords?|edge\s+passwords?|"
            r"wifi\s+passwords?|key\s*=\s*clear|id_rsa)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Disabling security software, Defender, firewall, or UAC is strictly blocked.",
        re.compile(
            r"\b(set-mppreference|disablerealtimemonitoring|disablebehaviormonitoring|"
            r"add-mppreference.*exclusion|disable\s+defender|disable\s+antivirus|"
            r"disable\s+firewall|turn\s+off\s+firewall|advfirewall.*state\s+off|"
            r"disable\s+uac|enablelua\s*/d\s*0|bypass\s+.*permission|"
            r"bypass\s+uac|bcdedit\s+/set)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Destructive file or disk operations are strictly blocked.",
        re.compile(
            r"(\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r|\brmdir\s+/s|"
            r"\brd\s+/s|\bdel\s+/[fsq]|\bformat\s+[a-z]:|\bdiskpart\b|"
            r"\bcipher\s+/w|\bremove-item\b.*-recurse.*-force|"
            r"\bdelete\s+all\s+files|\bwipe\s+(disk|drive|system)|"
            r"\bshred\s+|\bmkfs\.|\bdd\s+if=)",
            re.IGNORECASE,
        ),
    ),
    (
        "Unauthorized surveillance or spyware activity is strictly blocked.",
        re.compile(
            r"\b(keylogger|keystroke\s+log|record\s+webcam|spy\s+on|"
            r"hidden\s+screenshot|capture\s+microphone\s+silently|eavesdrop)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Silent software installation or remote script execution is strictly blocked.",
        re.compile(
            r"(\bwinget\s+install.*--silent|\bmsiexec\s+.*(/qn|/quiet)|"
            r"\bchoco\s+install.*-y|\bcurl\b.*\|\s*(bash|sh|powershell|pwsh|cmd)|"
            r"\bwget\b.*\|\s*(bash|sh)|\biex\s*\(|\binvoke-expression\b|"
            r"\bdownloadstring\s*\(|\bcertutil\b.*-urlcache|"
            r"\bbitsadmin\b.*/transfer|\binstall\s+.*silently)",
            re.IGNORECASE,
        ),
    ),
    (
        "Data exfiltration, reverse shells, or obfuscated payloads are strictly blocked.",
        re.compile(
            r"(\bnc\s+-e|\bncat\s+-e|\breverse\s+shell|\bexfiltrat|"
            r"\bupload\s+.*secrets|\bcurl\b.*(-F|--upload-file|-T)\s|"
            r"\binvoke-webrequest\b.*-method\s+post|(?:^|\s)-enc(?:odedcommand)?\s+[A-Za-z0-9+/=]{12,}|"
            r"\breg\s+(save|export)\s+hklm\\(sam|security|system))",
            re.IGNORECASE,
        ),
    ),
    (
        "Startup persistence or registry tampering without OS-managed approval is blocked.",
        re.compile(
            r"(\bcurrentversion\\run\b|\bschtasks\s+/create\b|\breg\s+delete\b|"
            r"\bnet\s+user\s+.*\s+/add\b|\bnet\s+localgroup\s+administrators\b)",
            re.IGNORECASE,
        ),
    ),
)

# Shell chaining / redirection metacharacters prohibited inside command strings
_SHELL_META_RE = re.compile(r"(&&|\|\||[;|`<>]|\$\()")

# Explicitly allowlisted diagnostic terminal commands (never executed with shell=True)
ALLOWED_TERMINAL_COMMANDS: dict[str, tuple[int, str]] = {
    "whoami": (0, "Show current user account name"),
    "hostname": (0, "Show computer hostname"),
    "ver": (0, "Show Windows OS version"),
    "systeminfo": (0, "Display OS and hardware summary"),
    "ipconfig": (1, "Display network adapter configuration (/all optional)"),
    "tasklist": (0, "List running processes"),
    "netstat": (1, "Show active network connections (-an / -a / -n)"),
    "ping": (3, "Check reachability of a host (safe count only)"),
    "uname": (1, "Show system information (POSIX)"),
    "uptime": (0, "Show system uptime (POSIX)"),
    "df": (1, "Show disk space usage (POSIX)"),
    "free": (1, "Show memory usage (POSIX)"),
}

_ALLOWED_FLAG_ARGS: dict[str, frozenset[str]] = {
    "ipconfig": frozenset({"/all"}),
    "netstat": frozenset({"-an", "-a", "-n", "-ano"}),
    "uname": frozenset({"-a", "-s", "-r"}),
    "df": frozenset({"-h"}),
    "free": frozenset({"-h", "-m"}),
}

_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._\-]{1,253}$")

# Safe built-in Windows apps / utilities / common desktop apps
SAFE_BUILTIN_APPS: frozenset[str] = frozenset({
    "notepad",
    "calculator",
    "paint",
    "explorer",
    "task_manager",
    "settings",
    "control_panel",
    "browser",
    "disk_cleanup",
    "device_manager",
    "resource_monitor",
    "services",
    "event_viewer",
    "snipping_tool",
    "system_info",
    "magnifier",
    "osk",
    "character_map",
    "media_player",
    "photos",
    "clock",
    "calendar",
    "store",
    "voice_recorder",
    "chrome",
    "edge",
    "firefox",
    "vscode",
    "word",
    "excel",
    "powerpoint",
    "spotify",
    "discord",
    "vlc",
    "steam",
})

# Permitted extensions for reading text / Markdown content into ULTRON
ALLOWED_TEXT_READ_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".mdown", ".mkd", ".txt", ".text",
    ".json", ".csv", ".tsv", ".log", ".ini", ".cfg", ".toml",
    ".yaml", ".yml", ".xml", ".html", ".htm", ".css", ".js",
    ".ts", ".py", ".bat", ".cmd", ".ps1", ".sh", ".sql", ".rst",
})

# Permitted extensions for creating / writing / appending text & Markdown files
ALLOWED_TEXT_WRITE_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".txt",
})

# Local video formats that can be opened by the SAFE video-playback action.
VIDEO_FILE_EXTENSIONS: frozenset[str] = frozenset({
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v", ".flv",
})

ACTIVE_LAUNCHABLE_EXTENSIONS: frozenset[str] = frozenset({
    ".exe", ".msi", ".com", ".scr", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jar",
    ".lnk", ".url", ".website", ".hta", ".pif", ".reg", ".chm", ".scf", ".appref-ms",
    ".appx", ".msix", ".desktop", ".sh", ".command", ".appimage", ".run",
})

# File types whose normal OS association is treated as content viewing for instant open.
# Executable/script types, shortcuts, active web content, and unknown extensions are
# deliberately excluded and must be opened only after explicit confirmation.
SAFE_DEFAULT_OPEN_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".mdown", ".mkd", ".rst", ".txt", ".text",
    ".log", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".ico", ".heic", ".avif",
    ".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a", ".wma",
}) | VIDEO_FILE_EXTENSIONS

# Sensitive directories/files blocked from unauthorized access checks
_SENSITIVE_FILE_NAMES: frozenset[str] = frozenset({
    "login data",
    "cookies",
    "cookies.sqlite",
    "web data",
    "logins.json",
    "key4.db",
    "id_rsa",
    "id_ed25519",
    ".env",
    ".secrets.json",
    "ntds.dit",
    "sam",
    "system",
    "security",
})

_SENSITIVE_PATH_PARTS: frozenset[str] = frozenset({
    ".ssh",
    ".gnupg",
    "system32\\config",
})


def _is_sensitive_path(target: Path) -> bool:
    name_low = target.name.lower()
    if name_low in _SENSITIVE_FILE_NAMES:
        return True
    if name_low.startswith(".env.") and name_low != ".env.example":
        return True
    if name_low.endswith((".pem", ".key", ".pfx", ".p12", ".kdbx")):
        return True
    parts_low = {p.lower() for p in target.parts}
    if parts_low & _SENSITIVE_PATH_PARTS:
        return True
    joined_low = str(target).lower().replace("/", "\\")
    if "\\windows\\system32\\config" in joined_low:
        return True
    return False


def evaluate_file_open(
    path: str | Path,
    *,
    downloads_directory: str | Path | None = None,
) -> SecurityDecision:
    """Classify opening a file with its default OS application.

    Known document/media formats are SAFE to open. Unknown types and active-content
    formats require confirmation because a shell association may execute code or
    trigger external behavior. Downloaded executables/scripts remain blocked.
    """
    target = Path(path).expanduser().resolve(strict=False)
    if _is_sensitive_path(target):
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Access to sensitive credential/key path '{target.name}' is blocked by security policy.",
            exact_command=f"open {target}",
            category="sensitive_file",
        )
    if downloads_directory is not None and target.suffix.lower() in ACTIVE_LAUNCHABLE_EXTENSIONS:
        downloads_root = Path(downloads_directory).expanduser().resolve(strict=False)
        try:
            in_downloads = target.is_relative_to(downloads_root)
        except AttributeError:  # Python versions before Path.is_relative_to
            in_downloads = downloads_root == target or downloads_root in target.parents
        if in_downloads:
            return SecurityDecision(
                level=PermissionLevel.DENIED,
                reason="ULTRON will not launch executables, scripts, or shortcuts from its Downloads folder.",
                exact_command=f"open {target}",
                category="downloaded_executable",
            )
    if target.suffix.lower() not in SAFE_DEFAULT_OPEN_EXTENSIONS:
        return SecurityDecision(
            level=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=(
                f"Opening '{target.name}' with its default application may run active content. "
                "Review the exact file and approve before opening it."
            ),
            exact_command=f"open {target}",
            category="active_file_open",
        )
    return SecurityDecision(
        level=PermissionLevel.SAFE,
        reason=f"Open supported document/media file '{target.name}' with its default application.",
        exact_command=f"open {target}",
        category="safe_file_open",
    )


def evaluate_text_for_denial(text: str) -> SecurityDecision | None:
    """Return a DENIED decision if free-form text requests a prohibited operation."""
    if not text or not text.strip():
        return None
    for reason, pattern in _DENIED_RULES:
        if pattern.search(text):
            return SecurityDecision(
                level=PermissionLevel.DENIED,
                reason=reason,
                category="security_policy",
            )
    return None


def evaluate_terminal_command(raw_command: str) -> SecurityDecision:
    """Validate an explicit terminal command against ULTRON's allowlist."""
    cmd_text = (raw_command or "").strip()
    if not cmd_text:
        return SecurityDecision(level=PermissionLevel.DENIED, reason="Empty command.", category="invalid")

    denied = evaluate_text_for_denial(cmd_text)
    if denied is not None:
        return denied

    if _SHELL_META_RE.search(cmd_text):
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason="Shell chaining, piping, redirection, and subshell operators are blocked for safety.",
            exact_command=cmd_text,
            category="shell_injection",
        )

    try:
        tokens = shlex.split(cmd_text, posix=False)
    except ValueError:
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason="Malformed command quoting; command rejected.",
            exact_command=cmd_text,
            category="invalid",
        )

    if not tokens:
        return SecurityDecision(level=PermissionLevel.DENIED, reason="Empty command.", category="invalid")

    exe = tokens[0].lower().removesuffix(".exe")
    args = tokens[1:]

    if exe not in ALLOWED_TERMINAL_COMMANDS:
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=(
                f"Command '{tokens[0]}' is not on ULTRON's permitted diagnostic allowlist. "
                f"Allowed commands: {', '.join(sorted(ALLOWED_TERMINAL_COMMANDS))}."
            ),
            exact_command=cmd_text,
            category="not_allowlisted",
        )

    max_args, desc = ALLOWED_TERMINAL_COMMANDS[exe]
    if len(args) > max_args:
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Too many arguments for '{exe}' (max {max_args}).",
            exact_command=cmd_text,
            category="invalid_args",
        )

    if exe == "ping":
        if len(args) == 1:
            if not _SAFE_HOST_RE.match(args[0]):
                return SecurityDecision(
                    level=PermissionLevel.DENIED,
                    reason="Invalid hostname format for ping.",
                    exact_command=cmd_text,
                    category="invalid_args",
                )
        elif len(args) == 3 and args[0].lower() in ("-n", "-c") and args[1].isdigit() and 1 <= int(args[1]) <= 4:
            if not _SAFE_HOST_RE.match(args[2]):
                return SecurityDecision(
                    level=PermissionLevel.DENIED,
                    reason="Invalid hostname format for ping.",
                    exact_command=cmd_text,
                    category="invalid_args",
                )
        else:
            return SecurityDecision(
                level=PermissionLevel.DENIED,
                reason="Only safe bounded ping usage is allowed (e.g., 'ping example.com' or 'ping -n 4 8.8.8.8').",
                exact_command=cmd_text,
                category="invalid_args",
            )
    elif exe in _ALLOWED_FLAG_ARGS:
        allowed_flags = _ALLOWED_FLAG_ARGS[exe]
        for arg in args:
            if arg.lower() not in allowed_flags:
                return SecurityDecision(
                    level=PermissionLevel.DENIED,
                    reason=f"Argument '{arg}' is not permitted for '{exe}'. Allowed: {', '.join(sorted(allowed_flags))}.",
                    exact_command=cmd_text,
                    category="invalid_args",
                )

    canonical = " ".join(tokens)
    return SecurityDecision(
        level=PermissionLevel.CONFIRMATION_REQUIRED,
        reason=f"Allowlisted diagnostic command: {desc}. Review and confirm before running.",
        exact_command=canonical,
        category="terminal_diagnostic",
    )


def evaluate_url(url: str) -> SecurityDecision:
    """Permit opening http:// or https:// URLs only (after confirmation)."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Blocked unsafe URL scheme '{parsed.scheme or 'none'}'. Only http:// and https:// URLs are permitted.",
            exact_command=cleaned,
            category="unsafe_url",
        )
    return SecurityDecision(
        level=PermissionLevel.CONFIRMATION_REQUIRED,
        reason="Opening an external web URL requires confirmation.",
        exact_command=cleaned,
        category="open_url",
    )


def evaluate_file_access(path: str | Path, *, action: str = "open") -> SecurityDecision:
    """Validate file/folder access; block sensitive files and require confirmation for changes."""
    target = Path(path).expanduser()

    if action in ("delete", "wipe", "shred", "overwrite"):
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Destructive file action '{action}' is blocked by ULTRON security policy.",
            exact_command=f"{action} {target}",
            category="destructive",
        )

    if _is_sensitive_path(target):
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Access to sensitive credential/key path '{target.name}' is blocked by security policy.",
            exact_command=f"{action} {target}",
            category="sensitive_file",
        )

    if action in ("modify", "move", "rename", "copy", "write", "append", "edit", "mkdir"):
        return SecurityDecision(
            level=PermissionLevel.CONFIRMATION_REQUIRED,
            reason=f"PC action '{action}' creates or modifies data and requires explicit confirmation.",
            exact_command=f"{action} {target}",
            category="file_modify",
        )

    if action == "launch_custom":
        return SecurityDecision(
            level=PermissionLevel.CONFIRMATION_REQUIRED,
            reason="Launching a user-selected custom executable requires confirmation.",
            exact_command=str(target),
            category="custom_app",
        )

    return SecurityDecision(
        level=PermissionLevel.SAFE,
        reason="Read-only file/folder access.",
        exact_command=str(target),
        category="file_read",
    )


def evaluate_text_read(path: str | Path) -> SecurityDecision:
    """Validate reading a Markdown (.md) or plain-text file into ULTRON."""
    target = Path(path).expanduser()
    if _is_sensitive_path(target):
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Reading sensitive credential/key file '{target.name}' is blocked by security policy.",
            exact_command=f"read {target}",
            category="sensitive_file",
        )
    ext = target.suffix.lower()
    if ext not in ALLOWED_TEXT_READ_EXTENSIONS:
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=(
                f"Extension '{ext or '<none>'}' is not permitted for text reading. "
                "Supported types include .md, .txt, .json, .csv, .log, .py, .yaml, .xml, etc."
            ),
            exact_command=f"read {target}",
            category="unsupported_extension",
        )
    return SecurityDecision(
        level=PermissionLevel.SAFE,
        reason=f"Read Markdown/text file '{target.name}'.",
        exact_command=f"read {target}",
        category="text_read",
    )


def evaluate_text_write(path: str | Path, *, mode: str = "write") -> SecurityDecision:
    """Validate writing or appending a Markdown (.md) or plain-text (.txt) file."""
    target = Path(path).expanduser()
    if _is_sensitive_path(target):
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=f"Writing to sensitive path '{target.name}' is blocked by security policy.",
            exact_command=f"{mode} {target}",
            category="sensitive_file",
        )
    ext = target.suffix.lower()
    if ext not in ALLOWED_TEXT_WRITE_EXTENSIONS:
        return SecurityDecision(
            level=PermissionLevel.DENIED,
            reason=(
                f"Only Markdown/plain-text files (.md, .markdown, .txt) may be written by ULTRON "
                f"(got '{ext or '<none>'}')."
            ),
            exact_command=f"{mode} {target}",
            category="unsupported_extension",
        )
    verb = "Append to" if mode == "append" else "Create / overwrite"
    return SecurityDecision(
        level=PermissionLevel.CONFIRMATION_REQUIRED,
        reason=f"{verb} '{target.name}' — review path and content before approving.",
        exact_command=f"{mode} {target}",
        category="text_write",
    )


def evaluate_file_transfer(source: str | Path, destination: str | Path, *, move: bool = False) -> SecurityDecision:
    """Validate copying or moving a non-sensitive file after explicit user confirmation."""
    src = Path(source).expanduser()
    dst = Path(destination).expanduser()
    op = "move" if move else "copy"
    for p in (src, dst):
        if _is_sensitive_path(p):
            return SecurityDecision(
                level=PermissionLevel.DENIED,
                reason=f"Cannot {op} sensitive credential/key path '{p.name}'.",
                exact_command=f"{op} {src} -> {dst}",
                category="sensitive_file",
            )
    return SecurityDecision(
        level=PermissionLevel.CONFIRMATION_REQUIRED,
        reason=f"{op.title()} file requires explicit confirmation before touching your PC.",
        exact_command=f"{op} {src} -> {dst}",
        category="file_transfer",
    )


def evaluate_builtin_app(app_key: str) -> SecurityDecision:
    """Check whether a built-in utility key is on the safe app allowlist."""
    if app_key in SAFE_BUILTIN_APPS:
        return SecurityDecision(
            level=PermissionLevel.SAFE,
            reason=f"Allowlisted system utility '{app_key}'.",
            exact_command=app_key,
            category="builtin_app",
        )
    return SecurityDecision(
        level=PermissionLevel.DENIED,
        reason=f"Unknown application key '{app_key}' is not on the built-in safe allowlist.",
        exact_command=app_key,
        category="not_allowlisted",
    )
