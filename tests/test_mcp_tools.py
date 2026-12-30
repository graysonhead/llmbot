# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for choosing the tools the MCP server exposes."""
# ruff: noqa: S101, ANN001, ANN201, ANN202, D102, PGH003
# type: ignore

import pytest

from llmbot import tools
from llmbot.mcp_tools import select_tools, to_mcp_tool, tool_annotations
from llmbot.plugins import LoadedPlugin

FULL_ENV = {
    "CALDAV_URL": "u",
    "CALDAV_USER": "u",
    "CALDAV_PASSWORD": "p",
    "GCAL_URL": "u",
    "GOOGLE_CLIENT_ID": "i",
    "GOOGLE_CLIENT_SECRET": "s",
    "GOOGLE_REFRESH_TOKEN": "t",
    "IMAP_USER": "u",
    "IMAP_PASSWORD": "p",
    "ONCALL_WEBCAL_URL": "u",
}


def _tool(name):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"{name} tool",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _names(selected):
    return [t["function"]["name"] for t in selected]


@pytest.fixture
def plugin():
    """Register a plugin providing two tools."""
    loaded = LoadedPlugin(
        name="parental-controls",
        tools=[_tool("pc_status"), _tool("pc_grant")],
        functions={"pc_status": lambda: "ok", "pc_grant": lambda: "ok"},
    )
    tools.register_plugins([loaded])
    return loaded


class TestSelectTools:
    """select_tools() exposure rules."""

    def test_default_excludes_discord_loop_and_delete(self):
        names = _names(select_tools(None, allow_destructive=False, env=FULL_ENV))
        assert names
        assert not [n for n in names if n.startswith(("discord_", "loop_"))]
        assert not [n for n in names if "_delete_" in n]
        assert "get_metar" in names
        assert "caldav_create_event" in names

    def test_allow_destructive_adds_deletes_only(self):
        names = _names(select_tools(None, allow_destructive=True, env=FULL_ENV))
        assert "caldav_delete_event" in names
        assert "gcal_delete_event" in names
        assert not [n for n in names if n.startswith(("discord_", "loop_"))]

    def test_patterns_cannot_reach_loop_or_discord(self):
        names = _names(select_tools(["*"], allow_destructive=True, env=FULL_ENV))
        assert not [n for n in names if n.startswith(("discord_", "loop_"))]

    def test_patterns_restrict(self):
        names = _names(
            select_tools(["get_*", "websearch"], allow_destructive=False, env={})
        )
        assert names == ["get_current_time", "get_metar", "get_taf", "websearch"]

    def test_delete_pattern_needs_allow_destructive(self):
        selected = select_tools(
            ["caldav_delete_event"], allow_destructive=False, env=FULL_ENV
        )
        assert selected == []

    @pytest.mark.parametrize(
        ("missing", "prefix"),
        [
            ("CALDAV_PASSWORD", "caldav_"),
            ("GOOGLE_REFRESH_TOKEN", "gcal_"),
            ("GCAL_URL", "gcal_"),
            ("IMAP_USER", "imap_"),
            ("ONCALL_WEBCAL_URL", "oncall_"),
        ],
    )
    def test_unconfigured_group_hidden(self, missing, prefix):
        env = {k: v for k, v in FULL_ENV.items() if k != missing}
        names = _names(select_tools(None, allow_destructive=True, env=env))
        assert not [n for n in names if n.startswith(prefix)]
        # The other groups stay.
        assert "get_metar" in names

    def test_oncall_gate_covers_is_oncall(self):
        assert "is_oncall" not in _names(
            select_tools(None, allow_destructive=False, env={})
        )

    def test_gating_applies_to_patterns(self):
        assert select_tools(["caldav_*"], allow_destructive=False, env={}) == []

    @pytest.mark.usefixtures("plugin")
    def test_plugin_tools_exposed_by_default(self):
        names = _names(select_tools(None, allow_destructive=False, env={}))
        assert {"pc_status", "pc_grant"} <= set(names)

    @pytest.mark.usefixtures("plugin")
    def test_plugin_group_pattern(self):
        names = _names(
            select_tools(["plugin:parental-controls"], allow_destructive=False, env={})
        )
        assert names == ["pc_status", "pc_grant"]

    @pytest.mark.usefixtures("plugin")
    def test_patterns_can_drop_plugin_tools(self):
        names = _names(select_tools(["get_metar"], allow_destructive=False, env={}))
        assert names == ["get_metar"]


class TestAnnotations:
    """Behaviour hints and Tool conversion."""

    @pytest.mark.parametrize(
        "name",
        [
            "caldav_get_events",
            "gcal_list_calendars",
            "imap_search_emails",
            "get_metar",
            "websearch",
            "is_oncall",
            "add_numbers",
            "get_current_time",
        ],
    )
    def test_read_only(self, name):
        assert tool_annotations(name).read_only_hint is True

    def test_destructive(self):
        ann = tool_annotations("gcal_delete_event")
        assert ann.destructive_hint is True
        assert ann.read_only_hint is False

    def test_writes_not_destructive(self):
        ann = tool_annotations("caldav_create_event")
        assert ann.read_only_hint is False
        assert ann.destructive_hint is False

    def test_unknown_has_none(self):
        assert tool_annotations("pc_grant") is None

    def test_to_mcp_tool_keeps_schema(self):
        definition = next(
            t for t in tools.TOOLS if t["function"]["name"] == "get_metar"
        )
        tool = to_mcp_tool(definition)
        assert tool.name == "get_metar"
        assert tool.input_schema == definition["function"]["parameters"]
        assert tool.annotations.read_only_hint is True
