"""ActionHistory - every executed action is recorded (Part 12).

JSONL at UData/logs/actions.jsonl with secret redaction; queried by the
PC Control UI and by ``task_history``.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from ultroncli.config import udata_path


class ActionHistory:
    def __init__(self, path: Optional[str] = None):
        self.path = (path or str(udata_path("logs", "actions.jsonl")))

    def record(self, action: str, args: Dict[str, Any], verdict: str,
               result: str = "", ok: bool = True, source: str = "agent",
               task_id: str = "", duration_ms: int = 0) -> Dict[str, Any]:
        from ultroncli.security import redact
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "epoch": time.time(),
            "action": action,
            "args": _clip_args(args),
            "verdict": verdict,
            "ok": ok,
            "result": redact(str(result))[:500],
            "source": source,
            "task_id": task_id,
            "duration_ms": duration_ms,
        }
        try:
            import os
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return entry

    def tail(self, limit: int = 50, action_prefix: str = "",
             ok_only: bool = False) -> List[Dict[str, Any]]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                lines = fh.readlines()
        except FileNotFoundError:
            return []
        out: List[Dict[str, Any]] = []
        for line in reversed(lines):
            try:
                e = json.loads(line)
            except Exception:
                continue
            if action_prefix and not str(e.get("action", "")).startswith(
                    action_prefix):
                continue
            if ok_only and not e.get("ok"):
                continue
            out.append(e)
            if len(out) >= limit:
                break
        return out

    def stats(self) -> Dict[str, Any]:
        entries = self.tail(limit=100000)
        by_action: Dict[str, int] = {}
        failures = 0
        for e in entries:
            by_action[e.get("action", "?")] = by_action.get(
                e.get("action", "?"), 0) + 1
            if not e.get("ok"):
                failures += 1
        return {"total": len(entries), "failures": failures,
                "by_action": dict(sorted(by_action.items(),
                                         key=lambda kv: -kv[1])[:20])}


def _clip_args(args: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for k, v in (args or {}).items():
        s = v if isinstance(v, (int, float, bool)) or v is None else str(v)
        if isinstance(s, str) and len(s) > 300:
            s = s[:300] + "…"
        out[k] = s
    return out
