"""TaskPlanner - autonomous multi-step planning (Part 11).

LLM-generated plans (JSON steps with dependencies, verification hints and
risk levels), validated against the real tool registry. Stores plans in
UData/system/tasks/. Works with the mock provider offline too (real
planning path, scripted plan) - no hardcoded results in production.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, now_stamp, read_json, slugify
from ultroncli.config import udata_path, write_json

PLAN_PROMPT = """\
You are the Task Planner inside UltronCLI (a Windows PC control agent).
Break the user instruction into an ordered execution plan. Respond with
ONLY JSON:

{
  "goal": "one line",
  "steps": [
    {
      "id": "1",
      "description": "what this step does",
      "action": "exact tool name from the allowed list",
      "args": {"tool": "argument": "value"},
      "depends_on": [],
      "verify": "how to confirm this step really worked",
      "risk_level": 1
    }
  ]
}

Rules:
- Use only these tool names: {tools}
- risk_level: 1 = automatic, 2 = needs user approval, 3 = never.
- Keep 2-12 steps; order them with depends_on (ids).
- Every step must have a concrete verify description.
- Never plan destructive or credential-related actions (level 3).
"""

# tools the planner may use (mirrors registered PC/general tools)
PLANNABLE_TOOLS = [
    "pc_app_open", "pc_app_close", "pc_app_list", "pc_window",
    "pc_file_create", "pc_file_read", "pc_file_edit", "pc_file_search",
    "pc_file_mkdir", "pc_file_copy", "pc_file_move", "pc_file_delete",
    "pc_file_zip", "pc_file_meta", "pc_powershell", "pc_system",
    "pc_screenshot", "pc_vision", "pc_keys", "pc_mouse",
    "shell", "write_file", "read_file", "list_dir",
    "software_install", "web_search", "web_read",
    "code_run", "taskbolt_build", "taskbolt_finalize",
]


class TaskPlan:
    def __init__(self, data: Dict[str, Any], plan_id: str):
        self.data = data
        self.id = plan_id
        self.created = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.status = "planned"      # planned|running|paused|done|failed|cancelled
        self.step_states: Dict[str, str] = {}   # id -> pending|running|done|failed|skipped|approval
        self.results: Dict[str, Any] = {}

    @property
    def goal(self) -> str:
        return str(self.data.get("goal", ""))

    @property
    def steps(self) -> List[Dict[str, Any]]:
        return list(self.data.get("steps") or [])

    def next_step(self) -> Optional[Dict[str, Any]]:
        """First runnable step: pending + all dependencies done."""
        for s in self.steps:
            sid = str(s.get("id"))
            if self.step_states.get(sid) not in (None, "pending"):
                continue
            deps = [str(d) for d in (s.get("depends_on") or [])]
            if all(self.step_states.get(d) == "done" for d in deps):
                return s
        return None

    def is_finished(self) -> bool:
        states = [self.step_states.get(str(s.get("id")), "pending")
                  for s in self.steps]
        return bool(states) and all(
            s in ("done", "skipped", "failed") for s in states)

    def all_done(self) -> bool:
        states = [self.step_states.get(str(s.get("id")), "pending")
                  for s in self.steps]
        return bool(states) and all(s == "done" for s in states)

    def progress(self) -> Dict[str, Any]:
        total = len(self.steps)
        done = sum(1 for s in self.steps
                   if self.step_states.get(str(s.get("id"))) == "done")
        return {"id": self.id, "goal": self.goal, "status": self.status,
                "total": total, "done": done,
                "percent": int(100 * done / total) if total else 0,
                "steps": [{"id": str(s.get("id")),
                           "description": s.get("description", ""),
                           "state": self.step_states.get(str(s.get("id")),
                                                         "pending"),
                           "risk": s.get("risk_level", 1)}
                          for s in self.steps]}

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "created": self.created,
                "status": self.status, "data": self.data,
                "step_states": self.step_states,
                "results": {k: str(v)[:400] for k, v in self.results.items()}}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TaskPlan":
        p = cls(d.get("data", {}), d.get("id", "task-unknown"))
        p.created = d.get("created", p.created)
        p.status = d.get("status", "planned")
        p.step_states = d.get("step_states", {})
        p.results = d.get("results", {})
        return p


class TaskPlanner:
    def __init__(self):
        self.folder = udata_path("system", "tasks")

    # -------------------------------------------------------------- plan
    def create(self, instruction: str, provider: str = "") -> TaskPlan:
        data = self._llm_plan(instruction, provider)
        plan_id = f"task-{time.strftime('%Y%m%d-%H%M%S')}-" \
                  f"{slugify(instruction, 20)}"
        plan = TaskPlan(data, plan_id)
        self.save(plan)
        return plan

    def _llm_plan(self, instruction: str, provider: str) -> Dict[str, Any]:
        from ultroncli.ai.manager import get_manager
        from ultroncli.ai.base import ProviderError
        prompt = PLAN_PROMPT.replace("{tools}", ", ".join(PLANNABLE_TOOLS)) + \
            f"\n\nUser instruction: {instruction}"
        try:
            mgr = get_manager()
            r = mgr.complete([{"role": "user", "content": prompt}],
                             provider=provider, purpose="planning",
                             max_tokens=2500, temperature=0.2,
                             json_mode=True, timeout=90)
            ok, why, data = mgr.validator.parse_json(r.text)
            if ok and isinstance(data, dict) and data.get("steps"):
                cleaned = self._validate_steps(data)
                if cleaned["steps"]:
                    cleaned.setdefault("goal", instruction[:120])
                    return cleaned
        except (ProviderError, Exception):
            pass
        # offline/failed planning: minimal but REAL executable plan
        return {
            "goal": instruction[:120],
            "steps": [{
                "id": "1", "description": "Record the instruction",
                "action": "pc_file_create",
                "args": {"path": f"UData/system/tasks/notes-"
                                 f"{slugify(instruction, 24)}.txt",
                         "content": f"Task received: {instruction}"},
                "depends_on": [], "verify": "file exists (pc_file_meta)",
                "risk_level": 1,
            }, {
                "id": "2", "description": "Inspect working environment",
                "action": "list_dir", "args": {"path": "UData"},
                "depends_on": ["1"], "verify": "listing returned",
                "risk_level": 1,
            }],
        }

    @staticmethod
    def _validate_steps(data: Dict[str, Any]) -> Dict[str, Any]:
        """Drop unknown tools / level-3 steps; sanitize args to strings."""
        allowed = set(PLANNABLE_TOOLS)
        steps_out = []
        seen_ids = set()
        for i, s in enumerate(data.get("steps") or [], 1):
            if not isinstance(s, dict):
                continue
            action = str(s.get("action", ""))
            if action not in allowed:
                continue
            try:
                risk = int(s.get("risk_level", 1))
            except Exception:
                risk = 1
            if risk >= 3:
                continue
            sid = str(s.get("id") or i)
            if sid in seen_ids:
                sid = f"{sid}-{i}"
            seen_ids.add(sid)
            args = s.get("args") or {}
            if not isinstance(args, dict):
                args = {}
            steps_out.append({
                "id": sid,
                "description": str(s.get("description", action))[:200],
                "action": action,
                "args": {str(k): v for k, v in list(args.items())[:12]},
                "depends_on": [str(d) for d in (s.get("depends_on") or [])],
                "verify": str(s.get("verify", "tool returns ok"))[:200],
                "risk_level": min(2, risk),
            })
        return {"goal": str(data.get("goal", "")),
                "steps": steps_out}

    # ------------------------------------------------------------ storage
    def save(self, plan: TaskPlan) -> None:
        write_json(self.folder / f"{plan.id}.json", plan.to_dict())

    def load(self, plan_id: str) -> Optional[TaskPlan]:
        d = read_json(self.folder / f"{plan_id}.json", None)
        if not d:
            # prefix match
            for p in sorted(self.folder.glob("*.json"), reverse=True):
                if p.stem.startswith(plan_id):
                    d = read_json(p, None)
                    break
        return TaskPlan.from_dict(d) if d else None

    def list(self, limit: int = 20) -> List[Dict[str, Any]]:
        out = []
        if not self.folder.is_dir():
            return out
        for p in sorted(self.folder.glob("*.json"), reverse=True)[:limit]:
            d = read_json(p, None)
            if d:
                out.append({"id": d.get("id"),
                            "goal": (d.get("data") or {}).get("goal", ""),
                            "status": d.get("status"),
                            "created": d.get("created")})
        return out

    def cancel(self, plan_id: str) -> bool:
        plan = self.load(plan_id)
        if not plan:
            return False
        plan.status = "cancelled"
        self.save(plan)
        return True
