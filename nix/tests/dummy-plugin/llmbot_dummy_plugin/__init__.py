"""Minimal llmbot plugin used to test plugin loading end to end."""

from typing import Any


def register(settings: dict[str, Any]) -> dict[str, Any]:
    """Return a tool that echoes the configured greeting, and one event."""
    greeting = settings.get("greeting", "unconfigured")

    def dummy_greet(name: str) -> str:
        return f"{greeting}, {name}!"

    return {
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "dummy_greet",
                    "description": "Greet someone with the configured greeting.",
                    "parameters": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                        "required": ["name"],
                    },
                },
            }
        ],
        "functions": {"dummy_greet": dummy_greet},
        "system_prompt": "The dummy plugin is loaded.",
        "events": {
            "waved": {
                "description": "Someone waved at the dummy plugin.",
                "payload": {
                    "type": "object",
                    "properties": {"who": {"type": "string"}},
                    "required": ["who"],
                },
            }
        },
    }
