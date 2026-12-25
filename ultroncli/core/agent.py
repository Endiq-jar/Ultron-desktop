"""The UltronCLI agent loop.

ReAct-style: stream model output -> execute tool calls -> feed results back
-> repeat until the model finishes (max_iterations guard). Emits typed
events so both the web UI (SSE) and the CLI can render progress.

Also runs the self-learning hooks:
  * mid-run nudge to persist knowledge (once, when nothing was saved yet)
  * post-run reflection -> skills / memory (best effort, in background)
"""

from __future__ import annotations

import json
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

from ultroncli.config import get_config, log_line, udata_path
from ultroncli.core import prompts, providers, tools
from ultroncli.skills import learner
from ultroncli.skills.store import SkillStore

Emit = Callable[[Dict[str, Any]], None]

# per-chat cancellation events so the UI Stop button works
_cancel_events: Dict[str, threading.Event] = {}


def cancel_run(run_key: str) -> None:
    ev = _cancel_events.get(run_key)
    if ev:
        ev.set()


def _last_user_text(messages: Optional[List[Dict[str, Any]]]) -> str:
    """The most recent user message as plain text ('' when there is none)."""
    for msg in reversed(messages or []):
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):          # multimodal parts
            return " ".join(
                str(part.get("text", "")) for part in content
                if isinstance(part, dict) and part.get("type") in (None, "text"))
    return ""


class Agent:
    def __init__(self, cfg: Optional[Dict[str, Any]] = None,
                 provider: Optional[str] = None):
        self.cfg = cfg or get_config()
        # provider explicitly pinned by the user (CLI --provider / UI) ->
        # manual routing (no failover). Otherwise the IntelligentRouter
        # picks providers per task and failover stays active.
        self.provider_explicit = bool(provider)
        self.provider = provider or providers.active_provider_name(self.cfg)
        self.max_iter = int(self.cfg.get("agent", {}).get("max_iterations", 25))
        self.max_tokens = int(self.cfg.get("agent", {}).get("max_tokens", 8192))

    # -- system prompt -----------------------------------------------------
    def system_message(self,
                       messages: Optional[List[Dict[str, Any]]] = None) -> Dict[str, str]:
        store = SkillStore()
        learn = self.cfg.get("learning", {})
        # 100+ skills ship with the app: put the ones that match this
        # request first so the prompt slice holds the useful ones
        context = _last_user_text(messages)
        skills_index = store.index_lines(context) \
            if learn.get("enabled", True) else []
        from ultroncli.memory import memory_digest
        mem = memory_digest(int(learn.get("max_facts_in_prompt", 25))) \
            if learn.get("enabled", True) else []
        return {"role": "system", "content": prompts.build_system_prompt(
            self.cfg, skills_index, mem, provider_name=self.provider)}

    # -- main loop ----------------------------------------------------------
    def run(self, messages: List[Dict[str, Any]],
            emit: Optional[Emit] = None,
            run_key: str = "") -> Dict[str, Any]:
        """Run the agent over `messages` (mutated in place). Returns result."""
        emit = emit or (lambda e: None)
        cancel = _cancel_events.get(run_key)
        learn_cfg = self.cfg.get("learning", {})
        nudged = False

        history: List[Dict[str, Any]] = [self.system_message(messages)] + list(messages)
        final_text = ""
        iterations = 0

        try:
            for iteration in range(1, self.max_iter + 1):
                iterations = iteration
                if cancel and cancel.is_set():
                    emit({"type": "error", "message": "Stopped by user."})
                    return {"ok": False, "cancelled": True, "text": final_text,
                            "iterations": iterations}

                emit({"type": "iter", "n": iteration})
                tool_calls: List[Dict[str, Any]] = []
                buffer: List[str] = []
                error: Optional[str] = None
                msg_sig = ""

                events = providers.chat_stream(
                    history, tools=tools.tool_schemas(), cfg=self.cfg,
                    provider=self.provider if self.provider_explicit else "",
                    max_tokens=self.max_tokens)
                for ev in events:
                    if cancel and cancel.is_set():
                        emit({"type": "error", "message": "Stopped by user."})
                        return {"ok": False, "cancelled": True,
                                "text": "".join(buffer),
                                "iterations": iterations}
                    if ev.get("type") == "delta":
                        buffer.append(ev["text"])
                        emit(ev)
                    elif ev.get("type") == "end":
                        tool_calls = ev.get("tool_calls") or []
                        msg_sig = str(ev.get("thought_signature") or "")
                        if ev.get("provider") or ev.get("model"):
                            emit({"type": "route_done",
                                  "provider": ev.get("provider", ""),
                                  "model": ev.get("model", ""),
                                  "latency_ms": ev.get("latency_ms", 0),
                                  "attempts": ev.get("attempts", [])})
                    elif ev.get("type") == "error":
                        error = ev.get("message", "provider error")
                    else:
                        # route / failover / usage / nudge events pass through
                        emit(ev)

                if error:
                    emit({"type": "error", "message": error})
                    log_line("logs", "agent.log",
                             f"{time.strftime('%F %T')} provider error: {error}")
                    return {"ok": False, "error": error,
                            "text": "".join(buffer),
                            "iterations": iterations}

                text = "".join(buffer)
                assistant: Dict[str, Any] = {"role": "assistant", "content": text or None}
                if tool_calls:
                    assistant["tool_calls"] = tool_calls
                if msg_sig:
                    # Gemini thought signature at message level too -
                    # the replay round needs it to avoid HTTP 400
                    assistant["thought_signature"] = msg_sig
                history.append(assistant)

                if not tool_calls:
                    final_text = text
                    break

                # ---- execute tools ------------------------------------------------
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        args = {}
                    emit({"type": "tool", "id": tc.get("id", ""), "name": name,
                          "args": _safe_args(args)})
                    if cancel and cancel.is_set():
                        break
                    result = tools.execute(name, args)
                    emit({"type": "tool_result", "id": tc.get("id", ""),
                          "name": name, "ok": not str(result).startswith("ERROR"),
                          "preview": str(result)[:300]})
                    history.append({"role": "tool",
                                    "tool_call_id": tc.get("id", ""),
                                    "content": result})

                # ---- learning nudge (once per run) --------------------------------
                if (learn_cfg.get("enabled") and learn_cfg.get("nudge")
                        and not nudged and iteration >= 3
                        and learner.should_nudge(history)):
                    nudged = True
                    history.append({"role": "system",
                                    "content": prompts.nudge_message()})
                    emit({"type": "nudge"})
            else:
                emit({"type": "error",
                      "message": f"Reached max iterations ({self.max_iter})."})

        except Exception as e:  # never crash the conversation
            log_line("logs", "agent.log",
                     f"{time.strftime('%F %T')} crash: "
                     f"{traceback.format_exc()[-2000:]}")
            emit({"type": "error", "message": f"{type(e).__name__}: {e}"})
            return {"ok": False, "error": str(e), "text": final_text,
                    "iterations": iterations}

        # return the updated conversation (without the system message)
        result = {"ok": True, "text": final_text, "iterations": iterations,
                  "messages": history[1:]}
        emit({"type": "done", "text": final_text, "iterations": iterations,
              "learning": self._reflect_async(history[1:])})
        return result

    # -- post-run reflection ------------------------------------------------
    def _reflect_async(self, messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Kick off reflection; return immediately with status (non-blocking
        for the first 'done' event is not needed - we run it inline but
        guarded, typically < a few seconds)."""
        learn = self.cfg.get("learning", {})
        if not (learn.get("enabled") and learn.get("reflect")):
            return {"enabled": False}
        # only reflect when real work happened
        used_tools = any(m.get("tool_calls") for m in messages
                         if m.get("role") == "assistant")
        if not used_tools and len(str(messages)) < 400:
            return {"enabled": True, "skipped": "no substantial work"}
        try:
            r = learner.reflect(messages, provider=self.provider)
            return {"enabled": True, **r}
        except Exception as e:
            log_line("logs", "learning.log", f"reflect crashed: {e}")
            return {"enabled": True, "error": str(e)}


def _safe_args(args: Dict[str, Any], limit: int = 400) -> Dict[str, Any]:
    """Compact args for UI display (no multi-KB file contents in the chip)."""
    out = {}
    for k, v in (args or {}).items():
        s = json.dumps(v) if not isinstance(v, str) else v
        if len(s) > limit:
            s = s[:limit] + "…"
        out[k] = s
    return out


# --------------------------------------------------------------------------
# Chat persistence (UData/chats/<id>.json)
# --------------------------------------------------------------------------

def chats_dir():
    return udata_path("chats")


def list_chats() -> List[Dict[str, Any]]:
    out = []
    d = chats_dir()
    for p in sorted(d.glob("*.json"), reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            out.append({
                "id": data.get("id", p.stem),
                "title": data.get("title", "Untitled"),
                "updated": data.get("updated", ""),
                "created": data.get("created", ""),
                "messages": len(data.get("messages", [])),
            })
        except Exception:
            continue
    out.sort(key=lambda c: c.get("updated", ""), reverse=True)
    return out


def load_chat(chat_id: str) -> Optional[Dict[str, Any]]:
    p = chats_dir() / f"{chat_id}.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_chat(chat_id: str, messages: List[Dict[str, Any]],
              title: str = "") -> None:
    from ultroncli.config import now_stamp, write_json
    data = load_chat(chat_id) or {"id": chat_id, "created": now_stamp()}
    data["messages"] = messages
    data["updated"] = now_stamp()
    if title:
        data["title"] = title
    elif not data.get("title"):
        first = next((m for m in messages if m.get("role") == "user"), None)
        if first and isinstance(first.get("content"), str):
            data["title"] = first["content"].strip()[:60]
    write_json(chats_dir() / f"{chat_id}.json", data)


def delete_chat(chat_id: str) -> bool:
    p = chats_dir() / f"{chat_id}.json"
    if p.is_file():
        p.unlink()
        return True
    return False
