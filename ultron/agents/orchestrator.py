"""Bounded, synchronous agent orchestration with explicit tool authorization.

Agent handlers are trusted application code. They receive only the task context and
can reach host capabilities through ``AgentContext.call_tool``; model output itself
never authorizes a host action.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..security import PermissionLevel


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BUDGET_EXCEEDED = "budget_exceeded"


@dataclass(frozen=True)
class Tool:
    name: str
    handler: Callable[..., Any]
    permission: PermissionLevel = PermissionLevel.SAFE
    description: str = ""
    tags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Agent:
    name: str
    handler: Callable[[AgentContext, Mapping[str, Any]], Any]
    tool_names: frozenset[str] = frozenset()


@dataclass(frozen=True)
class TaskStep:
    agent: str
    input: Mapping[str, Any]
    label: str = ""


@dataclass
class TaskResult:
    task_id: str
    status: TaskStatus
    outputs: list[Any] = field(default_factory=list)
    completed_steps: int = 0
    error: str = ""
    elapsed_seconds: float = 0.0


class ToolAuthorizationError(PermissionError):
    """Raised when a capability is missing, denied, or not explicitly approved."""


@dataclass
class AgentContext:
    task_id: str
    shared: dict[str, Any]
    cancel_event: threading.Event
    _tools: Mapping[str, Tool]
    _allowed_tools: frozenset[str]
    _authorize: Callable[[Tool, Mapping[str, Any]], bool]
    _budget: int
    _calls: int = 0

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise InterruptedError("Task cancelled by user.")

    @property
    def tool_calls(self) -> int:
        return self._calls

    def call_tool(self, name: str, **arguments: Any) -> Any:
        self.check_cancelled()
        if name not in self._allowed_tools:
            raise ToolAuthorizationError(f"Agent is not permitted to use tool '{name}'.")
        tool = self._tools.get(name)
        if tool is None:
            raise ToolAuthorizationError(f"Tool '{name}' is not registered.")
        if tool.permission == PermissionLevel.DENIED:
            raise ToolAuthorizationError(f"Tool '{name}' is denied by policy.")
        if self._calls >= self._budget:
            raise RuntimeError("Task tool-call budget exceeded.")
        if tool.permission != PermissionLevel.SAFE and not self._authorize(tool, arguments):
            raise ToolAuthorizationError(f"Explicit approval was not granted for '{name}'.")
        self._calls += 1
        self.check_cancelled()
        return tool.handler(**arguments)


class AgentRegistry:
    """In-memory allowlisted registries; no dynamic imports or code execution."""

    def __init__(self) -> None:
        self._agents: dict[str, Agent] = {}
        self._tools: dict[str, Tool] = {}

    def register_tool(self, tool: Tool) -> None:
        key = tool.name.strip().lower()
        if not key or key in self._tools:
            raise ValueError("Tool name must be non-empty and unique.")
        self._tools[key] = tool

    def register_agent(self, agent: Agent) -> None:
        key = agent.name.strip().lower()
        if not key or key in self._agents:
            raise ValueError("Agent name must be non-empty and unique.")
        unknown = agent.tool_names.difference(self._tools)
        if unknown:
            raise ValueError(f"Agent references unregistered tools: {', '.join(sorted(unknown))}.")
        self._agents[key] = agent

    def agents(self) -> tuple[str, ...]:
        return tuple(sorted(self._agents))

    def tools(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def tool_specs(self) -> Mapping[str, Tool]:
        """Return a read-only snapshot of the registered tool descriptors."""
        from types import MappingProxyType

        return MappingProxyType(dict(self._tools))

    def get_agent(self, name: str) -> Agent:
        try:
            return self._agents[name.strip().lower()]
        except KeyError as exc:
            raise KeyError(f"Unknown agent: {name}") from exc


class AgentOrchestrator:
    """Run an explicit plan with strict step, call, and wall-clock limits."""

    def __init__(
        self,
        registry: AgentRegistry,
        *,
        authorize: Callable[[Tool, Mapping[str, Any]], bool] | None = None,
        max_steps: int = 10,
        max_tool_calls: int = 20,
        max_duration_seconds: float = 120.0,
        checkpoint: Callable[[str, int, Any], None] | None = None,
        max_workers: int = 1,
        max_queued_tasks: int = 2,
    ) -> None:
        if max_steps < 1 or max_tool_calls < 0 or max_duration_seconds <= 0:
            raise ValueError("Orchestration budgets must be positive (tool budget may be zero).")
        if max_workers < 1 or max_queued_tasks < 0:
            raise ValueError("Worker count must be positive and queue limit non-negative.")
        self.registry = registry
        self.authorize = authorize or (lambda _tool, _args: False)
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls
        self.max_duration_seconds = max_duration_seconds
        self.checkpoint = checkpoint
        self._cancel: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._max_workers = max_workers
        self._executor: ThreadPoolExecutor | None = None
        self._slots = threading.BoundedSemaphore(max_workers + max_queued_tasks)

    def submit(self, steps: list[TaskStep] | tuple[TaskStep, ...], *, shared: dict[str, Any] | None = None) -> AgentJob:
        """Queue work on a lazily-created bounded worker pool; reject overload."""
        if not self._slots.acquire(blocking=False):
            raise RuntimeError("Agent queue is full; wait for a task to finish before submitting another.")
        task_id, event = uuid.uuid4().hex, threading.Event()
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="ultron-agent")
            self._cancel[task_id] = event
            executor = self._executor
        try:
            future = executor.submit(self.run, steps, shared=shared, task_id=task_id, cancel_event=event)
        except Exception:
            with self._lock:
                self._cancel.pop(task_id, None)
            self._slots.release()
            raise
        future.add_done_callback(lambda _future: self._slots.release())
        return AgentJob(task_id, future, event)

    def close(self, *, wait: bool = False) -> None:
        """Stop accepting work and signal active jobs; no worker remains idle before submit."""
        with self._lock:
            for event in self._cancel.values():
                event.set()
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=True)

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            event = self._cancel.get(task_id)
        if event is None:
            return False
        event.set()
        return True

    def run(self, steps: list[TaskStep] | tuple[TaskStep, ...], *, shared: dict[str, Any] | None = None,
            task_id: str | None = None, cancel_event: threading.Event | None = None) -> TaskResult:
        task_id = task_id or uuid.uuid4().hex
        result = TaskResult(task_id, TaskStatus.RUNNING)
        started = time.monotonic()
        cancel_event = cancel_event or threading.Event()
        with self._lock:
            self._cancel[task_id] = cancel_event
        common = shared if shared is not None else {}
        calls = 0
        try:
            if len(steps) > self.max_steps:
                raise _BudgetError(f"Plan exceeds the {self.max_steps}-step limit.")
            for index, step in enumerate(steps):
                if cancel_event.is_set():
                    raise InterruptedError("Task cancelled by user.")
                if time.monotonic() - started >= self.max_duration_seconds:
                    raise _BudgetError("Task exceeded its wall-clock budget.")
                agent = self.registry.get_agent(step.agent)
                context = AgentContext(task_id, common, cancel_event, self.registry._tools,
                                       agent.tool_names, self.authorize,
                                       max(0, self.max_tool_calls - calls))
                output = agent.handler(context, step.input)
                calls += context.tool_calls
                if time.monotonic() - started >= self.max_duration_seconds:
                    raise _BudgetError("Task exceeded its wall-clock budget.")
                result.outputs.append(output)
                result.completed_steps += 1
                if self.checkpoint:
                    self.checkpoint(task_id, index, output)
            result.status = TaskStatus.COMPLETED
        except InterruptedError as exc:
            result.status, result.error = TaskStatus.CANCELLED, str(exc)
        except _BudgetError as exc:
            result.status, result.error = TaskStatus.BUDGET_EXCEEDED, str(exc)
        except Exception as exc:  # noqa: BLE001 - task errors are returned to the caller, never retried
            result.status, result.error = TaskStatus.FAILED, f"{type(exc).__name__}: {exc}"
        finally:
            result.elapsed_seconds = max(0.0, time.monotonic() - started)
            with self._lock:
                self._cancel.pop(task_id, None)
        return result


@dataclass
class AgentJob:
    task_id: str
    future: Future[TaskResult]
    _cancel_event: threading.Event

    def cancel(self) -> None:
        self._cancel_event.set()

    def done(self) -> bool:
        return self.future.done()


class _BudgetError(RuntimeError):
    pass
