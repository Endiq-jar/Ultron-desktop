"""FileSystemManager - complete file & folder management (Part 6).

create/read/edit/rename/move/copy/search/delete/mkdir/zip/unzip/metadata
for TXT, MD, JSON, Python, JS, HTML, CSS, PDF, DOCX, XLSX, ZIP.

Safety: deletes and moves of existing files require ``confirm=True``;
overwrites are refused unless ``overwrite=True`` (and then a ``.bak`` is
written first); paths are resolved so nothing escapes into system dirs
without the system-writes setting.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, slugify, udata_path

TEXT_EXTS = {".txt", ".md", ".markdown", ".py", ".js", ".ts", ".jsx",
             ".html", ".htm", ".css", ".json", ".jsonl", ".yaml", ".yml",
             ".toml", ".ini", ".cfg", ".conf", ".csv", ".tsv", ".sh",
             ".bat", ".ps1", ".sql", ".xml", ".env", ".gitignore", ".rst"}
BINARY_SAFE_EXTS = TEXT_EXTS | {".pdf", ".docx", ".xlsx", ".png", ".jpg",
                                ".jpeg", ".gif", ".webp", ".zip", ".pptx",
                                ".exe", ".dll", ".bin", ".mp3", ".mp4"}


class FileSystemManager:
    """All operations return dicts: {ok, ...} / {ok: False, error}."""

    # ------------------------------------------------------------ helpers
    def _resolve(self, path: str) -> Path:
        p = Path(str(path)).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        return p

    def _blocked_write(self, p: Path) -> Optional[str]:
        from ultroncli.core.tools import _guard_path
        return _guard_path(str(p), for_write=True)

    def _exists(self, path: str) -> Path:
        return self._resolve(path)

    # ------------------------------------------------------------- create
    def create_file(self, path: str, content: str = "",
                    overwrite: bool = False) -> Dict[str, Any]:
        p = self._resolve(path)
        blocked = self._blocked_write(p)
        if blocked:
            return {"ok": False, "error": blocked}
        if p.exists() and not overwrite:
            return {"ok": False, "error":
                    f"{p} already exists (pass overwrite=true to replace; "
                    f"a .bak backup is written first)"}
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            try:
                shutil.copy2(p, str(p) + ".bak")
            except Exception:
                pass
        p.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(p), "bytes": len(content.encode())}

    def read_file(self, path: str, max_chars: int = 60000) -> Dict[str, Any]:
        p = self._resolve(path)
        if not p.is_file():
            return {"ok": False, "error": f"File not found: {p}"}
        ext = p.suffix.lower()
        if ext not in BINARY_SAFE_EXTS:
            return {"ok": False, "error":
                    f"Unsupported text extension '{ext}'. "
                    f"Use read_document for PDF/DOCX/XLSX or copy content."}
        try:
            data = p.read_bytes()
        except Exception as e:
            return {"ok": False, "error": str(e)}
        text = None
        for enc in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except Exception:
                continue
        if text is None:
            text = data.decode("utf-8", "replace")
        truncated = len(text) > max_chars
        if truncated:
            text = text[: max_chars // 2] + "\n...\n[truncated]\n...\n" + \
                text[-max_chars // 2:]
        return {"ok": True, "path": str(p), "chars": len(text),
                "truncated": truncated, "content": text}

    def edit_file(self, path: str, old: str = "", new: str = "",
                  append: str = "", overwrite: bool = True) -> Dict[str, Any]:
        """Edit via exact replacement, or append. Refuses silent clobber
        unless overwrite=True (default for edits, .bak written first)."""
        p = self._resolve(path)
        if not p.is_file():
            return {"ok": False, "error": f"File not found: {p}"}
        blocked = self._blocked_write(p)
        if blocked:
            return {"ok": False, "error": blocked}
        try:
            original = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return {"ok": False, "error": str(e)}
        if append:
            updated = original + append
        elif old:
            if old not in original:
                return {"ok": False, "error":
                        "old text not found in file (exact match required)"}
            if original.count(old) > 1 and not overwrite:
                return {"ok": False, "error":
                        "old text matches multiple places - provide more "
                        "context or overwrite=true"}
            updated = original.replace(old, new, 1)
        else:
            return {"ok": False, "error": "provide old/new or append"}
        try:
            shutil.copy2(p, str(p) + ".bak")
        except Exception:
            pass
        p.write_text(updated, encoding="utf-8")
        return {"ok": True, "path": str(p),
                "changed": len(updated) - len(original)}

    def rename(self, path: str, new_name: str,
               confirm: bool = False) -> Dict[str, Any]:
        p = self._resolve(path)
        if not p.exists():
            return {"ok": False, "error": f"Not found: {p}"}
        target = p.parent / new_name
        if target.exists():
            return {"ok": False, "error": f"Target exists: {target}"}
        if not confirm:
            return self._need_approval("pc_file_rename", str(p), str(target))
        try:
            p.rename(target)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "from": str(p), "to": str(target)}

    def move(self, path: str, dest: str,
             confirm: bool = False) -> Dict[str, Any]:
        p = self._resolve(path)
        d = self._resolve(dest)
        if not p.exists():
            return {"ok": False, "error": f"Not found: {p}"}
        if d.is_dir():
            target = d / p.name
        else:
            target = d
        if target.exists():
            return {"ok": False, "error": f"Target exists: {target}"}
        if not confirm:
            return self._need_approval("pc_file_move", str(p), str(target))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(target))
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "from": str(p), "to": str(target)}

    def copy(self, path: str, dest: str) -> Dict[str, Any]:
        p = self._resolve(path)
        d = self._resolve(dest)
        if not p.exists():
            return {"ok": False, "error": f"Not found: {p}"}
        target = d / p.name if d.is_dir() else d
        if target.exists():
            return {"ok": False, "error":
                    f"Target exists: {target} (delete or rename first)"}
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if p.is_dir():
                shutil.copytree(str(p), str(target))
            else:
                shutil.copy2(str(p), str(target))
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "from": str(p), "to": str(target)}

    def delete(self, path: str, confirm: bool = False,
               recursive: bool = False) -> Dict[str, Any]:
        p = self._resolve(path)
        if not p.exists():
            return {"ok": False, "error": f"Not found: {p}"}
        # refuse system locations regardless of confirm
        blocked = self._blocked_write(p)
        if blocked:
            return {"ok": False, "error": blocked}
        if not confirm:
            return self._need_approval(
                "pc_file_delete", str(p),
                f"{'directory (recursive)' if p.is_dir() else 'file'}")
        try:
            if p.is_dir():
                if recursive:
                    shutil.rmtree(str(p))
                else:
                    p.rmdir()  # only empty dirs without recursive
            else:
                p.unlink()
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "deleted": str(p), "recursive": recursive}

    def mkdir(self, path: str) -> Dict[str, Any]:
        p = self._resolve(path)
        blocked = self._blocked_write(p / "x")
        if blocked:
            return {"ok": False, "error": blocked}
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(p)}

    # -------------------------------------------------------------- search
    def search(self, query: str, root: str = "",
               kind: str = "name", limit: int = 50) -> Dict[str, Any]:
        """kind: name (glob) | content (grep text files) | ext (.py etc)."""
        base = self._resolve(root) if root else Path.cwd()
        if not base.is_dir():
            return {"ok": False, "error": f"Not a directory: {base}"}
        hits: List[Dict[str, Any]] = []
        q = query.lower()
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv",
                     ".mypy_cache", ".pytest_cache"}
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for fname in files:
                fp = Path(dirpath) / fname
                matched = False
                snippet = ""
                try:
                    if kind == "name":
                        matched = q in fname.lower()
                    elif kind == "ext":
                        matched = fp.suffix.lower() == (query if
                                                        query.startswith(".")
                                                        else "." + query).lower()
                    elif kind == "content":
                        if fp.suffix.lower() in TEXT_EXTS and fp.stat().st_size < 2_000_000:
                            text = fp.read_text(encoding="utf-8",
                                                errors="ignore")
                            idx = text.lower().find(q)
                            if idx >= 0:
                                matched = True
                                snippet = text[max(0, idx - 60):idx + 120] \
                                    .replace("\n", " ")
                except (OSError, UnicodeError):
                    continue
                if matched:
                    try:
                        size = fp.stat().st_size
                    except OSError:
                        size = 0
                    hits.append({"path": str(fp), "size": size,
                                 "snippet": snippet})
                    if len(hits) >= limit:
                        return {"ok": True, "root": str(base),
                                "hits": hits, "truncated": True}
        return {"ok": True, "root": str(base), "hits": hits,
                "truncated": False}

    # --------------------------------------------------------------- arch
    def zip_paths(self, paths: List[str], out: str) -> Dict[str, Any]:
        out_p = self._resolve(out)
        if not str(out_p).endswith(".zip"):
            out_p = Path(str(out_p) + ".zip")
        if out_p.exists():
            return {"ok": False, "error": f"Archive exists: {out_p}"}
        out_p.parent.mkdir(parents=True, exist_ok=True)
        added = 0
        try:
            with zipfile.ZipFile(out_p, "w", zipfile.ZIP_DEFLATED) as zf:
                for raw in paths:
                    src = self._resolve(raw)
                    if not src.exists():
                        return {"ok": False, "error": f"Not found: {src}"}
                    if src.is_dir():
                        for f in src.rglob("*"):
                            if f.is_file():
                                zf.write(f, f.relative_to(src.parent))
                                added += 1
                    else:
                        zf.write(src, src.name)
                        added += 1
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "archive": str(out_p), "entries": added,
                "bytes": out_p.stat().st_size}

    def unzip(self, archive: str, dest: str = "") -> Dict[str, Any]:
        a = self._resolve(archive)
        if not a.is_file():
            return {"ok": False, "error": f"Not found: {a}"}
        d = self._resolve(dest) if dest else a.parent / a.stem
        # zip-slip protection
        d.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(a) as zf:
                names = zf.namelist()
                for n in names:
                    target = (d / n).resolve()
                    if not str(target).startswith(str(d.resolve())):
                        return {"ok": False, "error":
                                f"Blocked unsafe entry in archive: {n}"}
                zf.extractall(d)
        except zipfile.BadZipFile:
            return {"ok": False, "error": "Not a valid ZIP archive"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "dest": str(d), "entries": len(names)}

    # ------------------------------------------------------------- meta
    def metadata(self, path: str) -> Dict[str, Any]:
        p = self._resolve(path)
        if not p.exists():
            return {"ok": False, "error": f"Not found: {p}"}
        try:
            st = p.stat()
        except OSError as e:
            return {"ok": False, "error": str(e)}
        info: Dict[str, Any] = {
            "ok": True, "path": str(p), "name": p.name,
            "type": "directory" if p.is_dir() else "file",
            "ext": p.suffix.lower(), "bytes": st.st_size,
            "created": time.strftime("%Y-%m-%d %H:%M:%S",
                                     time.localtime(st.st_ctime)),
            "modified": time.strftime("%Y-%m-%d %H:%M:%S",
                                      time.localtime(st.st_mtime)),
            "readable": os.access(p, os.R_OK),
            "writable": os.access(p, os.W_OK),
        }
        if p.is_file() and p.suffix.lower() in TEXT_EXTS:
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
                info["lines"] = len(text.splitlines())
                info["words"] = len(text.split())
            except Exception:
                pass
        if p.is_dir():
            try:
                info["children"] = sum(1 for _ in p.iterdir())
            except OSError:
                pass
        return info

    def organize(self, folder: str, confirm: bool = False) -> Dict[str, Any]:
        """Sort a messy folder into category subfolders (level 2 - it
        moves files). Returns a plan when confirm=False."""
        base = self._resolve(folder)
        if not base.is_dir():
            return {"ok": False, "error": f"Not a directory: {base}"}
        categories = {
            "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"},
            "Documents": {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx",
                          ".txt", ".md", ".rtf"},
            "Code": {".py", ".js", ".ts", ".jsx", ".html", ".css", ".json",
                     ".java", ".c", ".cpp", ".go", ".rs"},
            "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
            "Media": {".mp3", ".wav", ".mp4", ".mkv", ".avi", ".mov"},
        }
        plan: List[Dict[str, str]] = []
        for item in sorted(base.iterdir()):
            if not item.is_file() or item.name.startswith("."):
                continue
            cat = next((c for c, exts in categories.items()
                        if item.suffix.lower() in exts), "Other")
            plan.append({"file": item.name, "dest": cat})
        if not confirm:
            return {"ok": True, "planned": len(plan), "plan": plan,
                    "message": "Dry run - confirm=true to move files."}
        moved = []
        for step in plan:
            dest_dir = base / step["dest"]
            dest_dir.mkdir(exist_ok=True)
            src = base / step["file"]
            target = dest_dir / step["file"]
            if target.exists():
                target = dest_dir / (slugify(Path(step["file"]).stem) +
                                     "-" + str(int(time.time())) +
                                     Path(step["file"]).suffix)
            try:
                src.rename(target)
                moved.append(step["file"])
            except Exception:
                continue
        return {"ok": True, "moved": len(moved), "files": moved}

    # ------------------------------------------------------- approval ref
    @staticmethod
    def _need_approval(action: str, *detail: str) -> Dict[str, Any]:
        return {"ok": False, "needs_approval": True, "action": action,
                "error": (f"Approval required for {action}: "
                          + " -> ".join(detail) +
                          ". Ask the user, then re-run with confirm=true.")}
