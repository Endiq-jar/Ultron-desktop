"""Skill store - UltronCLI's self-learning skill files.

Skills are markdown files with a YAML-ish frontmatter block, stored in
UData/skills/. They are created from experience (see learner.py), indexed
into the system prompt, and improved/used during later runs.

File format (UData/skills/<id>.md):

    ---
    id: skill-20261219-101530-clean-temp
    name: Clean Windows temp junk
    description: Remove temp files safely on Windows...
    trigger: slow pc, free disk space, junk files
    created: 2026-12-19T10:15:30
    updated: 2026-12-19T10:15:30
    version: 1
    uses: 0
    successes: 0
    tags: system, windows
    ---

    ## Steps
    1. ...

    ## Notes
    ...
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import read_json, slugify, udata_path, write_json

# skills shipped with the product (committed to the repo / bundled into
# the exe) - fresh installs already know them, no learning required
BUNDLED_DIR = Path(__file__).resolve().parent / "bundled"


@dataclass
class Skill:
    id: str
    name: str
    description: str
    trigger: str = ""
    created: str = ""
    updated: str = ""
    version: int = 1
    uses: int = 0
    successes: int = 0
    tags: str = ""
    body: str = ""
    path: Optional[Path] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "trigger": self.trigger, "created": self.created, "updated": self.updated,
            "version": self.version, "uses": self.uses, "successes": self.successes,
            "tags": self.tags, "body": self.body,
        }


def _parse_frontmatter(text: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    body = text
    if text.startswith("---"):
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
        if m:
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = m.group(2)
    return {"meta": meta, "body": body}


def _render_frontmatter(sk: Skill) -> str:
    return (
        "---\n"
        f"id: {sk.id}\n"
        f"name: {sk.name}\n"
        f"description: {sk.description}\n"
        f"trigger: {sk.trigger}\n"
        f"created: {sk.created}\n"
        f"updated: {sk.updated}\n"
        f"version: {sk.version}\n"
        f"uses: {sk.uses}\n"
        f"successes: {sk.successes}\n"
        f"tags: {sk.tags}\n"
        "---\n\n"
        f"{sk.body.strip()}\n"
    )


def _as_int(v: Any, default: int = 0) -> int:
    try:
        return int(str(v).strip() or default)
    except Exception:
        return default


# Words that carry no signal when matching a request to a skill.
_STOPWORDS = {
    "the", "and", "for", "with", "you", "your", "this", "that", "these",
    "those", "are", "was", "were", "not", "all", "any", "can", "use",
    "used", "using", "from", "how", "why", "what", "when", "who", "get",
    "set", "its", "has", "have", "had", "but", "out", "off", "one", "two",
    "into", "over", "then", "than", "them", "they", "will", "would",
    "could", "should", "about", "please", "need", "want", "make", "made",
    "just", "like", "some", "more", "most", "very", "also", "may", "per",
    "new", "old", "own", "our", "his", "her", "their", "there", "here",
    "now", "see", "way", "help", "give", "tell", "let", "via", "too",
}


def _keywords(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) >= 3 and w not in _STOPWORDS]


def _skill_score(sk: "Skill", words: List[str]) -> int:
    """Weighted keyword hit count: name beats trigger beats description."""
    name = sk.name.lower()
    trigger = sk.trigger.lower()
    desc = f"{sk.description} {sk.tags}".lower()
    points = 0
    for word in words:
        if word in name:
            points += 3
        elif word in trigger:
            points += 2
        elif word in desc:
            points += 1
    return points


class SkillStore:
    """Load / save / index skills under UData/skills/.

    Bundled skills shipped in ``ultroncli/skills/bundled/`` load
    automatically alongside the local ones; a local file with the same
    id overrides the bundled copy (that is how users customize or
    retire a shipped skill without editing the install).
    """

    def __init__(self, folder: Optional[Path] = None,
                 bundled: Optional[Path] = None):
        self.folder = folder or udata_path("skills")
        self.bundled = Path(bundled) if bundled is not None else BUNDLED_DIR

    def _path(self, skill_id: str) -> Path:
        return self.folder / f"{skill_id}.md"

    @staticmethod
    def _skill_from_file(p: Path) -> Optional[Skill]:
        try:
            raw = p.read_text(encoding="utf-8")
            parsed = _parse_frontmatter(raw)
            meta = parsed["meta"]
            return Skill(
                id=meta.get("id", p.stem),
                name=meta.get("name", p.stem),
                description=meta.get("description", ""),
                trigger=meta.get("trigger", ""),
                created=meta.get("created", ""),
                updated=meta.get("updated", ""),
                version=_as_int(meta.get("version"), 1),
                uses=_as_int(meta.get("uses")),
                successes=_as_int(meta.get("successes")),
                tags=meta.get("tags", ""),
                body=parsed["body"],
                path=p,
            )
        except Exception:
            return None

    def _bundled_skills(self) -> List[Skill]:
        out: List[Skill] = []
        if not self.bundled.is_dir():
            return out
        for p in sorted(self.bundled.glob("*.md")):
            try:
                # only real skill files (frontmatter first) - a README
                # or doc in the folder must not become a skill
                if not p.read_text(encoding="utf-8").lstrip().startswith("---"):
                    continue
                sk = self._skill_from_file(p)
                if sk and sk.id:
                    out.append(sk)
            except Exception:
                continue
        return out

    def load_all(self) -> List[Skill]:
        merged: Dict[str, Skill] = {}
        order: List[str] = []
        # bundled first, local UData files override the same id
        for sk in self._bundled_skills() + self._scan(self.folder):
            if sk.id not in merged:
                order.append(sk.id)
            merged[sk.id] = sk
        return [merged[i] for i in order]

    @classmethod
    def _scan(cls, folder: Path) -> List[Skill]:
        out: List[Skill] = []
        if not folder.is_dir():
            return out
        for p in sorted(folder.glob("*.md")):
            sk = cls._skill_from_file(p)
            if sk:
                out.append(sk)
        return out

    def get(self, skill_id: str) -> Optional[Skill]:
        for sk in self.load_all():
            if sk.id == skill_id or sk.id.endswith(skill_id) or sk.name.lower() == skill_id.lower():
                return sk
        # direct filename match
        p = self._path(skill_id)
        if p.is_file():
            return self.load_all()[0] if False else self._load_path(p)
        return None

    def _load_path(self, p: Path) -> Optional[Skill]:
        raw = p.read_text(encoding="utf-8")
        parsed = _parse_frontmatter(raw)
        meta = parsed["meta"]
        return Skill(
            id=meta.get("id", p.stem), name=meta.get("name", p.stem),
            description=meta.get("description", ""), trigger=meta.get("trigger", ""),
            created=meta.get("created", ""), updated=meta.get("updated", ""),
            version=_as_int(meta.get("version"), 1), uses=_as_int(meta.get("uses")),
            successes=_as_int(meta.get("successes")), tags=meta.get("tags", ""),
            body=parsed["body"], path=p,
        )

    def save(self, sk: Skill) -> Path:
        if not sk.created:
            sk.created = time.strftime("%Y-%m-%dT%H:%M:%S")
        sk.updated = time.strftime("%Y-%m-%dT%H:%M:%S")
        if not sk.id:
            sk.id = f"skill-{time.strftime('%Y%m%d-%H%M%S')}-{slugify(sk.name, 24)}"
        path = self._path(sk.id)
        path.write_text(_render_frontmatter(sk), encoding="utf-8")
        sk.path = path
        return path

    def delete(self, skill_id: str) -> bool:
        """Remove the LOCAL copy of a skill.

        Only UData files are ever deleted - bundled skills ship with
        the product (repo / read-only install dir) and a bundled-only
        skill cannot be forgotten, only overridden by saving a local
        file with the same id.
        """
        sk = self.get(skill_id)
        if not sk:
            return False
        p = self._path(sk.id)
        if p.is_file():
            p.unlink()
            return True
        return False

    def index_lines(self, context: str = "",
                    limit: Optional[int] = None) -> List[str]:
        """Compact lines for the system prompt.

        An install ships 100+ skills but only a slice fits in a prompt, so
        when ``context`` (what the user just asked) is given, the skills
        whose name/triggers/tags/description overlap it come first. Ties
        keep a stable name order, and without a context the order is
        unchanged.
        """
        skills = self.load_all()
        words = _keywords(context)
        if words:
            skills = sorted(skills,
                            key=lambda s: (-_skill_score(s, words),
                                           s.name.lower()))
        lines = []
        for sk in skills:
            trig = f" | triggers: {sk.trigger}" if sk.trigger else ""
            lines.append(f"{sk.name} (v{sk.version}, uses {sk.uses}) - {sk.description}{trig}")
        return lines[:limit] if limit else lines

    def search(self, query: str, limit: int = 25) -> List[Skill]:
        """Keyword search over name, triggers, description and tags."""
        words = _keywords(query)
        if not words:
            words = [w for w in re.findall(r"[a-z0-9]{2,}", (query or "").lower())]
        if not words:
            return []
        ranked = sorted(((_skill_score(sk, words), sk) for sk in self.load_all()),
                        key=lambda pair: (-pair[0], pair[1].name.lower()))
        return [sk for points, sk in ranked if points > 0][:limit]

    def record_use(self, skill_id: str, success: bool) -> None:
        sk = self.get(skill_id)
        if not sk:
            return
        sk.uses += 1
        if success:
            sk.successes += 1
        self.save(sk)

    def find_similar(self, name: str, description: str = "") -> Optional[Skill]:
        """Fuzzy-find a skill this new one would improve instead of duplicate."""
        tokens = set(re.findall(r"[a-z0-9]+", (name + " " + description).lower()))
        best, best_score = None, 0.0
        for sk in self.load_all():
            other = set(re.findall(r"[a-z0-9]+", (sk.name + " " + sk.description).lower()))
            if not tokens or not other:
                continue
            score = len(tokens & other) / len(tokens | other)
            if score > best_score:
                best, best_score = sk, score
        if best is not None and best_score >= 0.5:
            return best
        return None

    def stats(self) -> Dict[str, Any]:
        skills = self.load_all()
        return {
            "count": len(skills),
            "total_uses": sum(s.uses for s in skills),
            "total_successes": sum(s.successes for s in skills),
        }
