"""Non-invasive consistency checks for registered agent tools and profiles."""
from __future__ import annotations

from dataclasses import dataclass

from ..security import PermissionLevel
from .orchestrator import AgentRegistry


@dataclass(frozen=True)
class HealthIssue:
    code: str
    subject: str
    detail: str


@dataclass(frozen=True)
class AgentHealthReport:
    healthy: bool
    checked_tools: int
    checked_agents: int
    issues: tuple[HealthIssue, ...]


class ToolHealthChecker:
    """Validate registry metadata without invoking tools or agent handlers."""

    def check(self, registry: AgentRegistry) -> AgentHealthReport:
        issues: list[HealthIssue] = []
        tools = registry.tool_specs()
        for name, tool in tools.items():
            if not name or name != name.strip().lower():
                issues.append(HealthIssue("invalid_tool_name", name, "Tool keys must be normalized non-empty names."))
            if not callable(tool.handler):
                issues.append(HealthIssue("invalid_handler", name, "Registered tool handler is not callable."))
            if not isinstance(tool.permission, PermissionLevel):
                issues.append(HealthIssue("invalid_permission", name, "Tool permission must be a PermissionLevel."))
            if any(not isinstance(tag, str) or not tag.strip() for tag in tool.tags):
                issues.append(HealthIssue("invalid_tag", name, "Tool tags must be non-empty strings."))

        checked_agents = 0
        for name in registry.agents():
            checked_agents += 1
            try:
                agent = registry.get_agent(name)
            except KeyError:
                issues.append(HealthIssue("missing_agent", name, "Agent could not be resolved from the registry."))
                continue
            if not callable(agent.handler):
                issues.append(HealthIssue("invalid_agent_handler", name, "Registered agent handler is not callable."))
            missing = agent.tool_names.difference(tools)
            if missing:
                issues.append(HealthIssue(
                    "missing_tools", name, "Agent references unregistered tools: " + ", ".join(sorted(missing))
                ))
        return AgentHealthReport(not issues, len(tools), checked_agents, tuple(issues))
