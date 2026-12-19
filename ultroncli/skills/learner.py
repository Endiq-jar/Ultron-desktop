"""The self-learning loop.

After each completed task UltronCLI reflects on what happened and, using
the same provider, extracts:

  * reusable skills  -> UData/skills/*.md   (created or improved)
  * durable facts    -> UData/memory/facts.jsonl

Reflection is best-effort: any failure is logged to UData/logs/learning.log
and never breaks the main conversation.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, log_line, slugify
from ultroncli.memory import save_fact
from ultroncli.skills.store import Skill, SkillStore

REFLECT_PROMPT = """\
You are the learning module of UltronCLI, an AI assistant running on a user's
computer. A task just finished. Extract reusable knowledge from it.

Respond with ONLY a JSON object (no markdown fences) of this exact shape:
{
  "skills": [
    {
      "name": "short imperative title",
      "description": "one line: what it does and when to use it",
      "trigger": "comma separated phrases that should trigger it",
      "steps": ["step 1", "step 2"],
      "tags": "comma,tags"
    }
  ],
  "facts": ["durable fact about this machine/user/environment"],
  "summary": "one sentence: what was learned"
}

Rules:
- At most 2 skills and 3 facts. Quality over quantity.
- Only extract genuinely reusable methods (not one-off trivia).
- Facts must be durable (paths, OS quirks, preferences, installed tools).
- If nothing worth persisting, return empty arrays.
- Skills must be concrete enough to follow without the original conversation.
"""


def _truncate_conversation(messages: List[Dict[str, Any]], max_chars: int = 6000) -> str:
    lines: List[str] = []
    for m in messages:
        role = m.get("role", "?")
        content = m.get("content") or ""
        if isinstance(content, list):
            content = " ".join(
                p.get("text", "") for p in content if isinstance(p, dict)
            )
        content = str(content).strip()
        if not content:
            if role == "assistant" and m.get("tool_calls"):
                names = [tc["function"]["name"] for tc in m["tool_calls"]]
                lines.append(f"assistant used tools: {', '.join(names)}")
            continue
        lines.append(f"{role}: {content[:1200]}")
    blob = "\n".join(lines)
    if len(blob) > max_chars:
        blob = blob[:max_chars // 2] + "\n...\n" + blob[-max_chars // 2:]
    return blob


def _extract_json(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M)
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def reflect(messages: List[Dict[str, Any]],
            chat_id: str = "",
            outcome: str = "ok",
            provider: Optional[str] = None) -> Dict[str, Any]:
    """Run one reflection pass. Returns {skills:[...], facts:[...], summary}."""
    cfg = get_config()
    learn = cfg.get("learning", {})
    if not learn.get("enabled", True) or not learn.get("reflect", True):
        return {"skills": [], "facts": [], "summary": "learning disabled"}

    from ultroncli.core.providers import chat_once  # deferred: avoids cycles

    user = (
        f"{REFLECT_PROMPT}\n\nConversation transcript:\n"
        f"{_truncate_conversation(messages)}\n\nOutcome: {outcome}"
    )
    try:
        raw = chat_once(
            [{"role": "user", "content": user}],
            cfg=cfg, provider=provider, max_tokens=1200, temperature=0.2,
            json_mode=True,
        )
        data = _extract_json(raw)
    except Exception as e:
        log_line("logs", "learning.log",
                 f"{time.strftime('%Y-%m-%d %H:%M:%S')} reflect failed: {e}")
        return {"skills": [], "facts": [], "summary": f"reflect error: {e}"}

    store = SkillStore()
    saved_skills: List[str] = []
    for s in (data.get("skills") or [])[:2]:
        if not isinstance(s, dict) or not s.get("name"):
            continue
        try:
            saved_skills.append(_persist_skill(store, s, chat_id))
        except Exception as e:
            log_line("logs", "learning.log", f"skill save failed: {e}")

    saved_facts: List[str] = []
    for f in (data.get("facts") or [])[:3]:
        if not isinstance(f, str) or not f.strip():
            continue
        try:
            save_fact(f.strip(), source=chat_id or "reflect")
            saved_facts.append(f.strip())
        except Exception:
            pass

    result = {
        "skills": saved_skills,
        "facts": saved_facts,
        "summary": str(data.get("summary", ""))[:300],
    }
    log_line("logs", "learning.log",
             f"{time.strftime('%Y-%m-%d %H:%M:%S')} reflect ok: "
             f"skills={len(saved_skills)} facts={len(saved_facts)} "
             f"summary={result['summary']}")
    return result


def _persist_skill(store: SkillStore, data: Dict[str, Any], chat_id: str) -> str:
    name = str(data.get("name", "")).strip()[:80]
    description = str(data.get("description", "")).strip()[:300]
    if not name:
        raise ValueError("skill without name")

    steps = [str(s) for s in (data.get("steps") or []) if str(s).strip()][:20]
    tags = str(data.get("tags") or "")
    trigger = str(data.get("trigger") or "")

    body_parts = ["## Steps"]
    body_parts += [f"{i}. {s}" for i, s in enumerate(steps, 1)] or ["1. (see description)"]
    if chat_id:
        body_parts += ["", "## Origin", f"- learned from chat `{chat_id}`"]
    body = "\n".join(body_parts)

    existing = store.find_similar(name, description)
    if existing:
        # improve the existing skill instead of duplicating it
        existing.version += 1
        existing.description = description or existing.description
        existing.trigger = ", ".join(dict.fromkeys(
            [t.strip() for t in (existing.trigger + "," + trigger).split(",") if t.strip()]
        ))[:300]
        if steps:
            have = existing.body.lower()
            new_steps = [s for s in steps if s.lower() not in have]
            if new_steps:
                existing.body = existing.body.rstrip() + "\n" + "\n".join(
                    f"{n}. {s}" for n, s in
                    enumerate(new_steps, len(existing.body.splitlines()) + 1)
                )
        if tags:
            existing.tags = ", ".join(dict.fromkeys(
                [t.strip() for t in (existing.tags + "," + tags).split(",") if t.strip()]
            ))[:200]
        store.save(existing)
        return f"{existing.name} (improved -> v{existing.version})"

    sk = Skill(
        id=f"skill-{time.strftime('%Y%m%d-%H%M%S')}-{slugify(name, 24)}",
        name=name,
        description=description or name,
        trigger=trigger,
        tags=tags,
        body=body,
    )
    store.save(sk)
    return sk.name


def should_nudge(messages: List[Dict[str, Any]]) -> bool:
    """True when the run has done real work but persisted nothing yet."""
    tool_names = set()
    for m in messages:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                tool_names.add(tc.get("function", {}).get("name", ""))
    if not tool_names:
        return False
    persisted = tool_names & {"skill_save", "memory_save", "skill_use"}
    return not persisted
