"""Offline mock provider - deterministic scripted replies for tests and
``ULTRON_MOCK=1``. Never contacts the network; never used by default."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterator, List, Optional

from ultroncli.ai.base import (CAP_STREAM, CAP_TOOLS, CompletionResult,
                               ProviderBase, Usage)

try:
    from ultroncli.config import udata_path
except Exception:  # pragma: no cover
    def udata_path(*a, **k):  # type: ignore
        from pathlib import Path
        return Path("/tmp") / (a[-1] if a else "udata")


class MockProvider(ProviderBase):
    name = "mock"
    label = "Mock (offline testing)"
    default_base_url = ""
    default_model = "mock-1"
    capabilities = {CAP_TOOLS, CAP_STREAM}

    # ------------------------------------------------------------------ chat
    def chat(self, messages, tools=None, model=None, max_tokens=4096,
             temperature=0.4, json_mode=False, timeout=120.0) -> CompletionResult:
        t0 = time.time()
        text, tool_calls = _reply(messages, tools, json_mode)
        return CompletionResult(
            text=text, provider="mock", model="mock-1",
            tool_calls=tool_calls, finish="tool_calls" if tool_calls else "stop",
            usage=Usage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            latency_ms=int((time.time() - t0) * 1000),
        )

    # ---------------------------------------------------------------- stream
    def stream(self, messages, tools=None, model=None, max_tokens=4096,
               temperature=0.4, timeout=180.0) -> Iterator[Dict[str, Any]]:
        text, tool_calls = _reply(messages, tools, False)
        # deep thinking is always on - even the offline mock shows its
        # (scripted) thought process so the UI path stays exercised
        yield {"type": "reasoning",
               "text": "Mock deep thinking: reading the request, "
                       "picking the scripted reply, checking the "
                       "tool contract before answering."}
        if text:
            half = max(1, len(text) // 2)
            yield {"type": "delta", "text": text[:half]}
            yield {"type": "delta", "text": text[half:]}
        yield {"type": "end", "finish": "tool_calls" if tool_calls else "stop",
               "tool_calls": tool_calls,
               "usage": {"prompt_tokens": 10, "completion_tokens": 10,
                         "total_tokens": 20},
               "model": "mock-1", "provider": "mock"}

    def list_models(self, timeout: float = 15.0):
        return [{"id": "mock-1", "owned_by": "ultroncli"}]

    def health_check(self, timeout: float = 15.0) -> Dict[str, Any]:
        return {"ok": True, "provider": "mock", "latency_ms": 1, "error": ""}


def _reply(messages: List[Dict[str, Any]], tools, json_mode: bool):
    """Scripted multi-turn behaviour (same contract as the old mock):
    1st call -> list_dir, 2nd -> write_file, 3rd+ -> final answer."""
    if json_mode:
        blob = json.dumps(messages)
        if "risk_level" in blob:      # planner prompt -> give a real plan
            return (json.dumps({
                "steps": [
                    {"id": "1", "description": "Create project folder",
                     "action": "write_file",
                     "args": {"path": "UData/code/demo/hello.txt",
                              "content": "hello"},
                     "depends_on": [], "verify": "file exists",
                     "risk_level": 1},
                    {"id": "2", "description": "List result",
                     "action": "list_dir",
                     "args": {"path": "UData/code/demo"},
                     "depends_on": [], "verify": "listing returned",
                     "risk_level": 1},
                ]}), [])
        return (json.dumps({"skills": [], "facts": [],
                            "summary": "mock reflection"}), [])

    tool_results = [m for m in messages if m.get("role") == "tool"]
    has_write = any("note.txt" in str(m.get("content") or "")
                    for m in tool_results)
    names = {t["function"]["name"] for t in (tools or [])}

    if not tool_results and "list_dir" in names:
        from ultroncli.config import udata_path
        return "", [{
            "id": "call_mock_1", "type": "function",
            "function": {"name": "list_dir",
                         "arguments": json.dumps({"path": str(udata_path("_").parent)})},
        }]
    if not has_write and tool_results and "write_file" in names:
        from ultroncli.config import udata_path
        return "", [{
            "id": "call_mock_2", "type": "function",
            "function": {"name": "write_file", "arguments": json.dumps({
                "path": str(udata_path("cache", "note.txt")),
                "content": "written by mock provider",
            })},
        }]
    if tool_results:
        return ("Done. I listed the UData folder and wrote "
                "UData/cache/note.txt. Self-learning check: nothing durable "
                "to persist from this run."), []
    # planner-style JSON requests get a usable plan
    blob = json.dumps(messages)
    if "JSON" in blob and "steps" in blob:
        return (json.dumps({
            "steps": [
                {"id": "1", "description": "Create project folder",
                 "action": "write_file", "args": {"path": "UData/code/demo/hello.txt",
                                                  "content": "hello"},
                 "verify": "file exists", "risk_level": 1},
                {"id": "2", "description": "List result",
                 "action": "list_dir", "args": {"path": "UData/code/demo"},
                 "verify": "listing returned", "risk_level": 1},
            ]}), [])
    return ("Hello! I am UltronCLI (mock provider). Set a real API key in "
            "Settings to start doing things."), []
