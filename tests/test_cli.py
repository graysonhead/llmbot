# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""This module provides tests for CLI module."""
# ruff: noqa: S101, ANN001, ANN002, ANN201, ANN202, D102, PGH003
# type: ignore

import pytest
from click.testing import CliRunner

from llmbot import cli


@pytest.fixture
def run(monkeypatch):
    """Invoke `llmbot mcp` without ever starting a server."""
    started = []
    monkeypatch.setattr(cli, "run_http", lambda *a: started.append(a))
    monkeypatch.setattr(cli.asyncio, "run", lambda coro: coro)
    for var in ("LLMBOT_MCP_TOKEN_FILE", "LLMBOT_MCP_ALLOWED_HOSTS"):
        monkeypatch.delenv(var, raising=False)

    def invoke(*args):
        result = CliRunner().invoke(cli.main, ["mcp", *args])
        return result, started

    return invoke


@pytest.fixture
def token_file(tmp_path):
    """Write a valid token file."""
    path = tmp_path / "token"
    path.write_text("x" * 40 + "\n")
    return str(path)


class TestMcpHttpStartup:
    """`llmbot mcp --transport http` refuses unsafe configurations."""

    def test_requires_token_file(self, run):
        result, started = run("--transport", "http", "--allowed-host", "h")
        assert result.exit_code != 0
        assert "--token-file" in result.output
        assert not started

    def test_requires_allowed_host(self, run, token_file):
        result, started = run("--transport", "http", "--token-file", token_file)
        assert result.exit_code != 0
        assert "--allowed-host" in result.output
        assert not started

    def test_rejects_short_token(self, run, tmp_path):
        path = tmp_path / "token"
        path.write_text("short")
        result, started = run(
            "--transport", "http", "--token-file", str(path), "--allowed-host", "h"
        )
        assert result.exit_code != 0
        assert "shorter" in result.output
        assert not started

    def test_rejects_missing_token_file(self, run, tmp_path):
        result, started = run(
            "--transport",
            "http",
            "--token-file",
            str(tmp_path / "nope"),
            "--allowed-host",
            "h",
        )
        assert result.exit_code != 0
        assert not started

    def test_starts_with_valid_config(self, run, token_file):
        result, started = run(
            "--transport",
            "http",
            "--token-file",
            token_file,
            "--allowed-host",
            "a.example,b.example",
            "--tools",
            "get_*",
        )
        assert result.exit_code == 0, result.output
        assert len(started) == 1
        assert "MCP tools exposed: get_current_time, get_metar, get_taf" in (
            result.output
        )
        assert "x" * 40 not in result.output
