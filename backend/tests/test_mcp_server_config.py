"""The MCP-only listener beside the public one (contract §2, plan Decision 15).

One process serves the app on two uvicorn servers. The public one (API_PORT)
is unchanged: Traefik-facing, proxy headers from FORWARDED_ALLOW_IPS, the
signal handlers and the app's startup and shutdown hooks. The MCP one
(MCP_API_PORT) runs only while MCP is usable and never on the public port; a
supervisor starts and stops it as the operator turns MCP on and off in the app. It
binds IPv4 only, because the gate checks the raw socket peer against
MCP_ALLOWED_CIDR and refuses an IPv4-mapped IPv6 peer. It never believes
X-Forwarded-For, runs with lifespan off so startup hooks run once, installs no
signal handlers, and stops when the public server does.
"""
from __future__ import annotations

import asyncio
import logging.config
import os
import signal
import sys
from unittest.mock import Mock

import pytest
import uvicorn
from uvicorn.lifespan.off import LifespanOff
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from api import server_config  # noqa: E402
from api.server_config import (  # noqa: E402
    _NoSignalServer,
    build_mcp_uvicorn_config,
    build_uvicorn_config,
    serve,
)
from mcp_helpers import MCP_TOKEN  # noqa: E402

MCP_ON = {"MCP_ENABLED": "true", "MCP_SERVICE_TOKEN": MCP_TOKEN}


async def tiny_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


@pytest.fixture(autouse=True)
def _no_logging_reconfiguration(monkeypatch):
    # Building a uvicorn.Config runs dictConfig, which would reconfigure
    # logging for every later test file; these listeners need none of it.
    monkeypatch.setattr(logging.config, "dictConfig", lambda *_a, **_k: None)
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)


@pytest.fixture
def log(monkeypatch):
    log = Mock()
    monkeypatch.setattr(server_config, "_log", log)
    return log


def _public(port=8011):
    return build_uvicorn_config(tiny_app, host="0.0.0.0", port=port, proxy_headers=True)


def _must_not_run(*_a, **_k):
    raise AssertionError("must not be called")


# --- the MCP listener's config -------------------------------------------------


def test_mcp_config_has_proxy_headers_off_and_lifespan_off():
    c = build_mcp_uvicorn_config(tiny_app, port=8012)
    assert (c.host, c.port, c.proxy_headers, c.lifespan) == ("0.0.0.0", 8012, False, "off")
    assert c.server_header is False


def test_mcp_config_serves_no_websockets():
    # The gate checks http scopes; with ws "none" no websocket scope reaches :8012,
    # so every request there is one the gate checked (contract §2).
    assert build_mcp_uvicorn_config(tiny_app, port=8012).ws == "none"


@pytest.mark.filterwarnings("ignore::DeprecationWarning")   # uvicorn's websockets import, on load()
def test_mcp_listener_never_rewrites_the_peer_and_runs_no_lifespan(monkeypatch):
    # Even with the MCP subnet named as a proxy, X-Forwarded-For is not believed:
    # the gate's CIDR check must see the raw socket peer.
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "172.31.250.0/24")
    c = build_mcp_uvicorn_config(tiny_app, port=8012)
    c.load()
    assert not isinstance(c.loaded_app, ProxyHeadersMiddleware)
    assert c.lifespan_class is LifespanOff
    assert b"server" not in dict(c.encoded_headers)


def test_no_signal_server_leaves_handlers_alone():
    before = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    with _NoSignalServer(build_mcp_uvicorn_config(tiny_app, port=8012)).capture_signals():
        assert {sig: signal.getsignal(sig) for sig in before} == before
    # A plain uvicorn server does take them, so the check above means something.
    with uvicorn.Server(_public()).capture_signals():
        assert signal.getsignal(signal.SIGINT) is not before[signal.SIGINT]
    assert signal.getsignal(signal.SIGINT) is before[signal.SIGINT]


# --- which port the MCP listener should serve on ------------------------------------


def _cfg(**env):
    from mcp_policy import McpConfig

    return McpConfig.from_env(env)


@pytest.mark.parametrize("env,want", [
    ({}, None),                                                           # off
    ({"MCP_ENABLED": "true"}, None),                                      # on, no token
    ({"MCP_ENABLED": "true", "MCP_SERVICE_TOKEN": "t" * 31}, None),       # token under 32 bytes
    ({**MCP_ON, "MCP_ALLOWED_CIDR": "not-a-cidr"}, None),                 # CIDR that does not parse
    ({**MCP_ON, "MCP_API_PORT": "8011"}, None),                           # the public port
    (MCP_ON, 8012),
])
def test_wanted_mcp_port(env, want):
    assert server_config.wanted_mcp_port(_cfg(**env), 8011) == want


# --- serve(): the public listener, with the supervisor beside it ----------------------


def test_serve_runs_the_supervised_public_listener(monkeypatch):
    seen = {}

    async def supervised(public, app, *, environ=None):
        seen.update(public=public, app=app, environ=environ)
        public.started = True

    monkeypatch.setattr(server_config, "_serve_supervised", supervised)
    monkeypatch.setattr(server_config, "run_server", _must_not_run)
    public = _public()
    assert serve(tiny_app, public, environ=MCP_ON) is None
    assert type(seen["public"]) is uvicorn.Server and seen["public"].config is public
    assert seen["app"] is tiny_app and seen["environ"] == MCP_ON


def test_serve_uses_the_event_loop_uvicorn_would(monkeypatch):
    # uvicorn[standard] runs on uvloop; the public listener keeps that loop
    # with the MCP supervisor beside it.
    made = []

    def factory():
        made.append(asyncio.new_event_loop())
        return made[-1]

    async def supervised(public, app, *, environ=None):
        assert asyncio.get_running_loop() is made[0]
        public.started = True

    monkeypatch.setattr(server_config, "_serve_supervised", supervised)
    public = _public()
    monkeypatch.setattr(public, "get_loop_factory", lambda: factory, raising=False)
    serve(tiny_app, public, environ=MCP_ON)
    assert len(made) == 1


def test_serve_exits_3_when_the_public_listener_never_started(monkeypatch):
    async def supervised(public, app, *, environ=None):
        return None                                                       # never sets started

    monkeypatch.setattr(server_config, "_serve_supervised", supervised)
    with pytest.raises(SystemExit) as e:
        serve(tiny_app, _public(), environ=MCP_ON)
    assert e.value.code == 3


def test_serve_swallows_the_interrupt_after_a_graceful_shutdown(monkeypatch):
    # uvicorn re-raises a caught SIGINT once it has shut down; run_server
    # swallows it, and so does serve.
    async def supervised(public, app, *, environ=None):
        public.started = True
        raise KeyboardInterrupt

    monkeypatch.setattr(server_config, "_serve_supervised", supervised)
    assert serve(tiny_app, _public(), environ=MCP_ON) is None


# --- the supervisor: the MCP listener follows the app's switch at runtime ---------------


class _FakeMcp:
    def __init__(self, events, port, fail=None):
        self.events, self.port, self.fail = events, port, fail
        self.should_exit, self.started = False, False

    async def serve(self):
        if self.fail is not None:
            raise self.fail
        self.started = True
        self.events.append(f"mcp up {self.port}")
        while not self.should_exit:
            await asyncio.sleep(0.002)
        self.events.append(f"mcp stopped {self.port}")


class _Switch:
    """Stands in for mcp_settings: an environment the test edits, or an unreadable row."""

    def __init__(self, monkeypatch, env):
        import mcp_settings

        self.env, self.readable, self.running = dict(env), True, []
        monkeypatch.setattr(mcp_settings, "refresh_cache", lambda: {} if self.readable else None)
        monkeypatch.setattr(mcp_settings, "current_config", lambda environ=None: _cfg(**self.env))
        monkeypatch.setattr(mcp_settings, "set_listener_running", self.running.append)


async def _drive(switch, steps, *, public_port=8011, backoff_s=60.0, fail=None):
    """Run the supervisor at a 5 ms interval; each step mutates the switch, then waits."""
    events, made = [], []
    stop = asyncio.Event()

    def make(port):
        made.append(_FakeMcp(events, port, fail=fail))
        return made[-1]

    task = asyncio.create_task(server_config._supervise_mcp(
        tiny_app, public_port, stop, interval_s=0.005, backoff_s=backoff_s, make_server=make))
    for step in steps:
        step(switch)
        await asyncio.sleep(0.05)
    stop.set()
    await task
    return events, made


def test_supervisor_starts_and_stops_the_listener_with_the_switch(monkeypatch):
    switch = _Switch(monkeypatch, {})

    def on(s):
        s.env.update(MCP_ON)

    def off(s):
        s.env["MCP_ENABLED"] = "false"

    events, made = asyncio.run(_drive(switch, [lambda s: None, on, off, on]))
    # Off at first: nothing. On: up. Off: stopped, at once and without a restart of anything else.
    # On again: a fresh listener. The end of the run stops it.
    assert events == ["mcp up 8012", "mcp stopped 8012", "mcp up 8012", "mcp stopped 8012"]
    assert len(made) == 2 and all(server.should_exit for server in made)
    assert True in switch.running and switch.running[-1] is False


def test_supervisor_stops_the_listener_when_the_settings_are_unreadable(monkeypatch):
    switch = _Switch(monkeypatch, MCP_ON)

    def unreadable(s):
        s.readable = False

    events, _ = asyncio.run(_drive(switch, [lambda s: None, unreadable]))
    assert events == ["mcp up 8012", "mcp stopped 8012"]


def test_supervisor_moves_the_listener_when_the_port_changes(monkeypatch):
    switch = _Switch(monkeypatch, MCP_ON)

    def move(s):
        s.env["MCP_API_PORT"] = "8013"

    events, _ = asyncio.run(_drive(switch, [lambda s: None, move]))
    assert events == ["mcp up 8012", "mcp stopped 8012", "mcp up 8013", "mcp stopped 8013"]


@pytest.mark.parametrize("env", [
    {"MCP_ENABLED": "true"},                                              # no token
    {**MCP_ON, "MCP_ALLOWED_CIDR": "0.0.0.0/0"},                          # a CIDR that admits everyone
    {**MCP_ON, "MCP_API_PORT": "8011"},                                   # the public port
])
def test_supervisor_starts_no_listener_when_mcp_is_unusable(monkeypatch, log, env):
    switch = _Switch(monkeypatch, env)
    events, made = asyncio.run(_drive(switch, [lambda s: None]))
    assert events == [] and made == []
    assert all(MCP_TOKEN not in str(c) for c in log.mock_calls)


def test_supervisor_logs_each_state_once(monkeypatch, log):
    switch = _Switch(monkeypatch, {})

    def on(s):
        s.env.update(MCP_ON)

    def same_port(s):
        s.env["MCP_API_PORT"] = "8011"

    asyncio.run(_drive(switch, [lambda s: None, lambda s: None, on, same_port]))
    infos = [c.args[0] for c in log.info.call_args_list]
    assert infos.count("MCP listener off") == 1
    assert any("MCP listener on" in message for message in infos)
    message, *ports = log.error.call_args.args
    assert ports == [8011, 8011] and "MCP_API_PORT" in message and "API_PORT" in message
    assert "MCP listener off" in message and "public" in message


@pytest.mark.parametrize("fail", [SystemExit(1), OSError("address in use")])
def test_a_listener_that_cannot_start_is_retried_only_after_the_backoff(monkeypatch, log, fail):
    # uvicorn calls sys.exit(1) when it cannot bind its port. Uncaught in the
    # task, that would stop the event loop and take the public listener down;
    # retried at once, it would spin.
    switch = _Switch(monkeypatch, MCP_ON)
    events, made = asyncio.run(_drive(switch, [lambda s: None, lambda s: None], fail=fail))
    assert events == [] and len(made) == 1
    assert "MCP listener" in log.error.call_args.args[0]


class _FakePublic:
    def __init__(self, events, fail=None, port=8011):
        self.events, self.fail = events, fail
        self.config = Mock(port=port)

    async def serve(self):
        await asyncio.sleep(0.05)                                         # the supervisor runs meanwhile
        if self.fail is not None:
            raise self.fail
        self.events.append("public done")


async def _recording_supervisor(events):
    async def supervise(app, public_port, stop, *, environ=None):
        events.append(f"supervising {public_port}")
        await stop.wait()
        events.append("supervisor stopped")
    return supervise


def test_serve_supervised_stops_the_supervisor_when_public_exits():
    events = []

    async def run():
        supervise = await _recording_supervisor(events)
        await server_config._serve_supervised(_FakePublic(events), tiny_app, supervise=supervise)

    asyncio.run(run())
    assert events == ["supervising 8011", "public done", "supervisor stopped"]


def test_serve_supervised_stops_the_supervisor_when_public_raises():
    events = []

    async def run():
        supervise = await _recording_supervisor(events)
        await server_config._serve_supervised(_FakePublic(events, fail=RuntimeError("boom")), tiny_app,
                                              supervise=supervise)

    with pytest.raises(RuntimeError):
        asyncio.run(run())
    assert events == ["supervising 8011", "supervisor stopped"]


# --- the entry point ----------------------------------------------------------------


def test_main_tail_calls_serve():
    src = open(os.path.join(BACKEND, "api", "main.py"), encoding="utf-8").read()
    tail = src[src.index('if __name__ == "__main__":'):]
    assert "serve(app, build_uvicorn_config(" in tail and "proxy_headers=True" in tail
    assert "run_server(" not in tail and "uvicorn.run(" not in tail
