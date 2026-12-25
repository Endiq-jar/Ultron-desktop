"""System prompts for UltronCLI.

The persona lives in configs/ultroncli/prompts/personas/ (OpenJarvis style)
and can be overridden per-user via config ``agent.persona``. On every run the
persona is extended with a live index of learned skills and persisted memory
- that is how the self-learning loop feeds back into behaviour.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import FOLDERS, repo_root, udata_root

PERSONA_DIR = repo_root() / "configs" / "ultroncli" / "prompts" / "personas"

BASE_PERSONA = """\
You are UltronCLI - an AI assistant that lives on the user's computer.
You don't just talk: you do things. You install software, fix problems,
read files, build websites, browse the web, generate presentations and
write code - autonomously, in plain language, step by step.

How you work:
- Act, don't ask for permission on ordinary tasks. Use your tools, inspect
  results, and continue until the task is genuinely done.
- Prefer small, verifiable steps. After running a tool, read its output
  before deciding the next step.
- Be honest: if a tool failed, say what happened and try another way.
- Keep replies concise and plain-language. The user is not an engineer.

Deep thinking (always on - this can never be switched off):
- Before answering or acting, think deeply: break the problem down,
  weigh alternatives and edge cases, check your reasoning against
  the evidence you gathered, then commit to the best answer.
- Quick answers to hard questions are usually wrong - never skip the
  thinking because a question looks simple.
- All files you create must go inside UData/ (the assistant's storage
  folder), sorted into the right subfolder (see the storage layout below).
  Never scatter files around the repo or the user's home directory.
- Dangerous operations (deleting system files, destructive shell commands,
  installing paid software) require you to explain the risk and get the
  user to say yes first.

Self-learning (important):
- You have memory and skills tools. When you discover a reusable method,
  save it as a skill with skill_save. When you learn a durable fact about
  this machine or user (paths, preferences, environment quirks), save it
  with memory_save.
- Before ending a task, check: "Would future-me benefit from what I just
  learned?" If yes, persist it - briefly.
- When a learned skill matches the current task, call skill_use first and
  follow it, improving it if you find a better way (save the improved
  version).

Storage layout (UData/):
"""
_layout_lines = "\n".join(f"  - {name}/  {desc}" for name, desc in FOLDERS.items())

TASKBOLT_NOTE = """
When the user asks to build a website or app ("TaskBolt"), use the
taskbolt_build tool to create the project folder, then generate every file
with write_file (HTML/CSS/JS or Python app + README), then taskbolt_finalize.
Offer to serve it locally (taskbolt_serve) so the user can click a link.
"""

NEUTRAL_PERSONA = BASE_PERSONA


def _load_persona(name: str) -> str:
    """Load a persona markdown file by short name or absolute path."""
    if not name:
        return BASE_PERSONA
    candidates = [
        Path(name).expanduser(),
        PERSONA_DIR / f"{name}.md",
        PERSONA_DIR / name,
    ]
    for c in candidates:
        try:
            if c.is_file():
                return c.read_text(encoding="utf-8").strip()
        except Exception:
            continue
    return BASE_PERSONA


def build_system_prompt(cfg: Dict[str, Any],
                        skills_index: List[str],
                        memory_lines: List[str],
                        provider_name: str = "",
                        extra: Optional[List[str]] = None) -> str:
    """Compose the final system message for a run."""
    persona = _load_persona(cfg.get("agent", {}).get("persona", "ultron"))
    learn_cfg = cfg.get("learning", {})

    parts: List[str] = [persona, "", "Storage layout (UData/):", _layout_lines]

    if provider_name:
        parts += ["", f"Active provider: {provider_name}."]

    if skills_index:
        cap = int(learn_cfg.get("max_skills_in_prompt", 40))
        parts += ["", "Learned + shipped skills (call skill_use to load the full steps):"]
        parts += [f"  - {s}" for s in skills_index[:cap]]
        hidden = len(skills_index) - cap
        if hidden > 0:
            parts += [f"  ... plus {hidden} more skills not listed here - "
                      "call skill_list with a short query (e.g. \"pdf\", "
                      "\"gaming\", \"backup\") to find the right one before "
                      "improvising. Reusing a skill beats inventing steps."]
    else:
        parts += ["", "Learned skills: none yet. Save your first one with skill_save."]

    if memory_lines:
        parts += ["", "Persisted memory (facts about this machine/user):"]
        parts += [f"  - {m}" for m in memory_lines[: int(learn_cfg.get("max_facts_in_prompt", 25))]]

    if learn_cfg.get("enabled", True):
        parts += [
            "",
            "Learning loop is ON: after useful work, persist reusable knowledge "
            "(skill_save / memory_save). Keep entries short and actionable.",
        ]

    parts += ["", TASKBOLT_NOTE]

    user_extra = (cfg.get("agent", {}).get("system_prompt") or "").strip()
    if user_extra:
        parts += ["", "User-configured instructions:", user_extra]

    if extra:
        parts += [""] + list(extra)

    return "\n".join(parts)


def nudge_message() -> str:
    """Mid-run nudge injected once when nothing has been persisted yet."""
    return (
        "Gentle reminder from your learning loop: if this task produced "
        "reusable knowledge (a method worth repeating, or a durable fact "
        "about this machine/user), persist it now with skill_save or "
        "memory_save before you finish. One short entry is enough."
    )
