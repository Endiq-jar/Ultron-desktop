"""Universal file upload (to AI) and download/export (from AI) helpers.

Supports multi-file uploads with stdlib-only extraction (zero mandatory deps):
- Text, Markdown, code, config, JSON, CSV, logs (secret-redacted)
- Images (PNG/JPG/WEBP/GIF/BMP inline; AVIF is safely decoded and normalized to PNG)
- PDFs (inline base64 for Gemini/OpenRouter + optional pypdf text extraction)
- Audio & video (inline base64 within safe size caps)
- Office OOXML (.docx, .xlsx, .pptx) & .zip archives (stdlib zipfile + XML text)

Download/export helpers:
- Detect fenced code blocks in AI replies and suggest clean filenames
- Save AI replies or file artifacts safely with non-overwrite numbering
- Stream URL downloads to Downloads after explicit user consent
"""

from __future__ import annotations

import base64
import ipaddress
import mimetypes
import os
import re
import socket
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from .actions import ActionResult
from .exceptions import ActionSecurityError
from .logger import get_logger, redact_secrets
from .runtime_paths import resolve_runtime_paths
from .security import _is_sensitive_path

logger = get_logger("file_io")

MAX_TEXT_CHARS = 120_000
_MAX_OFFICE_XML_BYTES = 4 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024      # 8 MB inline image
MAX_PDF_BYTES = 10 * 1024 * 1024       # 10 MB inline PDF
MAX_MEDIA_BYTES = 12 * 1024 * 1024     # 12 MB inline audio/video
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024 # 100 MB URL download cap
VIRUSTOTAL_MAX_UPLOAD_BYTES = 32 * 1024 * 1024 # VirusTotal standard upload endpoint limit


def get_downloads_directory() -> Path:
    """Return ULTRON's app-local download folder, never the OS-wide Downloads folder."""
    paths = resolve_runtime_paths(
        frozen=bool(getattr(sys, "frozen", False)),
        package_file=__file__,
        executable=sys.executable,
        environment=os.environ,
        extraction_dir=getattr(sys, "_MEIPASS", None),
    )
    if paths.frozen:
        # Frozen installs may live under protected locations; use persistent app data.
        return paths.data_dir / "Downloads"
    return paths.project_root / "CDATA-AGI" / "Downloads"

TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".mdown", ".mkd", ".txt", ".text", ".rst",
    ".json", ".jsonl", ".csv", ".tsv", ".log", ".ini", ".cfg", ".conf",
    ".toml", ".yaml", ".yml", ".xml", ".svg", ".html", ".htm", ".css",
    ".scss", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".py", ".pyw",
    ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php",
    ".swift", ".kt", ".bat", ".cmd", ".ps1", ".sh", ".sql", ".r", ".lua",
})

IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"})
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"})
VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".webm", ".mov", ".avi", ".mkv", ".m4v"})
OFFICE_EXTENSIONS: frozenset[str] = frozenset({".docx", ".xlsx", ".pptx"})

_LANG_EXT_MAP: dict[str, str] = {
    "python": ".py", "py": ".py",
    "javascript": ".js", "js": ".js",
    "typescript": ".ts", "ts": ".ts",
    "html": ".html", "htm": ".html",
    "css": ".css",
    "json": ".json",
    "csv": ".csv",
    "yaml": ".yaml", "yml": ".yaml",
    "toml": ".toml",
    "xml": ".xml",
    "sql": ".sql",
    "powershell": ".ps1", "ps1": ".ps1",
    "batch": ".bat", "bat": ".bat", "cmd": ".cmd",
    "bash": ".sh", "sh": ".sh", "shell": ".sh",
    "markdown": ".md", "md": ".md",
    "text": ".txt", "txt": ".txt",
    "c": ".c", "cpp": ".cpp", "csharp": ".cs", "cs": ".cs",
    "java": ".java", "go": ".go", "rust": ".rs", "rs": ".rs",
    "svg": ".svg",
}

_CODE_BLOCK_RE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\r?\n(.*?)```", re.DOTALL)
_FILENAME_HINT_RE = re.compile(
    r"^(?:#|//|--|<!--|REM\s)\s*(?:file(?:name)?\s*:\s*)?([A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,8})",
    re.IGNORECASE,
)


@dataclass
class Attachment:
    """One file staged by the user to upload to the active AI provider."""

    name: str
    path: str
    mime_type: str
    size_bytes: int
    kind: str  # "text" | "image" | "pdf" | "audio" | "video" | "office" | "binary"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    text_content: str = ""
    base64_data: str = ""
    truncated: bool = False
    note: str = ""

    @property
    def extension(self) -> str:
        return Path(self.name).suffix.lower()

    @property
    def display_size(self) -> str:
        if self.size_bytes < 1024:
            return f"{self.size_bytes} B"
        if self.size_bytes < 1024 ** 2:
            return f"{self.size_bytes / 1024:.1f} KB"
        return f"{self.size_bytes / (1024 ** 2):.1f} MB"

    @property
    def supports_inline_binary(self) -> bool:
        return bool(self.base64_data) and self.kind in ("image", "pdf", "audio", "video")


@dataclass
class DownloadArtifact:
    """A downloadable file detected inside an AI response (code block or text)."""

    filename: str
    content: str
    language: str = ""


def _read_office_xml(zf: zipfile.ZipFile, member: str) -> Any:
    """Parse a bounded OOXML member while rejecting DTD/entity declarations."""
    info = zf.getinfo(member)
    if info.file_size > _MAX_OFFICE_XML_BYTES:
        raise ValueError(f"Office XML member '{Path(member).name}' exceeds the safe size limit.")
    with zf.open(info, "r") as stream:
        xml_bytes = stream.read(_MAX_OFFICE_XML_BYTES + 1)
    if len(xml_bytes) > _MAX_OFFICE_XML_BYTES:
        raise ValueError(f"Office XML member '{Path(member).name}' exceeds the safe size limit.")
    xml_upper = xml_bytes.upper()
    if b"<!DOCTYPE" in xml_upper or b"<!ENTITY" in xml_upper:
        raise ValueError("Office XML DTD and entity declarations are not accepted.")
    try:
        return ET.fromstring(xml_bytes)
    except DefusedXmlException as exc:
        raise ValueError("Office XML DTD and entity declarations are not accepted.") from exc


def _read_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        root = _read_office_xml(zf, "word/document.xml")
    paragraphs: list[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            chunks = [el.text for el in p.iter() if el.tag.endswith("}t") and el.text]
            if chunks:
                paragraphs.append("".join(chunks))
    return "\n".join(paragraphs)


def _read_xlsx_text(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = _read_office_xml(zf, "xl/sharedStrings.xml")
            for si in sroot.iter():
                if si.tag.endswith("}si"):
                    shared.append("".join(el.text or "" for el in si.iter() if el.tag.endswith("}t")))
        lines: list[str] = []
        sheet_names = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        for sname in sheet_names[:5]:
            lines.append(f"--- Sheet: {Path(sname).stem} ---")
            root = _read_office_xml(zf, sname)
            for row in root.iter():
                if not row.tag.endswith("}row"):
                    continue
                vals: list[str] = []
                for c in row:
                    if not c.tag.endswith("}c"):
                        continue
                    ctype = c.attrib.get("t", "")
                    val_el = next((ch for ch in c if ch.tag.endswith("}v")), None)
                    if val_el is None or val_el.text is None:
                        is_el = next((ch for ch in c if ch.tag.endswith("}is")), None)
                        vals.append("".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t")) if is_el is not None else "")
                    elif ctype == "s":
                        try:
                            vals.append(shared[int(val_el.text)])
                        except (ValueError, IndexError):
                            vals.append(val_el.text)
                    else:
                        vals.append(val_el.text)
                if any(v.strip() for v in vals):
                    lines.append(" | ".join(vals))
    return "\n".join(lines)


def _read_pptx_text(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        slides = sorted(n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
        out: list[str] = []
        for idx, sname in enumerate(slides[:30], start=1):
            root = _read_office_xml(zf, sname)
            texts = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
            if texts:
                out.append(f"--- Slide {idx} ---\n" + "\n".join(texts))
    return "\n\n".join(out)


def _read_pdf_text_optional(path: Path) -> str:
    try:
        import pypdf  # type: ignore[import-not-found]
        reader = pypdf.PdfReader(str(path))
        pages = [(p.extract_text() or "").strip() for p in reader.pages[:30]]
        return "\n\n".join(t for t in pages if t)
    except Exception:
        return ""


def _read_zip_manifest(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        infos = zf.infolist()[:120]
        lines = [f"ZIP archive contents ({len(zf.infolist())} entries):"]
        for info in infos:
            lines.append(f"  {info.file_size:>10,} B  {info.filename}")
    return "\n".join(lines)


def validate_image_preview_path(file_path: str | Path) -> str | None:
    """Return a safe existing local image path for history previews, otherwise None."""
    try:
        target = Path(file_path).expanduser().resolve(strict=True)
        if (
            not target.is_file()
            or target.suffix.lower() not in IMAGE_EXTENSIONS
            or target.stat().st_size > MAX_IMAGE_BYTES
            or _is_sensitive_path(target)
        ):
            return None
        return str(target)
    except (OSError, RuntimeError, ValueError):
        return None


def load_attachment(file_path: str | Path) -> Attachment:
    """Load any supported file into an :class:`Attachment` (blocks sensitive credentials)."""
    target = Path(file_path).expanduser().resolve()
    if _is_sensitive_path(target):
        raise ActionSecurityError(
            f"Refusing to upload sensitive credential/key file '{target.name}' to an AI provider."
        )
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: {target}")

    size = target.stat().st_size
    ext = target.suffix.lower()
    guessed_mime, _ = mimetypes.guess_type(target.name)
    mime = guessed_mime or "application/octet-stream"

    # Images (multimodal inline base64)
    if ext in IMAGE_EXTENSIONS:
        if size > MAX_IMAGE_BYTES:
            raise ValueError(f"Image '{target.name}' is {size / 1e6:.1f} MB (max {MAX_IMAGE_BYTES // (1024 * 1024)} MB).")
        if ext == ".avif":
            # Normalize AVIF to PNG because multimodal endpoints do not consistently accept AVIF.
            # The shared decoder enforces pixel/frame limits before this conversion.
            from io import BytesIO

            from .image_processing import load_image_preview

            preview = load_image_preview(target)
            try:
                with BytesIO() as output:
                    preview.image.save(output, format="PNG")
                    image_bytes = output.getvalue()
            finally:
                preview.image.close()
            if len(image_bytes) > MAX_IMAGE_BYTES:
                raise ValueError("Decoded AVIF exceeds the safe inline PNG size limit.")
            mime_type = "image/png"
            note = "AVIF attachment converted to PNG for multimodal compatibility."
        else:
            image_bytes = target.read_bytes()
            mime_type = mime if mime.startswith("image/") else f"image/{ext.lstrip('.')}"
            note = "Attached image (sent inline to multimodal models)."
        b64 = base64.b64encode(image_bytes).decode("ascii")
        return Attachment(
            name=target.name,
            path=str(target),
            mime_type=mime_type,
            size_bytes=size,
            kind="image",
            base64_data=b64,
            note=note,
        )

    # PDFs (inline base64 + optional text extraction fallback)
    if ext == ".pdf":
        if size > MAX_PDF_BYTES:
            raise ValueError(f"PDF '{target.name}' is {size / 1e6:.1f} MB (max {MAX_PDF_BYTES // (1024 * 1024)} MB).")
        b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        extracted = redact_secrets(_read_pdf_text_optional(target))
        trunc = len(extracted) > MAX_TEXT_CHARS
        if trunc:
            extracted = extracted[:MAX_TEXT_CHARS]
        return Attachment(
            name=target.name,
            path=str(target),
            mime_type="application/pdf",
            size_bytes=size,
            kind="pdf",
            text_content=extracted,
            base64_data=b64,
            truncated=trunc,
            note="Attached PDF document.",
        )

    # Audio
    if ext in AUDIO_EXTENSIONS:
        if size > MAX_MEDIA_BYTES:
            raise ValueError(f"Audio '{target.name}' exceeds {MAX_MEDIA_BYTES // (1024 * 1024)} MB inline limit.")
        b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        return Attachment(
            name=target.name,
            path=str(target),
            mime_type=mime if mime.startswith("audio/") else "audio/mpeg",
            size_bytes=size,
            kind="audio",
            base64_data=b64,
            note="Attached audio clip.",
        )

    # Video
    if ext in VIDEO_EXTENSIONS:
        if size > MAX_MEDIA_BYTES:
            raise ValueError(f"Video '{target.name}' exceeds {MAX_MEDIA_BYTES // (1024 * 1024)} MB inline limit.")
        b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        return Attachment(
            name=target.name,
            path=str(target),
            mime_type=mime if mime.startswith("video/") else "video/mp4",
            size_bytes=size,
            kind="video",
            base64_data=b64,
            note="Attached video clip.",
        )

    # Office OOXML (.docx, .xlsx, .pptx)
    if ext in OFFICE_EXTENSIONS:
        try:
            if ext == ".docx":
                txt = _read_docx_text(target)
            elif ext == ".xlsx":
                txt = _read_xlsx_text(target)
            else:
                txt = _read_pptx_text(target)
        except Exception as exc:
            txt = f"(Could not parse {ext} contents: {exc})"
        txt = redact_secrets(txt)
        trunc = len(txt) > MAX_TEXT_CHARS
        return Attachment(
            name=target.name,
            path=str(target),
            mime_type=mime,
            size_bytes=size,
            kind="office",
            text_content=txt[:MAX_TEXT_CHARS],
            truncated=trunc,
            note=f"Extracted text from {ext.upper()} document.",
        )

    # ZIP archive manifest
    if ext == ".zip":
        try:
            txt = _read_zip_manifest(target)
        except Exception as exc:
            txt = f"(Could not inspect ZIP archive: {exc})"
        return Attachment(
            name=target.name,
            path=str(target),
            mime_type="application/zip",
            size_bytes=size,
            kind="text",
            text_content=txt[:MAX_TEXT_CHARS],
            truncated=len(txt) > MAX_TEXT_CHARS,
            note="ZIP file listing.",
        )

    # Plain text / code / Markdown / unknown UTF-8 text check
    if ext in TEXT_EXTENSIONS or size <= 512_000:
        try:
            raw = target.read_bytes()
            if b"\x00" not in raw[:2048]:
                decoded = redact_secrets(raw.decode("utf-8", errors="replace"))
                trunc = len(decoded) > MAX_TEXT_CHARS
                return Attachment(
                    name=target.name,
                    path=str(target),
                    mime_type=mime if mime != "application/octet-stream" else "text/plain",
                    size_bytes=size,
                    kind="text",
                    text_content=decoded[:MAX_TEXT_CHARS],
                    truncated=trunc,
                )
        except OSError as exc:
            raise ValueError(f"Could not read '{target.name}': {exc}") from exc

    return Attachment(
        name=target.name,
        path=str(target),
        mime_type=mime,
        size_bytes=size,
        kind="binary",
        text_content=f"[Binary file attached: {target.name}, {size:,} bytes, MIME: {mime}, path: {target}]",
        note="Binary file metadata only.",
    )


def format_attachments_as_text(attachments: list[Attachment]) -> str:
    """Build clean text context blocks for text/office/archive/PDF fallback content."""
    blocks: list[str] = []
    for att in attachments:
        if att.text_content:
            trunc_note = " (truncated)" if att.truncated else ""
            blocks.append(
                f"--- Uploaded File: {att.name} ({att.display_size}{trunc_note}) ---\n"
                f"{att.text_content}\n"
                f"--- End of {att.name} ---"
            )
        elif att.kind in ("image", "audio", "video"):
            blocks.append(f"[Uploaded {att.kind.upper()} file: {att.name} ({att.display_size}, {att.mime_type})]")
    return "\n\n".join(blocks)


def sanitize_filename(name: str, default: str = "ultron_output.txt") -> str:
    """Strip directory traversal and invalid Windows filename characters."""
    cleaned = Path(str(name or "").strip()).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", cleaned).rstrip(" .")
    return cleaned or default


def unique_download_path(folder: Path, filename: str) -> Path:
    """Return a non-overwriting path inside ``folder`` (e.g. ``report (1).csv``)."""
    safe_name = sanitize_filename(filename)
    folder.mkdir(parents=True, exist_ok=True)
    candidate = folder / safe_name
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    for idx in range(1, 1000):
        alt = folder / f"{stem} ({idx}){suffix}"
        if not alt.exists():
            return alt
    return folder / f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"


def detect_downloadable_artifacts(markdown_text: str) -> list[DownloadArtifact]:
    """Extract fenced code blocks (excluding ``ultron-action``) as downloadable files."""
    if not markdown_text or "```" not in markdown_text:
        return []
    artifacts: list[DownloadArtifact] = []
    for idx, match in enumerate(_CODE_BLOCK_RE.finditer(markdown_text), start=1):
        lang = (match.group(1) or "").strip().lower()
        body = match.group(2)
        if lang in ("ultron-action", "ultron_action"):
            continue
        if "<ultron-action" in body.lower() or "<ultron_action" in body.lower():
            continue
        if not body or len(body.strip()) < 8:
            continue
        ext = _LANG_EXT_MAP.get(lang, ".txt")
        fname = f"ultron_snippet_{idx}{ext}"
        first_line = body.lstrip().splitlines()[0] if body.strip() else ""
        hint = _FILENAME_HINT_RE.match(first_line.strip())
        if hint:
            fname = sanitize_filename(hint.group(1), default=fname)
        artifacts.append(DownloadArtifact(filename=fname, content=body, language=lang or "text"))
    return artifacts[:8]


def save_content_to_file(content: str, dest_path: str | Path) -> ActionResult:
    """Save UTF-8 text content to a user-chosen path (refuses sensitive credential files)."""
    target = Path(dest_path).expanduser().resolve()
    if _is_sensitive_path(target):
        raise ActionSecurityError(f"Refusing to overwrite sensitive path '{target.name}'.")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        logger.info("Saved downloaded AI artifact to %s (%d bytes).", target, len(content.encode("utf-8")))
        return ActionResult(ok=True, message=f"Saved file to:\n{target}", data={"path": str(target)})
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to save file '{target}': {exc}")


def save_bytes_to_file(raw_bytes: bytes, dest_path: str | Path) -> ActionResult:
    """Save binary bytes to a user-chosen path (refuses sensitive credential files)."""
    target = Path(dest_path).expanduser().resolve()
    if _is_sensitive_path(target):
        raise ActionSecurityError(f"Refusing to overwrite sensitive path '{target.name}'.")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw_bytes)
        return ActionResult(ok=True, message=f"Saved binary file ({len(raw_bytes):,} bytes) to:\n{target}", data={"path": str(target)})
    except OSError as exc:
        return ActionResult(ok=False, message=f"Failed to save file '{target}': {exc}")


def _validate_public_http_url(url: str) -> None:
    """Reject URL credentials and destinations that could reach local/private networks."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ActionSecurityError(f"Blocked unsafe URL scheme '{parsed.scheme or 'none'}'. Only http/https allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise ActionSecurityError("URLs containing embedded credentials are not allowed.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ActionSecurityError("Download URL contains an invalid port.") from exc
    if port is not None and port not in (80, 443):
        raise ActionSecurityError("Downloads are limited to standard HTTP/HTTPS ports (80 and 443).")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal", ".test")):
        raise ActionSecurityError("Downloads to local or internal network hostnames are blocked.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            addresses = {item[4][0] for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)}
        except OSError as exc:
            raise ActionSecurityError(f"Could not safely resolve download host '{host}'.") from exc
        if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
            raise ActionSecurityError("Downloads to hosts resolving to local, private, or reserved IP addresses are blocked.")
    else:
        if not ip.is_global:
            raise ActionSecurityError("Downloads to local, private, or reserved IP addresses are blocked.")


def _scan_with_virustotal(path: Path, *, timeout: int) -> tuple[str, bool]:
    """Upload an explicitly selected download to VirusTotal and return its analysis status."""
    api_key = os.environ.get("VIRUSTOTAL_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("VirusTotal scan was requested, but VIRUSTOTAL_API_KEY is not configured. The file was downloaded but was not scanned.")
    if path.stat().st_size > VIRUSTOTAL_MAX_UPLOAD_BYTES:
        raise RuntimeError("VirusTotal's standard upload endpoint accepts files up to 32 MB. The file was downloaded but not scanned.")
    headers = {"x-apikey": api_key}
    with path.open("rb") as sample:
        response = requests.post(
            "https://www.virustotal.com/api/v3/files",
            headers=headers,
            files={"file": (path.name, sample)},
            timeout=(10, timeout),
        )
    response.raise_for_status()
    analysis_id = str(response.json().get("data", {}).get("id", ""))
    if not analysis_id:
        raise RuntimeError("VirusTotal did not return an analysis ID; the file was downloaded but scan status is unknown.")
    # VT analysis may finish asynchronously. Poll briefly; never claim a clean result unless complete.
    for attempt in range(5):
        check = requests.get(
            f"https://www.virustotal.com/api/v3/analyses/{analysis_id}",
            headers=headers,
            timeout=(10, timeout),
        )
        check.raise_for_status()
        report = check.json().get("data", {}).get("attributes", {})
        if report.get("status") == "completed":
            stats = report.get("stats", {})
            malicious = int(stats.get("malicious", 0))
            suspicious = int(stats.get("suspicious", 0))
            harmless = int(stats.get("harmless", 0))
            return (
                f"VirusTotal analysis complete: {malicious} malicious, {suspicious} suspicious, "
                f"{harmless} harmless detections.",
                True,
            )
        if attempt < 4:
            time.sleep(2)
    return (
        f"VirusTotal accepted the file; analysis is still pending (analysis ID: {analysis_id}). "
        "Do not treat it as cleared.",
        False,
    )


def download_url_to_downloads(
    url: str,
    *,
    filename: str = "",
    confirmed: bool = False,
    scan_virustotal: bool = False,
    timeout: int = 30,
) -> ActionResult:
    """Download an HTTP(S) file to ULTRON's app-local Downloads after explicit approval."""
    if not confirmed:
        return ActionResult(ok=False, message="Explicit approval is required to download a file from a URL.")
    cleaned_url = (url or "").strip()
    _validate_public_http_url(cleaned_url)
    parsed = urlparse(cleaned_url)

    inferred = Path(parsed.path).name or "downloaded_file"
    dest = unique_download_path(get_downloads_directory(), filename or inferred)
    if _is_sensitive_path(dest):
        raise ActionSecurityError(f"Refusing to download to sensitive filename '{dest.name}'.")

    total = 0
    try:
        # Do not follow redirects implicitly: each destination must pass the same SSRF guard.
        current_url = cleaned_url
        for _ in range(6):
            _validate_public_http_url(current_url)
            with requests.get(current_url, stream=True, timeout=(10, timeout), allow_redirects=False) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("Location")
                    if not location:
                        return ActionResult(ok=False, message="Download stopped: server returned an invalid redirect.")
                    from urllib.parse import urljoin
                    current_url = urljoin(current_url, location)
                    continue
                resp.raise_for_status()
                with dest.open("wb") as fh:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            fh.close()
                            dest.unlink(missing_ok=True)
                            return ActionResult(
                                ok=False,
                                message=f"Download aborted: file exceeded {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB safety cap.",
                            )
                        fh.write(chunk)
                break
        else:
            return ActionResult(ok=False, message="Download stopped after too many redirects.")
        message = f"Downloaded {total / 1024:.1f} KB to:\n{dest}\nDo not run/open downloaded executables or scripts unless you trust their source and have verified them."
        data: dict[str, Any] = {"path": str(dest), "bytes": total, "scanned": False}
        if scan_virustotal:
            try:
                scan_message, scan_complete = _scan_with_virustotal(dest, timeout=timeout)
                message += "\n" + scan_message
                data["scanned"] = scan_complete
                data["scan_pending"] = not scan_complete
            except (requests.RequestException, RuntimeError, OSError, ValueError, TypeError, AttributeError) as exc:
                message += f"\nVirusTotal scan did not complete: {redact_secrets(str(exc))}"
                data["scan_error"] = redact_secrets(str(exc))
        return ActionResult(ok=True, message=message, data=data)
    except requests.RequestException as exc:
        dest.unlink(missing_ok=True)
        return ActionResult(ok=False, message=f"Download failed: {redact_secrets(str(exc))}")
    except OSError as exc:
        return ActionResult(ok=False, message=f"Could not write downloaded file: {exc}")
