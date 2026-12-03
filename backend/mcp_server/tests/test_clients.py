"""The client registry: RFC 8252 redirect matching, codes, refresh families and tokens bound to their client,
the sign-in page naming the client, and dynamic registration held for the operator's approval.

Every request goes through the authorization server's and the sign-in pages' own routes over
httpx.ASGITransport, so each sign-in starts at a real /authorize, passes the password and TOTP steps, and ends
with a real /token exchange. The registry is filled the way a settings sync fills it (ClientRegistry.update).
"""
import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pyotp
import pytest
from starlette.applications import Starlette

from conftest import seed_enrolled_user
from fake_api import FakeApi
from mcp_server.audit import AuditSink
from mcp_server.authdb import AuthDB
from mcp_server.clients import MAX_PENDING, REGISTRATION_WINDOW_S, REGISTRATIONS_PER_HOUR, ClientRegistry
from mcp_server.config import SCOPE, canonical_redirect_uri, redirect_matches
from mcp_server.login import login_routes
from mcp_server.oauth_provider import IntelliStockOAuthProvider, build_auth_routes
from mcp_server.pages import WebDeps, static_routes
from mcp_server.passkeys import PasskeyService
from mcp_server.sessions import SessionService
from mcp_server.settings_sync import SettingsSync
from mcp_server.throttle import LoginThrottle
from mcp_server.tokens import AccessTokenIssuer, McpTokenVerifier, SigningKeyring
from mcp_server.totp import TotpService

USER = "u-123"
PASSWORD = "correct horse"
STATE = "st-client.7"
CLAUDE = {"client_id": "claude-code", "name": "Claude Code", "redirect_uris": ["http://localhost/callback"],
          "enabled": True, "status": "approved"}
WEB = {"client_id": "web-app", "name": "Web App", "redirect_uris": ["https://app.example.com/oauth/cb"],
       "enabled": True, "status": "approved"}
PENDING = {"client_id": "0b6f1f9e-3c1a-4a55-9d1e-6d4f1f3f2a10", "name": "Cursor",
           "redirect_uris": ["http://127.0.0.1/callback"], "enabled": False, "status": "pending"}
OFF = {"client_id": "old-app", "name": "Old App", "redirect_uris": ["http://localhost/callback"],
       "enabled": False, "status": "approved"}
CLAUDE_CALLBACK = "http://localhost:51234/callback"
REGISTRATION = {"client_name": "Cursor", "redirect_uris": ["http://127.0.0.1:6274/callback"],
                "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"]}


class Monotonic:
    def __init__(self):
        self.now = 1_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def db(settings):
    store = AuthDB(settings.db_path)
    yield store
    store.close()


@pytest.fixture
def mono():
    return Monotonic()


@pytest.fixture
def registry(settings, db, clock, mono):
    clients = ClientRegistry(settings, db, clock=clock, monotonic=mono)
    clients.update([CLAUDE, WEB, PENDING, OFF], False)
    return clients


@pytest.fixture
async def deps(settings, db, clock, registry):
    api = FakeApi(users={"operator": (PASSWORD, USER)}).client()
    audit = AuditSink(db, api, clock=clock)
    keyring = SigningKeyring(db, settings.master_key, clock=clock)
    issuer = AccessTokenIssuer(keyring, settings, clock=clock)
    sessions = SessionService(db, issuer, settings.master_key, clock=clock, on_reuse=lambda event: None)
    verifier = McpTokenVerifier(keyring, settings, clock=clock, session_active=sessions.is_active,
                                disabled=lambda: False, client_active=registry.is_active)
    yield WebDeps(
        settings=settings, db=db,
        provider=IntelliStockOAuthProvider(settings, db, sessions, verifier, clock=clock, registry=registry),
        api=api, throttle=LoginThrottle(db, clock=clock, on_lockout=lambda *args: None),
        totp=TotpService(db, settings.master_key, clock=clock),
        passkeys=PasskeyService(db, rp_id=settings.rp_id, origin=settings.public_origin, clock=clock),
        audit=audit, sessions=sessions, clock=clock,
    )
    await api.aclose()


@pytest.fixture
def secret(deps):
    return seed_enrolled_user(deps.db, deps.passkeys, deps.totp)[1]


@pytest.fixture
async def http(deps, settings):
    app = Starlette(routes=build_auth_routes(deps.provider, settings) + login_routes(deps) + static_routes())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.public_base) as client:
        yield client


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def _query(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def _origin(settings):
    return {"Origin": settings.public_origin}


async def _authorize(http, settings, client_id, redirect_uri):
    """(the /authorize response, the code verifier)."""
    verifier, challenge = _pkce()
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
              "code_challenge": challenge, "code_challenge_method": "S256", "state": STATE, "scope": SCOPE,
              "resource": settings.resource_url}
    response = await http.get("/authorize", params={key: value for key, value in params.items() if value is not None})
    return response, verifier


async def _sign_in(http, settings, secret, clock, client_id, redirect_uri):
    """A whole sign-in through the pages: (code, verifier, password page, second-factor page)."""
    response, verifier = await _authorize(http, settings, client_id, redirect_uri)
    assert response.status_code == 302, response.text
    txn_id = _query(response.headers["location"])["txn"]
    first = await http.get("/login", params={"txn": txn_id})
    assert first.status_code == 200
    moved = await http.post("/login", data={"txn": txn_id, "username": "operator", "password": PASSWORD},
                            headers=_origin(settings))
    assert moved.status_code == 303, moved.text
    second = await http.get("/login/second", params={"txn": txn_id})
    assert second.status_code == 200
    done = await http.post("/login/totp", data={"txn": txn_id, "code": pyotp.TOTP(secret).at(clock())},
                           headers=_origin(settings))
    assert done.status_code == 303, done.text
    location = done.headers["location"]
    assert location.startswith(redirect_uri + "?")
    assert _query(location)["state"] == STATE
    return _query(location)["code"], verifier, first, second


async def _exchange(http, settings, client_id, code, verifier, redirect_uri):
    return await http.post("/token", data={"grant_type": "authorization_code", "code": code,
                                           "redirect_uri": redirect_uri, "client_id": client_id,
                                           "code_verifier": verifier, "resource": settings.resource_url})


async def _refresh(http, settings, client_id, refresh_token):
    return await http.post("/token", data={"grant_type": "refresh_token", "refresh_token": refresh_token,
                                           "client_id": client_id, "resource": settings.resource_url})


def _txn_count(db):
    return db.query_one("SELECT COUNT(*) AS n FROM auth_txns")["n"]


# --- the redirect rules (config, shared with the api) --------------------------------------------------------


@pytest.mark.parametrize("uri,canonical", [
    ("http://localhost/callback", "http://localhost/callback"),
    ("http://LOCALHOST:33418/callback", "http://localhost:33418/callback"),
    ("http://127.0.0.1:8080/cb", "http://127.0.0.1:8080/cb"),
    ("http://[::1]/callback", "http://[::1]/callback"),
    ("http://localhost:80/callback", "http://localhost/callback"),
    ("https://app.example.com/oauth/cb", "https://app.example.com/oauth/cb"),
    ("https://app.example.com:443/cb", "https://app.example.com/cb"),
    ("https://app.example.com:8443/", "https://app.example.com:8443/"),
])
def test_a_redirect_uri_is_registered_in_its_canonical_form(uri, canonical):
    assert canonical_redirect_uri(uri) == canonical


@pytest.mark.parametrize("uri", [
    "http://app.example.com/cb",            # http only on loopback
    "http://10.0.0.1/cb",
    "http://localhost",                     # a path is required
    "http://localhost/cb?x=1", "http://localhost/cb#f", "http://user@localhost/cb",
    "https://app.example.com/a/../b", "https://app.example.com/./b",
    "http://localhost:70000/cb", "http://localhost:0/cb", "ftp://localhost/cb", "javascript:alert(1)//",
    "http://localhost/call back", "http://localhost/call%20back", "http://localhost./cb",
    "https://" + "a" * 600 + ".example.com/cb", "", None, 42,
])
def test_a_redirect_uri_breaking_a_rule_is_refused(uri):
    assert canonical_redirect_uri(uri) is None


def test_a_loopback_registration_matches_any_port_and_https_only_itself():
    assert redirect_matches("http://localhost/callback", "http://localhost:51234/callback")
    assert redirect_matches("http://localhost:33418/callback", "http://localhost:40000/callback")
    assert redirect_matches("http://localhost/callback", "http://localhost/callback")
    assert redirect_matches("http://[::1]/callback", "http://[::1]:5000/callback")
    for wrong in ("http://127.0.0.1:51234/callback", "http://localhost:51234/other", "http://localhost:51234/callback/",
                  "http://localhost:51234/callback?x=1", "http://localhost:51234/callback#x",
                  "https://localhost:51234/callback", "http://user@localhost:51234/callback",
                  "http://localhost:99999/callback"):
        assert not redirect_matches("http://localhost/callback", wrong), wrong
    assert redirect_matches("https://app.example.com/oauth/cb", "https://app.example.com/oauth/cb")
    for wrong in ("https://app.example.com:8443/oauth/cb", "https://evil.example.com/oauth/cb",
                  "http://app.example.com/oauth/cb", "https://app.example.com/oauth/cb2"):
        assert not redirect_matches("https://app.example.com/oauth/cb", wrong), wrong
    # A registration that is not itself canonical matches nothing.
    assert not redirect_matches("http://LOCALHOST/callback", "http://localhost:1/callback")


def test_the_registry_takes_only_valid_entries_and_never_jarvis(settings, db, clock):
    registry = ClientRegistry(settings, db, clock=clock)
    registry.update([CLAUDE, {**WEB, "redirect_uris": ["http://evil.example.com/cb"]},
                     {**CLAUDE, "client_id": settings.jarvis_client_id, "redirect_uris": ["http://localhost/x"]},
                     {**CLAUDE, "client_id": ".."}, {**OFF, "status": "trusted"}, {**OFF, "enabled": "yes"},
                     "junk", {**CLAUDE, "name": ""}], True)
    assert registry.lookup("claude-code").client_name == "Claude Code"
    assert registry.lookup("web-app") is None and registry.lookup("old-app") is None
    jarvis = registry.lookup(settings.jarvis_client_id)
    assert [str(uri) for uri in jarvis.redirect_uris] == [settings.jarvis_redirect_uri]
    assert registry.dcr_enabled is True
    registry.update(None, None)
    assert registry.lookup("claude-code") is None and registry.dcr_enabled is False
    assert registry.is_active(settings.jarvis_client_id)


# --- signing in, and what stays bound to the client --------------------------------------------------------


async def test_a_loopback_client_signs_in_on_whatever_port_it_listens(http, deps, settings, secret, clock):
    for port in (51234, 40000):
        redirect = f"http://localhost:{port}/callback"
        code, verifier, _, _ = await _sign_in(http, settings, secret, clock, "claude-code", redirect)
        response = await _exchange(http, settings, "claude-code", code, verifier, redirect)
        assert response.status_code == 200, response.text
        token = response.json()["access_token"]
        assert jwt.decode(token, options={"verify_signature": False})["client_id"] == "claude-code"
        assert (await deps.provider.load_access_token(token)).client_id == "claude-code"
        clock.advance(31)  # the next sign-in needs the next TOTP step
    assert [info.client_id for info in deps.sessions.list()] == ["claude-code", "claude-code"]


@pytest.mark.parametrize("client_id,redirect_uri", [
    ("claude-code", "http://127.0.0.1:51234/callback"),       # registered as localhost, not 127.0.0.1
    ("claude-code", "http://localhost:51234/other"),
    ("claude-code", "http://localhost:51234/callback?next=x"),
    ("claude-code", "https://app.example.com/oauth/cb"),       # another client's URI
    ("claude-code", None),                                    # never the sole registered URI by default
    ("web-app", "https://app.example.com:8443/oauth/cb"),     # https: no port variation
    ("web-app", "https://app.example.com/oauth/cb2"),
    ("web-app", CLAUDE_CALLBACK),
    ("jarvis", "http://127.0.0.1:40000/callback"),            # Jarvis keeps its one exact URI
    ("jarvis", "http://localhost:33418/callback"),
])
async def test_a_redirect_the_client_did_not_register_is_refused_without_a_redirect(http, settings, db,
                                                                                    client_id, redirect_uri):
    response, _ = await _authorize(http, settings, client_id, redirect_uri)
    assert response.status_code == 400
    assert "location" not in response.headers
    assert response.json()["error"] == "invalid_request"
    assert _txn_count(db) == 0


@pytest.mark.parametrize("entry,text", [(PENDING, "Cursor is waiting for approval"),
                                        (OFF, "Old App is turned off")])
async def test_a_pending_or_turned_off_client_cannot_start_a_sign_in(http, settings, db, entry, text):
    response, verifier = await _authorize(http, settings, entry["client_id"], "http://localhost:5000/callback")
    assert response.status_code == 400
    assert "location" not in response.headers and text in response.text
    assert response.headers["content-security-policy"].startswith("default-src 'none'")
    assert _txn_count(db) == 0
    token = await http.post("/token", data={"grant_type": "authorization_code", "code": "mcpac_x",
                                            "redirect_uri": "http://localhost:5000/callback",
                                            "client_id": entry["client_id"], "code_verifier": verifier})
    assert token.status_code == 401 and token.json()["error"] == "invalid_client"


async def test_a_code_and_a_refresh_token_stay_with_the_client_that_started_them(http, deps, settings, secret, clock):
    code, verifier, _, _ = await _sign_in(http, settings, secret, clock, "claude-code", CLAUDE_CALLBACK)
    for other, redirect in ((settings.jarvis_client_id, settings.jarvis_redirect_uri),
                            (settings.jarvis_client_id, CLAUDE_CALLBACK), ("web-app", CLAUDE_CALLBACK)):
        response = await _exchange(http, settings, other, code, verifier, redirect)
        assert response.status_code == 400 and response.json()["error"] == "invalid_grant", other
    # The right client on another port than it authorized with: refused, and the code is not spent.
    moved = await _exchange(http, settings, "claude-code", code, verifier, "http://localhost:40000/callback")
    assert moved.status_code == 400 and moved.json()["error"] == "invalid_request"
    pair = await _exchange(http, settings, "claude-code", code, verifier, CLAUDE_CALLBACK)
    assert pair.status_code == 200, pair.text
    refresh = pair.json()["refresh_token"]
    for other in (settings.jarvis_client_id, "web-app"):
        response = await _refresh(http, settings, other, refresh)
        assert response.status_code == 400 and response.json()["error"] == "invalid_grant", other
    rotated = await _refresh(http, settings, "claude-code", refresh)
    assert rotated.status_code == 200
    claims = jwt.decode(rotated.json()["access_token"], options={"verify_signature": False})
    assert claims["client_id"] == "claude-code"

    # And the other way: Jarvis's code is Jarvis's alone.
    clock.advance(31)
    jarvis_code, jarvis_verifier, _, _ = await _sign_in(http, settings, secret, clock, settings.jarvis_client_id,
                                                        settings.jarvis_redirect_uri)
    stolen = await _exchange(http, settings, "claude-code", jarvis_code, jarvis_verifier,
                             settings.jarvis_redirect_uri)
    assert stolen.status_code == 400 and stolen.json()["error"] == "invalid_grant"
    jarvis = await _exchange(http, settings, settings.jarvis_client_id, jarvis_code, jarvis_verifier,
                             settings.jarvis_redirect_uri)
    assert jarvis.status_code == 200
    assert jwt.decode(jarvis.json()["access_token"], options={"verify_signature": False})["client_id"] == "jarvis"
    assert sorted(info.client_id for info in deps.sessions.list()) == ["claude-code", "jarvis"]


async def test_turning_a_client_off_stops_its_tokens_and_its_refresh(http, deps, registry, settings, secret, clock):
    code, verifier, _, _ = await _sign_in(http, settings, secret, clock, "claude-code", CLAUDE_CALLBACK)
    pair = (await _exchange(http, settings, "claude-code", code, verifier, CLAUDE_CALLBACK)).json()
    assert await deps.provider.load_access_token(pair["access_token"]) is not None
    registry.update([{**CLAUDE, "enabled": False}, WEB], False)
    assert await deps.provider.load_access_token(pair["access_token"]) is None
    refused = await _refresh(http, settings, "claude-code", pair["refresh_token"])
    assert refused.status_code == 401 and refused.json()["error"] == "invalid_client"
    # The api's revoke_client command ends the client's sessions for good, and no other client's.
    clock.advance(31)
    jarvis_code, jarvis_verifier, _, _ = await _sign_in(http, settings, secret, clock, settings.jarvis_client_id,
                                                        settings.jarvis_redirect_uri)
    assert (await _exchange(http, settings, settings.jarvis_client_id, jarvis_code, jarvis_verifier,
                            settings.jarvis_redirect_uri)).status_code == 200
    assert deps.sessions.revoke_all("admin", client_id="claude-code") == 1
    registry.update([CLAUDE, WEB], False)
    assert await deps.provider.load_access_token(pair["access_token"]) is None
    assert (await _refresh(http, settings, "claude-code", pair["refresh_token"])).status_code == 400
    assert [info.client_id for info in deps.sessions.list()] == ["jarvis"]


async def test_the_sign_in_pages_name_the_client_and_submit_only_to_its_callback(http, settings, secret, clock):
    _, _, first, second = await _sign_in(http, settings, secret, clock, "claude-code", CLAUDE_CALLBACK)
    for page in (first, second):
        assert "<strong>Claude Code</strong> is asking for access" in page.text
        assert "<strong>localhost:51234</strong>" in page.text and "on this computer" in page.text
        csp = page.headers["content-security-policy"]
        assert "form-action 'self' http://localhost:51234;" in csp and "127.0.0.1" not in csp

    clock.advance(31)
    _, _, first, second = await _sign_in(http, settings, secret, clock, settings.jarvis_client_id,
                                         settings.jarvis_redirect_uri)
    for page in (first, second):
        assert "<strong>Jarvis</strong> is asking for access" in page.text
        csp = page.headers["content-security-policy"]
        assert "form-action 'self' http://127.0.0.1:33418;" in csp and "localhost" not in csp

    response, _ = await _authorize(http, settings, "web-app", "https://app.example.com/oauth/cb")
    page = await http.get("/login", params={"txn": _query(response.headers["location"])["txn"]})
    assert "<strong>Web App</strong> is asking for access" in page.text
    assert "<strong>app.example.com</strong>" in page.text and "on this computer" not in page.text
    assert "form-action 'self' https://app.example.com;" in page.headers["content-security-policy"]


# --- dynamic client registration ------------------------------------------------------------------------------


async def test_registration_is_off_until_the_operator_turns_it_on(http, registry, settings):
    assert (await http.post("/register", json=REGISTRATION)).status_code == 404
    metadata = (await http.get("/.well-known/oauth-authorization-server")).json()
    assert "registration_endpoint" not in metadata and "client_id_metadata_document_supported" not in metadata
    registry.update([CLAUDE], True)
    metadata = (await http.get("/.well-known/oauth-authorization-server")).json()
    assert metadata["registration_endpoint"] == settings.public_base + "/register"
    assert metadata["token_endpoint_auth_methods_supported"] == ["none"]


async def test_a_registration_waits_for_the_operators_approval(http, deps, registry, settings, secret, clock):
    registry.update([CLAUDE], True)
    response = await http.post("/register", json=REGISTRATION)
    assert response.status_code == 201, response.text
    body = response.json()
    client_id = body["client_id"]
    assert body.get("client_secret") is None and body["token_endpoint_auth_method"] == "none"
    assert await deps.provider.get_client(client_id) is None
    waiting, _ = await _authorize(http, settings, client_id, "http://127.0.0.1:6274/callback")
    assert waiting.status_code == 400 and "Cursor is waiting for approval" in waiting.text
    assert registry.registrations() == [{"client_id": client_id, "name": "Cursor",
                                         "redirect_uris": ["http://127.0.0.1:6274/callback"],
                                         "registered_at": clock()}]
    # The api took it into the registry as pending: no longer reported here, still refused.
    entry = {"client_id": client_id, "name": "Cursor", "redirect_uris": ["http://127.0.0.1:6274/callback"],
             "enabled": False, "status": "pending"}
    registry.update([CLAUDE, entry], True)
    assert registry.registrations() == []
    still, _ = await _authorize(http, settings, client_id, "http://127.0.0.1:6274/callback")
    assert still.status_code == 400 and "waiting for approval" in still.text
    # Approved in the app: it signs in, and as a loopback client on any port.
    registry.update([CLAUDE, {**entry, "enabled": True, "status": "approved"}], True)
    redirect = "http://127.0.0.1:7000/callback"
    code, verifier, first, _ = await _sign_in(http, settings, secret, clock, client_id, redirect)
    assert "<strong>Cursor</strong> is asking for access" in first.text
    assert (await _exchange(http, settings, client_id, code, verifier, redirect)).status_code == 200


@pytest.mark.parametrize("change,error", [
    ({"token_endpoint_auth_method": "client_secret_post"}, "invalid_client_metadata"),
    ({"token_endpoint_auth_method": None}, "invalid_client_metadata"),     # omitted: RFC 7591's default is a secret
    ({"redirect_uris": ["http://app.example.com/cb"]}, "invalid_redirect_uri"),
    ({"redirect_uris": ["http://localhost:5000/cb?x=1"]}, "invalid_redirect_uri"),
    ({"redirect_uris": [f"https://app{n}.example.com/cb" for n in range(6)]}, "invalid_client_metadata"),
    ({"scope": "mcp admin"}, "invalid_client_metadata"),
    ({"grant_types": ["authorization_code", "client_credentials"]}, "invalid_client_metadata"),
    ({"client_name": "x" * 81}, "invalid_client_metadata"),
])
async def test_a_registration_breaking_a_rule_is_refused(http, registry, change, error):
    registry.update([], True)
    body = {key: value for key, value in {**REGISTRATION, **change}.items() if value is not None}
    response = await http.post("/register", json=body)
    assert response.status_code == 400 and response.json()["error"] == error, response.text
    assert registry.registrations() == []


async def test_registrations_are_capped_and_limited_per_hour(http, registry, mono):
    assert MAX_PENDING == REGISTRATIONS_PER_HOUR
    registry.update([], True)
    ids = []
    for _ in range(MAX_PENDING):
        response = await http.post("/register", json=REGISTRATION)
        assert response.status_code == 201
        ids.append(response.json()["client_id"])
    full = await http.post("/register", json=REGISTRATION)
    assert full.status_code == 429 and "waiting for approval" in full.json()["error_description"]
    # Taken into the registry, they still wait there and still count.
    pending = [{"client_id": client_id, "name": "Cursor", "redirect_uris": ["http://127.0.0.1:6274/callback"],
                "enabled": False, "status": "pending"} for client_id in ids]
    registry.update(pending, True)
    assert registry.registrations() == []
    assert (await http.post("/register", json=REGISTRATION)).status_code == 429
    # The operator removed them all: the hourly limit still holds until the hour has passed.
    registry.update([], True)
    limited = await http.post("/register", json=REGISTRATION)
    assert limited.status_code == 429 and "try again later" in limited.json()["error_description"]
    mono.now += REGISTRATION_WINDOW_S + 1
    assert (await http.post("/register", json=REGISTRATION)).status_code == 201


async def test_registration_is_refused_while_the_server_is_disabled(settings, db, clock, registry, deps):
    from mcp_server.app import DisabledMiddleware

    registry.update([], True)
    app = DisabledMiddleware(Starlette(routes=build_auth_routes(deps.provider, settings)), disabled=lambda: True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=settings.public_base) as client:
        response = await client.post("/register", json=REGISTRATION)
    assert response.status_code == 503 and registry.registrations() == []


# --- the settings sync carries the registry both ways ---------------------------------------------------------


async def test_the_sync_delivers_the_registry_and_takes_registrations_back(http, deps, registry, settings, secret,
                                                                          clock):
    sync = SettingsSync(api=None, base_env=None, settings=settings, clock=clock, on_restart=lambda reason: None,
                        db=deps.db, sessions=deps.sessions, throttle=deps.throttle, audit=deps.audit,
                        registry=registry)
    sync._accept({"enabled": True, "clients": [CLAUDE], "dcr_enabled": True}, run_commands=False)
    assert registry.lookup("claude-code") is not None and registry.lookup("web-app") is None
    assert registry.dcr_enabled is True
    client_id = (await http.post("/register", json=REGISTRATION)).json()["client_id"]
    code, verifier, _, _ = await _sign_in(http, settings, secret, clock, "claude-code", CLAUDE_CALLBACK)
    assert (await _exchange(http, settings, "claude-code", code, verifier, CLAUDE_CALLBACK)).status_code == 200

    report = sync.report()
    assert [item["client_id"] for item in report["registrations"]] == [client_id]
    assert report["client_last_used"] == {"claude-code": clock()}
    assert [item["client_id"] for item in report["sessions"]] == ["claude-code"]

    # registrations_received drops what the api took; revoke_client ends that client's sessions.
    command = {"id": "c" * 32, "kind": "revoke_client", "args": {"client_id": "claude-code"}}
    bad = {"id": "d" * 32, "kind": "revoke_client", "args": {"client_id": "../x"}}
    sync._accept({"enabled": True, "clients": [CLAUDE], "dcr_enabled": False, "commands": [command, bad],
                  "registrations_received": [client_id]}, run_commands=True)
    assert registry.registrations() == [] and registry.dcr_enabled is False
    assert deps.sessions.list() == []
    acks = {ack["id"]: ack for ack in sync._acks}
    assert acks["c" * 32]["ok"] is True and acks["c" * 32]["result"] == "Revoked 1 session(s) of claude-code"
    assert acks["d" * 32]["ok"] is False
    # An answer without a registry (an api from before it) leaves Jarvis alone.
    sync._accept({"enabled": True}, run_commands=False)
    assert registry.lookup("claude-code") is None and registry.is_active(settings.jarvis_client_id)


# --- the registry taking over the legacy built-in client (registry_only) ----------------------------------------

JARVIS_SEEDED = {"client_id": "jarvis", "name": "Jarvis", "redirect_uris": ["http://127.0.0.1:33418/callback"],
                 "enabled": True, "status": "approved"}


def test_registry_only_makes_the_built_in_client_an_ordinary_registry_client(settings, db, clock):
    registry = ClientRegistry(settings, db, clock=clock)
    assert registry.is_builtin("jarvis") and registry.registry_only is False
    registry.update([JARVIS_SEEDED, CLAUDE], False, True)
    assert registry.registry_only is True and not registry.is_builtin("jarvis")
    jarvis = registry.lookup("jarvis")
    # The seeded entry, matched as any registry client: the same loopback host and path on any port.
    assert jarvis.client_name == "Jarvis" and jarvis.redirect_allowed("http://127.0.0.1:40000/callback")
    assert not jarvis.redirect_allowed("http://localhost:33418/callback")
    assert registry.name("jarvis") == "Jarvis"
    # Turned off in the app: it can no longer sign in.
    registry.update([{**JARVIS_SEEDED, "enabled": False}, CLAUDE], False, True)
    assert registry.lookup("jarvis") is None and registry.inactive_reason("jarvis") == "disabled"
    # Removed in the app: the environment's built-in client does not come back.
    registry.update([CLAUDE], False, True)
    assert registry.lookup("jarvis") is None and registry.name("jarvis") is None
    # An api that predates the seed never says registry_only: the built-in client, as before.
    registry.update([{**JARVIS_SEEDED, "redirect_uris": ["http://localhost/x"]}, CLAUDE], False)
    assert registry.is_builtin("jarvis")
    assert [str(uri) for uri in registry.lookup("jarvis").redirect_uris] == [settings.jarvis_redirect_uri]


async def test_a_session_of_the_built_in_client_carries_on_once_the_registry_takes_it_over(http, deps, registry,
                                                                                         settings, secret, clock):
    redirect = settings.jarvis_redirect_uri
    code, verifier, _, _ = await _sign_in(http, settings, secret, clock, "jarvis", redirect)
    pair = await _exchange(http, settings, "jarvis", code, verifier, redirect)
    assert pair.status_code == 200, pair.text
    access, refresh = pair.json()["access_token"], pair.json()["refresh_token"]
    # The api moves the client into the registry with the same id and redirect URI.
    registry.update([JARVIS_SEEDED, CLAUDE], False, True)
    assert (await deps.provider.load_access_token(access)).client_id == "jarvis"
    renewed = await _refresh(http, settings, "jarvis", refresh)
    assert renewed.status_code == 200, renewed.text
    assert jwt.decode(renewed.json()["access_token"], options={"verify_signature": False})["client_id"] == "jarvis"
    # And it signs in again on another port now, as a registry loopback client.
    clock.advance(31)
    other = "http://127.0.0.1:40001/callback"
    code, verifier, _, _ = await _sign_in(http, settings, secret, clock, "jarvis", other)
    assert (await _exchange(http, settings, "jarvis", code, verifier, other)).status_code == 200
    # Turned off: its tokens stop working at once.
    registry.update([{**JARVIS_SEEDED, "enabled": False}, CLAUDE], False, True)
    assert await deps.provider.load_access_token(renewed.json()["access_token"]) is None
    refused = await _refresh(http, settings, "jarvis", renewed.json()["refresh_token"])
    assert refused.status_code in (400, 401)


def test_the_sync_answer_says_when_the_registry_holds_every_client(deps, registry, settings, clock):
    sync = SettingsSync(api=None, base_env=None, settings=settings, clock=clock, on_restart=lambda reason: None,
                        db=deps.db, sessions=deps.sessions, throttle=deps.throttle, audit=deps.audit,
                        registry=registry)
    sync._accept({"enabled": True, "clients": [JARVIS_SEEDED, CLAUDE], "dcr_enabled": False, "registry_only": True},
                 run_commands=False)
    assert registry.registry_only is True and not registry.is_builtin("jarvis")
    sync._accept({"enabled": True, "clients": [CLAUDE], "dcr_enabled": False}, run_commands=False)
    assert registry.registry_only is False and registry.is_builtin("jarvis")
