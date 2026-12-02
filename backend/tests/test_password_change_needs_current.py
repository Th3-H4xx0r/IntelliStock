"""PUT /auth/users/{id} changes a password only with the caller's own password.

The route used to change any password, the operator's included, on the strength
of a session alone. A stolen web session could therefore set the operator's
password to one it chose and then pass every check that asks for that password
again (the MCP sign-in, and the MCP settings that re-ask for it). Now a request
that sets ``password`` must carry ``current_password``, the CALLER's password,
whoever the target is. A wrong one is counted against the login limiter in a
bucket of its own, keyed by the caller's account. An email change needs none.

These go through the real app, the real login, and the real bcrypt.
"""
from __future__ import annotations

import os
import sys

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

OPERATOR, OPERATOR_PW = "operator", "operators-long-password"
COLLEAGUE, COLLEAGUE_PW = "colleague", "colleagues-long-password"
NEW_PW = "a-brand-new-long-password"
WRONG_PW = "not-the-right-password"

# api.main loads .env at import, so a developer's limits would leak in.
_LIMIT_ENV = (
    "LOGIN_RATE_LIMIT_MAX_ATTEMPTS",
    "LOGIN_RATE_LIMIT_WINDOW_SECONDS",
    "LOGIN_RATE_LIMIT_PER_IP_MAX_ATTEMPTS",
)


@pytest.fixture
def api(store, monkeypatch):
    """The real app over the test store, with two accounts in it."""
    from fastapi.testclient import TestClient
    import auth_utils
    from api import main

    monkeypatch.setenv("JWT_SECRET", "test-signing-secret-for-password-changes")
    monkeypatch.delenv("JWT_EXPIRE_HOURS", raising=False)
    for name in _LIMIT_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(auth_utils, "store", store)
    monkeypatch.setattr(auth_utils, "ensure_users_table", lambda conn=None: None)
    monkeypatch.setattr(main, "ensure_users_table", lambda conn=None: None)
    auth_utils.reset_login_rate_limit()
    auth_utils.create_user(None, OPERATOR, OPERATOR_PW)
    auth_utils.create_user(None, COLLEAGUE, COLLEAGUE_PW)

    main.app.dependency_overrides[main.conn_dependency] = lambda: None
    try:
        with TestClient(main.app) as client:
            yield client, auth_utils
    finally:
        main.app.dependency_overrides.pop(main.conn_dependency, None)
        auth_utils.reset_login_rate_limit()


def _login(client, username, password):
    return client.post("/auth/login", json={"username": username, "password": password})


def _session(client, username, password):
    res = _login(client, username, password)
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _id(auth_utils, username):
    return auth_utils.get_user_by_username(None, username)["id"]


def _put(client, headers, user_id, **body):
    return client.put(f"/auth/users/{user_id}", headers=headers, json=body)


def _alive(client, headers):
    return client.get("/auth/me", headers=headers).status_code == 200


def _code(res):
    detail = res.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else detail


# --- refused -----------------------------------------------------------------


@pytest.mark.parametrize("current", [None, ""], ids=["absent", "empty"])
def test_changing_your_own_password_without_the_current_one_is_refused(api, current):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    body = {"password": NEW_PW}
    if current is not None:
        body["current_password"] = current

    res = _put(client, me, _id(auth_utils, OPERATOR), **body)

    assert res.status_code == 403, res.text
    assert _code(res) == "current_password_required"
    # Nothing changed, and the session that asked is not signed out.
    assert _login(client, OPERATOR, OPERATOR_PW).status_code == 200
    assert _login(client, OPERATOR, NEW_PW).status_code == 401
    assert _alive(client, me)


def test_changing_another_users_password_without_yours_is_refused(api):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    theirs = _session(client, COLLEAGUE, COLLEAGUE_PW)

    res = _put(client, me, _id(auth_utils, COLLEAGUE), password=NEW_PW)

    assert res.status_code == 403, res.text
    assert _code(res) == "current_password_required"
    assert _login(client, COLLEAGUE, COLLEAGUE_PW).status_code == 200
    assert _alive(client, theirs)


def test_a_wrong_current_password_is_refused_without_signing_the_caller_out(api):
    """403, not 401: the clients read a 401 as an expired session."""
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)

    res = _put(client, me, _id(auth_utils, OPERATOR), password=NEW_PW,
               current_password=WRONG_PW)

    assert res.status_code == 403, res.text
    assert _code(res) == "current_password_incorrect"
    assert _login(client, OPERATOR, OPERATOR_PW).status_code == 200
    assert _alive(client, me)


def test_the_targets_password_does_not_stand_in_for_the_callers(api):
    """Knowing the target's password is not knowing your own."""
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)

    res = _put(client, me, _id(auth_utils, COLLEAGUE), password=NEW_PW,
               current_password=COLLEAGUE_PW)

    assert res.status_code == 403, res.text
    assert _code(res) == "current_password_incorrect"
    assert _login(client, COLLEAGUE, COLLEAGUE_PW).status_code == 200


# --- accepted ----------------------------------------------------------------


def test_the_right_current_password_changes_your_own_and_ends_every_session(api):
    client, auth_utils = api
    first = _session(client, OPERATOR, OPERATOR_PW)
    second = _session(client, OPERATOR, OPERATOR_PW)
    colleague = _session(client, COLLEAGUE, COLLEAGUE_PW)

    res = _put(client, first, _id(auth_utils, OPERATOR), password=NEW_PW,
               current_password=OPERATOR_PW)

    assert res.status_code == 200, res.text
    assert "password_hash" not in res.json()
    # Every session of the account is over, the one that asked included...
    assert not _alive(client, first)
    assert not _alive(client, second)
    # ...another account's is not...
    assert _alive(client, colleague)
    # ...and only the new password signs in.
    assert _login(client, OPERATOR, OPERATOR_PW).status_code == 401
    assert _alive(client, _session(client, OPERATOR, NEW_PW))


def test_your_password_resets_another_users_and_ends_only_their_sessions(api):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    theirs = _session(client, COLLEAGUE, COLLEAGUE_PW)

    res = _put(client, me, _id(auth_utils, COLLEAGUE), password=NEW_PW,
               current_password=OPERATOR_PW)

    assert res.status_code == 200, res.text
    assert not _alive(client, theirs)
    assert _alive(client, me)
    assert _login(client, COLLEAGUE, COLLEAGUE_PW).status_code == 401
    assert _login(client, COLLEAGUE, NEW_PW).status_code == 200


def test_an_email_change_needs_no_current_password(api):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)

    res = _put(client, me, _id(auth_utils, OPERATOR), email="operator@example.com")

    assert res.status_code == 200, res.text
    assert res.json()["email"] == "operator@example.com"
    assert _alive(client, me)


def test_a_current_password_without_a_new_one_is_never_checked(api):
    """Nothing to authorise, so no password check, no oracle, no charge."""
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    uid = _id(auth_utils, OPERATOR)

    for _ in range(12):
        res = _put(client, me, uid, email="operator@example.com",
                   current_password=WRONG_PW)
        assert res.status_code == 200, res.text

    res = _put(client, me, uid, password=NEW_PW, current_password=OPERATOR_PW)
    assert res.status_code == 200, res.text


# --- rate limit --------------------------------------------------------------


def _exhaust(client, headers, user_ids, max_attempts):
    for i in range(max_attempts):
        res = _put(client, headers, user_ids[i % len(user_ids)], password=NEW_PW,
                   current_password=WRONG_PW)
        assert res.status_code == 403, (i, res.text)


def test_wrong_current_passwords_are_limited_like_logins(api):
    """Ten wrong in the window (the login limit's default), then 429 -- even
    for the right password, so the limit cannot be waited out by guessing."""
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    uid = _id(auth_utils, OPERATOR)
    max_attempts, window = auth_utils.login_rate_limit_config()
    assert max_attempts == 10

    _exhaust(client, me, [uid], max_attempts)
    res = _put(client, me, uid, password=NEW_PW, current_password=OPERATOR_PW)

    assert res.status_code == 429, res.text
    assert res.headers.get("Retry-After") == str(window)
    assert _login(client, OPERATOR, NEW_PW).status_code == 401


def test_the_limit_follows_the_caller_whoever_the_target_is(api):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    targets = [_id(auth_utils, OPERATOR), _id(auth_utils, COLLEAGUE)]
    max_attempts = auth_utils.login_rate_limit_config()[0]

    _exhaust(client, me, targets, max_attempts)

    for uid in targets:
        res = _put(client, me, uid, password=NEW_PW, current_password=OPERATOR_PW)
        assert res.status_code == 429, res.text
    # The colleague's own attempts are a different bucket.
    theirs = _session(client, COLLEAGUE, COLLEAGUE_PW)
    res = _put(client, theirs, targets[1], password=NEW_PW, current_password=COLLEAGUE_PW)
    assert res.status_code == 200, res.text


def test_the_right_password_clears_the_count(api):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    uid = _id(auth_utils, OPERATOR)
    max_attempts = auth_utils.login_rate_limit_config()[0]

    _exhaust(client, me, [uid], max_attempts - 1)
    res = _put(client, me, uid, password=NEW_PW, current_password=OPERATOR_PW)
    assert res.status_code == 200, res.text

    again = _session(client, OPERATOR, NEW_PW)
    _exhaust(client, again, [uid], max_attempts - 1)
    res = _put(client, again, uid, password=OPERATOR_PW, current_password=NEW_PW)
    assert res.status_code == 200, res.text


def test_password_change_guesses_do_not_lock_the_caller_out_of_login(api):
    client, auth_utils = api
    me = _session(client, OPERATOR, OPERATOR_PW)
    uid = _id(auth_utils, OPERATOR)
    max_attempts = auth_utils.login_rate_limit_config()[0]

    _exhaust(client, me, [uid], max_attempts)
    assert _put(client, me, uid, password=NEW_PW,
                current_password=OPERATOR_PW).status_code == 429

    assert _login(client, OPERATOR, OPERATOR_PW).status_code == 200
