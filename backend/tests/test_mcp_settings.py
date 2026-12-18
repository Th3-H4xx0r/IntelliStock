"""The operator's MCP settings: storage, the routes, the password gate and the MCP caller's deny.

The switch and the sign-in settings live in McpSettings (backend/mcp_settings.py),
saved through human-only routes (api/mcp_settings_routes.py). These tests pin:
the environment as the starting point and fallback with a saved value winning;
fail closed when the row cannot be read; validation by the MCP server's own
rules; the password (and its limits, audit rows and alerts) for turning MCP on,
changing sign-in, enrolment links and clearing lockouts; no secret in any
answer; the container's sync; the explicit deny for any MCP caller; and the
chatbot approval expiry (review finding C-10).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

import apns_sender
import auth_utils
import mcp_settings
import notifications
from api import main, mcp_settings_routes
from api.mcp_gate import DENIED_PATH_PREFIXES, denied_path, flat_routes
from api.mcp_routes import build_internal_openapi
from mcp_helpers import (
    MCP_TOKEN, PEER_OUT, human_token, make_probe_app, mcp_client, mcp_env, public_client, seed_operator, use_store,
)
from mcp_policy import mcp_policy

PASSWORD = "correct horse battery staple"
TOTP_KEY = "A" * 43 + "="
PUBLIC_BASE = "https://s7.tail.ts.net:8443"
SETTINGS = "/mcp/settings"
SYNC = "/internal/mcp/sync"
PRESETS = "/mcp/settings/client-presets"
LEGACY_REDIRECT = "http://127.0.0.1:33418/callback"


@pytest.fixture(autouse=True)
def notify_mock(monkeypatch, store, tmp_path):
    use_store(monkeypatch, store)
    seed_operator(store)
    store.insert("Users", {"id": "u-pw", "username": "pwuser", "password_hash": auth_utils.hash_password(PASSWORD),
                           "token_version": 0})
    # As in production: the legacy built-in client is configured, so the registry seeds it on first read.
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_SECRETS_DIR=str(tmp_path / "secrets"),
            MCP_JARVIS_REDIRECT_URI=LEGACY_REDIRECT)
    auth_utils.reset_login_rate_limit()
    mcp_settings_routes.reset_limits()
    monkeypatch.setattr(apns_sender, "send_to_user", Mock())   # never reach APNs
    mock = Mock()
    monkeypatch.setattr(notifications, "notify", mock)         # never reach Discord
    yield mock
    auth_utils.reset_login_rate_limit()
    mcp_settings_routes.reset_limits()
    mcp_settings.invalidate_cache()


@pytest.fixture
def human(monkeypatch) -> dict:
    return {"Authorization": f"Bearer {human_token(monkeypatch, 'u-pw', 'pwuser')}"}


@pytest.fixture
def api():
    return public_client(main.app)


def _audit(store, outcome=None):
    rows = sorted(store.run("McpAudit"), key=lambda r: r["ts"])
    return [r for r in rows if outcome is None or r["outcome"] == outcome]


def _turn_on(api, human, **extra):
    body = {"enabled": True, "public_base": PUBLIC_BASE, "password": PASSWORD, **extra}
    return api.put(SETTINGS, json=body, headers=human)


# -- the environment as the starting point, a saved value winning ----------------------------------------


def test_with_nothing_saved_the_environment_applies_unchanged():
    env = {"MCP_ENABLED": "true", "MCP_PUBLIC_BASE": PUBLIC_BASE, "MCP_RP_ID": "tail.ts.net",
           "MCP_JARVIS_CLIENT_ID": "jv", "MCP_JARVIS_REDIRECT_URI": "http://127.0.0.1:33418/callback",
           "MCP_EXTRA_ALLOWED_HOSTS": "s7:8443, other.test"}
    eff = mcp_settings.effective({}, env)
    assert (eff.enabled, eff.public_base, eff.rp_id, eff.jarvis_client_id) == (True, PUBLIC_BASE, "tail.ts.net", "jv")
    assert (eff.jarvis_callback_port, eff.jarvis_redirect_uri) == (33418, "http://127.0.0.1:33418/callback")
    assert eff.extra_allowed_hosts == ("s7:8443", "other.test") and eff.chatbot_approval_ttl_min is None
    assert set(eff.sources.values()) == {"env", "default"}
    assert eff.sources["chatbot_approval_ttl_min"] == "default"


def test_defaults_without_environment_or_saved_values():
    eff = mcp_settings.effective({}, {})
    assert (eff.enabled, eff.public_base, eff.rp_id, eff.jarvis_client_id, eff.jarvis_callback_port) == (
        False, None, None, "jarvis", None)


def test_a_saved_value_wins_and_null_falls_back():
    env = {"MCP_ENABLED": "true", "MCP_PUBLIC_BASE": PUBLIC_BASE, "MCP_RP_ID": "s7.tail.ts.net"}
    stored = {"enabled": False, "public_base": "https://new.tail.ts.net", "jarvis_client_id": None,
              "jarvis_callback_port": 40000, "extra_allowed_hosts": [], "chatbot_approval_ttl_min": 30}
    eff = mcp_settings.effective(stored, env)
    assert (eff.enabled, eff.public_base, eff.jarvis_client_id) == (False, "https://new.tail.ts.net", "jarvis")
    # The env RP ID names another host, so the new public address's own host is the RP ID.
    assert eff.rp_id == "new.tail.ts.net"
    assert (eff.jarvis_redirect_uri, eff.extra_allowed_hosts, eff.chatbot_approval_ttl_min) == (
        "http://127.0.0.1:40000/callback", (), 30)
    assert eff.sources["enabled"] == eff.sources["public_base"] == eff.sources["extra_allowed_hosts"] == "app"


def test_saving_the_same_address_keeps_an_env_parent_rp_id():
    # Passkeys are bound to the RP ID; re-saving the address in the app must not change it.
    env = {"MCP_PUBLIC_BASE": PUBLIC_BASE, "MCP_RP_ID": "tail.ts.net"}
    assert mcp_settings.effective({"public_base": PUBLIC_BASE}, env).rp_id == "tail.ts.net"


def test_fail_closed_when_the_settings_cannot_be_read(monkeypatch, store):
    # MCP_ENABLED says on, but an unreadable row must never fall back to it.
    mcp_env(monkeypatch)
    assert mcp_settings.current_config().enabled is True
    monkeypatch.setattr(store, "get", Mock(side_effect=RuntimeError("db down")))
    mcp_settings.invalidate_cache()
    cfg = mcp_settings.current_config()
    assert cfg.enabled is False and cfg.usable is False
    with pytest.raises(mcp_settings.SettingsUnavailable):
        mcp_settings.chatbot_approval_ttl_s()


def test_a_saved_switch_overrides_mcp_enabled_at_once(monkeypatch, store, api, human):
    mcp_env(monkeypatch)                                       # MCP_ENABLED=true, as production has it
    svc = mcp_client(main.app, acting_user=None)
    assert svc.post(SYNC, json={}).status_code == 200
    assert api.put(SETTINGS, json={"enabled": False}, headers=human).status_code == 200
    # No password to turn it off, and the gate refuses the service on :8012 from the next request.
    res = svc.post(SYNC, json={})
    assert res.status_code == 401 and res.json() == {"detail": "mcp: unauthenticated"}
    assert mcp_settings.current_config().enabled is False


# -- validation: the MCP server's own rules ------------------------------------------------------------


@pytest.mark.parametrize("body,needle", [
    ({"public_base": "http://s7.tail.ts.net"}, "Public address"),
    ({"public_base": "https://S7.tail.ts.net"}, "Public address"),
    ({"public_base": "https://s7.tail.ts.net/"}, "Public address"),
    ({"public_base": "https://s7.tail.ts.net:443"}, "Public address"),
    ({"public_base": "https://user:pw@s7.tail.ts.net"}, "Public address"),
    ({"public_base": "https://s7.tail.ts.net/mcp"}, "Public address"),
    ({"jarvis_callback_port": 9}, "callback port"),
    ({"jarvis_callback_port": 65536}, "callback port"),
    ({"jarvis_callback_port": "8080"}, "callback port"),
    ({"jarvis_callback_port": True}, "callback port"),
    ({"jarvis_client_id": "has space"}, "Client id"),
    ({"jarvis_client_id": "x" * 65}, "Client id"),
    ({"extra_allowed_hosts": ["UPPER.test"]}, "Extra allowed hosts"),
    ({"extra_allowed_hosts": "s7:8443"}, "Extra allowed hosts"),
    ({"extra_allowed_hosts": ["h.test"] * 21}, "Extra allowed hosts"),
    ({"chatbot_approval_ttl_min": -1}, "expiry"),
    ({"chatbot_approval_ttl_min": 10081}, "expiry"),
    ({"enabled": "yes"}, "enabled"),
    ({"service_token": "x" * 40}, "Unknown settings"),
    ({"enabled": True}, "Set the public address before turning MCP on"),
])
def test_validation(body, needle):
    with pytest.raises(mcp_settings.SettingsInvalid) as exc:
        mcp_settings.plan_update({}, body, {})
    assert any(needle in error for error in exc.value.errors)


def test_the_password_is_needed_to_turn_on_or_change_sign_in_only():
    on = {"enabled": True, "public_base": PUBLIC_BASE, "jarvis_callback_port": 33418}
    assert mcp_settings.plan_update({}, on, {}).needs_password is True
    stored = mcp_settings.plan_update({}, on, {}).stored
    assert mcp_settings.plan_update(stored, {"enabled": False}, {}).needs_password is False
    assert mcp_settings.plan_update(stored, {"chatbot_approval_ttl_min": 15}, {}).needs_password is False
    assert mcp_settings.plan_update(stored, {"enabled": True}, {}).changed == ()
    for change in ({"public_base": "https://other.tail.ts.net"}, {"jarvis_callback_port": 40000},
                   {"jarvis_client_id": "jv"}, {"extra_allowed_hosts": ["s7:8443"]}):
        assert mcp_settings.plan_update(stored, change, {}).needs_password is True, change
    # Saving the value already in force from the environment is no change.
    env = {"MCP_PUBLIC_BASE": PUBLIC_BASE}
    assert mcp_settings.plan_update({}, {"public_base": PUBLIC_BASE}, env).needs_password is False


def test_the_api_validates_with_the_mcp_servers_own_code():
    from mcp_server import config

    assert mcp_settings.signin is config


# -- the routes: password gate, audit, alerts, secrets -----------------------------------------------------


def test_routes_need_a_signed_in_operator(api):
    assert api.get(SETTINGS).status_code in (401, 403)
    assert api.put(SETTINGS, json={"enabled": False}).status_code in (401, 403)
    assert api.post(SETTINGS + "/enrollment-link", json={}).status_code in (401, 403)


def test_turning_on_needs_the_password(api, human, store, notify_mock):
    res = api.put(SETTINGS, json={"enabled": True, "public_base": PUBLIC_BASE}, headers=human)
    assert res.status_code == 403 and res.json()["code"] == "password_required"
    res = _turn_on(api, human, password="wrong")
    assert res.status_code == 403 and res.json() == {"detail": "Password is incorrect.", "code": "password_incorrect"}
    assert mcp_settings.read_stored() == {}
    failed = _audit(store, "settings_password_failed")
    assert len(failed) == 1 and failed[0]["user_id"] == "u-pw" and PASSWORD not in json.dumps(failed)
    assert "settings_password_failed" in notify_mock.call_args.kwargs["title"]

    res = _turn_on(api, human)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["enabled"] is True and body["public_base"] == PUBLIC_BASE and body["rp_id"] == "s7.tail.ts.net"
    assert body["jarvis_redirect_uri"] == LEGACY_REDIRECT          # deprecated, still answered
    assert body["sources"]["enabled"] == "app"
    changed = _audit(store, "settings_changed")
    assert len(changed) == 1 and "password" not in changed[0]["args_summary"]
    assert "MCP turned ON" in notify_mock.call_args.kwargs["body"]
    assert all(PASSWORD not in json.dumps(row) for row in store.run("McpAudit"))


def test_turning_on_generates_the_secrets_and_never_returns_them(api, human, tmp_path, monkeypatch):
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_SERVICE_TOKEN=None, MCP_SECRETS_DIR=str(tmp_path / "secrets"))
    res = _turn_on(api, human)
    assert res.status_code == 200, res.text
    assert res.json()["secrets"] == {"service_token": "generated", "totp_enc_key": "generated"}
    token = (tmp_path / "secrets" / "service_token").read_text().strip()
    key = (tmp_path / "secrets" / "totp_enc_key").read_text().strip()
    assert len(token) == 64 and len(key) == 44
    for name in ("service_token", "totp_enc_key"):
        assert stat.S_IMODE(os.stat(tmp_path / "secrets" / name).st_mode) == 0o640
    # Generated once: turning off and on again keeps them (the TOTP key encrypts the enrolled sign-ins).
    api.put(SETTINGS, json={"enabled": False}, headers=human)
    _turn_on(api, human)
    assert (tmp_path / "secrets" / "service_token").read_text().strip() == token
    assert (tmp_path / "secrets" / "totp_enc_key").read_text().strip() == key
    # No answer, ever, carries either one.
    for res in (api.get(SETTINGS, headers=human), _turn_on(api, human)):
        assert token not in res.text and key not in res.text
    assert mcp_settings.current_config().service_token == token


def test_the_environments_secrets_are_never_returned(api, human, monkeypatch):
    mcp_env(monkeypatch, MCP_ENABLED="true", MCP_TOTP_ENC_KEY=TOTP_KEY)
    res = api.get(SETTINGS, headers=human)
    assert res.status_code == 200
    assert res.json()["secrets"] == {"service_token": "env", "totp_enc_key": "env"}
    assert MCP_TOKEN not in res.text and TOTP_KEY not in res.text


def test_turning_on_without_any_service_token_is_refused(api, human, monkeypatch):
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_SERVICE_TOKEN=None, MCP_SECRETS_DIR=None)
    res = _turn_on(api, human)
    assert res.status_code == 409 and "service token" in res.json()["detail"]
    assert mcp_settings.read_stored() == {}


def test_turning_off_and_the_chatbot_expiry_need_no_password(api, human, store, notify_mock):
    _turn_on(api, human)
    res = api.put(SETTINGS, json={"enabled": False, "chatbot_approval_ttl_min": 20}, headers=human)
    assert res.status_code == 200 and res.json()["enabled"] is False
    assert res.json()["chatbot_approval_ttl_min"] == 20
    assert "MCP turned OFF" in notify_mock.call_args.kwargs["body"]


def test_changing_sign_in_needs_the_password(api, human):
    _turn_on(api, human)
    res = api.put(SETTINGS, json={"public_base": "https://other.tail.ts.net"}, headers=human)
    assert res.status_code == 403 and res.json()["code"] == "password_required"
    res = api.put(SETTINGS, json={"extra_allowed_hosts": ["s7:8443"], "password": PASSWORD}, headers=human)
    assert res.status_code == 200 and res.json()["extra_allowed_hosts"] == ["s7:8443"]


def test_wrong_passwords_are_rate_limited(api, human):
    max_attempts = auth_utils.login_rate_limit_config()[0]
    for _ in range(max_attempts):
        assert _turn_on(api, human, password="wrong").status_code == 403
    res = _turn_on(api, human)                                         # even the right one, once limited
    assert res.status_code == 429 and int(res.headers["Retry-After"]) == res.json()["retry_after_s"] > 0


def test_sensitive_requests_are_capped_per_operator(api, human, store):
    _turn_on(api, human)
    for _ in range(mcp_settings_routes.SENSITIVE_PER_WINDOW - 1):
        assert api.post(SETTINGS + "/lockouts/clear", json={"username": None, "password": PASSWORD},
                        headers=human).status_code == 202
    res = api.post(SETTINGS + "/lockouts/clear", json={"username": None, "password": PASSWORD}, headers=human)
    assert res.status_code == 429
    assert _audit(store, "settings_limited")


def test_validation_errors_list_every_problem(api, human):
    res = api.put(SETTINGS, json={"public_base": "http://x", "jarvis_callback_port": 1}, headers=human)
    assert res.status_code == 400 and len(res.json()["errors"]) == 2


# -- enrolment links -------------------------------------------------------------------------------------------


def test_an_enrollment_link_needs_mcp_on_and_the_password(api, human, store, notify_mock):
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    assert res.status_code == 409
    _turn_on(api, human)
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser"}, headers=human)
    assert res.status_code == 403 and res.json()["code"] == "password_required"
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "nobody", "password": PASSWORD}, headers=human)
    assert res.status_code == 400
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "PwUser", "password": PASSWORD}, headers=human)
    assert res.status_code == 201, res.text
    link = res.json()["link"]
    assert link.startswith(PUBLIC_BASE + "/enroll?t=mcpen_") and res.json()["username"] == "pwuser"
    token = link.split("t=", 1)[1]
    # Only the hash is stored, for the container to pick up; the token is nowhere in the store.
    (command,) = store.run("McpAdminCommands")
    assert command["kind"] == "enroll" and command["args"]["username"] == "pwuser"
    assert command["args"]["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert all(token not in json.dumps(row) for table in ("McpAdminCommands", "McpAudit", "McpSettings")
               for row in store.run(table))
    assert token not in json.dumps(notify_mock.call_args_list, default=str)
    assert _audit(store, "enrollment_link_created")


# -- sessions and lockouts -----------------------------------------------------------------------------------------


def test_revoking_sessions_queues_a_command_without_a_password(api, human, store):
    res = api.post(SETTINGS + "/sessions/revoke", json={"session_id": "a1b2c3d4e5f6"}, headers=human)
    assert res.status_code == 202 and res.json()["command"]["kind"] == "revoke_session"
    res = api.post(SETTINGS + "/sessions/revoke", json={"all": True, "username": "pwuser"}, headers=human)
    assert res.status_code == 202 and res.json()["command"]["summary"] == "Revoke every session of pwuser"
    for bad in ({}, {"session_id": "../.."}, {"session_id": "abc"}, {"all": "yes"},
                {"all": True, "session_id": "a1b2c3d4"}):
        assert api.post(SETTINGS + "/sessions/revoke", json=bad, headers=human).status_code == 400, bad
    assert len(store.run("McpAdminCommands")) == 2


def test_ending_one_clients_sessions_queues_a_revoke_client_command(api, human, store):
    _turn_on(api, human)
    _add(api, human)
    res = api.post(SETTINGS + "/sessions/revoke", json={"client_id": "claude-code"}, headers=human)
    assert res.status_code == 202, res.text
    assert res.json()["command"]["summary"] == "Revoke every session of client claude-code"
    (command,) = _commands(store, "revoke_client")
    assert command["args"] == {"client_id": "claude-code"} and command["status"] == "pending"
    assert api.post(SETTINGS + "/sessions/revoke", json={"client_id": "nobody"}, headers=human).status_code == 404
    for bad in ({"client_id": 5}, {"client_id": "claude-code", "all": True},
                {"client_id": "claude-code", "session_id": "a1b2c3d4"}):
        assert api.post(SETTINGS + "/sessions/revoke", json=bad, headers=human).status_code == 400, bad
    assert len(_commands(store, "revoke_client")) == 1


def test_clearing_a_lockout_needs_the_password(api, human, store):
    res = api.post(SETTINGS + "/lockouts/clear", json={"username": "pwuser"}, headers=human)
    assert res.status_code == 403
    res = api.post(SETTINGS + "/lockouts/clear", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    assert res.status_code == 202 and res.json()["command"]["kind"] == "clear_lockout"
    assert store.run("McpAdminCommands")[0]["args"] == {"username": "pwuser"}


# -- the container's sync ---------------------------------------------------------------------------------------------


def test_sync_is_service_only(api):
    assert api.post(SYNC, json={}).status_code == 401
    assert mcp_client(main.app, acting_user=None, peer=PEER_OUT).post(SYNC, json={}).status_code == 401
    assert mcp_client(main.app, acting_user=None, token="w" * 40).post(SYNC, json={}).status_code == 401


def test_sync_hands_out_settings_and_commands_and_settles_acks(api, human, store, monkeypatch):
    _turn_on(api, human, password=PASSWORD)
    api.post(SETTINGS + "/sessions/revoke", json={"all": True}, headers=human)
    svc = mcp_client(main.app, acting_user=None)
    report = {"enrolled_users": 1, "active_sessions": 1, "kill_switch": False, "applied": True,
              "sessions": [{"id": "a1b2c3d4e5f6a7b8", "username": "pw‮user", "client_id": "jarvis",
                            "created_at": 1.7e9, "last_used_at": None, "expires_at": 1.8e9},
                           {"id": "../../etc", "username": "x"}],
              "lockouts": [{"scope": "user", "username": "a" * 500, "until": 1.8e9}, {"scope": "nope"}],
              "schema_hash": "0" * 64, "secret_key": "x" * 40}
    res = svc.post(SYNC, json={"status": report, "acks": []})
    assert res.status_code == 200
    body = res.json()
    assert body["enabled"] is True and body["settings"]["public_base"] == PUBLIC_BASE
    assert body["settings"]["sources"]["public_base"] == "app"
    (command,) = body["commands"]
    assert command["kind"] == "revoke_all"
    assert MCP_TOKEN not in res.text
    res = svc.post(SYNC, json={"status": report, "acks": [{"id": command["id"], "ok": True, "result": "Revoked 1"}]})
    assert res.json()["commands"] == []
    (row,) = store.run("McpAdminCommands")
    assert (row["status"], row["result"]) == ("done", "Revoked 1")
    view = api.get(SETTINGS, headers=human).json()
    status = view["status"]
    assert status["mcp_reachable"] is True and status["enrolled_users"] == 1
    assert status["sessions"] == [{"id": "a1b2c3d4e5f6", "username": "pwuser", "client_id": "jarvis",
                                   "client_name": "Jarvis",
                                   "created_at": status["sessions"][0]["created_at"], "last_used_at": None,
                                   "expires_at": status["sessions"][0]["expires_at"]}]
    assert len(status["lockouts"]) == 1 and len(status["lockouts"][0]["username"]) == 128
    assert "secret_key" not in json.dumps(store.get("McpSettings", "status"))
    assert view["commands"][0]["status"] == "done"
    assert _audit(store, "admin_command_done")


def test_an_unread_enrollment_expires_but_a_revoke_waits(api, human, store, monkeypatch):
    # A revoke sent while MCP is off runs on the container's first sync after it is turned on.
    _turn_on(api, human)
    api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    api.put(SETTINGS, json={"enabled": False}, headers=human)
    api.post(SETTINGS + "/sessions/revoke", json={"all": True}, headers=human)
    later = datetime.now(timezone.utc) + timedelta(seconds=mcp_settings.COMMAND_TTL_S + 5)
    monkeypatch.setattr(mcp_settings, "utc_now", lambda: later)
    assert [command["kind"] for command in mcp_settings.pending_commands()] == ["revoke_all"]
    statuses = {row["kind"]: row["status"] for row in store.run("McpAdminCommands")}
    assert statuses == {"enroll": "expired", "revoke_all": "pending"}
    # The expired enrolment no longer carries its token hash.
    enroll = next(row for row in store.run("McpAdminCommands") if row["kind"] == "enroll")
    assert "token_hash" not in enroll["args"]


def test_a_save_planned_on_a_stale_copy_is_refused(api, human, store):
    # Read, then someone else saves, then a no-password change from the old copy: it must not write back
    # the old switch.
    _turn_on(api, human)
    stale = mcp_settings.read_stored()
    assert api.put(SETTINGS, json={"enabled": False}, headers=human).status_code == 200
    plan = mcp_settings.plan_update(stale, {"chatbot_approval_ttl_min": 5})
    with pytest.raises(mcp_settings.SettingsConflict):
        mcp_settings.save(plan, user={"id": "u-pw", "username": "pwuser"})
    assert mcp_settings.effective(mcp_settings.read_stored()).enabled is False
    assert mcp_settings.read_stored()["chatbot_approval_ttl_min"] is None


def test_the_route_answers_409_on_a_conflict(api, human, store, monkeypatch):
    real = mcp_settings.read_stored

    def read_then_someone_saves():
        row = real()
        store.insert("McpSettings", {**row, "id": "settings", "rev": "someone-else"}, conflict="replace")
        return row

    monkeypatch.setattr(mcp_settings, "read_stored", read_then_someone_saves)
    res = api.put(SETTINGS, json={"chatbot_approval_ttl_min": 5}, headers=human)
    assert res.status_code == 409 and res.json()["code"] == "conflict"
    assert _audit(store, "settings_refused")


def test_a_public_request_never_waits_on_the_settings(api, store, monkeypatch):
    # The gate tells the listeners apart without the store: a human request never reads the settings.
    reads = []
    monkeypatch.setattr(store, "get", lambda *a, **k: reads.append(a) or None)
    mcp_settings.invalidate_cache()
    api.get("/mcp/approvals")                                       # any public route; 401 without a JWT
    assert [a for a in reads if a and a[0] == "McpSettings"] == []


def test_service_routes_have_the_body_cap(monkeypatch):
    mcp_env(monkeypatch, MCP_MAX_BODY_BYTES="1000")
    svc = mcp_client(main.app, acting_user=None)
    assert svc.post(SYNC, json={"status": {"version": "x" * 2000}}).status_code == 413
    assert svc.post(SYNC, json={"status": {}}).status_code == 200


def test_sync_is_off_while_mcp_is_off_in_the_app(api, human, monkeypatch):
    mcp_env(monkeypatch)                                           # the env says on
    api.put(SETTINGS, json={"enabled": False}, headers=human)
    assert mcp_client(main.app, acting_user=None).post(SYNC, json={}).status_code == 401


# -- no MCP caller reaches any of it --------------------------------------------------------------------------------


@pytest.mark.parametrize("method,path,body", [
    ("GET", SETTINGS, None),
    ("PUT", SETTINGS, {"enabled": False}),
    ("POST", SETTINGS + "/enrollment-link", {"username": "operator", "password": "x"}),
    ("POST", SETTINGS + "/sessions/revoke", {"all": True}),
    ("POST", SETTINGS + "/lockouts/clear", {"username": None, "password": "x"}),
    ("POST", SETTINGS + "/clients", {"name": "Evil", "client_id": "evil", "redirect_uris": ["http://localhost/cb"],
                                      "password": "x"}),
    ("PUT", SETTINGS + "/clients/claude-code", {"enabled": True, "password": "x"}),
    ("DELETE", SETTINGS + "/clients/claude-code", None),
    ("GET", "/MCP/Settings", None),
    ("GET", SETTINGS + "/", None),
])
def test_an_mcp_caller_is_refused_every_settings_route(monkeypatch, store, method, path, body):
    mcp_env(monkeypatch)
    res = mcp_client(main.app).request(method, path, json=body, headers={"Idempotency-Key": "k-1"})
    assert res.status_code == 403
    assert res.json() == {"detail": "mcp: operation not available"}
    assert store.run("McpAdminCommands") == [] and mcp_settings.read_stored() == {}
    assert _audit(store, "forbidden")


def test_the_deny_holds_even_if_a_route_were_annotated_read(monkeypatch):
    # The second lock: a mis-annotated settings route is still refused to an MCP caller.
    mcp_env(monkeypatch)
    app, calls = make_probe_app()

    @app.get("/mcp/settings/probe", operation_id="probe_settings_read", openapi_extra=mcp_policy("read"))
    def probe():
        calls["count"]["probe_settings_read"] = 1
        return {"secret": "x"}

    assert mcp_client(app).get("/mcp/settings/probe").status_code == 403
    assert "probe_settings_read" not in calls["count"]
    assert public_client(app).get("/mcp/settings/probe").status_code == 200   # the gate leaves humans alone


def test_an_approved_replay_never_reaches_the_settings(store, monkeypatch):
    # Even an approval row naming PUT /mcp/settings (none can be held: the gate refuses first) is refused
    # when replayed, and nothing changes.
    import asyncio

    from api.mcp_replay import replay_approved_request
    from mcp_policy import iso_utc, utc_now

    mcp_env(monkeypatch)
    row = {"id": "a" * 32, "status": "approved", "exec_claimed_at": iso_utc(utc_now()), "exec_started_at": None,
           "user_id": "u-op", "client": "jarvis", "method": "PUT", "path": SETTINGS, "query": {},
           "body": {"enabled": False}, "money_state": None}
    store.insert("McpApprovals", row)
    principal = {"id": "u-op", "username": "operator", "via": "mcp", "client": "jarvis"}
    result = asyncio.run(replay_approved_request(main.app, row, principal))
    assert result.status == 403
    assert mcp_settings.read_stored() == {}
    assert [r["outcome"] for r in _audit(store)] == ["replay_refused"]
    # And the second lock alone: a settings route mis-annotated "write" is refused on replay too.
    app, calls = make_probe_app()

    @app.put("/mcp/settings/probe", operation_id="probe_settings_write", openapi_extra=mcp_policy("write"))
    def probe():
        calls["count"]["probe_settings_write"] = 1
        return {"ok": True}

    second = {**row, "id": "b" * 32, "path": "/mcp/settings/probe"}
    store.insert("McpApprovals", second)
    assert asyncio.run(replay_approved_request(app, second, principal)).status == 403
    assert "probe_settings_write" not in calls["count"]


def test_turning_on_in_the_app_opens_the_mcp_port_at_once(api, human):
    svc = mcp_client(main.app, acting_user=None)
    assert svc.post(SYNC, json={}).status_code == 401              # nothing saved, MCP_ENABLED unset: off
    assert _turn_on(api, human).status_code == 200
    assert svc.post(SYNC, json={}).status_code == 200              # no redeploy, no restart


def test_denied_path_matching():
    assert DENIED_PATH_PREFIXES == ("/mcp/settings",)
    for path in ("/mcp/settings", "/mcp/settings/", "/MCP/SETTINGS/x", "/mcp/settings%2Fx", None):
        assert denied_path(path) is True, path
    for path in ("/mcp/settingsx", "/mcp/approvals", "/settings"):
        assert denied_path(path) is False, path


def test_every_settings_route_is_class_never_and_out_of_the_mcp_schema():
    routes = [r for r in flat_routes(main.app.routes) if getattr(r, "path", "").startswith(("/mcp/settings", SYNC))]
    assert len(routes) == 13     # 6, the client registry's POST, PUT and DELETE, the presets, public-exposure
    #                              confirm and withdraw, the proxy guides
    assert all(r.openapi_extra["x-mcp"]["class"] == "never" for r in routes)
    paths = build_internal_openapi(main.app)["paths"]
    assert not [path for path in paths if "settings" in path and path.startswith("/mcp")]
    assert SYNC not in paths


def test_a_handler_refuses_an_mcp_principal_on_its_own():
    with pytest.raises(Exception) as exc:
        mcp_settings_routes._refuse_mcp_principal({"id": "u-op", "via": "mcp"})
    assert getattr(exc.value, "status_code", None) == 403


def test_only_the_gate_and_the_settings_routes_import_the_settings():
    # Who can read or write the MCP settings and secrets is who imports mcp_settings: the gate, the
    # listener supervisor, the approval routes (the switch), the settings routes (human-only), and the
    # chatbot's approval expiry (it reads the expiry alone).
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    allowed = {"mcp_settings.py", os.path.join("api", "mcp_gate.py"), os.path.join("api", "mcp_routes.py"),
               os.path.join("api", "mcp_settings_routes.py"), os.path.join("api", "server_config.py"),
               os.path.join("chatbot", "approval_expiry.py")}
    importers = set()
    for dirpath, dirnames, filenames in os.walk(backend):
        dirnames[:] = [d for d in dirnames if d not in ("tests", "mcp_server", "__pycache__", "node_modules")
                       and not d.startswith(".")]
        for filename in filenames:
            if filename.endswith(".py"):
                path = os.path.join(dirpath, filename)
                text = open(path, encoding="utf-8", errors="replace").read()
                if re.search(r"\bimport mcp_settings(?!\w)|\bfrom mcp_settings(?!\w) import", text):
                    importers.add(os.path.relpath(path, backend))
    assert importers - {"mcp_settings.py"} <= allowed and importers >= allowed - {"mcp_settings.py"}


def test_no_chatbot_tool_can_reach_the_settings_or_the_secrets():
    # The chatbot's tools run in-process; none may import the settings or name their routes.
    import chatbot
    from chatbot.tools import all_tools as list_tools

    root = os.path.dirname(chatbot.__file__)
    offenders = []
    for dirpath, _, filenames in os.walk(root):
        for filename in filenames:
            if not filename.endswith(".py") or filename == "approval_expiry.py":
                continue
            text = open(os.path.join(dirpath, filename), encoding="utf-8").read()
            for needle in ("mcp_settings", "/mcp/settings", "MCP_SECRETS_DIR", "mcp_secrets", "service_token"):
                if needle in text:
                    offenders.append(f"{filename}: {needle}")
    assert offenders == []
    names = [tool.name for tool in list_tools()]
    assert names and not [name for name in names if "settings" in name and "mcp" in name]


# -- chatbot approval expiry (review finding C-10) -------------------------------------------------------------------


def _stamp(minutes_ago: float) -> str:
    return (datetime.utcnow() - timedelta(minutes=minutes_ago)).isoformat() + "Z"


def test_chatbot_approvals_never_expire_by_default():
    assert mcp_settings.chatbot_approval_ttl_s() is None
    assert mcp_settings.chatbot_approval_expired(_stamp(60 * 24 * 30)) is False


def test_chatbot_approvals_expire_once_the_operator_sets_a_limit(api, human):
    api.put(SETTINGS, json={"chatbot_approval_ttl_min": 30}, headers=human)
    assert mcp_settings.chatbot_approval_ttl_s() == 1800
    assert mcp_settings.chatbot_approval_expired(_stamp(29)) is False
    assert mcp_settings.chatbot_approval_expired(_stamp(31)) is True
    assert mcp_settings.chatbot_approval_expired("not a time") is True
    api.put(SETTINGS, json={"chatbot_approval_ttl_min": 0}, headers=human)
    assert mcp_settings.chatbot_approval_ttl_s() is None



# -- the OAuth client registry -------------------------------------------------------------------------------

CLIENTS = SETTINGS + "/clients"
CLAUDE = {"name": "Claude Code", "client_id": "claude-code", "redirect_uris": ["http://localhost/callback"]}


def _add(api, human, body=None, password=PASSWORD):
    return api.post(CLIENTS, json={**(CLAUDE if body is None else body), "password": password}, headers=human)


def _commands(store, kind):
    return [row for row in store.run("McpAdminCommands") if row["kind"] == kind]


def test_the_view_lists_jarvis_as_an_ordinary_registry_client_and_the_presets(api, human):
    _turn_on(api, human)
    view = api.get(SETTINGS, headers=human).json()
    assert view["dcr_enabled"] is False and view["sources"]["dcr_enabled"] == "default"
    assert view["mcp_url"] == PUBLIC_BASE + "/mcp" and view["public_reach"] == "private"
    assert view["registry_migrated"] is True
    (jarvis,) = view["clients"]
    assert (jarvis["client_id"], jarvis["name"], jarvis["builtin"], jarvis["origin"], jarvis["preset"]) == (
        "jarvis", "Jarvis", False, "migrated", "jarvis")
    assert (jarvis["redirect_uris"], jarvis["enabled"], jarvis["status"]) == ([LEGACY_REDIRECT], True, "approved")
    assert jarvis["loopback_any_port"] is True and jarvis["add_command"] is None
    assert jarvis["setup_steps"][0]["code"] == PUBLIC_BASE + "/mcp"
    assert "33418" in jarvis["setup_steps"][-1]["text"]
    keys = [preset["key"] for preset in view["client_presets"]]
    assert keys == ["claude-code", "codex", "claude-ai", "chatgpt", "cursor", "vscode", "gemini-cli", "jarvis", "other"]
    claude = view["client_presets"][0]
    # The fields app builds before the platform list read are still there.
    assert (claude["key"], claude["name"], claude["client_id"], claude["redirect_uris"]) == (
        "claude-code", "Claude Code", "claude-code", ["http://localhost/callback", "http://127.0.0.1/callback"])
    assert claude["registerable"] is True and claude["connected"] is False and claude["available"] is True
    jarvis_preset = view["client_presets"][7]
    assert jarvis_preset["connected"] is True and jarvis_preset["connected_client_id"] == "jarvis"


def test_adding_a_client_needs_the_password_and_is_audited(api, human, store, notify_mock):
    _turn_on(api, human)
    refused = _add(api, human, password=None)
    assert refused.status_code == 403 and refused.json()["code"] == "password_required"
    wrong = _add(api, human, password="nope")
    assert wrong.status_code == 403 and wrong.json()["code"] == "password_incorrect"
    assert [item["client_id"] for item in mcp_settings.read_clients()[0]] == ["jarvis"]
    res = _add(api, human)
    assert res.status_code == 201, res.text
    jarvis, claude = res.json()["clients"]
    assert jarvis["client_id"] == "jarvis"
    assert (claude["client_id"], claude["name"], claude["status"], claude["enabled"], claude["origin"]) == (
        "claude-code", "Claude Code", "approved", True, "operator")
    assert claude["loopback_any_port"] is True and claude["created_by"] == claude["approved_by"] == "pwuser"
    assert claude["add_command"] == ("claude mcp add --transport http --client-id claude-code intellistock "
                                     + PUBLIC_BASE + "/mcp")
    (row,) = _audit(store, "client_created")
    assert row["username"] == "pwuser" and "claude-code" in json.dumps(row["args_summary"])
    assert PASSWORD not in json.dumps(_audit(store))
    assert any("client_added" in str(call) for call in notify_mock.call_args_list)
    # A fixed port shows in the command, and still matches any port at sign-in.
    res = _add(api, human, {"name": "Claude 2", "client_id": "claude-2",
                            "redirect_uris": ["http://localhost:33418/callback"]})
    assert res.json()["clients"][2]["add_command"].startswith(
        "claude mcp add --transport http --client-id claude-2 --callback-port 33418 intellistock ")


@pytest.mark.parametrize("body,needle", [
    ({**CLAUDE, "redirect_uris": ["http://app.example.com/cb"]}, "redirect URI"),
    ({**CLAUDE, "redirect_uris": ["http://localhost/cb?x=1"]}, "redirect URI"),
    ({**CLAUDE, "redirect_uris": []}, "redirect URIs"),
    ({**CLAUDE, "redirect_uris": ["https://a.example.com/cb"] * 6}, "redirect URIs"),
    ({**CLAUDE, "client_id": "jarvis"}, "already has that client id"),
    ({**CLAUDE, "client_id": ".hidden"}, "Client id"),
    ({**CLAUDE, "client_id": "has space"}, "Client id"),
    ({**CLAUDE, "name": ""}, "Name"),
    ({**CLAUDE, "name": "x" * 81}, "Name"),
    ({**CLAUDE, "enabled": True}, "Unknown fields"),
])
def test_a_client_breaking_a_rule_is_refused(api, human, store, body, needle):
    _turn_on(api, human)
    res = _add(api, human, body)
    assert res.status_code == 400
    assert any(needle in error for error in res.json()["errors"]), res.json()
    assert [item["client_id"] for item in mcp_settings.read_clients()[0]] == ["jarvis"]
    assert _audit(store, "settings_refused")


def test_a_client_id_is_used_once(api, human):
    _turn_on(api, human)
    assert _add(api, human).status_code == 201
    again = _add(api, human, {**CLAUDE, "name": "Other"})
    assert again.status_code == 400 and "already has that client id" in again.json()["detail"]
    # The legacy client's id is no longer a setting: it is the registry entry's.
    res = api.put(SETTINGS, json={"jarvis_client_id": "claude-code", "password": PASSWORD}, headers=human)
    assert res.status_code == 400 and res.json()["detail"] == mcp_settings.LEGACY_MOVED


def test_turning_a_client_off_needs_no_password_and_revokes_its_sessions(api, human, store):
    _turn_on(api, human)
    _add(api, human)
    res = api.put(CLIENTS + "/claude-code", json={"enabled": False}, headers=human)
    assert res.status_code == 200, res.text
    assert res.json()["clients"][1]["enabled"] is False
    (command,) = _commands(store, "revoke_client")
    assert command["args"] == {"client_id": "claude-code"} and command["status"] == "pending"
    assert _audit(store, "client_updated")
    # Turning it back on, renaming it or changing its redirects each need the password.
    for body in ({"enabled": True}, {"name": "Renamed"}, {"redirect_uris": ["http://127.0.0.1/callback"]}):
        refused = api.put(CLIENTS + "/claude-code", json=body, headers=human)
        assert refused.status_code == 403 and refused.json()["code"] == "password_required", body
        assert api.put(CLIENTS + "/claude-code", json={**body, "password": PASSWORD},
                       headers=human).status_code == 200
    _jarvis, claude = mcp_settings.read_clients()[0]
    assert (claude["enabled"], claude["name"], claude["redirect_uris"]) == (True, "Renamed",
                                                                         ["http://127.0.0.1/callback"])
    assert len(_commands(store, "revoke_client")) == 1


def test_removing_a_client_revokes_its_sessions(api, human, store):
    _turn_on(api, human)
    _add(api, human)
    assert api.delete(CLIENTS + "/nobody", headers=human).status_code == 404
    res = api.delete(CLIENTS + "/claude-code", headers=human)
    assert res.status_code == 200 and [item["client_id"] for item in res.json()["clients"]] == ["jarvis"]
    (command,) = _commands(store, "revoke_client")
    assert command["args"] == {"client_id": "claude-code"}
    assert _audit(store, "client_removed")
    # Jarvis is an ordinary client now: turned off and removed like any other, its sessions revoked.
    assert api.put(CLIENTS + "/jarvis", json={"enabled": False}, headers=human).status_code == 200
    res = api.delete(CLIENTS + "/jarvis", headers=human)
    assert res.status_code == 200 and res.json()["clients"] == []
    assert [row["args"]["client_id"] for row in _commands(store, "revoke_client")].count("jarvis") == 2
    # Seeded once: the environment does not bring it back, and its id is free for the Jarvis card again.
    assert api.get(SETTINGS, headers=human).json()["clients"] == []
    readded = api.post(CLIENTS, json={"preset": "jarvis", "password": PASSWORD}, headers=human)
    assert readded.status_code == 201, readded.text
    assert [(item["client_id"], item["preset"]) for item in readded.json()["clients"]] == [("jarvis", "jarvis")]


def test_registration_is_off_by_default_and_turning_it_on_needs_the_password(api, human, store):
    _turn_on(api, human)
    refused = api.put(SETTINGS, json={"dcr_enabled": True}, headers=human)
    assert refused.status_code == 403 and refused.json()["code"] == "password_required"
    res = api.put(SETTINGS, json={"dcr_enabled": True, "password": PASSWORD}, headers=human)
    assert res.status_code == 200 and res.json()["dcr_enabled"] is True
    assert api.put(SETTINGS, json={"dcr_enabled": False}, headers=human).json()["dcr_enabled"] is False
    assert api.put(SETTINGS, json={"dcr_enabled": "yes"}, headers=human).status_code == 400


def _registration(client_id="0b6f1f9e-3c1a-4a55-9d1e-6d4f1f3f2a10", **extra):
    return {"client_id": client_id, "name": "Cursor", "redirect_uris": ["http://127.0.0.1:6274/callback"],
            "registered_at": 1.9e9, **extra}


def test_the_sync_takes_self_registered_clients_as_pending_only_while_registration_is_on(api, human, store,
                                                                                          notify_mock):
    _turn_on(api, human)
    _add(api, human)
    svc = mcp_client(main.app, acting_user=None)
    reg = _registration()
    # Off: acknowledged and dropped.
    body = svc.post(SYNC, json={"status": {"registrations": [reg]}, "acks": []}).json()
    assert body["registrations_received"] == [reg["client_id"]] and body["dcr_enabled"] is False
    assert [item["client_id"] for item in body["clients"]] == ["jarvis", "claude-code"]
    assert [item["client_id"] for item in mcp_settings.read_clients()[0]] == ["jarvis", "claude-code"]
    api.put(SETTINGS, json={"dcr_enabled": True, "password": PASSWORD}, headers=human)
    bad = _registration("1b6f1f9e-3c1a-4a55-9d1e-6d4f1f3f2a10", redirect_uris=["http://evil.example.com/cb"])
    taken = _registration("claude-code")
    body = svc.post(SYNC, json={"status": {"registrations": [reg, bad, taken]}, "acks": []}).json()
    assert body["dcr_enabled"] is True
    assert body["registrations_received"] == [reg["client_id"], bad["client_id"], "claude-code"]
    clients = {item["client_id"]: item for item in body["clients"]}
    assert set(clients) == {"jarvis", "claude-code", reg["client_id"]}
    assert clients[reg["client_id"]] == {"client_id": reg["client_id"], "name": "Cursor",
                                         "redirect_uris": ["http://127.0.0.1:6274/callback"], "enabled": False,
                                         "status": "pending"}
    (row,) = _audit(store, "client_registered")
    assert row["username"] is None and reg["client_id"] in json.dumps(row["args_summary"])
    assert any("client_registered" in str(call) for call in notify_mock.call_args_list)
    # Reported again (a lost answer): taken once.
    svc.post(SYNC, json={"status": {"registrations": [reg]}, "acks": []})
    assert len(mcp_settings.read_clients()[0]) == 3
    # A self-registered client cannot pass for one the operator knows by name.
    for n, name in enumerate(("Jarvis", "claude code")):
        svc.post(SYNC, json={"status": {"registrations": [_registration(f"{n}c6f1f9e-3c1a-4a55-9d1e-6d4f1f3f2a1",
                                                                        name=name)]}, "acks": []})
    names = [item["name"] for item in mcp_settings.read_clients()[0]][3:]
    assert names == ["Jarvis (self-registered)", "claude code (self-registered)"]
    for item in mcp_settings.read_clients()[0][3:]:
        api.delete(CLIENTS + "/" + item["client_id"], headers=human)
    # The operator approves it, with the password: approved, enabled, and so delivered.
    view = api.get(SETTINGS, headers=human).json()
    pending = view["clients"][2]
    assert (pending["status"], pending["enabled"], pending["origin"]) == ("pending", False, "dcr")
    refused = api.put(CLIENTS + "/" + reg["client_id"], json={"enabled": True}, headers=human)
    assert refused.status_code == 403
    approved = api.put(CLIENTS + "/" + reg["client_id"], json={"enabled": True, "password": PASSWORD}, headers=human)
    assert approved.status_code == 200
    entry = approved.json()["clients"][2]
    assert (entry["status"], entry["enabled"], entry["approved_by"]) == ("approved", True, "pwuser")
    body = svc.post(SYNC, json={"status": {}, "acks": []}).json()
    assert {"client_id": reg["client_id"], "name": "Cursor", "redirect_uris": ["http://127.0.0.1:6274/callback"],
            "enabled": True, "status": "approved"} in body["clients"]


def test_pending_registrations_are_capped(api, human):
    _turn_on(api, human, dcr_enabled=True)
    svc = mcp_client(main.app, acting_user=None)
    regs = [_registration(f"{n:08x}-3c1a-4a55-9d1e-6d4f1f3f2a10") for n in range(mcp_settings.MAX_PENDING_CLIENTS + 3)]
    svc.post(SYNC, json={"status": {"registrations": regs[:10]}, "acks": []})
    svc.post(SYNC, json={"status": {"registrations": regs[10:]}, "acks": []})
    clients = [item for item in mcp_settings.read_clients()[0] if item["client_id"] != "jarvis"]
    assert len(clients) == mcp_settings.MAX_PENDING_CLIENTS and {c["status"] for c in clients} == {"pending"}


def test_sessions_and_clients_show_the_client_and_its_last_use(api, human):
    _turn_on(api, human)
    _add(api, human)
    svc = mcp_client(main.app, acting_user=None)
    report = {"sessions": [{"id": "a1b2c3d4e5f6a7b8", "username": "pwuser", "client_id": "claude-code",
                            "created_at": 1.9e9, "last_used_at": None, "expires_at": 1.95e9}],
              "client_last_used": {"claude-code": 1.9e9, "../bad": 1.9e9, "jarvis": "soon"}}
    svc.post(SYNC, json={"status": report, "acks": []})
    view = api.get(SETTINGS, headers=human).json()
    assert view["status"]["sessions"][0]["client_name"] == "Claude Code"
    jarvis, claude = view["clients"]
    assert claude["active_sessions"] == 1 and claude["last_used_at"].startswith("2030-03-17")
    assert jarvis["last_used_at"] is None and jarvis["active_sessions"] == 0


# -- the legacy built-in client moving into the registry, and the platform presets ----------------------------


def test_the_legacy_client_moves_into_the_registry_with_its_id_and_redirect(api, human, monkeypatch, store):
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_JARVIS_CLIENT_ID="jv", MCP_JARVIS_REDIRECT_URI=LEGACY_REDIRECT)
    _turn_on(api, human)
    svc = mcp_client(main.app, acting_user=None)
    body = svc.post(SYNC, json={"status": {}, "acks": []}).json()
    # The container gets the same client, approved and on, and stops using its built-in one.
    assert body["registry_only"] is True
    assert body["clients"] == [{"client_id": "jv", "name": "Jarvis", "redirect_uris": [LEGACY_REDIRECT],
                                "enabled": True, "status": "approved"}]
    # Its sign-in settings are unchanged, so the container's fingerprint is too: no restart, no new sign-in.
    assert (body["settings"]["jarvis_client_id"], body["settings"]["jarvis_redirect_uri"]) == ("jv", LEGACY_REDIRECT)
    row = store.get("McpSettings", "clients")
    assert row[mcp_settings.MIGRATED_FIELD] is True and row["clients"][0]["origin"] == "migrated"
    # Seeded once: more reads add nothing.
    for _ in range(3):
        api.get(SETTINGS, headers=human)
        svc.post(SYNC, json={"status": {}, "acks": []})
    assert [item["client_id"] for item in mcp_settings.read_clients()[0]] == ["jv"]


def test_a_callback_saved_in_the_app_moves_too(api, human, monkeypatch, store):
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_JARVIS_REDIRECT_URI=None)
    store.insert("McpSettings", {"id": "settings", "jarvis_callback_port": 8765, "public_base": PUBLIC_BASE})
    view = api.get(SETTINGS, headers=human).json()
    (jarvis,) = view["clients"]
    assert (jarvis["client_id"], jarvis["redirect_uris"]) == ("jarvis", ["http://127.0.0.1:8765/callback"])
    # The deprecated keys are still answered, for app builds that read them.
    assert (view["jarvis_client_id"], view["jarvis_callback_port"], view["jarvis_redirect_uri"]) == (
        "jarvis", 8765, "http://127.0.0.1:8765/callback")


def test_without_a_legacy_client_mcp_turns_on_with_only_an_address(api, human, monkeypatch):
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_JARVIS_REDIRECT_URI=None)
    res = _turn_on(api, human)
    assert res.status_code == 200, res.text
    assert res.json()["clients"] == [] and res.json()["registry_migrated"] is True
    body = mcp_client(main.app, acting_user=None).post(SYNC, json={"status": {}, "acks": []}).json()
    assert body["registry_only"] is True and body["clients"] == []


def test_the_legacy_settings_can_no_longer_be_changed(api, human):
    _turn_on(api, human)
    for change in ({"jarvis_callback_port": 40000}, {"jarvis_client_id": "jv"}, {"jarvis_callback_port": None}):
        res = api.put(SETTINGS, json={**change, "password": PASSWORD}, headers=human)
        assert res.status_code == 400 and res.json()["errors"] == [mcp_settings.LEGACY_MOVED], change


def test_a_legacy_client_the_registry_cannot_take_stays_built_in(api, human, monkeypatch):
    # "_jv" is a valid legacy id but not a registry one (a registry id starts with a letter or digit).
    mcp_env(monkeypatch, MCP_ENABLED=None, MCP_JARVIS_CLIENT_ID="_jv", MCP_JARVIS_REDIRECT_URI=LEGACY_REDIRECT)
    _turn_on(api, human)
    view = api.get(SETTINGS, headers=human).json()
    assert view["registry_migrated"] is False
    assert [(item["client_id"], item["builtin"]) for item in view["clients"]] == [("_jv", True)]
    body = mcp_client(main.app, acting_user=None).post(SYNC, json={"status": {}, "acks": []}).json()
    assert body["registry_only"] is False
    assert api.delete(CLIENTS + "/_jv", headers=human).status_code == 400


def test_the_presets_say_which_apps_can_connect_and_how(api, human):
    res = api.get(PRESETS, headers=human)
    assert res.status_code == 200
    assert {item["key"]: item["unavailable_reason"] for item in res.json()["presets"]}["codex"] == (
        "Set this server's public address first (Advanced).")
    _turn_on(api, human)
    body = api.get(PRESETS, headers=human).json()
    assert body["public_reach"] == "private" and body["mcp_url"] == PUBLIC_BASE + "/mcp"
    presets = {item["key"]: item for item in body["presets"]}
    # Apps that connect from the cloud cannot reach a private (Tailscale) address: said, not faked.
    for key in ("claude-ai", "chatgpt"):
        assert presets[key]["available"] is False and "public address" in presets[key]["unavailable_reason"]
    for key in ("claude-code", "codex", "cursor", "vscode", "gemini-cli", "jarvis", "other"):
        assert presets[key]["available"] is True, key
    assert presets["jarvis"]["connected"] is True                 # the migrated legacy client
    codex = presets["codex"]["steps"][0]["code"]
    assert codex == f"codex mcp add intellistock --url {PUBLIC_BASE}/mcp --oauth-client-id codex"
    assert '"allowPrivateNetwork": true' in presets["gemini-cli"]["steps"][0]["code"]
    assert presets["other"]["registerable"] is False and presets["other"]["client_id"] == ""
    assert all(item["needs_dcr"] is False for item in presets.values())
    # On a public address the cloud apps can connect, and Gemini needs no private-network switch.
    api.put(SETTINGS, json={"public_base": "https://mcp.example.com", "password": PASSWORD}, headers=human)
    presets = {item["key"]: item for item in api.get(PRESETS, headers=human).json()["presets"]}
    assert presets["claude-ai"]["available"] is True and presets["chatgpt"]["available"] is True
    assert presets["claude-ai"]["steps"][0]["code"] == "https://mcp.example.com/mcp"
    assert "allowPrivateNetwork" not in presets["gemini-cli"]["steps"][0]["code"]
    assert mcp_client(main.app).get(PRESETS).status_code in (401, 403, 404)


def test_every_preset_logo_is_bundled_with_the_web_and_ios_apps():
    """Each card has its own mark and both apps ship it; a missing file would quietly fall back to letters."""
    import mcp_client_presets as presets
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    web = os.path.join(root, "frontend", "src", "assets", "mcp-logos")
    ios = os.path.join(root, "ios", "IntelliStock", "Resources", "Assets.xcassets", "McpLogos")
    if not (os.path.isdir(web) and os.path.isdir(ios)):
        pytest.skip("frontend/ and ios/ are not checked out here")
    logos = [preset["logo"] for preset in presets.PRESETS]
    assert all(logos) and len(set(logos)) == len(logos)
    for logo in logos:
        assert os.path.isfile(os.path.join(web, logo + ".svg")), logo
        assert os.path.isfile(os.path.join(ios, f"McpLogo-{logo}.imageset", logo + ".svg")), logo
    assert os.path.isfile(os.path.join(web, "ATTRIBUTIONS.md")) and os.path.isfile(os.path.join(ios, "ATTRIBUTIONS.md"))


def test_a_preset_card_adds_its_app_once_with_the_password(api, human, store, notify_mock):
    _turn_on(api, human)
    refused = api.post(CLIENTS, json={"preset": "codex"}, headers=human)
    assert refused.status_code == 403 and refused.json()["code"] == "password_required"
    res = api.post(CLIENTS, json={"preset": "codex", "password": PASSWORD}, headers=human)
    assert res.status_code == 201, res.text
    codex = next(item for item in res.json()["clients"] if item["client_id"] == "codex")
    assert (codex["name"], codex["preset"], codex["redirect_uris"], codex["status"], codex["enabled"]) == (
        "Codex CLI", "codex", ["http://127.0.0.1/callback"], "approved", True)
    assert codex["setup_steps"][-1]["code"] == "codex mcp login intellistock"
    preset = next(item for item in res.json()["client_presets"] if item["key"] == "codex")
    assert preset["connected"] is True and preset["connected_client_id"] == "codex"
    (row,) = _audit(store, "client_created")
    assert '"preset": "codex"' in json.dumps(row["args_summary"]) or "codex" in json.dumps(row["args_summary"])
    for body, needle in (({"preset": "codex"}, "already connected"), ({"preset": "other"}, "added by hand"),
                         ({"preset": "nope"}, "Unknown app preset"), ({"preset": 3}, "Unknown app preset")):
        bad = api.post(CLIENTS, json={**body, "password": PASSWORD}, headers=human)
        assert bad.status_code == 400 and any(needle in error for error in bad.json()["errors"]), body
    # A client added by hand with a platform's id counts as that platform (production's Claude Code).
    _add(api, human)
    presets = {item["key"]: item for item in api.get(SETTINGS, headers=human).json()["client_presets"]}
    assert presets["claude-code"]["connected"] is True
    again = api.post(CLIENTS, json={"preset": "claude-code", "password": PASSWORD}, headers=human)
    assert again.status_code == 400
