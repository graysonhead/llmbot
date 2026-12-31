# Copyright (C) 2026 Grayson Head
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the healthchecks plugin."""
# ruff: noqa: S101, ANN001, ANN002, ANN003, ANN201, ANN202, ANN204, D102, D103, D107, FBT002, PGH003
# type: ignore

import subprocess

import llmbot_healthchecks as hc
import pytest
import requests

URL = "https://hc.example.net"
UNIT = "restic-backups-home.service"
DOWN_AT = "2026-12-30T08:00:27+00:00"


def _check(slug, status="down", **extra):
    return {
        "name": slug.title(),
        "slug": slug,
        "uuid": f"uuid-{slug}",
        "status": status,
        "started": False,
        "last_ping": DOWN_AT,
        "desc": "",
        "timeout": 86400,
        "grace": 3600,
        **extra,
    }


def _ping(n, kind, time, body=False):
    return {
        "n": n,
        "type": kind,
        "date": f"2026-12-30T{time}.123456+00:00",
        "body_url": "x" if body else None,
    }


FAILED_RUN = [_ping(2, "fail", "08:00:27", body=True), _ping(1, "start", "08:00:00")]
LOG = f"unit={UNIT} host=blue\nrepo already locked"


class FakeResponse:
    """The parts of requests.Response the plugin uses."""

    def __init__(self, data):
        self._data = data
        self.text = data if isinstance(data, str) else ""

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


@pytest.fixture
def server(monkeypatch):
    """Serve canned API responses. Tests change them through the dict."""
    responses = {
        "checks/": {"checks": [_check("home"), _check("web"), _check("ok", "up")]},
        "checks/uuid-home/pings/": {"pings": FAILED_RUN},
        "checks/uuid-home/pings/2/body": LOG,
        "checks/uuid-web/pings/": {"pings": []},
        "checks/uuid-ok/pings/": {"pings": FAILED_RUN},
        "checks/uuid-ok/pings/2/body": LOG,
        "checks/uuid-home/flips/": {"flips": [{"timestamp": DOWN_AT, "up": 0}]},
    }

    def request(method, url, headers, json, timeout):
        assert headers == {"X-Api-Key": "key"}
        assert timeout
        if method == "POST":
            check = url.rpartition("uuid-")[2]
            responses["posted"] = (check, json)
            return FakeResponse(_check(check) | json)
        return FakeResponse(responses[url.removeprefix(f"{URL}/api/v3/")])

    monkeypatch.setattr(requests, "request", request)
    return responses


@pytest.fixture
def started(monkeypatch):
    """Record systemctl calls instead of running them."""
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **_: calls.append(cmd))
    return calls


@pytest.fixture
def call(monkeypatch, server):  # noqa: ARG001
    """Call a registered tool by name."""
    monkeypatch.setenv("HEALTHCHECKS_API_KEY", "key")
    spec = hc.register({"url": f"{URL}/", "host": "blue", "units": [UNIT]})
    assert {t["function"]["name"] for t in spec["tools"]} == set(spec["functions"])
    return lambda name, **kwargs: spec["functions"][name](**kwargs)


def test_list_shows_only_failing_by_default(call):
    out = call("hc_list_checks")
    assert "id: home): down" in out
    assert "id: ok)" not in out
    assert "id: ok)" in call("hc_list_checks", failing_only=False)


def test_list_marks_rerunnable(call):
    home, web = call("hc_list_checks").splitlines()
    assert home.endswith(f"job: {UNIT} on blue; can rerun: yes")
    assert web.endswith("can rerun: no")


def test_failure_log(call):
    assert "repo already locked" in call("hc_get_failure_log", check="Home")


def test_failure_log_without_failure_ping(call, server):
    server["checks/uuid-home/pings/"] = {"pings": []}
    assert "hasn't run" in call("hc_get_failure_log", check="home")


def test_failure_log_ignores_failures_before_last_success(call, server):
    server["checks/uuid-home/pings/"] = {
        "pings": [_ping(3, "success", "09:00:00", body=True), *FAILED_RUN]
    }
    assert "no failure since" in call("hc_get_failure_log", check="home")


def test_update_window(call, server):
    out = call("hc_update_window", check="home", period_hours=168)
    assert out == "Home was period 24h, grace 1h. Now period 168h, grace 1h."
    assert server["posted"] == ("home", {"timeout": 604800})


@pytest.mark.parametrize(
    "args", [{}, {"period_hours": 0}, {"grace_hours": 9000}, {"grace_hours": -1}]
)
def test_update_window_refuses_bad_values(call, server, args):
    assert "Not changed" in call("hc_update_window", check="home", **args)
    assert "posted" not in server


def test_update_window_keeps_schedules(call, server):
    server["checks/"] = {"checks": [_check("home", schedule="0 2 * * *")]}
    assert "0 2 * * *" in call("hc_update_window", check="home", period_hours=1)
    assert "posted" not in server
    call("hc_update_window", check="home", grace_hours=2)
    assert server["posted"] == ("home", {"grace": 7200})


def test_history(call):
    out = call("hc_get_history", check="home")
    assert f"{DOWN_AT} went down" in out
    assert "#2" in out


def test_unknown_check_lists_available(call):
    assert "Available: home, web, ok" in call("hc_get_history", check="nope")


def test_api_error_is_reported(call, monkeypatch):
    def fail(*_, **__):
        msg = "refused"
        raise requests.ConnectionError(msg)

    monkeypatch.setattr(requests, "request", fail)
    assert "Error reaching Healthchecks" in call("hc_list_checks")


def test_rerun_starts_unit(call, started):
    assert f"Started {UNIT}" in call("hc_rerun_job", check="home")
    assert [c[-1] for c in started] == [UNIT]


@pytest.mark.parametrize(
    ("check", "reason"), [("web", "no job"), ("ok", "is up, not down")]
)
def test_rerun_refused(call, started, check, reason):
    assert reason in call("hc_rerun_job", check=check)
    assert not started


@pytest.mark.parametrize(
    "log",
    [
        f"unit={UNIT} host=green\nx",
        "unit=sshd.service host=blue\nx",
        f"some output\nunit={UNIT} host=blue",
    ],
)
def test_rerun_refused_for_other_jobs(call, started, server, log):
    server["checks/uuid-home/pings/2/body"] = log
    assert "no job" in call("hc_rerun_job", check="home")
    assert not started


def test_rerun_only_once_per_failure(call, started, server):
    server["checks/uuid-home/pings/"] = {
        "pings": [
            _ping(4, "fail", "09:00:20"),
            _ping(3, "start", "09:00:00"),
            *FAILED_RUN,
        ]
    }
    assert "already ran again" in call("hc_rerun_job", check="home")
    assert not started


def test_rerun_allowed_for_a_new_failure(call, started, server):
    server["checks/uuid-home/flips/"] = {
        "flips": [
            {"timestamp": "2026-12-30T10:00:00+00:00", "up": 0},
            {"timestamp": "2026-12-30T09:30:00+00:00", "up": 1},
            {"timestamp": DOWN_AT, "up": 0},
        ]
    }
    server["checks/uuid-home/pings/"] = {
        "pings": [
            _ping(4, "fail", "10:00:00", body=True),
            _ping(3, "start", "09:59:00"),
        ]
    }
    server["checks/uuid-home/pings/4/body"] = LOG
    call("hc_rerun_job", check="home")
    assert started


def test_rerun_reports_systemctl_failure(call, monkeypatch):
    def deny(cmd, **_):
        raise subprocess.CalledProcessError(1, cmd, stderr="Access denied\n")

    monkeypatch.setattr(subprocess, "run", deny)
    assert "Access denied" in call("hc_rerun_job", check="home")
