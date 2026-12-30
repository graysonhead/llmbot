# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the MCP server over streamable HTTP."""
# ruff: noqa: S101, ANN001, ANN201, ANN202, D102, PLR2004, PGH003
# type: ignore

import asyncio

import pytest
from starlette.testclient import TestClient

from llmbot import tools
from llmbot.mcp import MIN_TOKEN_BYTES, build_http_app, build_server, read_token
from llmbot.mcp_tools import select_tools

TOKEN = "t" * 40
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
    "Authorization": f"Bearer {TOKEN}",
}
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


def _boom():
    msg = "upstream exploded"
    raise RuntimeError(msg)


def _where():
    """Report whether this runs on an event loop thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return "worker thread"
    return "event loop"


def _fn(name, description):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


@pytest.fixture
def exposed():
    """Exposed tools: the defaults plus a failing one and a thread probe."""
    tools.TOOLS.extend([_fn("boom", "Always fails"), _fn("where", "Thread probe")])
    tools.TOOL_FUNCTIONS["boom"] = _boom
    tools.TOOL_FUNCTIONS["where"] = _where
    return select_tools(None, allow_destructive=False, env={})


@pytest.fixture
def client(exposed):
    """Test client for the HTTP app, with its lifespan running."""
    app = build_http_app(
        build_server(exposed, "Be nice."), TOKEN.encode(), ["testserver"]
    )
    with TestClient(app) as c:
        yield c


def _rpc(client, method, params=None, rid=2, headers=HEADERS):
    body = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    return client.post(
        "/mcp", json=body, headers={**headers, "MCP-Protocol-Version": "2025-06-18"}
    )


class TestAuth:
    """Every path is behind the bearer token."""

    @pytest.mark.parametrize(
        "auth",
        [None, "Bearer wrong", f"Basic {TOKEN}", f"Bearer {TOKEN}x", TOKEN],
    )
    def test_bad_auth_is_401(self, client, auth):
        headers = {k: v for k, v in HEADERS.items() if k != "Authorization"}
        if auth is not None:
            headers["Authorization"] = auth
        r = client.post("/mcp", json=INIT, headers=headers)
        assert r.status_code == 401
        assert r.headers["www-authenticate"] == "Bearer"

    def test_other_path_is_401(self, client):
        assert client.get("/.well-known/oauth-protected-resource").status_code == 401

    def test_bad_host_is_421(self, client):
        r = client.post("/mcp", json=INIT, headers={**HEADERS, "Host": "evil.example"})
        assert r.status_code == 421


class TestProtocol:
    """initialize, tools/list and tools/call with the right token and host."""

    def test_initialize(self, client):
        r = client.post("/mcp", json=INIT, headers=HEADERS)
        assert r.status_code == 200
        result = r.json()["result"]
        assert result["serverInfo"]["name"] == "llmbot"
        assert result["instructions"] == "Be nice."

    def test_tools_list_matches_selection(self, client, exposed):
        r = _rpc(client, "tools/list")
        listed = {t["name"]: t for t in r.json()["result"]["tools"]}
        assert set(listed) == {t["function"]["name"] for t in exposed}
        for t in exposed:
            f = t["function"]
            assert listed[f["name"]]["inputSchema"] == f["parameters"]
        assert listed["get_metar"]["annotations"]["readOnlyHint"] is True

    def test_call_tool(self, client):
        r = _rpc(
            client, "tools/call", {"name": "add_numbers", "arguments": {"a": 2, "b": 3}}
        )
        result = r.json()["result"]
        assert result["isError"] is False
        assert result["content"][0]["text"] == "5"

    def test_unexposed_tool_refused(self, client):
        assert "loop_list" in tools.TOOL_FUNCTIONS
        r = _rpc(client, "tools/call", {"name": "loop_list", "arguments": {}})
        result = r.json()["result"]
        assert result["isError"] is True
        assert result["content"][0]["text"] == "Unknown tool"

    def test_tool_error(self, client):
        r = _rpc(client, "tools/call", {"name": "boom", "arguments": {}})
        result = r.json()["result"]
        assert result["isError"] is True
        text = result["content"][0]["text"]
        assert text == "RuntimeError: upstream exploded"
        assert "Traceback" not in text

    def test_tools_run_off_the_event_loop(self, client):
        r = _rpc(client, "tools/call", {"name": "where", "arguments": {}})
        assert r.json()["result"]["content"][0]["text"] == "worker thread"

    def test_missing_arguments(self, client):
        r = _rpc(client, "tools/call", {"name": "get_current_time"})
        assert r.json()["result"]["isError"] is False


class TestReadToken:
    """Token file rules."""

    def test_strips_whitespace(self, tmp_path):
        path = tmp_path / "token"
        path.write_text(TOKEN + "\n")
        assert read_token(str(path)) == TOKEN.encode()

    def test_short_token_rejected(self, tmp_path):
        path = tmp_path / "token"
        path.write_text("x" * (MIN_TOKEN_BYTES - 1) + "  \n")
        with pytest.raises(ValueError, match="shorter"):
            read_token(str(path))
