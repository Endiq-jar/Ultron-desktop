"""Read & analyze files - documents, spreadsheets, reports, images.

Pure-stdlib extraction wherever possible:
  txt/md/csv/json/log/code -> direct parse
  docx / xlsx              -> zip + XML (OOXML) parsing
  pdf                      -> pypdf if installed, otherwise a clear hint
  png/jpg/webp/gif         -> header parsing for dimensions & metadata
  html                     -> tag stripping
"""

from __future__ import annotations

import csv
import io
import json
import re
import struct
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

MAX_EXTRACT_CHARS = 40_000

_TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json",
    ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".py",
    ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", ".h", ".hpp",
    ".cs", ".go", ".rs", ".rb", ".php", ".sh", ".bat", ".ps1", ".sql",
    ".css", ".xml", ".svg", ".env", ".gitignore", ".rst",
}
_HTML_EXT = {".html", ".htm", ".xhtml"}
_DOCX_EXT = {".docx"}
_XLSX_EXT = {".xlsx", ".xlsm"}
_IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
_PDF_EXT = {".pdf"}


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    html = re.sub(r"&nbsp;", " ", html)
    html = re.sub(r"&amp;", "&", html)
    html = re.sub(r"&lt;", "<", html)
    html = re.sub(r"&gt;", ">", html)
    html = re.sub(r"&quot;", '"', html)
    html = re.sub(r"&#\d+;", "", html)
    return re.sub(r"[ \t]+", " ", html).strip()


def _xml_texts(data: bytes) -> List[str]:
    """Extract all <w:t>/<a:t>/shared-string style text nodes from XML bytes."""
    try:
        root = ET.fromstring(data)
    except Exception:
        return []
    out: List[str] = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("t",) and el.text:
            out.append(el.text)
    return out


def _extract_docx(path: Path) -> Dict[str, Any]:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        paras: List[str] = []
        if "word/document.xml" in names:
            data = zf.read("word/document.xml")
            try:
                root = ET.fromstring(data)
                for p in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
                    texts = [t.text or "" for t in p.iter(
                        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")]
                    if texts:
                        paras.append("".join(texts))
            except Exception:
                paras = _xml_texts(data)
        return {"kind": "docx", "paragraphs": len(paras),
                "text": "\n".join(paras)}


def _extract_xlsx(path: Path, max_rows: int = 200) -> Dict[str, Any]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            try:
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root.findall("m:si", ns):
                    shared.append("".join(t.text or "" for t in si.iter(
                        "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
            except Exception:
                pass
        sheets = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml", n))
        result_sheets: Dict[str, List[List[str]]] = {}
        for sheet in sheets[:5]:
            try:
                root = ET.fromstring(zf.read(sheet))
            except Exception:
                continue
            rows: List[List[str]] = []
            for row in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row"):
                vals: List[str] = []
                for c in row:
                    t = c.get("t", "")
                    v = None
                    for child in c:
                        tag = child.tag.rsplit("}", 1)[-1]
                        if tag == "v":
                            v = child.text
                        elif tag == "is":
                            v = "".join(x.text or "" for x in child.iter(
                                "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
                    if v is None:
                        vals.append("")
                    elif t == "s":
                        try:
                            vals.append(shared[int(v)])
                        except Exception:
                            vals.append(v)
                    else:
                        vals.append(v)
                rows.append(vals)
                if len(rows) >= max_rows:
                    break
            result_sheets[sheet.rsplit("/", 1)[-1]] = rows
        return {"kind": "xlsx", "sheets": len(sheets), "data": result_sheets}


def _extract_pdf(path: Path) -> Dict[str, Any]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return {"kind": "pdf", "text": "",
                "note": "PDF support needs pypdf: pip install pypdf "
                        "(or `pip install ultroncli[pdf]`)."}
    reader = PdfReader(str(path))
    parts: List[str] = []
    for page in reader.pages[:30]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            continue
    return {"kind": "pdf", "pages": len(reader.pages), "text": "\n".join(parts)}


def _image_info(path: Path) -> Dict[str, Any]:
    data = path.read_bytes()[:4096]
    kind = path.suffix.lower()
    w = h = None
    try:
        if kind == ".png" and data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
        elif kind in (".jpg", ".jpeg") and data[:2] == b"\xff\xd8":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    break
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seglen = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + seglen
        elif kind == ".gif":
            w, h = struct.unpack("<HH", data[6:10])
        elif kind == ".webp" and data[:4] == b"RIFF":
            fmt = data[12:16]
            if fmt == b"VP8X":
                w = int.from_bytes(data[24:27], "little") + 1
                h = int.from_bytes(data[27:30], "little") + 1
            elif fmt == b"VP8 " and data[23] == 0x9D:
                w, h = struct.unpack("<HH", data[26:30])
    except Exception:
        pass
    return {"kind": "image", "format": kind.lstrip(".").upper(),
            "width": w, "height": h, "bytes": path.stat().st_size}


def _csv_summary(path: Path, max_rows: int = 50) -> Dict[str, Any]:
    text = _read_text(path)
    try:
        dialect = csv.Sniffer().sniff(text[:4096])
    except Exception:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    header = rows[0] if rows else []
    sample = rows[1:max_rows + 1]
    return {"kind": "csv", "columns": header, "row_count": max(0, len(rows) - 1),
            "sample": sample}


def analyze(path: str, max_chars: int = MAX_EXTRACT_CHARS) -> Dict[str, Any]:
    """Analyze a file and return a structured extract for the LLM."""
    p = Path(path).expanduser()
    if not p.is_file():
        return {"kind": "error", "error": f"File not found: {p}"}
    ext = p.suffix.lower()
    info: Dict[str, Any] = {
        "path": str(p), "name": p.name, "bytes": p.stat().st_size, "ext": ext,
    }
    try:
        if ext in _IMG_EXT:
            info.update(_image_info(p))
            info["note"] = ("Image: only metadata is extracted here. "
                            "Describe what to look for if you can view it.")
        elif ext in _PDF_EXT:
            info.update(_extract_pdf(p))
        elif ext in _DOCX_EXT:
            info.update(_extract_docx(p))
        elif ext in _XLSX_EXT:
            info.update(_extract_xlsx(p))
        elif ext in _HTML_EXT:
            info["kind"] = "html"
            info["text"] = _strip_html(_read_text(p))
        elif ext in (".csv", ".tsv"):
            info.update(_csv_summary(p))
        elif ext == ".json":
            data = json.loads(_read_text(p))
            info["kind"] = "json"
            if isinstance(data, (dict, list)):
                info["top_level"] = (list(data.keys())[:40] if isinstance(data, dict)
                                     else f"list of {len(data)}")
            info["text"] = json.dumps(data, indent=2, ensure_ascii=False)
        elif ext in _TEXT_EXT or _looks_like_text(p):
            info["kind"] = "text"
            info["text"] = _read_text(p)
        else:
            info["kind"] = "unknown"
            info["note"] = (f"Unsupported extension '{ext}'. "
                            "Copy-paste content or convert the file first.")
    except zipfile.BadZipFile:
        info["kind"] = "error"
        info["error"] = "File looks corrupted (bad zip container)."
    except Exception as e:
        info["kind"] = "error"
        info["error"] = f"{type(e).__name__}: {e}"

    text = info.get("text") or ""
    if isinstance(text, str):
        info["chars"] = len(text)
        if len(text) > max_chars:
            info["text"] = text[:max_chars // 2] + "\n...\n[truncated]\n...\n" + text[-max_chars // 2:]
    return info


def _looks_like_text(p: Path) -> bool:
    try:
        chunk = p.read_bytes()[:2048]
    except Exception:
        return False
    if b"\x00" in chunk:
        return False
    return True


def summarize_for_prompt(path: str) -> str:
    """Compact text summary the agent sees as a tool result."""
    info = analyze(path)
    lines: List[str] = [f"File: {info.get('name')} ({info.get('bytes', '?')} bytes)"]
    kind = info.get("kind")
    if kind == "error":
        return f"ERROR: {info.get('error')}"
    if kind == "csv":
        lines.append(f"CSV with {info['row_count']} rows, columns: {', '.join(info['columns'])}")
        for row in info.get("sample", [])[:10]:
            lines.append("  " + " | ".join(str(c) for c in row))
    elif kind == "xlsx":
        lines.append(f"Workbook, {info.get('sheets', 0)} sheet(s)")
        for sheet, rows in (info.get("data") or {}).items():
            lines.append(f"[{sheet}]")
            for row in rows[:15]:
                lines.append("  " + " | ".join(str(c) for c in row))
    elif kind == "image":
        lines.append(f"Image {info.get('format')} {info.get('width')}x{info.get('height')}")
        if info.get("note"):
            lines.append(info["note"])
    elif kind == "pdf":
        if info.get("note"):
            lines.append(info["note"])
        lines.append(f"Pages: {info.get('pages', '?')}")
        lines.append((info.get("text") or "")[:6000])
    elif info.get("text"):
        lines.append(f"Type: {kind}")
        lines.append(info["text"][:12000])
    else:
        lines.append(info.get("note", ""))
    return "\n".join(lines).strip()
