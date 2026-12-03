"""The MCP container following the operator's settings in the IntelliStock app (settings_sync).

The api is FakeApi; its /internal/mcp/sync answers from fake.mcp_enabled,
fake.signin and fake.commands, and records each request in fake.syncs.
"""
import json
import uuid

import httpx
import httpx2
import pytest

from fake_api import BASE_URL, SERVICE_TOKEN, FakeApi
from mcp_server import settings_sync
from mcp_server.admin import main as admin_main
from mcp_server.app import build_app, build_deps
from mcp_server.config import load_settings
from mcp_server.crypto import hash_token, new_token
from mcp_server.settings_sync import STALE_S, merged_env, with_secret_files

PUBLIC_BASE = "https://mcp.test:8443"
SOURCES_ENV = {"public_base": "env", "jarvis_client_id": "env", "jarvis_callback_port": "env",
               "extra_allowed_hosts": "env"}


class Mono:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def app_env(env):
    return {**env, "MCP_PUBLIC_BASE": PUBLIC_BASE, "MCP_RP_ID": "mcp.test", "MCP_API_BASE": BASE_URL,
            "MCP_SERVICE_TOKEN": SERVICE_TOKEN}


@pytest.fixture
def fake():
    return FakeApi()


@pytest.fixture
async def deps(app_env, clock, fake):
    built = build_deps(load_settings(app_env), clock=clock, api_transport=fake.transport(), base_env=app_env)
    yield built
    await built.api.aclose()
    built.db.close()


def _command(kind, **args):
    return {"id": uuid.uuid4().hex, "kind": kind, "args": args}


def _seed_user(db, clock, user_id="u-123", username="operator"):
    db.query("INSERT INTO users (user_id, username, enrolled_at, totp_secret_enc) VALUES (?, ?, ?, ?)",
             (user_id, username, clock(), b"sealed"))


# --- merging the app's settings over the environment ---------------------------------------------------


def test_merged_env_takes_only_the_values_saved_in_the_app(app_env):
    answer = {"settings": {"public_base": "https://new.test", "rp_id": "new.test", "jarvis_client_id": "jv",
                           "jarvis_redirect_uri": "http://127.0.0.1:41000/callback",
                           "extra_allowed_hosts": ["a.test", "b.test:8443"],
                           "sources": {"public_base": "app", "jarvis_client_id": "env",
                                       "jarvis_callback_port": "app", "extra_allowed_hosts": "app"}}}
    out = merged_env(app_env, answer)
    assert (out["MCP_PUBLIC_BASE"], out["MCP_RP_ID"]) == ("https://new.test", "new.test")
    assert out["MCP_JARVIS_CLIENT_ID"] == app_env["MCP_JARVIS_CLIENT_ID"]        # "env": this container's own
    assert out["MCP_JARVIS_REDIRECT_URI"] == "http://127.0.0.1:41000/callback"
    assert out["MCP_EXTRA_ALLOWED_HOSTS"] == "a.test,b.test:8443"
    assert out["MCP_SERVICE_TOKEN"] == app_env["MCP_SERVICE_TOKEN"]


@pytest.mark.parametrize("answer", [
    None, {}, {"settings": "x"},
    {"settings": {"public_base": 5, "rp_id": "x", "sources": {"public_base": "app"}}},
    {"settings": {"extra_allowed_hosts": ["a,b"], "sources": {"extra_allowed_hosts": "app"}}},
    {"settings": {"extra_allowed_hosts": "a", "sources": {"extra_allowed_hosts": "app"}}},
])
def test_merged_env_ignores_malformed_answers(app_env, answer):
    assert merged_env(app_env, answer) == app_env


def test_the_rp_id_is_derived_from_the_public_address_when_unset(app_env):
    from mcp_server.settings_sync import desired_settings, with_derived_rp_id

    env = {name: value for name, value in app_env.items() if name != "MCP_RP_ID"}
    assert with_derived_rp_id(env)["MCP_RP_ID"] == "mcp.test"
    assert with_derived_rp_id(app_env)["MCP_RP_ID"] == app_env["MCP_RP_ID"]          # a set one is kept
    assert with_derived_rp_id({"MCP_PUBLIC_BASE": "http://bad"}).get("MCP_RP_ID") is None
    settings, problems = desired_settings(env, None)
    assert problems == [] and settings.rp_id == "mcp.test"


def test_secret_files_fill_only_what_the_environment_lacks(tmp_path):
    (tmp_path / "service_token").write_text("f" * 40 + "\n")
    (tmp_path / "totp_enc_key").write_text("key-from-file\n")
    out = with_secret_files({"MCP_SECRETS_DIR": str(tmp_path), "MCP_TOTP_ENC_KEY": "key-from-env"})
    assert out["MCP_SERVICE_TOKEN"] == "f" * 40
    assert out["MCP_TOTP_ENC_KEY"] == "key-from-env"
    assert with_secret_files({"MCP_SECRETS_DIR": "relative/dir"}) == {"MCP_SECRETS_DIR": "relative/dir"}
    (tmp_path / "service_token").write_bytes(b"x" * 5000)
    assert "MCP_SERVICE_TOKEN" not in with_secret_files({"MCP_SECRETS_DIR": str(tmp_path)})


# --- the switch ---------------------------------------------------------------------------------------------


async def test_the_switch_is_off_until_the_api_says_on(deps, fake):
    assert deps.sync.enabled_now() is False
    assert await deps.sync.tick() is True
    assert deps.sync.enabled_now() is True
    fake.mcp_enabled = False
    await deps.sync.tick()
    assert deps.sync.enabled_now() is False


async def test_a_refusal_turns_mcp_off_at_once(deps, fake):
    await deps.sync.tick()
    fake.service_enabled = False                                     # the api's gate: MCP off, 401
    assert await deps.sync.tick() is False
    assert deps.sync.enabled_now() is False


async def test_an_unreachable_api_turns_mcp_off_once_the_last_answer_is_stale(app_env, clock, fake):
    mono = Mono()
    api = fake.client()
    sync = settings_sync.SettingsSync(api, base_env=app_env, settings=load_settings(app_env), clock=clock,
                                      on_restart=lambda reason: None, monotonic=mono)
    try:
        assert await sync.tick() is True

        def down(request):
            raise httpx.ConnectError("down")

        fake.set_route("POST", "/internal/mcp/sync", 0, down)
        mono.now += STALE_S - 1
        assert await sync.tick() is False and sync.enabled_now() is True
        mono.now += 2
        assert sync.enabled_now() is False
    finally:
        await api.aclose()


async def test_the_server_answers_503_while_mcp_is_off_in_the_app(deps, fake):
    fake.mcp_enabled = False
    app = build_app(deps)
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=PUBLIC_BASE) as http:
        await deps.sync.tick()
        for path in ("/mcp", "/authorize", "/token", "/login", "/enroll"):
            assert (await http.post(path)).json() == {"error": "disabled"}
        fake.mcp_enabled = True
        await deps.sync.tick()
        assert (await http.post("/mcp")).status_code == 401           # on: the bearer check answers now


# --- the report ---------------------------------------------------------------------------------------------


async def test_the_report_carries_state_and_never_a_secret(deps, fake, clock, app_env):
    _seed_user(deps.db, clock)
    family_id, _ = deps.sessions.start(user_id="u-123", client_id="jarvis")
    for _ in range(10):
        deps.throttle.record_failure("Operator", "password")
    await deps.sync.tick()
    report = fake.syncs[-1]["status"]
    assert report["configured"] is True and report["enrolled_users"] == 1 and report["active_sessions"] == 1
    assert report["sessions"][0]["id"] == family_id[:12] and report["sessions"][0]["username"] == "operator"
    assert report["lockouts"] == [{"scope": "user", "username": "operator", "until": pytest.approx(clock() + 60)}]
    assert report["kill_switch"] is False
    assert report["fingerprint"] == deps.settings.signin_fingerprint
    text = json.dumps(fake.syncs)
    assert app_env["MCP_SERVICE_TOKEN"] not in text and app_env["MCP_TOTP_ENC_KEY"] not in text
    assert family_id not in text                                          # only its first 12 characters


# --- commands --------------------------------------------------------------------------------------------------


async def test_an_enrollment_made_in_the_app_opens_once(deps, fake, clock):
    token = new_token("mcpen_")
    command = _command("enroll", username="operator", token_hash=hash_token(token), expires_at=clock() + 9999)
    fake.commands = [command]
    await deps.sync.tick()
    row = deps.db.query_one("SELECT username, expires_at, stage FROM enrollments WHERE token_hash = ?",
                            (hash_token(token),))
    assert (row["username"], row["stage"]) == ("operator", "password")
    assert row["expires_at"] == pytest.approx(clock() + 600)            # never past the link's 10 minutes
    # Acknowledged on the next sync, which the api uses to settle the command.
    await deps.sync.tick()
    assert fake.syncs[-1]["acks"] == [{"id": command["id"], "ok": True, "result": "Enrollment link ready"}]
    assert fake.commands == []


async def test_a_command_delivered_twice_runs_once(deps, fake, clock):
    _seed_user(deps.db, clock)
    deps.sessions.start(user_id="u-123", client_id="jarvis")
    command = _command("revoke_all")
    fake.set_route("POST", "/internal/mcp/sync", 200, {"enabled": True, "commands": [command]})
    await deps.sync.tick()
    deps.sessions.start(user_id="u-123", client_id="jarvis")              # a new session after the revoke
    await deps.sync.tick()
    assert len(deps.sessions.list()) == 1
    acks = [ack for request in fake.requests if request.url.path == "/internal/mcp/sync"
            for ack in json.loads(request.content)["acks"]]
    assert acks[0] == {"id": command["id"], "ok": True, "result": "Revoked 1 session(s)"}


async def test_revoke_one_session_by_its_id(deps, fake, clock):
    _seed_user(deps.db, clock)
    keep, _ = deps.sessions.start(user_id="u-123", client_id="jarvis")
    gone, _ = deps.sessions.start(user_id="u-123", client_id="jarvis")
    fake.commands = [_command("revoke_session", session_id=gone[:12]), _command("revoke_session", session_id="ab" * 6)]
    await deps.sync.tick()
    assert [info.family_id for info in deps.sessions.list()] == [keep]
    await deps.sync.tick()
    results = [ack["result"] for ack in fake.syncs[-1]["acks"]]
    assert results == ["Revoked 1 session", "No active session has that id"]
    assert [event for event in deps.db.query("SELECT event FROM auth_events")][-1]["event"] == "session_revoked"


async def test_clear_lockouts_from_the_app(deps, fake, clock):
    for _ in range(10):
        deps.throttle.record_failure("operator", "password")
    for _ in range(10):
        deps.throttle.record_failure("other", "password")
    fake.commands = [_command("clear_lockout", username="Operator")]
    await deps.sync.tick()
    assert deps.throttle.check("operator") is None
    assert deps.throttle.check("other") is not None
    fake.commands = [_command("clear_lockout")]
    await deps.sync.tick()
    assert deps.throttle.check("other") is None and deps.throttle.active_lockouts() == []


@pytest.mark.parametrize("command", [
    {"id": "not-hex", "kind": "revoke_all", "args": {}},
    {"id": "a" * 32, "kind": "format_disk", "args": {}},
    {"id": "b" * 32, "kind": "enroll", "args": {"username": "x", "token_hash": "short", "expires_at": 1}},
    {"id": "c" * 32, "kind": "revoke_session", "args": {"session_id": "../.."}},
])
async def test_malformed_commands_do_nothing(deps, fake, clock, command):
    _seed_user(deps.db, clock)
    deps.sessions.start(user_id="u-123", client_id="jarvis")
    fake.commands = [command]
    await deps.sync.tick()
    assert len(deps.sessions.list()) == 1
    await deps.sync.tick()
    acks = fake.syncs[-1]["acks"]
    assert all(ack["ok"] is False for ack in acks)
    assert (acks == []) == (command["id"] == "not-hex")


# --- restarting on new sign-in settings ------------------------------------------------------------------------


async def test_new_sign_in_settings_restart_the_server_after_acknowledging(app_env, clock, fake):
    restarts = []
    settings = load_settings(app_env)
    deps = build_deps(settings, clock=clock, api_transport=fake.transport(), base_env=app_env,
                      on_restart=restarts.append)
    try:
        fake.commands = [_command("clear_lockout")]
        fake.signin = {"public_base": "https://new.test", "rp_id": "new.test",
                       "sources": {**SOURCES_ENV, "public_base": "app"}}

        async def no_sleep(seconds):
            raise AssertionError("must restart, not sleep")

        deps.sync._sleep = no_sleep
        await deps.sync.run()
        assert restarts == ["settings changed"]
        assert fake.commands == []                                          # acknowledged before leaving
        assert fake.syncs[-1]["status"]["applied"] is False
    finally:
        await deps.api.aclose()
        deps.db.close()


async def test_the_same_settings_never_restart(deps, fake):
    await deps.sync.tick()
    assert deps.sync.restart_requested is False
    assert fake.syncs[-1]["status"]["applied"] is None                     # first report: not compared yet
    await deps.sync.tick()
    assert fake.syncs[-1]["status"]["applied"] is True


async def test_invalid_app_settings_are_reported_not_applied(deps, fake):
    fake.signin = {"public_base": "http://plain.test", "rp_id": "plain.test",
                   "sources": {**SOURCES_ENV, "public_base": "app"}}
    await deps.sync.tick()
    await deps.sync.tick()
    assert deps.sync.restart_requested is False
    assert fake.syncs[-1]["status"]["applied"] is False
    assert any("MCP_PUBLIC_BASE" in problem for problem in fake.syncs[-1]["status"]["problems"])


# --- a link opened just after it was made ------------------------------------------------------------------------


async def test_an_unknown_link_triggers_one_prompt_sync(deps, fake, clock):
    token = new_token("mcpen_")
    app = build_app(deps)
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=PUBLIC_BASE) as http:
        await deps.sync.tick()
        deps.sync._last_attempt = float("-inf")
        fake.commands = [_command("enroll", username="operator", token_hash=hash_token(token),
                                  expires_at=clock() + 600)]
        page = await http.get("/enroll", params={"t": token})
        assert page.status_code == 200 and "operator" in page.text
        # Garbage links do not make the server hammer the api.
        before = len(fake.syncs)
        for _ in range(5):
            await http.get("/enroll", params={"t": new_token("mcpen_")})
        assert len(fake.syncs) - before <= 1


# --- the admin CLI's unlock (review finding S-1) ---------------------------------------------------------------


def test_cli_unlock(app_env, clock, capsys):
    from mcp_server.authdb import AuthDB
    from mcp_server.throttle import LoginThrottle

    db = AuthDB(load_settings(app_env).db_path)
    throttle = LoginThrottle(db, clock=clock, on_lockout=lambda *a: None)
    for _ in range(10):
        throttle.record_failure("operator", "password")
    db.close()
    import io

    out = io.StringIO()
    assert admin_main(["unlock", "--user", "operator"], env=app_env, out=out, clock=clock,
                      api_transport=FakeApi().transport()) == 0
    assert "Lifted 1 lockout(s)" in out.getvalue()
    db = AuthDB(load_settings(app_env).db_path)
    try:
        assert LoginThrottle(db, clock=clock, on_lockout=lambda *a: None).check("operator") is None
    finally:
        db.close()
