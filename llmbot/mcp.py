# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP server exposing llmbot's tools over stdio or streamable HTTP.

The HTTP transport is meant to sit behind a TLS reverse proxy and is guarded
by one static bearer token, checked by :class:`BearerAuth` around the whole
app. No OAuth metadata is served or advertised.
"""

import hmac
import logging
from typing import Any

import anyio.to_thread
import mcp_types as types
import uvicorn
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .mcp_tools import to_mcp_tool
from .tools import invoke_tool

logger = logging.getLogger(__name__)

SERVER_NAME = "llmbot"
MIN_TOKEN_BYTES = 32


def build_server(
    exposed: list[dict[str, Any]], instructions: str | None = None
) -> Server[Any]:
    """Build an MCP server for the given tool definitions.

    Args:
        exposed: Tool definitions (Ollama/OpenAI format) to list and allow.
            Calls to any other tool are refused, even ones in the registry.
        instructions: Text sent to clients at initialization, e.g. plugin
            system prompts.

    Returns:
        The server, ready for :func:`run_stdio` or :func:`build_http_app`.
    """
    mcp_tools = [to_mcp_tool(t) for t in exposed]
    schemas = {t.name: t.input_schema for t in mcp_tools}

    async def on_list_tools(
        _ctx: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=mcp_tools)

    async def on_call_tool(
        _ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        name = params.name
        if name not in schemas:
            logger.warning("Refused MCP call to unexposed tool %r", name)
            return _error("Unknown tool")
        args = dict(params.arguments or {})
        try:
            result = await anyio.to_thread.run_sync(invoke_tool, name, args)
        except Exception as e:
            logger.exception("MCP tool %s failed", name)
            return _error(f"{type(e).__name__}: {e}")
        return types.CallToolResult(content=[types.TextContent(text=result)])

    return Server(
        SERVER_NAME,
        version=__version__,
        instructions=instructions,
        get_tool_input_schema=schemas.get,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def _error(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=text)], is_error=True)


async def run_stdio(server: Server[Any]) -> None:
    """Serve ``server`` over stdin/stdout until the client disconnects."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


class BearerAuth:
    """ASGI middleware that rejects HTTP requests without the bearer token."""

    def __init__(self, app: ASGIApp, token: bytes) -> None:
        """Wrap ``app``; requests must send ``Authorization: Bearer <token>``."""
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the token on HTTP requests; pass other scopes through."""
        if scope["type"] == "http":
            header = dict(scope["headers"]).get(b"authorization", b"")
            scheme, _, presented = header.partition(b" ")
            if scheme.lower() != b"bearer" or not hmac.compare_digest(
                presented, self.token
            ):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"www-authenticate", b"Bearer"),
                        ],
                    }
                )
                await send(
                    {"type": "http.response.body", "body": b'{"error":"unauthorized"}'}
                )
                return
        await self.app(scope, receive, send)


def read_token(path: str) -> bytes:
    """Read the bearer token from a file.

    Args:
        path: File holding the token. Trailing whitespace is stripped.

    Returns:
        The token bytes.

    Raises:
        ValueError: If the token is shorter than ``MIN_TOKEN_BYTES``.
    """
    with open(path, "rb") as f:  # noqa: PTH123
        token = f.read().strip()
    if len(token) < MIN_TOKEN_BYTES:
        msg = f"token in {path} is shorter than {MIN_TOKEN_BYTES} bytes"
        raise ValueError(msg)
    return token


def build_http_app(
    server: Server[Any], token: bytes, allowed_hosts: list[str], path: str = "/mcp"
) -> ASGIApp:
    """Build the streamable HTTP app, with every path behind the bearer token.

    Args:
        server: Server from :func:`build_server`.
        token: Bearer token clients must present.
        allowed_hosts: Accepted ``Host`` header values (others get 421).
        path: Endpoint path.

    Returns:
        An ASGI app to serve with uvicorn.
    """
    app = server.streamable_http_app(
        streamable_http_path=path,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=[],
        ),
    )
    return BearerAuth(app, token)


async def run_http(app: ASGIApp, host: str, port: int) -> None:
    """Serve ``app`` with uvicorn until interrupted."""
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        log_level="info",
    )
    await uvicorn.Server(config).serve()
