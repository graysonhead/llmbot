# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tools for managing access overrides in the `parental-controls` app.

`parental-controls` is a small FastAPI service (sibling repo:
`parental-controls`) that gates a child's login access to a schedule of
allowed times. A parent can temporarily override that schedule in either
direction:

- a **grant** ("positive") override lets a child log in outside their normal
  allowed hours
- a **revoke** ("negative") override blocks a child from logging in even
  during hours they'd normally be allowed

Its `/api/v1` HTTP API has no authentication of any kind and is only ever
bound to localhost (127.0.0.1), so these tools assume llmbot runs on the
same host as the parental-controls service. Base URL defaults to
`http://127.0.0.1:8000` and is overridable via the `PARENTAL_CONTROLS_URL`
environment variable.

Important semantics an LLM using these tools needs to know:

- An override takes effect **immediately** upon creation and lasts for the
  chosen `duration`. There is no way to schedule one to start in the future.
  Because of that, "current" and "upcoming" overrides are the same set:
  anything returned by `pc_list_overrides` is, by definition, still active
  (not yet expired) right now.
- Creating a new override does **not** automatically cancel an existing one
  for the same child. If asked to "change" or "replace" a child's override,
  cancel the old one (`pc_cancel_override`) before creating the new one.
- Children are referred to by name in these tools; call `pc_list_children`
  first if you don't already know the exact names configured.
"""

import logging
import os
from collections.abc import Callable
from typing import Any

import requests  # type: ignore[import-untyped]

logger = logging.getLogger(__name__)

_PARENTAL_CONTROLS_URL = os.environ.get(
    "PARENTAL_CONTROLS_URL", "http://127.0.0.1:8000"
)

_VALID_DURATIONS = {"1h", "today", "tomorrow", "weekend"}
_VALID_OVERRIDE_TYPES = {"grant", "revoke"}

_HTTP_NOT_FOUND = 404
_HTTP_NO_CONTENT = 204


def _api(path: str) -> str:
    """Build a full URL for a parental-controls API path."""
    return f"{_PARENTAL_CONTROLS_URL.rstrip('/')}{path}"


def _format_override(o: dict[str, Any]) -> str:
    kind = (
        "GRANT (extra access)" if o["override_type"] == "grant" else "REVOKE (blocked)"
    )
    reason = f" — {o['reason']}" if o.get("reason") else ""
    return f"  #{o['id']} child_id={o['child_id']}: {kind}, expires {o['expires_at']}{reason}"


def _find_child_id(name: str) -> tuple[int | None, str]:
    """Resolve a child's name to their id.

    Args:
        name: Child's name, matched case-insensitively.

    Returns:
        Tuple of (child_id, error_message). child_id is None if no match was
        found or the API couldn't be reached; error_message explains why
        (and lists the available names) in that case.
    """
    try:
        resp = requests.get(_api("/api/v1/children"), timeout=10)
        resp.raise_for_status()
        children = resp.json()
    except requests.RequestException as e:
        return None, f"Error reaching parental-controls API: {e}"

    matches = [c for c in children if c["name"].lower() == name.strip().lower()]
    if matches:
        return matches[0]["id"], ""

    available = ", ".join(c["name"] for c in children) or "(no children configured)"
    return None, f"No child named {name!r} found. Available children: {available}"


def pc_list_children() -> str:
    """List the children configured in the parental-controls app.

    Returns:
        A formatted list of child names and ids, or an error message.
    """
    try:
        resp = requests.get(_api("/api/v1/children"), timeout=10)
        resp.raise_for_status()
        children = resp.json()
    except requests.RequestException as e:
        return f"Error reaching parental-controls API: {e}"

    if not children:
        return "No children are configured in the parental-controls app."
    lines = ["Children:"]
    lines += [f"  #{c['id']} {c['name']}" for c in children]
    return "\n".join(lines)


def pc_get_access_status() -> str:
    """Get each child's current screen-time access status.

    Shows whether each child is currently allowed or blocked from logging
    in, why, and the details of any active override causing that state.

    Returns:
        A formatted status report, or an error message.
    """
    try:
        resp = requests.get(_api("/api/v1/access"), timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        return f"Error reaching parental-controls API: {e}"

    lines = [f"Access status as of {data['checked_at']}:"]
    for c in data["children"]:
        state = "ALLOWED" if c["allowed"] else "BLOCKED"
        lines.append(f"  {c['child_name']} (#{c['child_id']}): {state} — {c['reason']}")
        ov = c.get("active_override")
        if ov:
            kind = "grant" if ov["override_type"] == "grant" else "revoke"
            reason = f" ({ov['reason']})" if ov.get("reason") else ""
            lines.append(
                f"    active override #{ov['id']}: {kind}, expires {ov['expires_at']}{reason}"
            )
    return "\n".join(lines)


def pc_list_overrides(child_name: str = "") -> str:
    """List currently active access overrides (current == upcoming).

    Overrides always start the moment they're created, so this API has no
    concept of a future-scheduled override — every override this returns is
    already in effect and simply hasn't expired yet.

    Args:
        child_name: Only list overrides for this child. Leave blank to list
            active overrides for every child.

    Returns:
        A formatted list of active overrides, or an error message.
    """
    try:
        if child_name.strip():
            child_id, err = _find_child_id(child_name)
            if child_id is None:
                return err
            resp = requests.get(
                _api(f"/api/v1/children/{child_id}/overrides"), timeout=10
            )
        else:
            resp = requests.get(_api("/api/v1/overrides"), timeout=10)
        resp.raise_for_status()
        overrides = resp.json()
    except requests.RequestException as e:
        return f"Error reaching parental-controls API: {e}"

    if not overrides:
        scope = f" for {child_name}" if child_name.strip() else ""
        return f"No active overrides{scope}."

    lines = ["Active overrides:"]
    lines += [_format_override(o) for o in overrides]
    return "\n".join(lines)


def pc_create_override(
    child_name: str,
    override_type: str,
    duration: str,
    reason: str = "",
) -> str:
    """Create an access override for a child.

    A 'grant' override is "positive": it lets the child log in / keep
    playing outside their normal allowed schedule. A 'revoke' override is
    "negative": it blocks the child from logging in even during hours
    they'd normally be allowed. The override takes effect immediately and
    lasts for `duration` — it cannot be scheduled to start later.

    Creating an override does not cancel any existing one for the same
    child; call pc_cancel_override first if you need to replace one.

    Args:
        child_name: Name of the child to apply the override to (see
            pc_list_children for valid names).
        override_type: 'grant' to allow access (positive override), or
            'revoke' to block access (negative override).
        duration: How long the override lasts, starting now. One of:
            '1h' (one hour from now), 'today' (until 11:59:59 PM today),
            'tomorrow' (until 11:59:59 PM tomorrow), or 'weekend' (until
            11:59:59 PM this coming Sunday).
        reason: Optional short note explaining why (shown in the parent UI
            and in pc_get_access_status/pc_list_overrides). Max 300 chars.

    Returns:
        Confirmation with the new override's id and expiry, or an error message.
    """
    override_type = override_type.strip().lower()
    duration = duration.strip().lower()

    if override_type not in _VALID_OVERRIDE_TYPES:
        return f"Invalid override_type {override_type!r}. Must be 'grant' or 'revoke'."
    if duration not in _VALID_DURATIONS:
        return f"Invalid duration {duration!r}. Must be one of: {sorted(_VALID_DURATIONS)}."

    child_id, err = _find_child_id(child_name)
    if child_id is None:
        return err

    body: dict[str, Any] = {"override_type": override_type, "duration": duration}
    if reason.strip():
        body["reason"] = reason.strip()

    try:
        resp = requests.post(
            _api(f"/api/v1/children/{child_id}/overrides"), json=body, timeout=10
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        return f"Error creating override: {e}"

    kind = "granted extra access" if override_type == "grant" else "revoked access"
    return f"Override #{data['id']} created: {child_name} has {kind} until {data['expires_at']}."


def pc_cancel_override(override_id: int) -> str:
    """Cancel (delete) an access override before it expires.

    Args:
        override_id: The id of the override to cancel, from pc_list_overrides
            or pc_get_access_status.

    Returns:
        Confirmation message, or an error message if the override doesn't exist.
    """
    try:
        resp = requests.delete(
            _api(f"/api/v1/overrides/{int(override_id)}"), timeout=10
        )
    except requests.RequestException as e:
        return f"Error canceling override: {e}"

    if resp.status_code == _HTTP_NOT_FOUND:
        return f"No override found with id {override_id}."
    if resp.status_code != _HTTP_NO_CONTENT:
        return f"Error canceling override: HTTP {resp.status_code} {resp.text}"
    return f"Override #{override_id} canceled."


PARENTAL_CONTROLS_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "pc_list_children",
            "description": "List the children configured in the parental-controls app, with their ids.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_get_access_status",
            "description": (
                "Get each child's current screen-time access status (allowed/blocked) "
                "and the active override, if any, causing that state."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_list_overrides",
            "description": (
                "List currently active access overrides — 'current' and 'upcoming' are "
                "the same thing here, since overrides always start immediately and this "
                "API has no future scheduling. Optionally filter to one child."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "child_name": {
                        "type": "string",
                        "description": "Only list overrides for this child. Omit to list overrides for all children.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_create_override",
            "description": (
                "Create an access override for a child: 'grant' gives extra access "
                "outside their normal schedule (positive override), 'revoke' blocks "
                "access early (negative override). Takes effect immediately."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "child_name": {
                        "type": "string",
                        "description": "Name of the child (see pc_list_children).",
                    },
                    "override_type": {
                        "type": "string",
                        "enum": ["grant", "revoke"],
                        "description": "'grant' to allow access (positive), 'revoke' to block access (negative).",
                    },
                    "duration": {
                        "type": "string",
                        "enum": ["1h", "today", "tomorrow", "weekend"],
                        "description": "How long the override lasts, starting immediately.",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Optional short reason shown to the parent (max 300 chars).",
                    },
                },
                "required": ["child_name", "override_type", "duration"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_cancel_override",
            "description": "Cancel an active access override before it expires, by its id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "override_id": {
                        "type": "integer",
                        "description": "The override id, from pc_list_overrides or pc_get_access_status.",
                    },
                },
                "required": ["override_id"],
            },
        },
    },
]

PARENTAL_CONTROLS_TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "pc_list_children": pc_list_children,
    "pc_get_access_status": pc_get_access_status,
    "pc_list_overrides": pc_list_overrides,
    "pc_create_override": pc_create_override,
    "pc_cancel_override": pc_cancel_override,
}
