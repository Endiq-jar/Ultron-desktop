# Agent API (implemented foundation)

Import the explicit primitives from `ultron.agents`:

```python
from ultron.agents import Agent, AgentOrchestrator, AgentRegistry, TaskStep, Tool
from ultron.security import PermissionLevel
```

Register tools first, then agents with a `frozenset` allowlist of tool names. An agent handler has signature `(context, input_mapping)`; it should check `context.check_cancelled()` around lengthy work and use `context.call_tool(...)` instead of calling host actions directly. Any non-SAFE tool requires an `authorize(tool, arguments)` callback that returns true for that specific call. DENIED is unconditional.

`AgentOrchestrator.run(steps)` accepts an explicit sequence and enforces `max_steps`, `max_tool_calls`, and `max_duration_seconds`. `submit(steps)` uses a lazily-created bounded worker pool and returns an `AgentJob`; call `job.cancel()` to signal cooperative cancellation and `job.future.result()` to collect the result. `close()` signals active jobs. A task result reports status, completed steps, outputs, elapsed time, and an error summary; the engine does not expose hidden chain-of-thought or automatically retry failures.

The current agent engine provides bounded safe-action coordination in chat and role profiles that are discovered only from real, tagged tools registered for a task. Profiles without capabilities are omitted, not represented by placeholder agents. This is not yet a user-facing general-purpose agent-workflow editor. The engine is not an OS sandbox and is not safe for untrusted agent handlers.
