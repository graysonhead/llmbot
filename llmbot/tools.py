# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Simple tools integration for llmbot."""

import logging
from collections.abc import Callable, Collection
from datetime import datetime
from typing import TYPE_CHECKING, Any

import requests  # type: ignore[import-untyped]

from .caldav_tools import CALDAV_TOOL_FUNCTIONS, CALDAV_TOOLS
from .gcal_tools import GCAL_TOOL_FUNCTIONS, GCAL_TOOLS
from .imap_tools import IMAP_TOOL_FUNCTIONS, IMAP_TOOLS
from .loop_tools import (
    LOOP_SELF_TOOL_FUNCTIONS,
    LOOP_SELF_TOOLS,
    LOOP_TOOL_FUNCTIONS,
    LOOP_TOOLS,
)
from .oncall_tools import ONCALL_TOOL_FUNCTIONS, ONCALL_TOOLS
from .plugins import PluginToolCollisionError

if TYPE_CHECKING:
    from .backends import LLMBackend
    from .plugins import LoadedPlugin

logger = logging.getLogger(__name__)

# Global tool configuration
_tool_config = {"searxng_url": "http://localhost:8080/search"}


def set_tool_config(searxng_url: str) -> None:
    """Set the tool configuration.

    Args:
        searxng_url: SearXNG instance URL to use for websearch
    """
    _tool_config["searxng_url"] = searxng_url


def add_numbers(a: float, b: float) -> int | float:
    """Add two numbers together.

    Args:
        a: First number
        b: Second number

    Returns:
        Sum of the two numbers (integer if whole number, float otherwise)
    """
    # Ensure arguments are converted to float to prevent string concatenation
    try:
        num_a = float(a)
        num_b = float(b)
        result = num_a + num_b

        # Return integer if the result is a whole number
        if result.is_integer():
            return int(result)
    except (ValueError, TypeError) as e:
        msg = f"Invalid number format: {e}"
        raise ValueError(msg) from e
    else:
        return result


def subtract_numbers(a: float, b: float) -> int | float:
    """Subtract two numbers.

    Args:
        a: First number (minuend)
        b: Second number (subtrahend)

    Returns:
        Difference of the two numbers (integer if whole number, float otherwise)
    """
    # Ensure arguments are converted to float to prevent string issues
    try:
        num_a = float(a)
        num_b = float(b)
        result = num_a - num_b

        # Return integer if the result is a whole number
        if result.is_integer():
            return int(result)
    except (ValueError, TypeError) as e:
        msg = f"Invalid number format: {e}"
        raise ValueError(msg) from e
    else:
        return result


def multiply_numbers(a: float, b: float) -> int | float:
    """Multiply two numbers.

    Args:
        a: First number
        b: Second number

    Returns:
        Product of the two numbers (integer if whole number, float otherwise)
    """
    # Ensure arguments are converted to float to prevent string issues
    try:
        num_a = float(a)
        num_b = float(b)
        result = num_a * num_b

        # Return integer if the result is a whole number
        if result.is_integer():
            return int(result)
    except (ValueError, TypeError) as e:
        msg = f"Invalid number format: {e}"
        raise ValueError(msg) from e
    else:
        return result


def divide_numbers(a: float, b: float) -> int | float:
    """Divide two numbers.

    Args:
        a: First number (dividend)
        b: Second number (divisor)

    Returns:
        Quotient of the two numbers (integer if whole number, float otherwise)

    Raises:
        ValueError: If division by zero is attempted
    """
    # Ensure arguments are converted to float to prevent string issues
    try:
        num_a = float(a)
        num_b = float(b)

        if num_b == 0:
            msg = "Division by zero is not allowed"
            raise ValueError(msg)  # noqa: TRY301

        result = num_a / num_b

        # Return integer if the result is a whole number
        if result.is_integer():
            return int(result)
    except (ValueError, TypeError) as e:
        msg = f"Invalid number format: {e}"
        raise ValueError(msg) from e
    else:
        return result


def get_current_time() -> str:
    """Get the current date and time.

    Returns:
        Current date and time formatted as a string
    """
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


_METAR_TIMESTAMP_FIELDS = {"receiptTime", "reportTime"}
_TAF_TIMESTAMP_FIELDS = {"issueTime", "validTimeFrom", "validTimeTo"}


def _to_local_time(value: str | float) -> str:
    """Convert a UTC ISO string or Unix timestamp to a local time string."""
    try:
        if isinstance(value, int | float):
            dt = datetime.fromtimestamp(value).astimezone()
        else:
            dt = datetime.fromisoformat(str(value)).astimezone()
        return dt.strftime("%Y-%m-%d %H:%M %Z")
    except (ValueError, OSError):
        return str(value)


def get_metar(icao_code: str, with_zulu_time: bool = False) -> str:  # noqa: C901, FBT001, FBT002
    """Get METAR weather data for an airport by ICAO code.

    Args:
        icao_code: 3 or 4-letter airport code (e.g., GTU, KGTU, KJFK)
        with_zulu_time: If True, timestamps are left in UTC/Zulu. Defaults to
            False (local time).

    Returns:
        Formatted METAR data including airport name, raw observation, and attributes
    """

    def fetch_metar_data(code: str) -> dict | None:
        """Fetch METAR data for a given code."""
        try:
            url = f"https://aviationweather.gov/api/data/metar?ids={code.upper()}&format=json"
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()
            return data[0] if data else None
        except (requests.RequestException, KeyError, IndexError):
            return None

    try:
        code = icao_code.upper().strip()

        # First, try the code as provided
        metar_data = fetch_metar_data(code)

        # If no data and it's a 3-letter code, try prepending "K"
        faa_code_length = 3
        if not metar_data and len(code) == faa_code_length:
            k_code = f"K{code}"
            metar_data = fetch_metar_data(k_code)
            if metar_data:
                code = k_code  # Update code for error messages

        if not metar_data:
            return f"No METAR data found for airport code: {icao_code}"

        # Extract basic info
        airport_name = metar_data.get("name", "Unknown Airport")
        raw_metar = metar_data.get("rawOb", "No raw observation available")

        # Build formatted response
        result = f"Airport: {airport_name}\n"
        result += f"Raw METAR: {raw_metar}\n\n"
        result += "Weather Data:\n"

        # Create table of non-null attributes (excluding specified fields)
        exclude_fields = {"name", "rawOb", "metar_id", "obsTime", "prior", "mostRecent"}
        for key, value in metar_data.items():
            if key not in exclude_fields and value is not None and value != "":
                if not with_zulu_time and key in _METAR_TIMESTAMP_FIELDS:
                    value = _to_local_time(value)  # noqa: PLW2901
                result += f"  {key}: {value}\n"

    except Exception as e:  # noqa: BLE001
        return f"Error fetching METAR data: {e}"
    else:
        return result


def _fetch_taf_data(code: str) -> dict | None:
    """Fetch TAF data for a given ICAO code."""
    try:
        url = f"https://aviationweather.gov/api/data/taf?ids={code.upper()}&format=json"
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        data = response.json()
        return data[0] if data else None
    except (requests.RequestException, KeyError, IndexError):
        return None


def _format_taf_periods(fcsts: list, with_zulu_time: bool = False) -> str:  # noqa: FBT001, FBT002
    """Format TAF forecast periods into a readable string."""
    exclude_fcst_fields = {"timeFrom", "timeTo"}
    result = "\nForecast Periods:\n"
    for period in fcsts:
        time_from = period.get("timeFrom", "?")
        time_to = period.get("timeTo", "?")
        if not with_zulu_time:
            time_from = _to_local_time(time_from)
            time_to = _to_local_time(time_to)
        result += f"  From: {time_from} To: {time_to}\n"
        for key, value in period.items():
            if (
                key not in exclude_fcst_fields
                and value is not None
                and value not in ("", [])
            ):
                result += f"    {key}: {value}\n"
    return result


def get_taf(icao_code: str, with_zulu_time: bool = False) -> str:  # noqa: FBT001, FBT002
    """Get TAF weather forecast for an airport by ICAO code.

    Args:
        icao_code: 3 or 4-letter airport code (e.g., GTU, KGTU, KJFK)
        with_zulu_time: If True, timestamps are left in UTC/Zulu. Defaults to
            False (local time).

    Returns:
        Formatted TAF data including airport name, raw forecast, and forecast periods
    """
    try:
        code = icao_code.upper().strip()

        taf_data = _fetch_taf_data(code)

        faa_code_length = 3
        if not taf_data and len(code) == faa_code_length:
            k_code = f"K{code}"
            taf_data = _fetch_taf_data(k_code)

        if not taf_data:
            return f"No TAF data found for airport code: {icao_code}"

        airport_name = taf_data.get("name", "Unknown Airport")
        raw_taf = taf_data.get("rawTAF", "No raw forecast available")

        result = f"Airport: {airport_name}\n"
        result += f"Raw TAF: {raw_taf}\n\n"

        exclude_fields = {
            "name",
            "rawTAF",
            "icaoId",
            "dbPopTime",
            "bulletinTime",
            "prior",
            "mostRecent",
            "fcsts",
        }
        for key, value in taf_data.items():
            if key not in exclude_fields and value is not None and value != "":
                if not with_zulu_time and key in _TAF_TIMESTAMP_FIELDS:
                    value = _to_local_time(value)  # noqa: PLW2901
                result += f"  {key}: {value}\n"

        fcsts = taf_data.get("fcsts", [])
        if fcsts:
            result += _format_taf_periods(fcsts, with_zulu_time=with_zulu_time)

    except Exception as e:  # noqa: BLE001
        return f"Error fetching TAF data: {e}"
    else:
        return result


def count_letters(text: str, letter: str) -> str:
    """Count occurrences of a specific letter in a text string.

    Args:
        text: The text to search in
        letter: The letter to count (case-insensitive)

    Returns:
        String describing the count result
    """
    if len(letter) != 1:
        return "Error: Please provide exactly one letter to count"

    # Convert to lowercase for case-insensitive counting
    text_lower = text.lower()
    letter_lower = letter.lower()

    count = text_lower.count(letter_lower)

    return f"The letter '{letter}' appears {count} times in '{text}'"


def websearch(query: str, limit: int = 10) -> str:
    """Search the web using a local SearXNG instance.

    Args:
        query: Search query string
        limit: Maximum number of results to return (default: 10)

    Returns:
        Formatted string with search results
    """
    # Get SearXNG URL from tool configuration
    searxng_url = _tool_config["searxng_url"]

    # Ensure limit is an integer (tool calls may pass it as string)
    limit = int(limit)

    params = {"q": query, "format": "json"}
    headers = {"User-Agent": "LLMBot/1.0"}

    try:
        response = requests.get(searxng_url, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        results = response.json()

        formatted_results = [
            {
                "title": result["title"],
                "url": result["url"],
                "snippet": result.get("content", "No snippet available"),
            }
            for result in results.get("results", [])[:limit]
        ]

        if not formatted_results:
            return f"No search results found for query: {query}"

        # Format results as a readable string
        output = f"Search results for '{query}':\n\n"
        for i, item in enumerate(formatted_results, 1):
            output += f"{i}. {item['title']}\n"
            output += f"   URL: {item['url']}\n"
            output += f"   {item['snippet']}\n\n"

        return output.strip()

    except requests.RequestException as e:
        return f"Error performing web search: {e!s}"


# Define tools in Ollama format
TOOLS = [
    *CALDAV_TOOLS,
    *GCAL_TOOLS,
    *IMAP_TOOLS,
    *ONCALL_TOOLS,
    *LOOP_TOOLS,
    {
        "type": "function",
        "function": {
            "name": "add_numbers",
            "description": "Add two numbers together",
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {
                        "type": "number",
                        "description": "First number to add",
                    },
                    "b": {
                        "type": "number",
                        "description": "Second number to add",
                    },
                },
                "required": ["a", "b"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current date and time",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_metar",
            "description": "Get METAR weather data for an airport by ICAO code",
            "parameters": {
                "type": "object",
                "properties": {
                    "icao_code": {
                        "type": "string",
                        "description": "3 or 4-letter airport code (e.g., GTU, KJFK)",
                    },
                    "with_zulu_time": {
                        "type": "boolean",
                        "description": "If true, timestamps are in UTC/Zulu. Defaults to false (local time).",
                    },
                },
                "required": ["icao_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_taf",
            "description": "Get TAF weather forecast for an airport by ICAO code",
            "parameters": {
                "type": "object",
                "properties": {
                    "icao_code": {
                        "type": "string",
                        "description": "3 or 4-letter airport code (e.g., GTU, KJFK)",
                    },
                    "with_zulu_time": {
                        "type": "boolean",
                        "description": "If true, timestamps are in UTC/Zulu. Defaults to false (local time).",
                    },
                },
                "required": ["icao_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "subtract_numbers",
            "description": "Subtract two numbers",
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {
                        "type": "number",
                        "description": "First number (minuend)",
                    },
                    "b": {
                        "type": "number",
                        "description": "Second number (subtrahend)",
                    },
                },
                "required": ["a", "b"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "multiply_numbers",
            "description": "Multiply two numbers",
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {
                        "type": "number",
                        "description": "First number",
                    },
                    "b": {
                        "type": "number",
                        "description": "Second number",
                    },
                },
                "required": ["a", "b"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "divide_numbers",
            "description": "Divide two numbers",
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {
                        "type": "number",
                        "description": "First number (dividend)",
                    },
                    "b": {
                        "type": "number",
                        "description": "Second number (divisor)",
                    },
                },
                "required": ["a", "b"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "count_letters",
            "description": "Count occurrences of a specific letter in a text string",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "The text to search in",
                    },
                    "letter": {
                        "type": "string",
                        "description": "The letter to count (single character)",
                    },
                },
                "required": ["text", "letter"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "websearch",
            "description": "Search the web using a local SearXNG instance",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query string",
                    },
                    "limit": {
                        "type": "integer",
                        "description": (
                            "Maximum number of results to return (default: 10)"
                        ),
                        "default": 10,
                    },
                },
                "required": ["query"],
            },
        },
    },
]

# Tool registry for easy lookup
TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "add_numbers": add_numbers,
    "subtract_numbers": subtract_numbers,
    "multiply_numbers": multiply_numbers,
    "divide_numbers": divide_numbers,
    "get_current_time": get_current_time,
    "get_metar": get_metar,
    "get_taf": get_taf,
    "count_letters": count_letters,
    "websearch": websearch,
    **CALDAV_TOOL_FUNCTIONS,
    **GCAL_TOOL_FUNCTIONS,
    **IMAP_TOOL_FUNCTIONS,
    **ONCALL_TOOL_FUNCTIONS,
    **LOOP_TOOL_FUNCTIONS,
}

# Tools available during loop *execution* — excludes loop management tools so the
# LLM doesn't try to create/trigger loops while running a scheduled prompt,
# but includes self-inspection tools so the loop can read and update its own config.
LOOP_EXECUTION_TOOLS = [
    t for t in TOOLS if t["function"]["name"] not in LOOP_TOOL_FUNCTIONS
] + LOOP_SELF_TOOLS
LOOP_EXECUTION_TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    **{k: v for k, v in TOOL_FUNCTIONS.items() if k not in LOOP_TOOL_FUNCTIONS},
    **LOOP_SELF_TOOL_FUNCTIONS,
}

# Tool name -> name of the plugin that provided it. Built-in tools are absent.
# Kept so per-plugin access control can filter tools later.
TOOL_PLUGIN: dict[str, str] = {}


def register_plugins(plugins: list["LoadedPlugin"]) -> str | None:
    """Merge plugin tools into the global tool registries.

    The registries are extended in place because other modules import them
    by reference.

    Args:
        plugins: Plugins returned by :func:`llmbot.plugins.load_plugins`.

    Returns:
        The plugins' system prompts joined together, or None if there are none.

    Raises:
        PluginToolCollisionError: If a plugin tool name is already taken by a
            built-in tool or another plugin.
    """
    for plugin in plugins:
        for name in plugin.tool_names:
            if name in TOOL_FUNCTIONS:
                owner = (
                    f"plugin {TOOL_PLUGIN[name]!r}"
                    if name in TOOL_PLUGIN
                    else "a built-in tool"
                )
                msg = f"plugin {plugin.name!r} tool {name!r} collides with {owner}"
                raise PluginToolCollisionError(msg)
            TOOL_PLUGIN[name] = plugin.name
            TOOL_FUNCTIONS[name] = plugin.functions[name]
            LOOP_EXECUTION_TOOL_FUNCTIONS[name] = plugin.functions[name]
        TOOLS.extend(plugin.tools)
        LOOP_EXECUTION_TOOLS.extend(plugin.tools)

    prompts = [p.system_prompt for p in plugins if p.system_prompt]
    return "\n\n".join(prompts) if prompts else None


ALLOW_ALL_TOOLS = "*"
PLUGIN_GROUP_PREFIX = "plugin:"


def _parse_tool_allowlist(spec: str) -> set[str]:
    return {entry.strip() for entry in spec.split(",") if entry.strip()}


def resolve_tool_allowlist(spec: str) -> list[dict[str, Any]]:
    """Return the loop-execution tools a loop's allowlist permits.

    Args:
        spec: Comma-separated entries, each ``*`` (every tool), a tool name, or
            ``plugin:<name>`` (every tool that plugin provides).

    Returns:
        Matching tool definitions from :data:`LOOP_EXECUTION_TOOLS`. Entries
        naming tools or plugins that aren't loaded are ignored.
    """
    entries = _parse_tool_allowlist(spec)
    if ALLOW_ALL_TOOLS in entries:
        return list(LOOP_EXECUTION_TOOLS)
    plugins = {
        e.removeprefix(PLUGIN_GROUP_PREFIX)
        for e in entries
        if e.startswith(PLUGIN_GROUP_PREFIX)
    }
    return [
        t
        for t in LOOP_EXECUTION_TOOLS
        if t["function"]["name"] in entries
        or TOOL_PLUGIN.get(t["function"]["name"]) in plugins
    ]


def unknown_tool_allowlist_entries(spec: str) -> list[str]:
    """Return allowlist entries that match no loaded tool or plugin.

    Args:
        spec: A tool allowlist, as accepted by :func:`resolve_tool_allowlist`.

    Returns:
        The unrecognised entries, sorted.
    """
    tool_names = {t["function"]["name"] for t in LOOP_EXECUTION_TOOLS}
    plugin_names = set(TOOL_PLUGIN.values())
    return sorted(
        e
        for e in _parse_tool_allowlist(spec)
        if e != ALLOW_ALL_TOOLS
        and e not in tool_names
        and e.removeprefix(PLUGIN_GROUP_PREFIX) not in plugin_names
    )


class UnknownToolError(LookupError):
    """Raised when a tool name isn't in the registry."""


def invoke_tool(tool_name: str, arguments: dict[str, Any]) -> str:
    """Call a tool by name, letting its errors propagate.

    Args:
        tool_name: Name of the tool to call.
        arguments: Arguments to pass to the tool.

    Returns:
        The tool's result as a string.

    Raises:
        UnknownToolError: If no tool has that name.
    """
    func = TOOL_FUNCTIONS.get(tool_name)
    if func is None:
        msg = f"Unknown tool: {tool_name}"
        raise UnknownToolError(msg)
    logger.info("Calling tool: %s with args: %s", tool_name, arguments)
    result = func(**arguments)
    logger.info("Tool result: %s", result)
    return str(result)


def call_tool(
    tool_name: str,
    arguments: dict[str, Any],
    allowed: Collection[str] | None = None,
) -> str:
    """Call a tool by name with arguments, returning errors as text.

    Args:
        tool_name: Name of the tool to call
        arguments: Arguments to pass to the tool
        allowed: Tool names the caller offered to the model, or None for any.
            Models sometimes call tools they weren't given, so this is
            enforced here rather than trusted.

    Returns:
        String result from the tool
    """
    if tool_name not in TOOL_FUNCTIONS:
        return f"Unknown tool: {tool_name}"
    if allowed is not None and tool_name not in allowed:
        logger.warning("Refused call to tool %r: not offered to the model", tool_name)
        return f"Tool {tool_name} is not available here"

    try:
        return invoke_tool(tool_name, arguments)
    except Exception as e:
        error_msg = f"Error calling tool {tool_name}: {e}"
        logger.exception(error_msg)
        return error_msg


_MAX_TOOL_ITERATIONS = 10


def chat_with_tools(
    messages: list[dict[str, Any]],
    backend: "LLMBackend",
    system: str,
    model: str | None = None,
    tools: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Chat using built-in tools with any LLM backend.

    Args:
        messages: Conversation history (without system message).
        backend: LLM backend to use for API calls.
        system: System prompt.
        model: Override model name, or None to use the backend default.
        tools: Tool definitions to expose; defaults to the full :data:`TOOLS` list.

    Returns:
        Tuple of (final response text, complete conversation with tool calls,
        tool call log as list of {name, arguments, result} dicts).
    """
    active_tools = TOOLS if tools is None else tools
    if not active_tools:
        logger.info("No tools available, using regular chat")
        response = backend.api_chat(messages, system, model=model)
        return backend.extract_text(response), messages, []

    backend_tools = backend.normalize_tools(active_tools)
    logger.info(
        "Sending message to backend with %d tools available", len(backend_tools)
    )

    allowed = {t["function"]["name"] for t in active_tools}
    tool_log: list[dict[str, Any]] = []
    conversation = messages.copy()
    response = backend.api_chat(conversation, system, tools=backend_tools, model=model)

    for _iteration in range(_MAX_TOOL_ITERATIONS):
        tool_calls = backend.extract_tool_calls(response)
        if not tool_calls:
            break

        logger.info("Model requested %d tool calls", len(tool_calls))
        conversation.append(backend.make_assistant_message(response))

        for tc in tool_calls:
            logger.info("Executing tool call: %s(%s)", tc["name"], tc["arguments"])
            tool_result = call_tool(tc["name"], tc["arguments"], allowed)
            conversation.append(backend.make_tool_result_message(tc["id"], tool_result))
            tool_log.append(
                {
                    "name": tc["name"],
                    "arguments": tc["arguments"],
                    "result": tool_result,
                }
            )

        logger.info("Sending conversation with tool results back to backend")
        response = backend.api_chat(
            conversation, system, tools=backend_tools, model=model
        )
    else:
        logger.warning(
            "Tool loop reached max iterations (%d); returning last response",
            _MAX_TOOL_ITERATIONS,
        )

    return backend.extract_text(response), conversation, tool_log
