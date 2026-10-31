# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test suite for llmbot plugin loading."""
# ruff: noqa: S101, ANN001, ANN002, ANN003, ANN201, ANN202, ANN204, D102, D107, PGH003
# type: ignore

import json

import pytest

from llmbot import plugins as plugins_mod
from llmbot import tools
from llmbot.plugins import PluginToolCollisionError, load_plugins


def _tool(name):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"{name} tool",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }


class FakeEntryPoint:
    """Stand-in for importlib.metadata.EntryPoint."""

    def __init__(self, name, register):
        self.name = name
        self._register = register

    def load(self):
        return self._register


def _spec(*names, prompt=None, **fixed):
    """Build a register() that records its settings and returns `names` as tools."""
    received = {}

    def register(settings):
        received.update(settings)
        spec = {
            "tools": [_tool(n) for n in names],
            "functions": {n: fixed.get(n, lambda n=n: f"{n} ran") for n in names},
        }
        if prompt:
            spec["system_prompt"] = prompt
        return spec

    register.received = received
    return register


@pytest.fixture
def entry_points(monkeypatch):
    """Install fake entry points; returns a setter taking name->register."""
    installed = []

    def fake_entry_points(group):
        assert group == "llmbot.plugins"
        return list(installed)

    monkeypatch.setattr(plugins_mod, "entry_points", fake_entry_points)

    def install(**registers):
        installed.extend(FakeEntryPoint(n, r) for n, r in registers.items())

    return install


@pytest.fixture(autouse=True)
def restore_registries():
    """Undo in-place registry mutations made by register_plugins."""
    saved = (
        list(tools.TOOLS),
        dict(tools.TOOL_FUNCTIONS),
        list(tools.LOOP_EXECUTION_TOOLS),
        dict(tools.LOOP_EXECUTION_TOOL_FUNCTIONS),
        dict(tools.TOOL_PLUGIN),
    )
    yield
    tools.TOOLS[:] = saved[0]
    tools.TOOL_FUNCTIONS.clear()
    tools.TOOL_FUNCTIONS.update(saved[1])
    tools.LOOP_EXECUTION_TOOLS[:] = saved[2]
    tools.LOOP_EXECUTION_TOOL_FUNCTIONS.clear()
    tools.LOOP_EXECUTION_TOOL_FUNCTIONS.update(saved[3])
    tools.TOOL_PLUGIN.clear()
    tools.TOOL_PLUGIN.update(saved[4])


class TestLoadPlugins:
    """Discovery, settings, and failure handling."""

    def test_settings_passed_by_name(self, entry_points, tmp_path):
        alpha, beta = _spec("alpha_tool"), _spec("beta_tool")
        entry_points(alpha=alpha, beta=beta)
        config = tmp_path / "plugins.json"
        config.write_text(json.dumps({"alpha": {"url": "http://x"}}))

        loaded = load_plugins(config)

        assert [p.name for p in loaded] == ["alpha", "beta"]
        assert alpha.received == {"url": "http://x"}
        assert beta.received == {}

    def test_missing_config_file_gives_empty_settings(self, entry_points, tmp_path):
        alpha = _spec("alpha_tool")
        entry_points(alpha=alpha)

        loaded = load_plugins(tmp_path / "nope.json")

        assert [p.name for p in loaded] == ["alpha"]
        assert alpha.received == {}

    def test_failing_plugin_is_skipped(self, entry_points):
        def broken(_settings):
            msg = "boom"
            raise RuntimeError(msg)

        entry_points(broken=broken, ok=_spec("ok_tool"))

        assert [p.name for p in load_plugins()] == ["ok"]

    def test_tool_without_function_is_skipped(self, entry_points):
        def bad(_settings):
            return {"tools": [_tool("orphan")], "functions": {}}

        entry_points(bad=bad)

        assert load_plugins() == []

    def test_configured_but_missing_plugin_warns(self, entry_points, tmp_path, caplog):
        entry_points()
        config = tmp_path / "plugins.json"
        config.write_text(json.dumps({"ghost": {}}))

        assert load_plugins(config) == []
        assert "ghost" in caplog.text


class TestRegisterPlugins:
    """Merging plugin tools into the global registries."""

    def test_tools_registered_and_dispatchable(self, entry_points):
        entry_points(alpha=_spec("alpha_tool", alpha_tool=lambda: "hello"))

        tools.register_plugins(load_plugins())

        names = [t["function"]["name"] for t in tools.TOOLS]
        loop_names = [t["function"]["name"] for t in tools.LOOP_EXECUTION_TOOLS]
        assert "alpha_tool" in names
        assert "alpha_tool" in loop_names
        assert "alpha_tool" in tools.LOOP_EXECUTION_TOOL_FUNCTIONS
        assert tools.TOOL_PLUGIN["alpha_tool"] == "alpha"
        assert tools.call_tool("alpha_tool", {}) == "hello"

    def test_system_prompts_joined(self, entry_points):
        entry_points(
            alpha=_spec("a_tool", prompt="Alpha notes."),
            beta=_spec("b_tool"),
            gamma=_spec("g_tool", prompt="Gamma notes."),
        )

        prompt = tools.register_plugins(load_plugins())

        assert prompt == "Alpha notes.\n\nGamma notes."

    def test_no_prompts_returns_none(self, entry_points):
        entry_points(alpha=_spec("a_tool"))

        assert tools.register_plugins(load_plugins()) is None

    def test_collision_with_builtin_raises(self, entry_points):
        entry_points(alpha=_spec("get_current_time"))

        with pytest.raises(PluginToolCollisionError, match="built-in"):
            tools.register_plugins(load_plugins())

    def test_collision_between_plugins_raises(self, entry_points):
        entry_points(alpha=_spec("shared_tool"), beta=_spec("shared_tool"))

        with pytest.raises(PluginToolCollisionError, match="'alpha'"):
            tools.register_plugins(load_plugins())
