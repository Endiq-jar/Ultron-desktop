from __future__ import annotations

import threading

import pytest

from ultron.agents import (
    Agent,
    AgentOrchestrator,
    AgentRegistry,
    TaskStatus,
    TaskStep,
    Tool,
)
from ultron.security import PermissionLevel


def test_orchestrator_runs_and_checkpoints_with_bounded_plan() -> None:
    registry = AgentRegistry()
    registry.register_agent(Agent("planning", lambda ctx, data: {"plan": data["goal"]}))
    checkpoints = []
    engine = AgentOrchestrator(registry, max_steps=2, checkpoint=lambda *args: checkpoints.append(args))
    result = engine.run([TaskStep("planning", {"goal": "summarize"})])
    assert result.status is TaskStatus.COMPLETED
    assert result.outputs == [{"plan": "summarize"}]
    assert result.completed_steps == len(checkpoints) == 1
    assert engine.run([TaskStep("planning", {}), TaskStep("planning", {}), TaskStep("planning", {})]).status is TaskStatus.BUDGET_EXCEEDED


def test_tool_capability_and_confirmation_gate_are_independent() -> None:
    calls = []
    registry = AgentRegistry()
    registry.register_tool(Tool("write", lambda text: calls.append(text), PermissionLevel.CONFIRMATION_REQUIRED))
    registry.register_agent(Agent("writer", lambda ctx, data: ctx.call_tool("write", text=data["text"]), frozenset({"write"})))
    engine = AgentOrchestrator(registry, authorize=lambda _tool, _args: False)
    denied = engine.run([TaskStep("writer", {"text": "no"})])
    assert denied.status is TaskStatus.FAILED
    assert calls == []
    engine.authorize = lambda _tool, _args: True
    allowed = engine.run([TaskStep("writer", {"text": "yes"})])
    assert allowed.status is TaskStatus.COMPLETED
    assert calls == ["yes"]


def test_agent_cannot_escalate_its_tool_allowlist() -> None:
    registry = AgentRegistry()
    registry.register_tool(Tool("safe", lambda: "ok"))
    registry.register_agent(Agent("restricted", lambda ctx, _: ctx.call_tool("safe"), frozenset()))
    result = AgentOrchestrator(registry).run([TaskStep("restricted", {})])
    assert result.status is TaskStatus.FAILED
    assert "not permitted" in result.error


def test_async_queue_is_bounded_and_cancellable() -> None:
    registry = AgentRegistry()
    entered, release = threading.Event(), threading.Event()

    def wait_for_cancel(ctx, _data):
        entered.set()
        while not ctx.cancel_event.is_set() and not release.wait(0.01):
            pass
        ctx.check_cancelled()

    registry.register_agent(Agent("worker", wait_for_cancel))
    engine = AgentOrchestrator(registry, max_workers=1, max_queued_tasks=0, max_duration_seconds=2)
    job = engine.submit([TaskStep("worker", {})])
    assert entered.wait(1)
    with pytest.raises(RuntimeError, match="queue is full"):
        engine.submit([TaskStep("worker", {})])
    job.cancel()
    assert job.future.result(timeout=1).status is TaskStatus.CANCELLED
    engine.close()


def test_specialists_are_discovered_only_for_registered_real_tools() -> None:
    from ultron.agents import register_specialists, specialist_for_tool

    registry = AgentRegistry()
    registry.register_tool(Tool("search_web", lambda query: query, tags=frozenset({"research", "browser"})))
    registry.register_tool(Tool("read_file", lambda path: path, tags=frozenset({"file"})))

    discovered = register_specialists(registry)

    assert set(discovered) >= {"research", "browser", "file"}
    assert "coding" not in discovered
    assert specialist_for_tool("search_web", discovered) == "research"
    assert specialist_for_tool("read_file", discovered) == "file"


def test_specialist_dispatch_uses_registered_tool_and_permission_gate() -> None:
    from ultron.agents import register_specialists

    calls = []
    registry = AgentRegistry()
    registry.register_tool(Tool(
        "write_note", lambda text: calls.append(text),
        PermissionLevel.CONFIRMATION_REQUIRED, tags=frozenset({"writing"}),
    ))
    specialists = register_specialists(registry)
    writer = next(name for name, names in specialists.items() if "write_note" in names)
    engine = AgentOrchestrator(registry, authorize=lambda _tool, _args: False)

    denied = engine.run([TaskStep(writer, {"tool_name": "write_note", "arguments": {"text": "blocked"}})])
    assert denied.status is TaskStatus.FAILED
    assert calls == []

    engine.authorize = lambda _tool, _args: True
    accepted = engine.run([TaskStep(writer, {"tool_name": "write_note", "arguments": {"text": "approved"}})])
    assert accepted.status is TaskStatus.COMPLETED
    assert calls == ["approved"]


def test_tool_health_checker_is_read_only() -> None:
    from ultron.agents import ToolHealthChecker

    calls = []
    registry = AgentRegistry()
    registry.register_tool(Tool("probe", lambda: calls.append("invoked")))
    registry.register_agent(Agent("checker", lambda _ctx, _data: None, frozenset({"probe"})))

    report = ToolHealthChecker().check(registry)

    assert report.healthy
    assert report.checked_tools == 1
    assert report.checked_agents == 1
    assert report.issues == ()
    assert calls == []


def test_specialist_cannot_call_another_roles_tool() -> None:
    from ultron.agents import register_specialists

    registry = AgentRegistry()
    registry.register_tool(Tool("search_web", lambda query: query, tags=frozenset({"research"})))
    registry.register_tool(Tool("read_file", lambda path: path, tags=frozenset({"file"})))
    register_specialists(registry)
    engine = AgentOrchestrator(registry)

    result = engine.run([TaskStep("research", {"tool_name": "read_file", "arguments": {"path": "private.txt"}})])

    assert result.status is TaskStatus.FAILED
    assert "not permitted" in result.error
