"""Re-enrolment step-up, rp_id-scoped passkeys and session lifetimes (public exposure).

A link the operator makes in the app (not the CLI's, which is preapproved) lets an already-enrolled user
replace their passkey only after their current passkey, a TOTP code (where TOTP is allowed) or a phone
approval vouches for it: a stolen web session and password are not enough to take over MCP sign-in.
"""
import secrets

import pytest

from mcp_server.admin import add_enrollment
from mcp_server.crypto import hash_token
from mcp_server.passkeys import PasskeyService
from mcp_server.sessions import SessionService
from mcp_server.tokens import AccessTokenIssuer, SigningKeyring
from test_enroll_flow import (  # noqa: F401 - fixtures by name
    DONE, PASSWORD, USER, _code, _enroll, _events, _failures, _open, _origin, _password, _register, _row,
    _send_code, _show_secret, app, browser, db, deps, device, fake,
)
from webauthn_fake import SoftAuthenticator

DAY = 86_400
NEEDS_STEPUP = "Confirm it is you"


def _app_link(deps, *, phone=False):
    """A link made in the app: not preapproved; phone: the API holds a phone approval for it."""
    token = "mcpen_" + secrets.token_urlsafe(32)
    add_enrollment(deps.db, "operator", hash_token(token), clock=deps.clock, phone_approval=phone)
    return f"/enroll?t={token}"


async def _to_stepup(http, deps, path):
    await _open(http, deps.settings, path)
    response = await _password(http, deps.settings)
    assert response.status_code == 303, response.text
    assert _row(deps.db, path)["stage"] == "stepup"
    page = await http.get("/enroll")
    assert page.status_code == 200
    return page


async def _finish(http, deps, new_device):
    assert (await _register(http, deps.settings, new_device)).status_code == 200
    secret = await _show_secret(http)
    done = await _send_code(http, deps.settings, _code(secret, deps.clock))
    assert DONE in done.text


@pytest.fixture
async def reenrolling(browser, deps, device):
    """operator enrolled once (through a preapproved CLI link); a second browser starts again."""
    await _enroll(browser, deps, device)
    deps.clock.advance(30)
    return device


async def test_a_first_enrolment_needs_no_step_up(browser, deps, device):
    path = _app_link(deps)
    await _open(browser, deps.settings, path)
    assert (await _password(browser, deps.settings)).status_code == 303
    assert _row(deps.db, path)["stage"] == "passkey"


async def test_an_app_link_for_an_enrolled_user_stops_at_step_up(app, deps, reenrolling):
    import httpx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=deps.settings.public_base) as http:
        path = _app_link(deps)
        page = await _to_stepup(http, deps, path)
        assert "/enroll/stepup/passkey" in page.text and "/enroll/stepup/totp" in page.text
        assert "/enroll/stepup/check" not in page.text           # no phone approval was sent for this link
        # Registering a new passkey is refused until something vouched for the link.
        assert (await http.post("/enroll/passkey/options", json={}, headers=_origin(deps.settings))).status_code == 400


async def test_step_up_with_the_current_passkey(app, deps, reenrolling):
    import httpx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=deps.settings.public_base) as http:
        path = _app_link(deps)
        await _to_stepup(http, deps, path)
        options = await http.post("/enroll/stepup/passkey/options", json={}, headers=_origin(deps.settings))
        assert options.status_code == 200
        answer = await http.post("/enroll/stepup/passkey", json={"credential": reenrolling.get(options.text)},
                                 headers=_origin(deps.settings))
        assert answer.json() == {"redirect": "/enroll"}
        assert _row(deps.db, path)["stepup_via"] == "passkey"
        await _finish(http, deps, SoftAuthenticator(deps.settings.rp_id, deps.settings.public_origin))
    enrolled = [detail for event, detail in _events(deps.db) if event == "enrolled"]
    assert enrolled[-1]["reenrolled"] is True and enrolled[-1]["stepup"] == "passkey"


async def test_a_wrong_step_up_code_counts_against_the_throttle(app, deps, reenrolling):
    import httpx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=deps.settings.public_base) as http:
        path = _app_link(deps)
        await _to_stepup(http, deps, path)
        wrong = await http.post("/enroll/stepup/totp", data={"code": "000000"}, headers=_origin(deps.settings))
        assert wrong.status_code == 401
        assert ("operator", "enroll_stepup") in _failures(deps.db)
        assert _row(deps.db, path)["stage"] == "stepup"


async def test_step_up_by_phone_approval(app, deps, reenrolling):
    import httpx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=deps.settings.public_base) as http:
        path = _app_link(deps, phone=True)
        page = await _to_stepup(http, deps, path)
        assert "/enroll/stepup/check" in page.text
        early = await http.post("/enroll/stepup/check", headers=_origin(deps.settings))
        assert early.status_code == 409                          # not approved yet
        # What the container's approve_enrollment command does once the operator approved on the phone.
        now = deps.clock()
        deps.db.query("UPDATE enrollments SET stepped_up_at = ?, stepup_via = 'phone' WHERE token_hash = ? "
                      "AND stepup_via = 'phone_offered'", (now, _row(deps.db, path)["token_hash"]))
        moved = await http.post("/enroll/stepup/check", headers=_origin(deps.settings))
        assert moved.status_code == 303 and _row(deps.db, path)["stage"] == "passkey"
        await _finish(http, deps, SoftAuthenticator(deps.settings.rp_id, deps.settings.public_origin))


# -- passkeys are scoped to the RP ID they were made for --------------------------------------------------


def test_rp_id_backfill_and_scoping(db, clock):
    old = PasskeyService(db, rp_id="s7.tail.ts.net", origin="https://s7.tail.ts.net:8443", clock=clock)
    db.query("INSERT INTO users (user_id, username, enrolled_at, totp_secret_enc) VALUES ('u-1', 'op', 1, ?)",
             (b"sealed",))
    db.query("INSERT INTO passkeys (credential_id, user_id, public_key, sign_count, created_at) "
             "VALUES (?, 'u-1', ?, 0, 1)", (b"old-cred", b"pk"))
    assert old.backfill_rp_id() == 1
    assert old.count_by_rp_id() == {"s7.tail.ts.net": 1}
    # The operator moves to a public address: the old passkey stays bound to the old RP ID.
    new = PasskeyService(db, rp_id="mcp.example.net", origin="https://mcp.example.net", clock=clock)
    assert new.backfill_rp_id() == 0
    assert new.count_by_rp_id() == {"s7.tail.ts.net": 1}
    assert new.has_passkey("u-1") is False and old.has_passkey("u-1") is True
    options, _ = new.authentication_options("u-1")
    assert "b2xkLWNyZWQ" not in options                          # the old credential is never offered


# -- session lifetimes ------------------------------------------------------------------------------------


def _sessions(db, clock, settings, idle_days, max_days):
    issuer = AccessTokenIssuer(SigningKeyring(db, settings.master_key, clock=clock), settings, clock=clock)
    return SessionService(db, issuer, settings.master_key, clock=clock, on_reuse=lambda event: None,
                          lifetimes=lambda: (idle_days * DAY, max_days * DAY))


def test_an_idle_session_ends(db, clock, settings):
    sessions = _sessions(db, clock, settings, 2, 30)
    family_id, pair = sessions.start(user_id="u-1", client_id="jarvis")
    clock.advance(DAY)
    pair = sessions.rotate(sessions.lookup(pair.refresh_token))  # used: the idle clock starts again
    clock.advance(DAY + 3600)
    assert sessions.is_active(family_id)
    clock.advance(DAY)
    assert not sessions.is_active(family_id) and sessions.lookup(pair.refresh_token) is None


def test_a_busy_session_still_ends_at_its_lifetime(db, clock, settings):
    sessions = _sessions(db, clock, settings, 2, 3)
    family_id, pair = sessions.start(user_id="u-1", client_id="jarvis")
    for _ in range(3):
        clock.advance(DAY - 60)
        found = sessions.lookup(pair.refresh_token)
        if found is None:
            break
        pair = sessions.rotate(found)
    clock.advance(DAY)
    assert not sessions.is_active(family_id)


def test_a_shorter_lifetime_applies_to_sessions_already_running(db, clock, settings):
    limits = {"idle": 14 * DAY, "max": 30 * DAY}
    issuer = AccessTokenIssuer(SigningKeyring(db, settings.master_key, clock=clock), settings, clock=clock)
    sessions = SessionService(db, issuer, settings.master_key, clock=clock, on_reuse=lambda event: None,
                              lifetimes=lambda: (limits["idle"], limits["max"]))
    family_id, _ = sessions.start(user_id="u-1", client_id="jarvis")
    clock.advance(2 * DAY)
    limits["max"] = DAY                                          # the operator shortened it in the app
    assert not sessions.is_active(family_id)



async def test_a_sprayed_global_lockout_never_blocks_enrolling(browser, deps, device):
    """Review finding A-4: 50 failures from a few networks locked every new browser out, enrolment included, and
    re-enrolling forgets the known devices that would have got through. A link is a single-use capability: its
    password step is checked against its address and user only."""
    for n in range(50):
        deps.throttle.record_failure(f"guess{n}", "password", ip=f"198.51.{n % 3}.{n}")
    assert deps.throttle.check("operator", ip="127.0.0.1") is not None          # sign-in is locked
    path = _app_link(deps)
    await _open(browser, deps.settings, path)
    response = await _password(browser, deps.settings)
    assert response.status_code == 303, response.text
