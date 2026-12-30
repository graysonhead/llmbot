# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared test fixtures."""
# ruff: noqa: ANN201, PGH003
# type: ignore

import pytest

from llmbot import hooks, tools


@pytest.fixture(autouse=True)
def restore_registries():
    """Undo in-place registry mutations made by register_plugins/register_events."""
    saved = (
        list(tools.TOOLS),
        dict(tools.TOOL_FUNCTIONS),
        list(tools.LOOP_EXECUTION_TOOLS),
        dict(tools.LOOP_EXECUTION_TOOL_FUNCTIONS),
        dict(tools.TOOL_PLUGIN),
        dict(hooks.EVENTS),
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
    hooks.EVENTS.clear()
    hooks.EVENTS.update(saved[5])
