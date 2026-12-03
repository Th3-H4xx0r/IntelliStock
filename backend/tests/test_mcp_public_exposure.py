"""Public exposure of the MCP server: client tiers at the gate, the public-exposure settings, the
readiness check and the operator's confirmation, the new-session push, re-enrolment approvals, the
known-device password bucket and the locked security notifications (finding G-17).

The container side (proxy-aware client address, layered lockouts, passkey-only public sign-in, the
edge middleware) is tested in backend/mcp_server/tests.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import apns_sender
import auth_utils
import mcp_approvals
import mcp_settings
import notifications
from api import main, mcp_settings_routes
from mcp_approvals import APPROVALS_TABLE, register_device
from mcp_helpers import (
    IDEM, MCP_TOKEN, T0, human_token, make_probe_app, mcp_client, mcp_env, public_client, seed_client,
    seed_money_fixture, seed_operator, sign_decision, use_store, p256_keypair,
)
from mcp_policy import iso_utc

PASSWORD = "correct horse battery staple"
PUBLIC = "https://mcp.example.net"
TAILNET = "https://s7.tail.ts.net:8443"
SETTINGS = "/mcp/settings"
CONFIRM = "/mcp/settings/public-exposure/confirm"
WITHDRAW = "/mcp/settings/public-exposure/withdraw"
SYNC = "/internal/mcp/sync"
VERIFY = "/internal/mcp/verify-password"
AUDIT_EVENT = "/internal/mcp/audit-event"
LIVE_ACT = "/probe/instances/alpaca-main/act"
PAPER_ACT = "/probe/instances/paper-1/act"


@pytest.fixture(autouse=True)
def notify_mock(monkeypatch, store):
    use_store(monkeypatch, store)
    seed_operator(store)
    seed_money_fixture(store)
    store.insert("Users", {"id": "u-pw", "username": "pwuser", "password_hash": auth_utils.hash_password(PASSWORD),
                           "token_version": 0})
    mcp_env(monkeypatch)
    auth_utils.reset_login_rate_limit()
    mcp_settings_routes.reset_limits()
    monkeypatch.setattr(apns_sender, "send_to_user", Mock())                  # never reach APNs
    monkeypatch.setattr(mcp_approvals, "notify_approval_async", Mock())       # no push thread
    mock = Mock()
    monkeypatch.setattr(notifications, "notify", mock)                        # never reach Discord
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


def _save(store, **fields) -> None:
    """Write the McpSettings row as the app would have saved it, and drop the cached copy."""
    row = store.get(mcp_settings.SETTINGS_TABLE, mcp_settings.SETTINGS_ID) or {"id": mcp_settings.SETTINGS_ID}
    store.insert(mcp_settings.SETTINGS_TABLE, {**row, **fields}, conflict="replace")
    mcp_settings.invalidate_cache()


def _report(store, **fields) -> None:
    """The container's last report, as /internal/mcp/sync stored it just now."""
    store.insert(mcp_settings.SETTINGS_TABLE, {"id": mcp_settings.STATUS_ID, **mcp_settings.sanitize_report(fields),
                                               "reported_at": iso_utc(mcp_settings.utc_now())}, conflict="replace")


def _audit(store, outcome):
    return [row for row in store.run("McpAudit") if row["outcome"] == outcome]


def _fresh_tier(client_id):
    mcp_settings.refresh_cache()
    return mcp_settings.client_tier(client_id)


# -- client tiers ------------------------------------------------------------------------------------


def test_client_tier_resolution(store):
    _save(store, public_base=PUBLIC)
    assert _fresh_tier("jarvis") == "full"
    seed_client(store, "reader", tier="read")
    seed_client(store, "trader", tier="paper")
    seed_client(store, "legacy", tier=None)                 # saved before tiers existed
    seed_client(store, "waiting", tier="full", enabled=False, status="pending")
    seed_client(store, "off", tier="full", enabled=False)
    assert [_fresh_tier(c) for c in ("reader", "trader", "legacy", "waiting", "off", "nobody")] == [
        "read", "paper", "read", "read", "read", "read"]
    _save(store, public_base=TAILNET)                       # a tailnet address: a legacy entry keeps full
    assert _fresh_tier("legacy") == "full"
    _save(store, jarvis_tier="paper")
    assert _fresh_tier("jarvis") == "paper"
    assert mcp_settings.client_tier(None) == "read"


def test_client_tier_is_read_when_the_cached_settings_are_gone(store, monkeypatch):
    seed_client(store, "trader", tier="full")
    mcp_settings.refresh_cache()
    monkeypatch.setattr(mcp_settings, "cached_stored", lambda *a, **k: None)
    assert mcp_settings.client_tier("jarvis") == mcp_settings.client_tier("trader") == "read"


def test_read_tier_refused_before_the_route_runs(store):
    seed_client(store, "reader", tier="read")
    app, calls = make_probe_app()
    client = mcp_client(app, client="reader")
    assert client.get("/probe/read").status_code == 200
    res = client.post("/probe/write", json={"n": 1}, headers=IDEM())
    assert res.status_code == 403 and "may only read" in res.json()["detail"]
    assert calls["count"].get("probe_write") is None
    assert client.delete("/probe/things/x", headers=IDEM()).status_code == 403
    assert len(_audit(store, "tier")) == 2


def test_paper_tier_writes_and_trades_paper_but_never_asks_for_an_approval(store):
    seed_client(store, "trader", tier="paper")
    app, calls = make_probe_app()
    client = mcp_client(app, client="trader")
    assert client.post("/probe/write", json={"n": 1}, headers=IDEM()).status_code == 200
    assert client.post(PAPER_ACT, json={"qty": 1}, headers=IDEM()).status_code == 200
    assert client.delete("/probe/things/x", headers=IDEM()).status_code == 403       # irreversible
    key = IDEM()
    live = client.post(LIVE_ACT, json={"qty": 1}, headers=key)
    assert live.status_code == 403 and "approval" in live.json()["detail"]
    assert store.run(APPROVALS_TABLE) == []                 # nothing held, no push
    # The key went back: once the operator raises the tier, the same retry is held for approval.
    seed_client(store, "trader", tier="full")
    retry = client.post(LIVE_ACT, json={"qty": 1}, headers=key)
    assert retry.status_code == 202, retry.text
    assert retry.json()["pending_approval"]["money_state"] == "live"


def test_full_tier_still_needs_the_phone_for_real_money(store):
    app, calls = make_probe_app()
    res = mcp_client(app).post(LIVE_ACT, json={"qty": 1}, headers=IDEM())
    assert res.status_code == 202 and calls["count"].get("probe_act") is None


def test_client_header_admits_any_registry_id(store):
    long_id = "a" * 64
    seed_client(store, long_id, tier="read")
    app, _ = make_probe_app()
    assert mcp_client(app, client=long_id).get("/probe/read").status_code == 200
    assert mcp_client(app, client="a" * 65).get("/probe/read").status_code == 401


def test_new_clients_default_to_read_on_a_public_address(api, human, store):
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    body = {"name": "Claude Code", "client_id": "claude-code", "redirect_uris": ["http://localhost:33418/callback"],
            "password": PASSWORD}
    res = api.post(SETTINGS + "/clients", json=body, headers=human)
    assert res.status_code == 201, res.text
    view = {item["client_id"]: item for item in res.json()["clients"]}
    assert view["claude-code"]["tier"] == "read" and view["jarvis"]["tier"] == "full"
    # Lowering needs no password; raising does.
    assert api.put(SETTINGS + "/clients/claude-code", json={"tier": "full"}, headers=human).status_code == 403
    assert api.put(SETTINGS + "/clients/claude-code", json={"tier": "paper", "password": PASSWORD},
                   headers=human).status_code == 200
    assert api.put(SETTINGS + "/clients/claude-code", json={"tier": "read"}, headers=human).status_code == 200
    assert api.put(SETTINGS + "/clients/claude-code", json={"tier": "admin", "password": PASSWORD},
                   headers=human).status_code == 400


def test_a_self_registered_client_starts_at_read(store):
    _save(store, enabled=True, public_base=TAILNET, jarvis_callback_port=33418, dcr_enabled=True)
    status = {"registrations": [{"client_id": "dcr-abc", "name": "Some app",
                                 "redirect_uris": ["http://127.0.0.1:5555/cb"], "registered_at": 1_800_000_000}]}
    assert mcp_client(main.app, acting_user=None).post(SYNC, json={"status": status}).status_code == 200
    (entry,) = [item for item in mcp_settings.read_clients()[0] if item["client_id"] == "dcr-abc"]
    assert (entry["status"], entry["enabled"], entry["tier"]) == ("pending", False, "read")


# -- the public-exposure settings --------------------------------------------------------------------


def test_policy_fields_are_validated_and_need_the_password(api, human, store):
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    bad = {"exposure": "everywhere", "trusted_proxies": ["0.0.0.0/0"], "client_ip_header": "x-client-ip",
           "totp_fallback": "yes", "session_idle_days": 0, "session_max_days": 91, "jarvis_tier": "admin"}
    res = api.put(SETTINGS, json={**bad, "password": PASSWORD}, headers=human)
    assert res.status_code == 400 and len(res.json()["errors"]) == 7
    good = {"exposure": "public", "trusted_proxies": ["172.31.250.1", "2001:db8::/32"],
            "client_ip_header": "cf-connecting-ip", "session_idle_days": 7, "session_max_days": 30}
    assert api.put(SETTINGS, json=good, headers=human).status_code == 403              # password required
    res = api.put(SETTINGS, json={**good, "password": PASSWORD}, headers=human)
    assert res.status_code == 200, res.text
    exposure = res.json()["exposure"]
    assert (exposure["declared"], exposure["trusted_proxies"], exposure["client_ip_header"]) == (
        "public", ["172.31.250.1/32", "2001:db8::/32"], "cf-connecting-ip")
    # The container gets exactly the saved values, and no confirmation yet.
    answer = mcp_client(main.app, acting_user=None).post(SYNC, json={}).json()
    assert answer["policy"] == {"exposure": "public", "trusted_proxies": ["172.31.250.1/32", "2001:db8::/32"],
                                "client_ip_header": "cf-connecting-ip", "session_idle_days": 7,
                                "session_max_days": 30, "public_confirmed_for": None}


def test_a_private_address_cannot_be_declared_private_when_public():
    assert mcp_settings.effective({"public_base": PUBLIC, "exposure": "private"}, {}).exposure == "public"
    assert mcp_settings.effective({"public_base": TAILNET}, {}).exposure == "private"
    assert mcp_settings.effective({"public_base": TAILNET, "exposure": "public"}, {}).exposure == "public"
    assert mcp_settings.effective({}, {}).exposure == "public"                          # no address: fail closed


def _ready_setup(store, **extra) -> None:
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418, trusted_proxies=["172.31.250.1/32"],
          client_ip_header="cf-connecting-ip", **extra)
    _report(store, exposure={"exposure": "public", "public_confirmed": False, "policy_received": True,
                             "trusted_proxies": ["172.31.250.1/32"], "client_ip_header": "cf-connecting-ip",
                             "totp_fallback": False, "session_idle_s": 1, "session_max_s": 2},
            rp_id="mcp.example.net", passkeys_by_rp_id={"s7.tail.ts.net": 1})


def test_readiness_names_every_blocker(store):
    eff = mcp_settings.effective({"public_base": PUBLIC}, {})
    readiness = mcp_settings.public_readiness(eff, {}, approval_devices=0, reachable=False)
    failing = {item["id"] for item in readiness["checks"] if item["ok"] is False}
    assert readiness["ready"] is False and readiness["exposure"] == "public"
    assert {"container", "client_ip", "container_client_ip", "passkey", "approval_device"} <= failing
    assert {item["id"] for item in readiness["checks"] if item["level"] == "manual"} == {"egress", "edge"}
    private = mcp_settings.public_readiness(mcp_settings.effective({"public_base": TAILNET}, {}), {})
    assert private == {"exposure": "private", "confirmed": False, "ready": True, "checks": []}


def test_a_public_address_needs_trusted_proxies_and_their_header():
    """A header without proxies, no header, and "none" (review finding P-4: every client would share the proxy's
    address) are all blockers on a public address; proxies and a header the container applies too pass."""
    status = {"exposure": {"exposure": "public", "policy_received": True, "trusted_proxies": [],
                           "client_ip_header": None}}
    for policy in ({"client_ip_header": "x-forwarded-for"}, {"client_ip_header": "none"}, {},
                   {"client_ip_header": "none", "trusted_proxies": ["172.31.250.1/32"]}):
        eff = mcp_settings.effective({"public_base": PUBLIC, **policy}, {})
        assert mcp_settings.public_readiness(eff, status)["ready"] is False, policy
    proxied = {"client_ip_header": "x-forwarded-for", "trusted_proxies": ["172.31.250.1/32"]}
    status["exposure"].update(proxied)
    eff = mcp_settings.effective({"public_base": PUBLIC, **proxied}, {})
    assert mcp_settings.public_readiness(eff, status)["ready"] is True


def test_readiness_reads_the_totp_fallback_the_container_applies():
    """Review finding G-3: MCP_TOTP_FALLBACK=true in the container's environment fails the check too."""
    status = {"exposure": {"exposure": "public", "policy_received": True, "totp_fallback": True}}
    eff = mcp_settings.effective({"public_base": PUBLIC}, {})
    checks = {item["id"]: item for item in mcp_settings.public_readiness(eff, status)["checks"]}
    assert checks["totp_fallback"]["ok"] is False and checks["totp_fallback"]["level"] == mcp_settings.WARNING
    status["exposure"]["totp_fallback"] = False
    checks = {item["id"]: item for item in mcp_settings.public_readiness(eff, status)["checks"]}
    assert checks["totp_fallback"]["ok"] is True


def test_each_readiness_check_says_what_it_found():
    """The apps print a check's text beside its pass or fail icon, so the text is the state the check found,
    never the requirement: a failing line must not read as if the thing were true."""
    jarvis_only = []
    with_full = [{"client_id": "c1", "name": "Claude Code", "enabled": True, "tier": "full"},
                 {"client_id": "c2", "name": "ChatGPT", "enabled": True, "tier": "full"},
                 {"client_id": "c3", "name": "Off", "enabled": False, "tier": "full"}]
    failing = mcp_settings.public_readiness(
        mcp_settings.effective({"totp_fallback": True, "dcr_enabled": True}, {}),
        {"exposure": {"exposure": "public", "totp_fallback": True}}, clients=with_full, approval_devices=0,
        reachable=False)
    proxied = {"public_base": PUBLIC, "trusted_proxies": ["172.31.250.1/32"], "client_ip_header": "x-forwarded-for"}
    passing = mcp_settings.public_readiness(
        mcp_settings.effective(proxied, {}),
        {"exposure": {"exposure": "public", "policy_received": True, "trusted_proxies": ["172.31.250.1/32"],
                      "client_ip_header": "x-forwarded-for", "totp_fallback": False},
         "passkeys_by_rp_id": {"mcp.example.net": 1}}, clients=jarvis_only, approval_devices=1)
    said = {item["id"]: (item["ok"], item["text"]) for item in failing["checks"]}
    assert said == {
        "address": (False, "No https public address is set"),
        "container": (False, "The MCP server hasn't confirmed these settings yet"),
        "client_ip": (False, "Trusted proxies and the client address header are not set"),
        "container_client_ip": (False, "The MCP server isn't using the saved trusted proxies and header yet"),
        "passkey": (False, "No passkey is enrolled for the public address yet"),
        "totp_fallback": (False, "Authenticator codes are allowed on the public address"),
        "dcr": (False, "Apps can register themselves, with your approval"),
        "client_tiers": (False, "Claude Code and ChatGPT have full access"),
        "approval_device": (False, "No iPhone is registered for approvals"),
        "egress": (None, "Check that the MCP server can reach only the API's MCP port"),
        "edge": (None, "Check that your proxy terminates TLS and rate-limits sign-in"),
    }
    said = {item["id"]: (item["ok"], item["text"]) for item in passing["checks"]}
    assert passing["ready"] is True and said == {
        "address": (True, "An https public address is set"),
        "container": (True, "The MCP server has taken these settings"),
        "client_ip": (True, "Trusted proxies and the client address header are set"),
        "container_client_ip": (True, "The MCP server uses the saved trusted proxies and header"),
        "passkey": (True, "A passkey is enrolled for mcp.example.net"),
        "totp_fallback": (True, "Only passkeys can sign in on the public address"),
        "dcr": (True, "Apps can't register themselves"),
        "client_tiers": (True, "No app besides Jarvis has full access"),
        "approval_device": (True, "An iPhone is registered for approvals"),
        "egress": (None, "Check that the MCP server can reach only the API's MCP port"),
        "edge": (None, "Check that your proxy terminates TLS and rate-limits sign-in"),
    }


def test_a_failing_readiness_check_names_what_is_missing():
    """Half a client address, six full-tier apps, and approval devices that could not be read."""
    def text(stored, check_id, **kwargs):
        readiness = mcp_settings.public_readiness(mcp_settings.effective({"public_base": PUBLIC, **stored}, {}), {},
                                                  **kwargs)
        return next(item["text"] for item in readiness["checks"] if item["id"] == check_id)

    assert text({"client_ip_header": "x-forwarded-for"}, "client_ip") == "No trusted proxies are set"
    assert text({"trusted_proxies": ["172.31.250.1/32"]}, "client_ip") == "The client address header is not set"
    assert text({"trusted_proxies": ["172.31.250.1/32"], "client_ip_header": "none"}, "client_ip") \
        == "The client address header is not set"
    six = [{"client_id": f"c{n}", "name": f"App {n}", "enabled": True, "tier": "full"} for n in range(1, 7)]
    assert text({}, "client_tiers", clients=six) == "App 1, App 2, App 3, App 4, App 5 and 1 more have full access"
    assert text({}, "client_tiers", clients=six[:1]) == "App 1 has full access"
    assert text({}, "approval_device", approval_devices=None) == "Approval devices couldn't be counted"
    assert text({}, "passkey") == "No passkey is enrolled for mcp.example.net yet"


def test_a_registry_client_named_jarvis_never_gets_jarvis_tier_from_an_unreadable_registry(store, monkeypatch):
    """Review finding G-6: the DEFAULT_CLIENT_ID fallback applies only while the registry can be read."""
    _save(store, public_base=PUBLIC, jarvis_client_id="jarvis-mac")
    seed_client(store, "jarvis", tier="read")
    assert _fresh_tier("jarvis") == "read" and _fresh_tier("jarvis-mac") == "full"

    def unreadable():
        raise mcp_settings.SettingsUnavailable("down")

    monkeypatch.setattr(mcp_settings, "read_clients", unreadable)
    assert _fresh_tier("jarvis") == "read" and mcp_settings.client_tier("jarvis-mac") == "full"


def test_the_approval_push_names_who_asks():
    """Review finding G-2: a third-party client's request no longer reads as Jarvis's."""
    assert mcp_approvals.push_title({}) == "An AI agent wants to act"
    assert mcp_approvals.push_title({"client": "jarvis"}) == "An AI agent (jarvis) wants to act"
    assert mcp_approvals.push_title({"client": "claude-code"}) == "An AI agent (claude-code) wants to act"
    assert mcp_approvals.push_title({"client": "@operator", "operation_id": mcp_approvals.ENROLLMENT_OPERATION}) \
        == "Allow a new MCP sign-in?"


def test_confirm_needs_readiness_then_the_password(api, human, store, notify_mock):
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    res = api.post(CONFIRM, json={"password": PASSWORD}, headers=human)
    assert res.status_code == 409 and res.json()["public_readiness"]["ready"] is False
    _ready_setup(store)
    assert api.post(CONFIRM, json={"password": "wrong"}, headers=human).status_code == 403
    res = api.post(CONFIRM, json={"password": PASSWORD}, headers=human)
    assert res.status_code == 200, res.text
    view = res.json()
    assert view["exposure"]["public_confirmed"] is True and view["exposure"]["public_confirmed_by"] == "pwuser"
    answer = mcp_client(main.app, acting_user=None).post(SYNC, json={}).json()
    assert answer["policy"]["public_confirmed_for"] == PUBLIC
    assert len(_audit(store, "public_exposure_confirmed")) == 1
    alerts = [c.kwargs for c in notify_mock.call_args_list if "ALLOWED" in c.kwargs["body"]]
    assert alerts and alerts[0]["category"] == "mcp_security"
    # Withdrawing needs no password and pauses public sign-in at the next sync.
    assert api.post(WITHDRAW, headers=human).status_code == 200
    assert mcp_client(main.app, acting_user=None).post(SYNC, json={}).json()["policy"]["public_confirmed_for"] is None


def test_changing_the_address_or_proxies_withdraws_the_confirmation(api, human, store):
    _ready_setup(store, public_confirmed_for=PUBLIC, public_confirmed_at="x", public_confirmed_by="pwuser")
    assert mcp_settings.effective(mcp_settings.read_stored(), {}).public_confirmed is True
    res = api.put(SETTINGS, json={"trusted_proxies": ["10.0.0.0/8"], "password": PASSWORD}, headers=human)
    assert res.status_code == 200 and res.json()["exposure"]["public_confirmed"] is False
    assert mcp_settings.read_stored()["public_confirmed_for"] is None
    # A confirmation names its address: a different address in force reads unconfirmed.
    assert mcp_settings.effective({"public_base": PUBLIC, "public_confirmed_for": "https://old.example.net"},
                                  {}).public_confirmed is False


def test_a_public_confirmation_cannot_be_set_through_the_settings_body(api, human, store):
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    res = api.put(SETTINGS, json={"public_confirmed_for": PUBLIC, "password": PASSWORD}, headers=human)
    assert res.status_code == 400 and "public_confirmed_for" in res.json()["detail"]


def test_report_sanitizing_keeps_known_fields_only():
    report = mcp_settings.sanitize_report({
        "lockouts": [{"scope": "ip", "username": "203.0.113.9", "until": 1_800_000_000},
                     {"scope": "net", "username": "203.0.113.0/24", "until": 1_800_000_000},
                     {"scope": "admin", "username": "x", "until": 1}],
        "exposure": {"exposure": "public", "trusted_proxies": ["0.0.0.0/0"], "client_ip_header": "evil",
                     "public_confirmed": "yes", "policy_received": True, "session_idle_s": -1},
        "passkeys_by_rp_id": {"mcp.example.net": 1, "bad\u0000": 2, "x": "many"},
        "failures_last_hour": 7,
        "recent_auth": [{"at": 1_800_000_000, "event": "login_ok", "ip": "203.0.113.9", "known_device": True,
                         "user_agent": "u" * 500, "password": "hunter2"},
                        {"at": 1, "event": "format_disk"}],
    })
    assert [(item["scope"], item["address"]) for item in report["lockouts"]] == [("ip", "203.0.113.9"),
                                                                                ("net", "203.0.113.0/24")]
    assert report["exposure"]["trusted_proxies"] == [] and report["exposure"]["client_ip_header"] is None
    assert report["exposure"]["public_confirmed"] is None and report["exposure"]["session_idle_s"] is None
    assert report["passkeys_by_rp_id"] == {"mcp.example.net": 1} and report["failures_last_hour"] == 7
    (entry,) = report["recent_auth"]
    assert "password" not in entry and len(entry["user_agent"]) == 160 and entry["known_device"] is True


# -- the password check's known-device bucket (finding S-1) ------------------------------------------


def test_a_known_device_has_its_own_password_bucket(monkeypatch):
    monkeypatch.setenv("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "3")
    svc = mcp_client(main.app, acting_user=None)
    for _ in range(3):
        assert svc.post(VERIFY, json={"username": "pwuser", "password": "guess"}).status_code == 401
    assert svc.post(VERIFY, json={"username": "pwuser", "password": PASSWORD}).status_code == 429
    ok = svc.post(VERIFY, json={"username": "pwuser", "password": PASSWORD, "trusted_device": True})
    assert ok.status_code == 200 and ok.json()["user_id"] == "u-pw"


# -- the new-session alert -----------------------------------------------------------------------------


def test_a_new_session_is_relayed_and_pushed_with_a_revoke_action(monkeypatch, notify_mock):
    from api import mcp_routes

    # The push runs on a daemon thread; here it runs at once.
    monkeypatch.setattr(mcp_routes, "threading", SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=target)))
    detail = {"session_id": "f" * 43, "user_id": "u-pw", "username": "pwuser", "client_id": "claude-code",
              "ip": "203.0.113.9", "public": True}
    svc = mcp_client(main.app, acting_user=None)
    assert svc.post(AUDIT_EVENT, json={"kind": "auth", "event": "session_started", "detail": detail}).status_code == 204
    assert notify_mock.call_args.kwargs["category"] == "mcp_session"
    kwargs = apns_sender.send_to_user.call_args.kwargs
    assert apns_sender.send_to_user.call_args.args == ("u-pw",)
    assert kwargs["category"] == "MCP_SESSION" and kwargs["data"] == {"session_id": "f" * 12}
    assert "claude-code" in kwargs["body"] and "203.0.113.9" in kwargs["body"]


# -- re-enrolment approved on the phone ------------------------------------------------------------------


PWUSER = {"id": "u-pw", "username": "pwuser"}


def _device(*, age: timedelta) -> SimpleNamespace:
    key, pub = p256_keypair()
    row = register_device(user=PWUSER, name="iPhone", public_key_b64=pub, now=T0 - age)
    return SimpleNamespace(key=key, id=row["id"])


@pytest.fixture
def device(store, monkeypatch):
    """pwuser's iPhone, registered a day and ten minutes before T0: old enough to approve a re-enrolment."""
    monkeypatch.setattr(mcp_approvals, "utc_now", lambda: T0)
    return _device(age=timedelta(days=1, seconds=601))


def _decision(row, device, ts=None) -> dict:
    ts = int(T0.timestamp()) if ts is None else ts
    return {"decision": "approve", "body_sha256": row["body_sha256"], "ts": ts, "device_id": device.id,
            "signature": sign_decision(device.key, row["id"], row["body_sha256"], "approve", ts)}


def _commands(store, kind):
    return [row for row in store.run(mcp_settings.COMMANDS_TABLE) if row["kind"] == kind]


def test_an_enrolment_link_holds_a_phone_approval_that_unlocks_it(api, human, store, device):
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    assert res.status_code == 201, res.text
    approval_id = res.json()["approval_id"]
    (enroll,) = _commands(store, "enroll")
    assert enroll["args"]["approval"] is True
    row = store.get(APPROVALS_TABLE, approval_id)
    assert row["operation_id"] == mcp_approvals.ENROLLMENT_OPERATION and row["user_id"] == "u-pw"
    assert row["body"]["token_hash"] == enroll["args"]["token_hash"]
    # Review finding G-5: an id no MCP client can have, so no client sees the row as its own.
    assert row["client"] == mcp_approvals.ENROLLMENT_CLIENT
    assert not mcp_approvals._visible_to(row, {"id": "u-pw", "via": "mcp", "client": "operator"})
    assert mcp_approvals.push_title(row) == mcp_approvals.ENROLLMENT_PUSH_TITLE
    decision = _decision(row, device)
    res = api.post(f"/mcp/approvals/{approval_id}/decision", json=decision, headers=human)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "executed"
    (approve,) = _commands(store, "approve_enrollment")
    assert approve["args"]["token_hash"] == enroll["args"]["token_hash"]
    # Decided once: a second approval of the same row is refused.
    assert api.post(f"/mcp/approvals/{approval_id}/decision", json=decision, headers=human).status_code == 409


def test_a_device_registered_within_a_day_cannot_approve_a_re_enrolment(api, human, store, device):
    """Review finding A-1: a stolen session with the password registers its own device, waits out the 10-minute
    activation and approves its own re-enrolment. A device younger than a day at the link cannot approve it."""
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    fresh = _device(age=timedelta(seconds=601))                     # active, but registered 10 minutes ago
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    assert res.status_code == 201, res.text
    row = store.get(APPROVALS_TABLE, res.json()["approval_id"])
    res = api.post(f"/mcp/approvals/{row['id']}/decision", json=_decision(row, fresh), headers=human)
    assert res.status_code == 403 and res.json()["detail"] == mcp_approvals.ENROLLMENT_DEVICE_TOO_NEW_DETAIL
    assert _commands(store, "approve_enrollment") == []
    assert store.get(APPROVALS_TABLE, row["id"])["status"] == "pending"
    # The operator's own, older device still can.
    res = api.post(f"/mcp/approvals/{row['id']}/decision", json=_decision(row, device), headers=human)
    assert res.status_code == 200 and res.json()["status"] == "executed"


def test_only_a_new_device_holds_no_phone_approval(api, human, store, monkeypatch):
    monkeypatch.setattr(mcp_approvals, "utc_now", lambda: T0)
    _device(age=timedelta(hours=23))
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    assert res.status_code == 201 and res.json()["approval_id"] is None
    assert store.run(APPROVALS_TABLE) == []


def test_a_public_address_takes_enrolment_links_for_the_caller_only(api, human, store):
    """Review finding A-2: a stolen session with the password could create a user and enrol it with no step-up.
    On a public address the app makes links for its own user only; on a tailnet address for anyone."""
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "operator", "password": PASSWORD}, headers=human)
    assert res.status_code == 403 and res.json()["detail"] == mcp_settings_routes.OWN_LINK_ONLY_DETAIL
    assert _commands(store, "enroll") == []
    assert api.post(SETTINGS + "/enrollment-link", json={"username": " PWUSER ", "password": PASSWORD},
                    headers=human).status_code == 201
    _save(store, public_base=TAILNET)
    assert api.post(SETTINGS + "/enrollment-link", json={"username": "operator", "password": PASSWORD},
                    headers=human).status_code == 201


def test_without_an_approval_device_the_link_needs_an_existing_factor(api, human, store):
    _save(store, enabled=True, public_base=PUBLIC, jarvis_callback_port=33418)
    res = api.post(SETTINGS + "/enrollment-link", json={"username": "pwuser", "password": PASSWORD}, headers=human)
    assert res.status_code == 201 and res.json()["approval_id"] is None
    (enroll,) = _commands(store, "enroll")
    assert "approval" not in enroll["args"] and store.run(APPROVALS_TABLE) == []


# -- what the apps show for going public (the settings screens) ---------------------------------------


def test_the_view_says_why_public_sign_in_paused(api, human, store):
    _ready_setup(store, public_confirmed_for=PUBLIC, public_confirmed_at="x", public_confirmed_by="pwuser")
    assert api.get(SETTINGS, headers=human).json()["exposure"]["withdrawn"] is None
    res = api.put(SETTINGS, json={"trusted_proxies": ["10.0.0.0/8"], "client_ip_header": "x-forwarded-for",
                                  "session_idle_days": 7, "password": PASSWORD}, headers=human)
    withdrawn = res.json()["exposure"]["withdrawn"]
    assert withdrawn["reason"] == "settings_changed" and isinstance(withdrawn["at"], str)
    assert withdrawn["fields"] == ["trusted_proxies", "client_ip_header"]
    # A later change that is not a reconfirm field keeps the reason the banner shows.
    api.put(SETTINGS, json={"chatbot_approval_ttl_min": 30}, headers=human)
    assert api.get(SETTINGS, headers=human).json()["exposure"]["withdrawn"]["reason"] == "settings_changed"
    _report(store, exposure={"exposure": "public", "public_confirmed": False, "policy_received": True,
                             "trusted_proxies": ["10.0.0.0/8"], "client_ip_header": "x-forwarded-for"})
    res = api.post(CONFIRM, json={"password": PASSWORD}, headers=human)
    assert res.status_code == 200, res.text
    assert res.json()["exposure"]["withdrawn"] is None and mcp_settings.read_stored()["public_withdrawn"] is None
    stopped = api.post(WITHDRAW, headers=human).json()["exposure"]["withdrawn"]
    assert stopped["reason"] == "stopped" and stopped["fields"] == []
    # Never from a PUT body.
    res = api.put(SETTINGS, json={"public_withdrawn": None, "password": PASSWORD}, headers=human)
    assert res.status_code == 400 and "public_withdrawn" in res.json()["detail"]


def test_a_funnel_address_declared_public_reaches_cloud_apps(api, human, store):
    _save(store, enabled=True, public_base=TAILNET, jarvis_callback_port=33418)
    view = api.get(SETTINGS, headers=human).json()
    cloud = {item["key"]: item for item in view["client_presets"]}["claude-ai"]
    assert view["public_reach"] == "private" and cloud["available"] is False
    assert "public address" in cloud["unavailable_reason"]
    _save(store, exposure="public")                          # tailscale funnel: declared public
    view = api.get(SETTINGS, headers=human).json()
    cloud = {item["key"]: item for item in view["client_presets"]}["claude-ai"]
    assert view["public_reach"] == "public" and cloud["available"] is True
    assert view["exposure"]["in_force"] == "public"
    presets = api.get("/mcp/settings/client-presets", headers=human).json()
    assert presets["public_reach"] == "public"
    assert {item["key"]: item for item in presets["presets"]}["chatgpt"]["available"] is True
    # A public host name reaches the cloud before the operator confirms it: the note clears with the address.
    _save(store, exposure=None, public_base=PUBLIC)
    assert api.get(SETTINGS, headers=human).json()["public_reach"] == "public"


def test_proxy_guides_fill_in_the_host_and_the_values_to_save(api, human, store):
    res = api.get("/mcp/settings/proxy-guides", params={"public_base": "https://intellistock-mcp.example.net"},
                  headers=human)
    assert res.status_code == 200, res.text
    body = res.json()
    guides = {item["key"]: item for item in body["guides"]}
    assert [item["key"] for item in body["guides"]] == ["cloudflare", "caddy", "nginx", "traefik", "tailscale_funnel"]
    assert body["host"] == "intellistock-mcp.example.net" and guides["cloudflare"]["recommended"] is True
    assert any("route dns intellistock-mcp intellistock-mcp.example.net" in (step["code"] or "")
               for step in guides["cloudflare"]["steps"])
    assert guides["nginx"]["client_ip_header"] == "x-real-ip" and guides["caddy"]["client_ip_header"] == "x-forwarded-for"
    assert guides["tailscale_funnel"]["exposure"] == "public" and guides["traefik"]["trusted_proxies"] == []
    # Without an address in the query, the saved one.
    _save(store, public_base=PUBLIC)
    assert api.get("/mcp/settings/proxy-guides", headers=human).json()["host"] == "mcp.example.net"
    for bad in ("http://mcp.example.net", "https://MCP.example.net", "https://mcp.example.net/", "nope"):
        res = api.get("/mcp/settings/proxy-guides", params={"public_base": bad}, headers=human)
        assert res.status_code == 400, bad
    assert api.get("/mcp/settings/proxy-guides").status_code == 401
