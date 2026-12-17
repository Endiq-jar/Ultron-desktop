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
