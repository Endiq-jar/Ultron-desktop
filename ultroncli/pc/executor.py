"""ActionExecutor + ActionVerifier - execute plans and verify results
(Part 11).

  * topological step execution with dependency handling
  * permission check per step (level >= require_approval_level pauses for
    approval via UData/cache/approvals.json - the UI or CLI user approves)
  * per-step verification (tool ok + verify hint executed when possible)
  * retry policy (configurable, default 2 attempts per step)
  * error recovery: failed non-critical steps are marked and execution
    continues when safe; critical failures abort
  * cancellation (emergency stop / cancel flag)
  * progress reporting + execution history (UData/system/tasks/*.json)
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

from ultroncli.config import get_config, read_json, udata_path, write_json
from ultroncli.pc.history import ActionHistory
from ultroncli.pc.permissions import (LEVEL2_APPROVAL, PermissionManager,
                                      get_permissions)
from ultroncli.pc.planner import TaskPlan, TaskPlanner

Emit = Callable[[Dict[str, Any]], None]

DEFAULT_RETRIES = 2


class ApprovalHub:
    """Pending approvals shared between executor, server and UI."""

    def __init__(self):
        self.path = udata_path("cache", "approvals.json")

    def _load(self) -> Dict[str, Any]:
        return read_json(self.path, {"pending": {}}) or {"pending": {}}

    def _save(self, data: Dict[str, Any]) -> None:
        write_json(self.path, data)

    def request(self, task_id: str, step_id: str, action: str,
                detail: str) -> str:
        data = self._load()
        approval_id = f"appr-{int(time.time() * 1000)}"
        data["pending"][approval_id] = {
            "id": approval_id, "task_id": task_id, "step_id": step_id,
            "action": action, "detail": detail[:400],
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "state": "pending"}
        self._save(data)
        return approval_id

    def decide(self, approval_id: str, approve: bool) -> Dict[str, Any]:
        data = self._load()
        entry = data["pending"].pop(approval_id, None)
        if not entry:
            return {"ok": False, "error": "approval not found"}
        entry["state"] = "approved" if approve else "denied"
        data.setdefault("resolved", {})[approval_id] = entry
        # keep resolved list small
        resolved = list(data.get("resolved", {}).items())[-50:]
        data["resolved"] = dict(resolved)
        self._save(data)
        return {"ok": True, "entry": entry}

    def pending(self) -> List[Dict[str, Any]]:
        return list((self._load().get("pending") or {}).values())

    def wait_for(self, approval_id: str, timeout: float = 300.0,
                 poll: float = 1.0) -> Optional[bool]:
        """Block until the user decides (server UI or CLI). None = timeout."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            data = self._load()
            if approval_id in (data.get("pending") or {}):
                time.sleep(poll)
                continue
            resolved = (data.get("resolved") or {}).get(approval_id)
            if resolved:
                return resolved.get("state") == "approved"
            return None
        return None


class ActionVerifier:
    """Verify a step actually worked - never claim success blindly."""

    def verify(self, step: Dict[str, Any], result: Dict[str, Any]
               ) -> Dict[str, Any]:
        if not isinstance(result, dict):
            return {"ok": False, "reason": "non-dict tool result"}
        if result.get("needs_approval"):
            return {"ok": False, "approval": True,
                    "reason": "awaiting approval"}
        if result.get("ok") is False or str(result.get("error", "")).startswith(
                ("ERROR", "BLOCKED")):
            return {"ok": False,
                    "reason": str(result.get("error", "tool failed"))[:300]}
        hint = str(step.get("verify", "")).lower()
        # concrete post-checks for common verify hints
        if "file exists" in hint or "exists" in hint:
            path = (step.get("args") or {}).get("path", "")
            if path and not _path_exists(path):
                return {"ok": False,
                        "reason": f"verify failed: {path} does not exist"}
        if "listing returned" in hint and not result.get("ok"):
            return {"ok": False, "reason": "listing empty/failed"}
        if "ok" in hint and result.get("ok") is False:
            return {"ok": False, "reason": "tool reported failure"}
        return {"ok": True, "reason": "verified"}

    @staticmethod
    def extra_check(step: Dict[str, Any], emit: Emit) -> Dict[str, Any]:
        """Run a follow-up read-back when the step defines one."""
        action = step.get("action", "")
        args = step.get("args") or {}
        if action in ("pc_file_create", "write_file", "pc_file_edit",
                      "pc_file_rename") and args.get("path"):
            from ultroncli.core import tools
            r = tools.execute("pc_file", {"op": "meta",
                                          "path": args["path"]})
            return {"ok": '"ok": true' in r.lower(), "detail": r[:300]}
        return {"ok": True, "detail": ""}


def _tool_exists(name: str) -> bool:
    from ultroncli.core import tools
    return any(t.name == name for t in tools.TOOLS)


def _path_exists(path: str) -> bool:
    from pathlib import Path
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.exists()


class ActionExecutor:
    def __init__(self, planner: Optional[TaskPlanner] = None,
                 emit: Optional[Emit] = None):
        self.planner = planner or TaskPlanner()
        self.emit = emit or (lambda e: None)
        self.perms: PermissionManager = get_permissions()
        self.verifier = ActionVerifier()
        self.approvals = ApprovalHub()
        self.history = ActionHistory()
        self.retries = DEFAULT_RETRIES

    # ------------------------------------------------------------- run
    def run(self, plan_id: str, auto_approve: bool = False,
            approval_timeout: float = 300.0) -> Dict[str, Any]:
        plan = self.planner.load(plan_id)
        if not plan:
            return {"ok": False, "error": f"plan not found: {plan_id}"}
        if plan.status in ("done", "cancelled"):
            return {"ok": plan.status == "done",
                    "error": f"plan already {plan.status}"}

        plan.status = "running"
        self.planner.save(plan)
        self.emit({"type": "task_start", "task_id": plan.id,
                   "goal": plan.goal, "total": len(plan.steps)})
        t0 = time.time()

        while True:
            # cancellation / emergency stop
            if self.perms.emergency_stop:
                plan.status = "cancelled"
                self.planner.save(plan)
                self.emit({"type": "task_cancelled", "task_id": plan.id,
                           "reason": "emergency stop"})
                return {"ok": False, "cancelled": True,
                        "progress": plan.progress()}

            step = plan.next_step()
            if step is None:
                break
            sid = str(step.get("id"))
            plan.step_states[sid] = "running"
            self.planner.save(plan)
            self.emit({"type": "step_start", "task_id": plan.id,
                       "step": sid, "description": step.get("description"),
                       "action": step.get("action")})

            outcome = self._run_step(plan, step, auto_approve,
                                     approval_timeout)
            plan.step_states[sid] = outcome["state"]
            plan.results[sid] = outcome["result_text"]
            self.planner.save(plan)
            self.emit({"type": "step_end", "task_id": plan.id, "step": sid,
                       "state": outcome["state"],
                       "ok": outcome["state"] == "done",
                       "detail": outcome["result_text"][:300]})

            if outcome["state"] == "failed" and outcome.get("abort"):
                plan.status = "failed"
                self.planner.save(plan)
                self.emit({"type": "task_failed", "task_id": plan.id,
                           "step": sid,
                           "error": outcome["result_text"][:300]})
                return {"ok": False, "error": outcome["result_text"][:300],
                        "progress": plan.progress()}
            if outcome["state"] == "approval":
                # user denied or timed out -> mark skipped, continue if safe
                plan.step_states[sid] = "skipped"
                self.planner.save(plan)

        plan.status = "done" if plan.all_done() else "failed"
        self.planner.save(plan)
        summary = plan.progress()
        summary.update({
            "ok": plan.status == "done",
            "status": plan.status,
            "duration_s": round(time.time() - t0, 1),
            "task_id": plan.id,
        })
        self.history.record("task_run", {"task_id": plan.id,
                                         "goal": plan.goal[:100]},
                            "auto" if plan.status == "done" else "partial",
                            f"{summary['done']}/{summary['total']} steps",
                            plan.status == "done", source="executor",
                            task_id=plan.id,
                            duration_ms=int((time.time() - t0) * 1000))
        self.emit({"type": "task_done", **summary})
        return summary

    # -------------------------------------------------------- one step
    def _run_step(self, plan: TaskPlan, step: Dict[str, Any],
                  auto_approve: bool, approval_timeout: float
                  ) -> Dict[str, Any]:
        from ultroncli.core import tools
        action = str(step.get("action", ""))
        args = dict(step.get("args") or {})
        risk = int(step.get("risk_level", 1))
        confirm = bool(args.pop("confirm", False))

        # permission gate
        decision = self.perms.check(action, confirmed=confirm or auto_approve,
                                    args=args)
        if decision.verdict == "deny":
            self.history.record(action, args, "deny", decision.reason, False,
                                task_id=plan.id)
            return {"state": "skipped", "result_text":
                    f"DENIED: {decision.reason}", "abort": False}
        if decision.verdict == "need_approval":
            approval_id = self.approvals.request(
                plan.id, str(step.get("id")), action,
                f"{step.get('description')} ({json.dumps(args)[:200]})")
            self.emit({"type": "approval_required", "task_id": plan.id,
                       "step": str(step.get("id")), "approval_id": approval_id,
                       "action": action,
                       "detail": str(step.get("description"))})
            decided = self.approvals.wait_for(approval_id,
                                              timeout=approval_timeout,
                                              poll=0.2)
            if decided is True:
                confirm = True
            else:
                reason = ("approval denied" if decided is False
                          else "approval timed out")
                self.history.record(action, args, "need_approval", reason,
                                    False, task_id=plan.id)
                return {"state": "approval", "result_text": reason,
                        "abort": False}

        # execute with retries
        last_result: Dict[str, Any] = {}
        for attempt in range(1, self.retries + 1):
            if self.perms.emergency_stop:
                return {"state": "failed", "result_text": "emergency stop",
                        "abort": True}
            t0 = time.time()
            exec_args = dict(args)
            if confirm:
                exec_args["confirm"] = True
            from ultroncli.pc.tools import resolve_tool
            tool_name, tool_args = resolve_tool(action, exec_args)
            result = tools.execute(tool_name, tool_args)
            parsed = _as_dict(result)
            duration = int((time.time() - t0) * 1000)
            last_result = parsed if isinstance(parsed, dict) else \
                {"ok": not str(result).startswith("ERROR"),
                 "raw": str(result)}

            v = self.verifier.verify(step, last_result)
            ok = bool(v.get("ok"))
            self.history.record(action, args,
                                "approved" if confirm else "auto",
                                str(result)[:300], ok, task_id=plan.id,
                                duration_ms=duration)
            if ok:
                # extra read-back verification when applicable
                extra = ActionVerifier.extra_check(step, self.emit)
                text = str(result)[:1500]
                if not extra.get("ok"):
                    if attempt < self.retries:
                        continue
                    return {"state": "failed",
                            "result_text": f"verify failed: "
                                           f"{extra.get('detail', '')}",
                            "abort": False}
                return {"state": "done", "result_text": text}
            if attempt < self.retries:
                time.sleep(0.4 * attempt)
                continue
            break

        # final failure: abort only if step is a hard dependency producer
        abort = bool(step.get("critical"))
        return {"state": "failed",
                "result_text": str(last_result.get("error") or
                                   last_result.get("raw") or
                                   "step failed after retries")[:500],
                "abort": abort}


def _as_dict(result: str) -> Dict[str, Any]:
    if isinstance(result, dict):
        return result
    try:
        data = json.loads(result)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"ok": not str(result).startswith("ERROR"),
            "raw": str(result)[:500]}


# ------------------------------------------------------------------ CLI/UI
def pending_approvals() -> List[Dict[str, Any]]:
    return ApprovalHub().pending()


def decide_approval(approval_id: str, approve: bool) -> Dict[str, Any]:
    return ApprovalHub().decide(approval_id, approve)
