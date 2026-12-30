# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Plugin loading for llmbot.

A plugin is any installed Python distribution that declares an entry point in
the ``llmbot.plugins`` group::

    [project.entry-points."llmbot.plugins"]
    my-plugin = "my_package:register"

The entry point must resolve to a callable taking the plugin's settings dict
and returning a :class:`PluginSpec`-shaped dict. Plugins never need to import
llmbot; the contract is purely by convention.

A plugin may also declare *events*: things that happen in the plugin's app
which external callers push to llmbot's hooks endpoint
(``POST /hooks/<plugin>/<event>``) to trigger loops bound to them.

Settings come from a JSON file mapping entry-point name to that plugin's
settings object (the NixOS module generates it from
``services.llmbot.plugins.<name>.settings``). A plugin with no entry in the
file receives ``{}``.
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from jsonschema.validators import validator_for  # type: ignore[import-untyped]

logger = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "llmbot.plugins"

# Event names appear in hook URLs, so keep them URL-safe.
_EVENT_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")


class EventSpec(TypedDict):
    """Shape of one entry in a plugin's ``events`` mapping."""

    description: str
    """What happened, shown to the LLM when the event fires."""
    payload: NotRequired[dict[str, Any]]
    """JSON Schema that incoming payloads must satisfy. Default: any object."""
    default_prompt: NotRequired[str]
    """Suggested loop prompt for workflows bound to this event."""


class PluginSpec(TypedDict):
    """Shape of the dict a plugin's ``register(settings)`` must return."""

    tools: list[dict[str, Any]]
    """Tool definitions in OpenAI/Ollama function format."""
    functions: dict[str, Callable[..., Any]]
    """Mapping of tool name to a synchronous callable implementing it."""
    system_prompt: NotRequired[str]
    """Optional text appended to the bot's system message."""
    events: NotRequired[dict[str, EventSpec]]
    """Events external apps can push to llmbot, keyed by event name."""


class PluginToolCollisionError(Exception):
    """Raised when a plugin tool name clashes with an existing tool."""


@dataclass
class LoadedPlugin:
    """A plugin that registered successfully."""

    name: str
    tools: list[dict[str, Any]]
    functions: dict[str, Callable[..., Any]]
    system_prompt: str | None = None
    events: dict[str, EventSpec] = field(default_factory=dict)
    tool_names: list[str] = field(init=False)

    def __post_init__(self) -> None:
        """Validate tool implementations and event declarations."""
        self.tool_names = [t["function"]["name"] for t in self.tools]
        missing = [n for n in self.tool_names if n not in self.functions]
        if missing:
            msg = f"plugin {self.name!r} declares tools with no function: {missing}"
            raise ValueError(msg)
        for event_name, event in self.events.items():
            if not _EVENT_NAME_RE.fullmatch(event_name):
                msg = f"plugin {self.name!r} event name {event_name!r} must match {_EVENT_NAME_RE.pattern}"
                raise ValueError(msg)
            if not event.get("description"):
                msg = f"plugin {self.name!r} event {event_name!r} has no description"
                raise ValueError(msg)
            schema = event.get("payload", {"type": "object"})
            validator_for(schema).check_schema(schema)


def read_plugin_config(config_path: Path | None) -> dict[str, dict[str, Any]]:
    """Read the plugin settings file.

    Args:
        config_path: Path to a JSON object keyed by plugin name, or None.

    Returns:
        The parsed settings, or ``{}`` if no path was given or it doesn't exist.
    """
    if config_path is None or not config_path.exists():
        return {}
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        msg = f"plugin config {config_path} must be a JSON object"
        raise TypeError(msg)
    return data


def load_plugins(config_path: Path | None = None) -> list[LoadedPlugin]:
    """Discover and register every installed llmbot plugin.

    A plugin whose ``register`` raises or returns a malformed spec is logged
    and skipped so one broken plugin can't take the bot down.

    Args:
        config_path: Path to the plugin settings JSON file, or None.

    Returns:
        The plugins that loaded successfully, sorted by name.
    """
    config = read_plugin_config(config_path)
    eps = sorted(entry_points(group=ENTRY_POINT_GROUP), key=lambda ep: ep.name)

    for name in sorted(set(config) - {ep.name for ep in eps}):
        logger.warning("Plugin %r is configured but not installed", name)

    loaded: list[LoadedPlugin] = []
    for ep in eps:
        try:
            spec = ep.load()(config.get(ep.name, {}))
            plugin = LoadedPlugin(
                name=ep.name,
                tools=list(spec["tools"]),
                functions=dict(spec["functions"]),
                system_prompt=spec.get("system_prompt") or None,
                events=dict(spec.get("events", {})),
            )
        except Exception:
            logger.exception("Failed to load plugin %r; skipping it", ep.name)
            continue
        logger.info(
            "Loaded plugin %r with %d tools: %s; events: %s",
            plugin.name,
            len(plugin.tool_names),
            ", ".join(plugin.tool_names),
            ", ".join(plugin.events) or "(none)",
        )
        loaded.append(plugin)
    return loaded
