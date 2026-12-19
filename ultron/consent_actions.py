"""Consent-gated universal PC action handlers (ULTRON v2.5.0).

Allows the AI to propose broad PC tasks — PowerShell/CMD/Bash commands, creating or
editing any non-credential text/code file, deleting files (Recycle Bin by default),
launching any app/path, and saving downloadable AI-generated files — while enforcing:

1. **ZERO silent execution**: Every universal action strictly enforces ``confirmed=True``.
   The user ALWAYS sees the exact command, target path, risk badge, and warning before
   clicking "I Understand — Approve & Run".
2. **Hard safety floor (even with consent)**: Credential-theft spyware (mimikatz,
   sekurlsa, logonpasswords), reverse shells, disk/partition wiping (format C:, diskpart,
   mkfs, dd if=), and tampering with credential files (.secrets.json, .ssh/id_rsa, SAM)
   remain unconditionally blocked.
3. **Output hygiene**: stdout/stderr are capped cleanly and redacted for secrets.
"""

from __future__ import annotations

import base64
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .actions import ActionResult, get_known_folder, launch_browser_url
from .exceptions import ActionSecurityError
from .file_io import (
    get_downloads_directory,
    save_bytes_to_file,
    save_content_to_file,
    unique_download_path,
)
from .logger import get_logger, redact_secrets
from .security import ACTIVE_LAUNCHABLE_EXTENSIONS, PermissionLevel, _is_sensitive_path

logger = get_logger("consent_actions")

# Hard floor — blocked unconditionally even if Full Consent Mode is enabled
_HARD_DENY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Credential-theft / password-dumping malware tools are permanently blocked.",
        re.compile(r"\b(mimikatz|sekurlsa|logonpasswords|lsadump|credential\s+dump|vaultcmd|cmdkey\s+/list)\b", re.IGNORECASE),
    ),
    (
        "Reverse shell payloads are permanently blocked.",
        re.compile(r"(\bnc\s+-e|\bncat\s+-e|/dev/tcp/|reverse\s+shell)", re.IGNORECASE),
    ),
    (
        "Full disk / partition formatting commands are permanently blocked.",
        re.compile(r"(\bformat\s+[a-z]:|\bdiskpart\b|\bmkfs\.|\bdd\s+if=|\bcipher\s+/w)", re.IGNORECASE),
    ),
    (
        "Tampering with ULTRON's encrypted/isolated secret store or SAM hive is permanently blocked.",
        re.compile(r"(\.secrets\.json|ntds\.dit|sam\.hiv|hklm\\(sam|security|system))", re.IGNORECASE),
    ),
    (
        "Disabling antivirus, firewall, or UAC protections is permanently blocked.",
        re.compile(r"(set-mppreference.*disable|disablerealtimemonitoring|disablebehaviormonitoring|add-mppreference.*exclusion|advfirewall.*state\s+off|disable\s+(defender|antivirus|firewall|uac)|bcdedit\s+/set)", re.IGNORECASE),
    ),
    (
        "Silent software installation and remote script execution are permanently blocked.",
        re.compile(r"(\bwinget\s+install.*--silent|\bmsiexec\s+.*(/qn|/quiet)|\bchoco\s+install.*-y|\b(curl|wget|iwr|invoke-webrequest)\b.*\|\s*(bash|sh|powershell|pwsh|cmd|iex)|\biex\s*\(|\binvoke-expression\b|\bdownloadstring\s*\(|\bcertutil\b.*-urlcache|\bbitsadmin\b.*/transfer)", re.IGNORECASE),
    ),
    (
        "Startup persistence, arbitrary scheduled tasks, and unauthorized account creation are permanently blocked.",
        re.compile(
            r"(currentversion\\run|\bschtasks(?:\.exe)?\s+/(create|change|delete|run|end)\b|"
            r"\b(register|new|set|unregister)-scheduledtask[a-z]*\b|"
            r"\bnet\s+user\s+.*\s+/add\b|\bnet\s+localgroup\s+administrators\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "Obfuscated command payloads and outbound file exfiltration are permanently blocked.",
        re.compile(r"((?:^|\s)-enc(?:odedcommand)?\s+[A-Za-z0-9+/=]{12,}|\bcurl\b.*(?:-F|--upload-file|-T)\s|\binvoke-webrequest\b.*-method\s+post)", re.IGNORECASE),
    ),
)

_MAX_OUTPUT_CHARS = 16_000


def assess_consent_command(command: str, shell: str = "powershell") -> tuple[PermissionLevel, str, str]:
    """Classify a consent-mode shell command into ``(permission, risk_label, warning)``.

    Returns ``DENIED`` only for the hard safety floor; everything else returns
    ``CONFIRMATION_REQUIRED`` with an honest risk label so the user decides explicitly.
    """
    cmd = (command or "").strip()
    if not cmd:
        return PermissionLevel.DENIED, "EMPTY", "Command cannot be empty."

    for reason, pat in _HARD_DENY_RULES:
        if pat.search(cmd):
            return PermissionLevel.DENIED, "HARD BLOCKED", reason

    low = cmd.lower()
    if re.search(r"\b(set-mppreference|disablerealtimemonitoring|advfirewall|bcdedit|net\s+user|reg\s+(add|delete)|schtasks)\b", low):
        return (
            PermissionLevel.CONFIRMATION_REQUIRED,
            "SYSTEM / SECURITY CHANGE",
            "This modifies Windows system or security configuration. Review every flag carefully before approving.",
        )
    if re.search(r"\b(remove-item|del\s|erase\s|rmdir\s|rd\s|rm\s)\b", low):
        return (
            PermissionLevel.CONFIRMATION_REQUIRED,
            "FILE DELETION",
            "This deletes files or folders. Confirm exact target paths before approving.",
        )
    if re.search(r"\b(winget|choco|scoop|pip\s+install|npm\s+install|msiexec)\b", low):
        return (
            PermissionLevel.CONFIRMATION_REQUIRED,
            "SOFTWARE INSTALL / UPDATE",
            "This installs or modifies software/packages on your PC.",
        )
    if re.search(r"\b(curl|wget|invoke-webrequest|invoke-restmethod|iwr\s|irm\s|start-bitstransfer)\b", low):
        return (
            PermissionLevel.CONFIRMATION_REQUIRED,
            "NETWORK / DOWNLOAD",
            "This accesses external URLs or downloads content from the internet.",
        )
    return (
        PermissionLevel.CONFIRMATION_REQUIRED,
        f"{shell.upper()} COMMAND",
        "Review the exact command carefully. It will run with your Windows user permissions.",
    )


def run_shell_command(
    command: str,
    *,
    shell: str = "powershell",
    confirmed: bool = False,
    allow_consented_commands: bool = True,
    timeout: int = 90,
) -> ActionResult:
    """Execute a user-approved shell command (PowerShell / CMD / Bash)."""
    if not allow_consented_commands:
        raise ActionSecurityError("Full Consent Mode is disabled in Settings. Enable it to run unrestricted commands.")
    if not confirmed:
        return ActionResult(ok=False, message="Explicit user approval is required before executing shell commands.")

    sh = (shell or "powershell").strip().lower()
    if sh not in ("powershell", "pwsh", "cmd", "bash", "sh"):
        sh = "powershell" if sys.platform == "win32" else "bash"

    # This argument selects an allowed command dialect for classification only.
    level, _label, warning = assess_consent_command(command, shell=sh)  # nosec B604
    if level == PermissionLevel.DENIED:
        raise ActionSecurityError(warning)

    if sys.platform == "win32":
        if sh in ("powershell", "pwsh"):
            exe = shutil.which("pwsh") if sh == "pwsh" else None
            argv = [exe or "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
        elif sh == "cmd":
            argv = ["cmd.exe", "/c", command]
        else:
            bash_exe = shutil.which("bash")
            if not bash_exe:
                return ActionResult(ok=False, message="Bash is not installed on this Windows PC. Use PowerShell or CMD.")
            argv = [bash_exe, "-c", command]
    else:
        # On Linux/macOS test or desktop environments, execute bash cleanly
        if sh in ("powershell", "pwsh") and shutil.which("pwsh"):
            argv = ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command]
        elif sh in ("powershell", "pwsh", "cmd"):
            return ActionResult(
                ok=False,
                message=f"'{sh}' runs natively on Windows 10/11 (current OS: {sys.platform}). Use 'bash' here or run ULTRON on Windows.",
            )
        else:
            argv = ["bash", "-c", command]

    start = time.monotonic()
    try:
        res = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(5, min(300, int(timeout))),
            check=False,
        )
        elapsed = time.monotonic() - start
        parts: list[str] = [f"Exit code: {res.returncode}  ({elapsed:.2f}s)"]
        out = redact_secrets((res.stdout or "").strip())
        err = redact_secrets((res.stderr or "").strip())
        if out:
            if len(out) > _MAX_OUTPUT_CHARS:
                out = out[:_MAX_OUTPUT_CHARS] + "\n... [output truncated]"
            parts.append(out)
        if err:
            if len(err) > _MAX_OUTPUT_CHARS // 2:
                err = err[: _MAX_OUTPUT_CHARS // 2] + "\n... [stderr truncated]"
            parts.append(f"[stderr]\n{err}")
        if not out and not err:
            parts.append("(Command produced no text output.)")
        logger.info("Executed user-approved %s command (exit=%d, %.2fs).", sh, res.returncode, elapsed)
        return ActionResult(ok=(res.returncode == 0), message="\n\n".join(parts))
    except subprocess.TimeoutExpired:
        return ActionResult(ok=False, message=f"Command timed out after {timeout}s.")
    except (FileNotFoundError, OSError) as exc:
        return ActionResult(ok=False, message=f"Could not start shell '{sh}': {exc}")


def write_any_text_file(
    file_path: str | Path,
    content: str,
    *,
    mode: str = "write",
    confirmed: bool = False,
) -> ActionResult:
    """Create, overwrite, or append ANY non-credential text/code file after user approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required before creating or editing files.")
    target = Path(file_path).expanduser().resolve()
    if _is_sensitive_path(target):
        raise ActionSecurityError(f"Refusing to modify sensitive credential path '{target.name}'.")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "append" and target.exists():
            with target.open("a", encoding="utf-8") as fh:
                fh.write(content)
            verb = "Appended to"
        else:
            target.write_text(content, encoding="utf-8")
            verb = "Wrote"
        logger.info("%s %s (%d chars) with user consent.", verb, target, len(content))
        return ActionResult(
            ok=True,
            message=f"{verb} file ({len(content):,} chars):\n{target}",
            data={"path": str(target)},
        )
    except PermissionError as exc:
        return ActionResult(
            ok=False,
            message=(
                f"Permission denied writing '{target}': {exc}. This location may be protected; "
                "choose a writable user folder such as Downloads or Documents, or use Save As."
            ),
        )
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to write '{target}': {exc}")


def delete_file_consented(
    file_path: str | Path,
    *,
    permanent: bool = False,
    confirmed: bool = False,
) -> ActionResult:
    """Delete a file/folder after consent (Recycle Bin by default on Windows)."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required before deleting files.")
    target = Path(file_path).expanduser().resolve()
    if _is_sensitive_path(target):
        raise ActionSecurityError(f"Refusing to delete sensitive credential path '{target.name}'.")
    if len(target.parts) <= 2 or target == Path.home().resolve():
        raise ActionSecurityError(f"Refusing to delete protected root directory '{target}'.")
    low_str = str(target).lower().replace("/", "\\")
    if low_str in (r"c:\windows", r"c:\program files", r"c:\program files (x86)", r"c:\users"):
        raise ActionSecurityError(f"Refusing to delete core OS directory '{target}'.")
    if not target.exists():
        return ActionResult(ok=False, message=f"Path does not exist: {target}")

    if not permanent and sys.platform == "win32":
        from .pc_power import delete_to_recycle_bin
        return delete_to_recycle_bin(target, confirmed=True)

    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return ActionResult(ok=True, message=f"Deleted{' permanently' if permanent else ''}: {target}")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to delete '{target}': {exc}")


_BROWSER_EXECUTABLES = {
    "msedge.exe": "edge",
    "chrome.exe": "chrome",
    "firefox.exe": "firefox",
}


def _validated_launch_path(path: str | Path) -> Path:
    """Resolve a launch binary/path and enforce sensitive/Downloads restrictions."""
    resolved = Path(path).expanduser().resolve(strict=False)
    if _is_sensitive_path(resolved):
        raise ActionSecurityError(f"Refusing to open sensitive credential path '{resolved.name}'.")
    downloads_root = get_downloads_directory().resolve(strict=False)
    try:
        in_downloads = resolved.is_relative_to(downloads_root)
    except AttributeError:  # Python versions before Path.is_relative_to
        in_downloads = downloads_root == resolved or downloads_root in resolved.parents
    if in_downloads and resolved.suffix.lower() in ACTIVE_LAUNCHABLE_EXTENSIONS:
        raise ActionSecurityError(
            "ULTRON will not launch an executable or script from its Downloads folder. "
            "Review it and launch manually only if you trust it."
        )
    return resolved


def _parse_browser_launch_target(target: str) -> tuple[str, str, str] | None:
    """Parse the supported ``browser.exe URL`` form without invoking a shell."""
    try:
        parts = shlex.split(target, posix=False)
    except ValueError:
        return None
    parts = [
        part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in {"'", '"'} else part
        for part in parts
    ]
    if len(parts) != 2:
        return None
    browser_key = _BROWSER_EXECUTABLES.get(Path(parts[0]).name.lower())
    if browser_key is None:
        return None
    return browser_key, parts[0], parts[1]


def launch_any_target(target: str, *, confirmed: bool = False) -> ActionResult:
    """Launch a user-approved path, app, or browser URL without shell parsing."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required to launch custom targets.")
    raw = (target or "").strip()
    if not raw:
        return ActionResult(ok=False, message="Launch target cannot be empty.")

    try:
        if sys.platform == "win32":
            browser_target = _parse_browser_launch_target(raw)
            if browser_target is not None:
                browser_key, executable, url = browser_target
                executable_path = Path(executable).expanduser()
                explicit_executable = (
                    executable_path.is_absolute()
                    or bool(executable_path.drive)
                    or executable_path.parent != Path(".")
                )
                if not explicit_executable:
                    from .actions import _find_app_executable

                    found = _find_app_executable(browser_key)
                    if not found:
                        return ActionResult(
                            ok=False,
                            message=f"{browser_key.title()} is not installed in a standard location or PATH.",
                        )
                    executable = found
                safe_executable = _validated_launch_path(executable)
                return launch_browser_url(
                    browser_key,
                    url,
                    confirmed=True,
                    executable_path=safe_executable,
                )

        path = Path(raw).expanduser()
        _validated_launch_path(path)
        if sys.platform == "win32":
            os.startfile(raw)  # type: ignore[attr-defined]
            return ActionResult(ok=True, message=f"Launched: {raw}")
        if path.exists():
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(path)], shell=False)
            return ActionResult(ok=True, message=f"Opened: {path}")
        return ActionResult(ok=False, message=f"Launching '{raw}' runs natively on Windows 10/11 (current OS: {sys.platform}).")
    except (OSError, FileNotFoundError) as exc:
        return ActionResult(ok=False, message=f"Could not launch '{raw}': {exc}")


def save_ai_file_artifact(
    filename: str,
    *,
    content: str = "",
    content_base64: str = "",
    folder: str = "downloads",
    dest_path: str | Path | None = None,
    confirmed: bool = False,
) -> ActionResult:
    """Save an AI-generated downloadable file to Downloads (or chosen path) after click."""
    if not confirmed:
        return ActionResult(ok=False, message="Click 'Save to Downloads' or 'Save As...' to save this file.")
    if _is_sensitive_path(Path(filename)):
        raise ActionSecurityError(f"Refusing to save sensitive credential filename '{filename}'.")
    if dest_path is not None:
        target = Path(dest_path)
    else:
        normalized_folder = folder.lower()
        if normalized_folder == "downloads":
            base = get_downloads_directory()
        elif normalized_folder in ("desktop", "documents", "pictures", "music", "videos"):
            base = get_known_folder(normalized_folder)
        else:
            base = Path(folder).expanduser()
        target = unique_download_path(base, filename)
    if content_base64:
        try:
            raw = base64.b64decode(content_base64)
        except Exception as exc:
            return ActionResult(ok=False, message=f"Invalid base64 payload: {exc}")
        return save_bytes_to_file(raw, target)
    return save_content_to_file(content, target)
