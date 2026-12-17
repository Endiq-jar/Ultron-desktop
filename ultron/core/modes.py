"""Thinking-mode execution profiles independent of private chain-of-thought."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ThinkingMode(str, Enum):
    INSTANT = "instant"
    BALANCED = "balanced"
    DEEP_THINKING = "deep_thinking"
    RESEARCH = "research"
    CODING = "coding"
    AUTONOMOUS = "autonomous"
    CREATIVE = "creative"
    PROBLEM_SOLVING = "problem_solving"


@dataclass(frozen=True)
class ThinkingProfile:
    mode: ThinkingMode
    planning_depth: int
    max_steps: int
    max_tool_calls: int
    max_duration_seconds: int
    allow_tools: bool
    research_tools: bool = False
    verify_results: bool = False


_PROFILES = {
    ThinkingMode.INSTANT: ThinkingProfile(ThinkingMode.INSTANT, 0, 1, 0, 20, False),
    ThinkingMode.BALANCED: ThinkingProfile(ThinkingMode.BALANCED, 1, 3, 3, 60, True),
    ThinkingMode.DEEP_THINKING: ThinkingProfile(ThinkingMode.DEEP_THINKING, 4, 6, 6, 150, True, verify_results=True),
    ThinkingMode.RESEARCH: ThinkingProfile(ThinkingMode.RESEARCH, 3, 7, 12, 180, True, research_tools=True, verify_results=True),
    ThinkingMode.CODING: ThinkingProfile(ThinkingMode.CODING, 3, 8, 12, 180, True, verify_results=True),
    ThinkingMode.AUTONOMOUS: ThinkingProfile(ThinkingMode.AUTONOMOUS, 5, 10, 20, 300, True, research_tools=True, verify_results=True),
    ThinkingMode.CREATIVE: ThinkingProfile(ThinkingMode.CREATIVE, 2, 3, 2, 90, True),
    ThinkingMode.PROBLEM_SOLVING: ThinkingProfile(ThinkingMode.PROBLEM_SOLVING, 4, 6, 8, 150, True, verify_results=True),
}


def get_thinking_profile(mode: ThinkingMode | str) -> ThinkingProfile:
    """Return an immutable mode profile; reject unknown names rather than guessing."""
    try:
        key = mode if isinstance(mode, ThinkingMode) else ThinkingMode(str(mode).strip().lower())
    except ValueError as exc:
        raise ValueError(f"Unknown thinking mode: {mode}") from exc
    return _PROFILES[key]


def thinking_modes() -> tuple[ThinkingMode, ...]:
    return tuple(ThinkingMode)


_THINKING_GUIDANCE = (
    "For this reply, take extra care to analyze the request, check assumptions, and verify "
    "the conclusion before answering. Do not reveal private chain-of-thought; give the user "
    "the conclusion and a concise rationale. Continue to follow all safety rules and approval gates."
)


def apply_chat_thinking_mode(
    system_instruction: str,
    task_override: str,
    enabled: bool,
) -> tuple[str, str]:
    """Prepare a deeper-reasoning request without exposing internal chain-of-thought."""
    if not enabled:
        return system_instruction, task_override
    instruction = f"{system_instruction.rstrip()}\n\n{_THINKING_GUIDANCE}"
    task = "reasoning" if task_override.strip().lower() in ("", "auto") else task_override
    return instruction, task
