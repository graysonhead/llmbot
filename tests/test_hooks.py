# Copyright (C) 2024 Grayson Head <grayson@graysonhead.net>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for push-triggered loops: plugin events, allowlists, and the hooks app."""
# ruff: noqa: S101, S107, ANN001, ANN003, ANN201, ANN202, ANN204, D102, D107, PGH003, PLR2004
# type: ignore

import asyncio
import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from llmbot import loop_tools, tools
from llmbot import plugins as plugins_mod
from llmbot.discord_bot import LLMBot
from llmbot.hooks import (
    EVENTS,
    HookEvent,
    create_hooks_app,
    format_event_message,
    register_events,
)
from llmbot.memory import MemoryStore
from llmbot.plugins import LoadedPlugin, load_plugins

CHORES_EVENT = "parental-controls.chores_completed"
CHORES_SCHEMA = {
    "type": "object",
    "properties": {
        "child_name": {"type": "string"},
        "chores": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["child_name"],
}


def _tool(name):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"{name} tool",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }


def _plugin(
    name="parental-controls", tool_names=("pc_get_access_status",), events=None
):
    return LoadedPlugin(
        name=name,
        tools=[_tool(n) for n in tool_names],
        functions={n: (lambda n=n: f"{n} ran") for n in tool_names},
        events=events
        if events is not None
        else {
            "chores_completed": {
                "description": "A child finished every chore for today.",
                "payload": CHORES_SCHEMA,
                "default_prompt": "Tell the parent.",
            }
        },
    )


@pytest.fixture
def pc_plugin():
    """Register a parental-controls-like plugin with one tool and one event."""
    plugin = _plugin()
    tools.register_plugins([plugin])
    register_events([plugin])
    return plugin


@pytest.fixture
def store(tmp_path):
    """Fresh MemoryStore wired into the loop tools."""
    s = MemoryStore(tmp_path / "memory.db")
    s.initialize()
    loop_tools.set_loop_tool_config(object(), s)
    return s


def _event_loop(store, **overrides):
    fields = {
        "name": "Chore reward",
        "frequency": "",
        "prompt": "Ask the parent about extra time.",
        "output_channel": 42,
        "next_run": None,
        "event": CHORES_EVENT,
        "tools": "plugin:parental-controls",
    }
    fields.update(overrides)
    return store.create_loop(**fields)


class TestPluginEvents:
    """Event declarations in PluginSpec."""

    def test_events_loaded_and_registered(self, monkeypatch):
        class EP:
            name = "parental-controls"

            def load(self):
                return lambda _s: {
                    "tools": [],
                    "functions": {},
                    "events": {
                        "chores_completed": {
                            "description": "Done.",
                            "payload": CHORES_SCHEMA,
                        }
                    },
                }

        monkeypatch.setattr(plugins_mod, "entry_points", lambda **_: [EP()])

        register_events(load_plugins())

        event = EVENTS[CHORES_EVENT]
        assert event.plugin == "parental-controls"
        assert event.schema == CHORES_SCHEMA

    def test_payload_schema_defaults_to_any_object(self):
        register_events([_plugin(events={"ping": {"description": "Ping."}})])

        assert EVENTS["parental-controls.ping"].schema == {"type": "object"}

    @pytest.mark.parametrize(
        ("name", "spec", "match"),
        [
            ("bad.name", {"description": "x"}, "event name"),
            ("ok", {"description": ""}, "no description"),
            ("ok", {"description": "x", "payload": {"type": 5}}, "5"),
        ],
    )
    def test_malformed_event_rejected(self, name, spec, match):
        with pytest.raises(Exception, match=match):
            _plugin(events={name: spec})


class TestToolAllowlist:
    """resolve_tool_allowlist and call_tool enforcement."""

    def _names(self, spec):
        return {t["function"]["name"] for t in tools.resolve_tool_allowlist(spec)}

    @pytest.mark.usefixtures("pc_plugin")
    def test_star_allows_every_loop_tool(self):
        assert self._names("*") == {
            t["function"]["name"] for t in tools.LOOP_EXECUTION_TOOLS
        }

    @pytest.mark.usefixtures("pc_plugin")
    def test_plugin_group_and_names(self):
        assert self._names("plugin:parental-controls") == {"pc_get_access_status"}
        assert self._names("plugin:parental-controls, get_metar") == {
            "pc_get_access_status",
            "get_metar",
        }

    @pytest.mark.usefixtures("pc_plugin")
    def test_loop_management_tools_never_included(self):
        assert "loop_create" not in self._names("loop_create")

    @pytest.mark.usefixtures("pc_plugin")
    def test_unknown_entries_reported(self):
        assert tools.unknown_tool_allowlist_entries(
            "*, get_metar, plugin:parental-controls, nope, plugin:ghost"
        ) == ["nope", "plugin:ghost"]

    def test_call_tool_refuses_unoffered_tool(self):
        result = tools.call_tool("get_current_time", {}, allowed={"get_metar"})

        assert result == "Tool get_current_time is not available here"

    def test_chat_with_tools_only_runs_offered_tools(self, monkeypatch):
        ran = []
        monkeypatch.setitem(
            tools.TOOL_FUNCTIONS, "add_numbers", lambda **_: ran.append(1)
        )
        backend = FakeBackend(
            tool_calls=[{"id": "1", "name": "add_numbers", "arguments": {}}]
        )

        _, _, log = tools.chat_with_tools(
            [{"role": "user", "content": "hi"}],
            backend,
            "sys",
            tools=tools.resolve_tool_allowlist("get_metar"),
        )

        assert ran == []
        assert log[0]["result"] == "Tool add_numbers is not available here"


class TestMemoryStore:
    """Schema migration and event-loop queries."""

    def test_old_database_migrated(self, tmp_path):
        db = tmp_path / "old.db"
        with sqlite3.connect(db) as conn:
            conn.execute(
                "CREATE TABLE loops (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                "frequency TEXT NOT NULL, prompt TEXT NOT NULL, output_channel INTEGER NOT NULL, "
                "target TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', "
                "enabled INTEGER NOT NULL DEFAULT 1, created_at DATETIME NOT NULL DEFAULT "
                "(datetime('now')), last_run DATETIME, next_run DATETIME NOT NULL)"
            )
            conn.execute(
                "INSERT INTO loops(name, frequency, prompt, output_channel, next_run) "
                "VALUES('old', 'daily@08:00', 'p', 1, '2026-01-01T08:00:00')"
            )
        store = MemoryStore(db)
        store.initialize()

        (lp,) = store.list_loops()
        assert lp["event"] == ""
        assert lp["tools"] == "*"
        assert lp["timezone"] == "UTC"

    def test_event_loops_never_due(self, store):
        _event_loop(store)

        assert store.get_due_loops(datetime(2100, 1, 1, tzinfo=UTC)) == []

    def test_get_event_loops_skips_disabled_and_other_events(self, store):
        wanted = _event_loop(store)
        _event_loop(store, event="parental-controls.other")
        store.update_loop(_event_loop(store), enabled=0)

        assert [lp["id"] for lp in store.get_event_loops(CHORES_EVENT)] == [wanted]


class TestLoopTools:
    """LLM-facing loop management with event triggers."""

    @pytest.mark.usefixtures("pc_plugin")
    def test_create_event_loop_defaults_to_emitter_tools(self, store):
        result = loop_tools.loop_create(
            name="Chores",
            frequency="",
            prompt="p",
            output_channel=1,
            event=CHORES_EVENT,
        )

        assert "Runs when parental-controls.chores_completed fires" in result
        (lp,) = store.list_loops()
        assert lp["tools"] == "plugin:parental-controls"
        assert lp["next_run"] == ""

    def test_create_scheduled_loop_defaults_to_all_tools(self, store):
        loop_tools.loop_create(
            name="Daily", frequency="daily@08:00", prompt="p", output_channel=1
        )

        assert store.list_loops()[0]["tools"] == "*"

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"frequency": "daily@08:00", "event": CHORES_EVENT}, "not both"),
            ({"frequency": "", "event": "nope.nope"}, "unknown event"),
            (
                {"frequency": "", "event": CHORES_EVENT, "tools": "ghost_tool"},
                "ghost_tool",
            ),
            ({"frequency": ""}, "not a recognised frequency"),
        ],
    )
    @pytest.mark.usefixtures("pc_plugin")
    def test_create_rejects_bad_triggers(self, store, kwargs, match):
        result = loop_tools.loop_create(
            name="x", prompt="p", output_channel=1, **kwargs
        )

        assert match in result
        assert store.list_loops() == []

    @pytest.mark.usefixtures("pc_plugin")
    def test_update_switches_between_event_and_schedule(self, store):
        loop_id = store.create_loop("x", "daily@08:00", "p", 1, datetime.now(UTC))

        loop_tools.loop_update(loop_id, event=CHORES_EVENT)
        lp = store.get_loop(loop_id)
        assert (lp["event"], lp["frequency"], lp["next_run"]) == (CHORES_EVENT, "", "")

        loop_tools.loop_update(loop_id, frequency="every:15m")
        lp = store.get_loop(loop_id)
        assert (lp["event"], lp["frequency"]) == ("", "every:15m")
        assert lp["next_run"]

    @pytest.mark.usefixtures("pc_plugin")
    def test_timezone_update_on_event_loop_keeps_no_schedule(self, store):
        loop_id = _event_loop(store)

        assert "updated" in loop_tools.loop_update(loop_id, timezone="America/Chicago")
        assert store.get_loop(loop_id)["next_run"] == ""

    @pytest.mark.usefixtures("pc_plugin")
    def test_run_and_enable_event_loop(self, store):
        loop_id = _event_loop(store)
        store.update_loop(loop_id, enabled=0)

        assert "only runs when that event fires" in loop_tools.loop_run(loop_id)
        assert "Runs when" in loop_tools.loop_enable(loop_id)
        assert store.get_loop(loop_id)["enabled"]

    @pytest.mark.usefixtures("pc_plugin")
    def test_list_events(self):
        out = loop_tools.loop_list_events()

        assert CHORES_EVENT in out
        assert "Tell the parent." in out


class TestHooksApp:
    """The POST /hooks/<plugin>/<event> endpoint."""

    TOKENS: ClassVar = {"parental-controls": "pc-secret", "other": "other-secret"}

    @pytest.fixture
    def client(self, store, pc_plugin):  # noqa: ARG002 (registers the event)
        self.dispatched = []

        def dispatch(loop, hook):
            # Record at call time; the returned coroutine runs on the client's loop.
            self.dispatched.append((loop["id"], hook))
            return asyncio.sleep(0)

        app = create_hooks_app(store, dispatch, token_lookup=self.TOKENS.get)
        with TestClient(app) as c:
            yield c

    def _post(
        self,
        client,
        token="pc-secret",
        payload=None,
        path=None,
        **headers,
    ):
        path = path or CHORES_EVENT.replace(".", "/")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return client.post(
            f"/hooks/{path}",
            json={"child_name": "Alice"} if payload is None else payload,
            headers=headers,
        )

    @pytest.mark.parametrize("token", [None, "wrong", "other-secret"])
    def test_bad_tokens_rejected(self, client, token):
        assert self._post(client, token=token).status_code == 401

    def test_unknown_plugin_rejected_before_lookup(self, client):
        assert self._post(client, path="ghost/chores_completed").status_code == 401

    def test_undeclared_event_404(self, client):
        assert self._post(client, path="parental-controls/nope").status_code == 404

    def test_payload_validated(self, client):
        resp = self._post(client, payload={"chores": ["dishes"]})

        assert resp.status_code == 422
        assert "child_name" in resp.json()["detail"]

    def test_non_object_payload_rejected(self, client):
        assert self._post(client, payload=["Alice"]).status_code == 422

    def test_no_bound_loops_is_accepted(self, client):
        resp = self._post(client)

        assert resp.status_code == 202
        assert resp.json() == {"run_ids": []}

    def test_dispatches_each_bound_loop(self, client, store):
        first, second = _event_loop(store), _event_loop(store)

        resp = self._post(client, payload={"child_name": "Alice", "chores": ["dishes"]})

        assert resp.status_code == 202
        run_ids = resp.json()["run_ids"]
        assert len(run_ids) == 2
        assert [loop_id for loop_id, _ in self.dispatched] == [first, second]
        hook = self.dispatched[0][1]
        assert hook.payload == {"child_name": "Alice", "chores": ["dishes"]}
        assert hook.event.qualified_name == CHORES_EVENT
        assert [h.run_id for _, h in self.dispatched] == run_ids

    def test_idempotency_key_dedupes(self, client, store):
        _event_loop(store)

        first = self._post(client, **{"Idempotency-Key": "abc"}).json()
        second = self._post(client, **{"Idempotency-Key": "abc"}).json()
        self._post(client, **{"Idempotency-Key": "def"})

        assert second == {"run_ids": first["run_ids"], "duplicate": True}
        assert len(self.dispatched) == 2


class FakeBackend:
    """Minimal LLMBackend: optionally requests tool calls once, then answers."""

    def __init__(self, text="Alice finished her chores.", tool_calls=None, error=None):
        self.text = text
        self.pending_tool_calls = list(tool_calls or [])
        self.error = error
        self.calls = []

    def normalize_tools(self, t):
        return t

    def api_chat(self, messages, system, tools=None, **_):
        if self.error:
            raise self.error
        self.calls.append(
            {"messages": list(messages), "system": system, "tools": tools}
        )
        calls, self.pending_tool_calls = self.pending_tool_calls, []
        return {"tool_calls": calls}

    def extract_tool_calls(self, response):
        return response["tool_calls"]

    def extract_text(self, _response):
        return self.text

    def make_assistant_message(self, _response):
        return {"role": "assistant", "content": ""}

    def make_tool_result_message(self, _id, result):
        return {"role": "tool", "content": result}


class FakeChannel:
    """Records messages sent to a Discord channel."""

    def __init__(self):
        self.sent = []

    async def send(self, content):
        self.sent.append(content)


class TestExecuteEventLoop:
    """LLMBot.execute_loop for event-triggered runs."""

    @pytest.fixture
    def channel(self, monkeypatch):
        channel = FakeChannel()
        # The bot only checks the channel is Messageable before sending.
        monkeypatch.setattr("llmbot.discord_bot.discord.abc.Messageable", FakeChannel)
        return channel

    def _bot(self, store, channel, backend):
        bot = LLMBot(backend, memory_store=store)
        bot.get_channel = lambda _id: channel
        return bot

    def _hook(self):
        return HookEvent(
            event=EVENTS[CHORES_EVENT],
            payload={"child_name": "Alice", "chores": ["dishes"]},
            run_id="run123",
        )

    @pytest.mark.usefixtures("pc_plugin")
    def test_payload_drives_run_with_allowlisted_tools(self, store, channel):
        backend = FakeBackend()
        bot = self._bot(store, channel, backend)
        lp = store.get_loop(_event_loop(store, target="<@1>"))

        asyncio.run(bot.run_event(lp, self._hook()))

        call = backend.calls[0]
        assert call["messages"][0]["content"] == format_event_message(self._hook())
        assert [t["function"]["name"] for t in call["tools"]] == [
            "pc_get_access_status"
        ]
        assert call["system"].startswith("Ask the parent about extra time.")
        assert channel.sent == ["<@1> Alice finished her chores."]
        assert store.get_loop(lp["id"])["last_run"]
        assert store.get_loop(lp["id"])["next_run"] == ""

    @pytest.mark.usefixtures("pc_plugin")
    def test_post_recorded_in_channel_history(self, store, channel):
        bot = self._bot(store, channel, FakeBackend())
        lp = store.get_loop(_event_loop(store))

        asyncio.run(bot.execute_loop(lp, self._hook()))

        note, post = store.get_raw_history(42)
        assert note["role"] == "user"
        assert CHORES_EVENT in note["content"]
        assert '"child_name":"Alice"' in note["content"]
        assert post == {"role": "assistant", "content": "Alice finished her chores."}

    @pytest.mark.usefixtures("pc_plugin")
    def test_history_appends_to_stored_history(self, store, channel):
        store.save_raw_history(42, [{"role": "user", "content": "Darkside: hi"}])
        bot = self._bot(store, channel, FakeBackend())

        asyncio.run(bot.execute_loop(store.get_loop(_event_loop(store)), self._hook()))

        history = store.get_raw_history(42)
        assert history[0] == {"role": "user", "content": "Darkside: hi"}
        assert len(history) == 3

    @pytest.mark.usefixtures("pc_plugin")
    def test_skip_posts_nothing(self, store, channel):
        bot = self._bot(store, channel, FakeBackend(text="SKIP"))

        asyncio.run(bot.execute_loop(store.get_loop(_event_loop(store)), self._hook()))

        assert channel.sent == []
        assert store.get_raw_history(42) == []

    @pytest.mark.usefixtures("pc_plugin")
    def test_failure_posts_notice(self, store, channel):
        bot = self._bot(store, channel, FakeBackend(error=RuntimeError("ollama down")))

        asyncio.run(bot.execute_loop(store.get_loop(_event_loop(store)), self._hook()))

        (notice,) = channel.sent
        assert "run123" in notice
        assert "RuntimeError: ollama down" in notice

    def test_scheduled_run_still_uses_default_message(self, store, channel):
        backend = FakeBackend()
        bot = self._bot(store, channel, backend)
        lp = store.get_loop(
            store.create_loop("Daily", "daily@08:00", "p", 42, datetime.now(UTC))
        )

        asyncio.run(bot.execute_loop(lp))

        assert (
            backend.calls[0]["messages"][0]["content"] == "Run your scheduled task now."
        )
        assert store.get_loop(lp["id"])["next_run"]
        assert "[loop 'Daily' ran]" in store.get_raw_history(42)[0]["content"]
