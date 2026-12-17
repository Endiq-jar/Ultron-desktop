"""Discover and register role-focused agents from explicitly registered tools.

This is a capability router, not a code generator: specialists can invoke only tool
handlers already registered by trusted application code, and each call still passes
through ``AgentContext.call_tool`` permission checks. No absent capability is faked.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .orchestrator import Agent, AgentContext, AgentRegistry, Tool


@dataclass(frozen=True)
class SpecialistProfile:
    key: str
    label: str
    description: str
    tags: frozenset[str]


# A profile becomes available only when one or more real registered tools carry one
# of its tags. The UI/action layer may add new tagged tools without changing this list.
SPECIALIST_PROFILES: tuple[SpecialistProfile, ...] = (
    SpecialistProfile("research", "Research Agent", "Research using registered source/search tools.", frozenset({"research"})),
    SpecialistProfile("coding", "Coding Agent", "Work with registered code editing and test tools.", frozenset({"coding"})),
    SpecialistProfile("browser", "Browser Agent", "Inspect public websites with registered browser tools.", frozenset({"browser"})),
    SpecialistProfile("windows", "Windows Agent", "Use registered, policy-checked Windows utilities.", frozenset({"windows"})),
    SpecialistProfile("file", "File Agent", "Use registered, permission-checked file tools.", frozenset({"file"})),
    SpecialistProfile("security", "Security Agent", "Use registered defensive security tools.", frozenset({"security"})),
    SpecialistProfile("creative", "Creative Agent", "Use registered creative and media tools.", frozenset({"creative"})),
    SpecialistProfile("writing", "Writing Agent", "Use registered writing and document tools.", frozenset({"writing"})),
    SpecialistProfile("data", "Data Agent", "Use registered data inspection and transformation tools.", frozenset({"data"})),
    SpecialistProfile("gamedev", "GameDev Agent", "Use registered game-development tools.", frozenset({"gamedev"})),
    SpecialistProfile("devops", "DevOps Agent", "Use registered build and deployment tools.", frozenset({"devops"})),
    SpecialistProfile("testing", "Testing Agent", "Use registered validation and test tools.", frozenset({"testing"})),
    SpecialistProfile("learning", "Learning Agent", "Use registered study and knowledge tools.", frozenset({"learning"})),
    SpecialistProfile("planning", "Planning Agent", "Coordinate registered planning capabilities.", frozenset({"planning"})),
    SpecialistProfile("supervisor", "Supervisor Agent", "Coordinate tools explicitly tagged for supervision.", frozenset({"supervisor"})),
    SpecialistProfile("desktop", "Desktop Agent", "Coordinate validated desktop actions not assigned to a narrower specialist.", frozenset({"desktop"})),
)

# Tags describe existing typed actions; unknown actions receive no inferred domain tag.
# ``desktop`` is a narrow coordinator profile for already validated SAFE UI actions.
_ACTION_TAGS: dict[str, frozenset[str]] = {
    "search_web": frozenset({"research", "browser"}),
    "read_web_page": frozenset({"research", "browser"}),
    "browser_dom_read": frozenset({"research", "browser"}),
    "open_app": frozenset({"windows"}),
    "open_settings_page": frozenset({"windows"}),
    "pc_status": frozenset({"windows"}),
    "disk_space": frozenset({"windows", "data"}),
    "network_status": frozenset({"windows", "security"}),
    "volume_control": frozenset({"windows"}),
    "media_control": frozenset({"windows", "creative"}),
    "set_brightness": frozenset({"windows"}),
    "analyze_cleanup": frozenset({"windows", "security"}),
    "list_processes": frozenset({"windows", "security"}),
    "free_memory": frozenset({"windows"}),
    "search_files": frozenset({"file"}),
    "list_folder": frozenset({"file"}),
    "open_folder": frozenset({"file"}),
    "open_file": frozenset({"file"}),
    "read_text_file": frozenset({"file", "writing", "data"}),
    "create_folder": frozenset({"file"}),
    "copy_file": frozenset({"file"}),
    "move_file": frozenset({"file"}),
    "write_md_file": frozenset({"file", "writing"}),
    "append_md_file": frozenset({"file", "writing"}),
    "write_any_file": frozenset({"file", "writing", "coding"}),
    "save_file": frozenset({"file", "writing"}),
    "create_zip_archive": frozenset({"file", "data"}),
    "extract_zip_archive": frozenset({"file", "data"}),
    "delete_file": frozenset({"file"}),
    "download_url": frozenset({"file", "research"}),
    "run_shell": frozenset({"coding", "devops", "testing"}),
    "disable_startup_apps": frozenset({"windows", "security"}),
    "take_screenshot": frozenset({"windows", "creative"}),
    "read_screen_text": frozenset({"windows", "data"}),
    "clipboard_read": frozenset({"windows", "file"}),
    "clipboard_copy": frozenset({"windows", "writing"}),
    "create_reminder": frozenset({"planning"}),
    "create_website_watch": frozenset({"research", "planning"}),
    "list_automations": frozenset({"planning"}),
    "cancel_automation": frozenset({"planning"}),
    "minimize_all": frozenset({"windows"}),
    "lock_pc": frozenset({"windows", "security"}),
    "cancel_shutdown": frozenset({"windows"}),
    "power_action": frozenset({"windows"}),
    "close_app": frozenset({"windows"}),
    "clean_temp_files": frozenset({"windows", "file"}),
    "empty_recycle_bin": frozenset({"windows", "file"}),
    "flush_dns": frozenset({"windows", "security"}),
    "delete_to_recycle_bin": frozenset({"file"}),
    "play_video": frozenset({"windows", "creative"}),
    "open_url": frozenset({"research", "browser"}),
    "launch_any_app": frozenset({"windows"}),
}


def tags_for_action(action: str) -> frozenset[str]:
    """Return domain tags for a known application action, without guessing unknowns."""
    tags = set(_ACTION_TAGS.get(str(action).strip().lower(), ()))
    if tags:
        tags.add("desktop")
    return frozenset(tags)


def _delegate(context: AgentContext, payload: Mapping[str, Any]) -> Any:
    tool_name = str(payload.get("tool_name", "")).strip().lower()
    arguments = payload.get("arguments", {})
    if not tool_name:
        raise ValueError("A registered tool name is required.")
    if not isinstance(arguments, Mapping):
        raise TypeError("Tool arguments must be a mapping.")
    return context.call_tool(tool_name, **dict(arguments))


def register_specialists(registry: AgentRegistry) -> dict[str, frozenset[str]]:
    """Register specialists for actual tagged tools and return their tool allowlists.

    The registry must contain trusted ``Tool`` instances before this function is
    called. Profiles with no corresponding capability are omitted instead of being
    registered as nonfunctional placeholders.
    """
    tools: Mapping[str, Tool] = registry.tool_specs()
    registered: dict[str, frozenset[str]] = {}
    for profile in SPECIALIST_PROFILES:
        allowed = frozenset(
            name for name, tool in tools.items()
            if profile.tags.intersection(str(tag).strip().lower() for tag in tool.tags)
        )
        if not allowed:
            continue
        registry.register_agent(Agent(profile.key, _delegate, allowed))
        registered[profile.key] = allowed
    return registered


def specialist_for_tool(tool_name: str, registered: Mapping[str, frozenset[str]]) -> str:
    """Select the first registered specialist allowed to call a tool."""
    normalized = str(tool_name).strip().lower()
    for profile in SPECIALIST_PROFILES:
        if normalized in registered.get(profile.key, frozenset()):
            return profile.key
    raise KeyError(f"No registered specialist can use tool '{normalized}'.")


def registered_specialists(registry: AgentRegistry) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Describe currently registered agents with their available tool names."""
    tools = registry.tool_specs()
    result = []
    for profile in SPECIALIST_PROFILES:
        try:
            agent = registry.get_agent(profile.key)
        except KeyError:
            continue
        result.append((profile.key, profile.label, tuple(sorted(agent.tool_names.intersection(tools)))))
    return tuple(result)
