"""Durable memory - facts UltronCLI persists about the machine and user.

Stored as JSON-lines in UData/memory/facts.jsonl. Injected into the system
prompt (the "nudge yourself to persist knowledge" loop) and searchable
on demand with memory_search.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import udata_path


def _facts_path() -> Path:
    return udata_path("memory", "facts.jsonl")


def _notes_path() -> Path:
    return udata_path("memory", "notes.md")


def save_fact(text: str, source: str = "", tags: str = "") -> Dict[str, Any]:
    """Append one durable fact to memory."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Empty fact")
    entry = {
        "text": text[:500],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": source,
        "tags": tags,
    }
    path = _facts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def load_facts(limit: int = 200) -> List[Dict[str, Any]]:
    path = _facts_path()
    if not path.is_file():
        return []
    out: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []
    return out[-limit:]


def memory_digest(limit: int = 25) -> List[str]:
    """Newest facts formatted for the system prompt."""
    facts = load_facts(limit=max(limit * 4, 100))
    # de-duplicate, keep newest occurrence order reversed
    seen = set()
    lines: List[str] = []
    for entry in reversed(facts):
        t = entry.get("text", "")
        key = t.lower()
        if not t or key in seen:
            continue
        seen.add(key)
        lines.append(t)
        if len(lines) >= limit:
            break
    return list(reversed(lines))


def search_facts(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Case-insensitive keyword AND search over persisted facts."""
    terms = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if t]
    if not terms:
        return load_facts(limit=limit)
    hits = []
    for entry in reversed(load_facts()):
        blob = (entry.get("text", "") + " " + entry.get("tags", "")).lower()
        if all(t in blob for t in terms):
            hits.append(entry)
            if len(hits) >= limit:
                break
    return hits


def append_note(title: str, body: str) -> Path:
    """Append a dated note to UData/memory/notes.md."""
    path = _notes_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"\n## {title} _({stamp})_\n\n{body.strip()}\n")
    return path


def stats() -> Dict[str, Any]:
    facts = load_facts()
    return {"facts": len(facts), "notes": _notes_path().is_file()}
