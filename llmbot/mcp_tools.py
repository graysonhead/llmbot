# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose which llmbot tools the MCP server exposes, and how to describe them."""

from collections.abc import Iterable, Mapping
from fnmatch import fnmatchcase
from typing import Any

import mcp_types as types

from . import tools
from .caldav_tools import CALDAV_TOOLS
from .gcal_tools import GCAL_TOOLS
from .imap_tools import IMAP_TOOLS
from .oncall_tools import ONCALL_TOOLS
from .tools import PLUGIN_GROUP_PREFIX

# Tools that need the Discord bot or the memory DB. Never exposed.
NEVER_EXPOSED = ("discord_*", "loop_*")
DESTRUCTIVE = ("*_delete_*",)
READ_ONLY = (
    "*_get_*",
    "*_list_*",
    "*_search_*",
    "get_metar",
    "get_taf",
    "websearch",
    "is_oncall",
    "add_numbers",
    "subtract_numbers",
    "multiply_numbers",
    "divide_numbers",
    "count_letters",
    "get_current_time",
)
WRITES = ("*_create_*", "*_update_*", "*_rerun_*")


def _names(group: list[dict[str, Any]]) -> frozenset[str]:
    return frozenset(t["function"]["name"] for t in group)


# Built-in tool groups and the env vars each needs before its tools can work.
ENV_GATED_GROUPS: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (_names(CALDAV_TOOLS), ("CALDAV_URL", "CALDAV_USER", "CALDAV_PASSWORD")),
    (
        _names(GCAL_TOOLS),
        (
            "GCAL_URL",
            "GOOGLE_CLIENT_ID",
            "GOOGLE_CLIENT_SECRET",
            "GOOGLE_REFRESH_TOKEN",
        ),
    ),
    (_names(IMAP_TOOLS), ("IMAP_USER", "IMAP_PASSWORD")),
    (_names(ONCALL_TOOLS), ("ONCALL_WEBCAL_URL",)),
)


def _matches(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(name, p) for p in patterns)


def _configured(name: str, env: Mapping[str, str]) -> bool:
    for group, required in ENV_GATED_GROUPS:
        if name in group:
            return all(env.get(var) for var in required)
    return True


def _selected(name: str, patterns: list[str], tool_plugin: Mapping[str, str]) -> bool:
    plugin = tool_plugin.get(name)
    for p in patterns:
        if p.startswith(PLUGIN_GROUP_PREFIX):
            if plugin == p.removeprefix(PLUGIN_GROUP_PREFIX):
                return True
        elif fnmatchcase(name, p):
            return True
    return False


def select_tools(
    patterns: list[str] | None,
    *,
    allow_destructive: bool,
    env: Mapping[str, str],
    registry: list[dict[str, Any]] | None = None,
    tool_plugin: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return the tool definitions the MCP server should expose.

    Args:
        patterns: Entries that each are an fnmatch pattern on the tool name or
            ``plugin:<name>``. None means every tool, plugin tools included.
        allow_destructive: Also expose ``*_delete_*`` tools.
        env: Environment used to check that a tool group is configured.
        registry: Tool definitions to choose from (default: ``tools.TOOLS``).
        tool_plugin: Tool name to plugin name (default: ``tools.TOOL_PLUGIN``).

    Returns:
        Matching definitions, in registry order. ``discord_*`` and ``loop_*``
        tools are never included, and neither are tools whose group's
        credentials aren't set in ``env``.

    >>> reg = [{"function": {"name": n}} for n in ("get_taf", "loop_run")]
    >>> [
    ...     t["function"]["name"]
    ...     for t in select_tools(
    ...         None, allow_destructive=False, env={}, registry=reg, tool_plugin={}
    ...     )
    ... ]
    ['get_taf']
    """
    registry = tools.TOOLS if registry is None else registry
    tool_plugin = tools.TOOL_PLUGIN if tool_plugin is None else tool_plugin
    selected = []
    for tool in registry:
        name = tool["function"]["name"]
        if _matches(name, NEVER_EXPOSED):
            continue
        if not allow_destructive and _matches(name, DESTRUCTIVE):
            continue
        if not _configured(name, env):
            continue
        if patterns is not None and not _selected(name, patterns, tool_plugin):
            continue
        selected.append(tool)
    return selected


def tool_annotations(name: str) -> types.ToolAnnotations | None:
    """Return MCP behaviour hints for a tool, or None if nothing is known.

    >>> tool_annotations("caldav_delete_event").destructive_hint
    True
    >>> tool_annotations("get_metar").read_only_hint
    True
    >>> tool_annotations("some_plugin_tool") is None
    True
    """
    if _matches(name, DESTRUCTIVE):
        return types.ToolAnnotations(read_only_hint=False, destructive_hint=True)
    if _matches(name, READ_ONLY):
        return types.ToolAnnotations(read_only_hint=True)
    if _matches(name, WRITES):
        return types.ToolAnnotations(read_only_hint=False, destructive_hint=False)
    return None


def to_mcp_tool(definition: dict[str, Any]) -> types.Tool:
    """Convert an Ollama/OpenAI-style tool definition to an MCP Tool."""
    f = definition["function"]
    return types.Tool(
        name=f["name"],
        description=f.get("description"),
        input_schema=f.get("parameters") or {"type": "object", "properties": {}},
        annotations=tool_annotations(f["name"]),
    )
