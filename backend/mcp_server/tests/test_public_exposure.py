"""Public exposure, end to end through a simulated reverse proxy.

The app build_app returns, with its lifespan entered, serves a public address (mcp.example.net); every
request reaches it from a socket peer that is or is not a trusted proxy, with forwarding headers an
attacker may have forged. The API is FakeApi, whose sync answer carries the app's "policy" object; the
auth store, passkeys, sessions and tokens are real.
"""
import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from conftest import seed_enrolled_user
from fake_api import BASE_URL, SERVICE_TOKEN, FakeApi
from mcp_server.app import build_app, build_deps
from mcp_server.config import SCOPE, load_settings
from mcp_server.edge import EdgeMiddleware, RateLimiter
from mcp_server.exposure import ExposurePolicy, client_ip, network_of
from test_app import TOOLS_LIST, _sample, _serving

PUBLIC = "https://mcp.example.net"
PROXY = ("10.0.0.5", 51000)          # the reverse proxy's address, as the socket peer
STRANGER = ("192.0.2.50", 51000)     # a peer that is not a trusted proxy
CLIENT = "203.0.113.9"               # the real client, as the proxy appends it
OTHER_CLIENT = "198.51.100.7"
PASSWORD = "correct horse"
TRUSTED = {"trusted_proxies": ["10.0.0.0/24"], "client_ip_header": "x-forwarded-for"}


@pytest.fixture
def app_env(env):
    return {**env, "MCP_PUBLIC_BASE": PUBLIC, "MCP_RP_ID": "mcp.example.net", "MCP_API_BASE": BASE_URL,
            "MCP_SERVICE_TOKEN": SERVICE_TOKEN}


@pytest.fixture
def settings(app_env):
    return load_settings(app_env)


@pytest.fixture
def fake():
    api = FakeApi(openapi=_sample())
    api.policy = {**TRUSTED, "public_confirmed_for": PUBLIC}
    return api


@pytest.fixture
async def deps(settings, clock, fake):
    built = build_deps(settings, clock=clock, api_transport=fake.transport())
    yield built
    await built.api.aclose()
    built.db.close()


@pytest.fixture
async def app(deps):
    async with _serving(build_app(deps)) as built:
        await deps.sync.tick()           # the policy is in force before the first request
        yield built


@pytest.fixture
def enrolled(deps):
    return seed_enrolled_user(deps.db, deps.passkeys, deps.totp)


def _browser(app, peer=PROXY, forwarded=None):
    headers = {} if forwarded is None else {"X-Forwarded-For": forwarded}
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app, client=peer), base_url=PUBLIC,
                              headers=headers)


def _query(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


async def _authorize(http, settings, *, expect=302):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    response = await http.get("/authorize", params={
        "response_type": "code", "client_id": settings.jarvis_client_id, "redirect_uri": settings.jarvis_redirect_uri,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "st", "scope": SCOPE,
        "resource": settings.resource_url})
    assert response.status_code == expect, response.text
    return (_query(response.headers["location"])["txn"] if expect == 302 else None), verifier


async def _open(http, settings):
    """/authorize, then the sign-in page in this browser (which binds the transaction to it)."""
    txn_id, verifier = await _authorize(http, settings)
    assert (await http.get("/login", params={"txn": txn_id})).status_code == 200
    return txn_id, verifier


async def _password(http, txn_id, password=PASSWORD):
    return await http.post("/login", data={"txn": txn_id, "username": "operator", "password": password},
                           headers={"Origin": PUBLIC})


def _events(db, name):
    return [json.loads(row["detail"]) for row in
            db.query("SELECT detail FROM auth_events WHERE event = ? ORDER BY id", (name,))]


# -- the client address -----------------------------------------------------------------------------------


def _scope(peer, headers):
    return {"type": "http", "client": (peer, 1), "headers": [(k.encode(), v.encode()) for k, v in headers]}


def test_client_ip_trusts_a_header_only_from_a_trusted_peer():
    trusted = ExposurePolicy.__new__(ExposurePolicy)  # only the parsing helpers below
    from mcp_server.config import parse_trusted_proxies
    nets = parse_trusted_proxies(["10.0.0.0/24", "172.31.250.1"])
    xff = [("x-forwarded-for", "6.6.6.6, 203.0.113.9")]
    assert client_ip(_scope("10.0.0.5", xff), nets, "x-forwarded-for") == "203.0.113.9"
    assert client_ip(_scope("192.0.2.50", xff), nets, "x-forwarded-for") == "192.0.2.50"     # forged, ignored
    assert client_ip(_scope("10.0.0.5", xff), (), "x-forwarded-for") == "10.0.0.5"          # no proxies: none
    # Trusted hops on the right are skipped; the first untrusted one from the right is the client.
    chain = [("x-forwarded-for", "6.6.6.6, 203.0.113.9, 172.31.250.1")]
    assert client_ip(_scope("10.0.0.5", chain), nets, "x-forwarded-for") == "203.0.113.9"
    # A single-value header must appear exactly once and parse as an address.
    twice = [("cf-connecting-ip", "1.1.1.1"), ("cf-connecting-ip", "2.2.2.2")]
    assert client_ip(_scope("10.0.0.5", twice), nets, "cf-connecting-ip") == "10.0.0.5"
    junk = [("cf-connecting-ip", "not-an-ip")]
    assert client_ip(_scope("10.0.0.5", junk), nets, "cf-connecting-ip") == "10.0.0.5"
    assert client_ip(_scope("10.0.0.5", [("cf-connecting-ip", "2001:db8::1")]), nets,
                     "cf-connecting-ip") == "2001:db8::1"
    # Another header than the configured one is never read.
    assert client_ip(_scope("10.0.0.5", [("x-real-ip", "1.2.3.4")]), nets, "x-forwarded-for") == "10.0.0.5"


def test_networks_are_24s_and_64s():
    assert network_of("203.0.113.9") == "203.0.113.0/24"
    assert network_of("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"


def test_a_missing_policy_clears_the_confirmation(settings):
    policy = ExposurePolicy(settings, {})
    assert policy.update({**TRUSTED, "public_confirmed_for": PUBLIC}) == []
    assert policy.confirmed and policy.exposure == "public"
    assert policy.update(None) == [] and not policy.confirmed and policy.trusted_proxies == ()
    assert policy.update({"public_confirmed_for": "https://elsewhere.example.net"}) == []
    assert not policy.confirmed                                     # names another address
    assert set(policy.update({"trusted_proxies": ["0.0.0.0/0"], "client_ip_header": "x-evil",
                              "exposure": "nowhere", "session_idle_days": 0})) == {
        "trusted_proxies", "client_ip_header", "exposure", "session_idle_days"}


# -- sign-in on a public address ----------------------------------------------------------------------------


async def test_public_sign_in_is_refused_until_the_operator_confirms(app, deps, fake, settings):
    fake.policy = dict(TRUSTED)                                     # no confirmation
    await deps.sync.tick()
    async with _browser(app, forwarded=CLIENT) as http:
        for path in ("/authorize", "/login", "/enroll"):
            response = await http.get(path)
            assert response.status_code == 503, path
            assert response.json()["error"] == "temporarily_unavailable"
        assert (await http.get("/.well-known/oauth-authorization-server")).status_code == 200
    fake.policy = {**TRUSTED, "public_confirmed_for": PUBLIC}
    await deps.sync.tick()                                          # no restart: the next sync lets it through
    async with _browser(app, forwarded=CLIENT) as http:
        await _authorize(http, settings)


async def test_passkey_sign_in_through_the_proxy(app, deps, settings, enrolled):
    authenticator, secret = enrolled
    # The client forged the left part of X-Forwarded-For; the proxy appended the real address.
    async with _browser(app, forwarded="6.6.6.6, " + CLIENT) as http:
        txn_id, verifier = await _authorize(http, settings)
        assert (await http.get("/login", params={"txn": txn_id})).status_code == 200
        response = await _password(http, txn_id)
        assert response.status_code == 303, response.text
        second = await http.get("/login/second", params={"txn": txn_id})
        assert "Use passkey" in second.text and 'name="code"' not in second.text   # passkey only in public
        import pyotp
        totp = await http.post("/login/totp", data={"txn": txn_id, "code": pyotp.TOTP(secret).now()},
                               headers={"Origin": PUBLIC})
        assert totp.status_code == 403
        options = await http.post("/login/passkey/options", json={"txn": txn_id}, headers={"Origin": PUBLIC})
        assert options.status_code == 200
        done = await http.post("/login/passkey", json={"txn": txn_id, "credential": authenticator.get(options.text)},
                               headers={"Origin": PUBLIC})
        assert done.status_code == 200, done.text
        assert "mcp_device=mcpdv_" in done.headers["set-cookie"]
        code = _query(done.json()["redirect"])["code"]
        token_form = {"grant_type": "authorization_code", "code": code, "redirect_uri": settings.jarvis_redirect_uri,
                      "client_id": settings.jarvis_client_id, "code_verifier": verifier}
        # RFC 8707: a token for another resource is refused, and the code is not spent by it.
        wrong = await http.post("/token", data={**token_form, "resource": "https://evil.example.net/mcp"})
        assert wrong.status_code == 400 and wrong.json()["error"] == "invalid_target"
        # Another client cannot redeem this client's code.
        stolen = await http.post("/token", data={**token_form, "client_id": "someone-else",
                                                 "resource": settings.resource_url})
        assert stolen.status_code in (400, 401) and "access_token" not in stolen.text
        token = await http.post("/token", data={**token_form, "resource": settings.resource_url})
        assert token.status_code == 200, token.text
        # The code is single-use: a replay is refused and revokes the session it made.
        replay = await http.post("/token", data={**token_form, "resource": settings.resource_url})
        assert replay.status_code == 400
    (ok,) = _events(deps.db, "login_ok")
    assert (ok["ip"], ok["public"], ok["method"]) == (CLIENT, True, "passkey")
    (started,) = _events(deps.db, "session_started")
    assert started["ip"] == CLIENT and started["client_id"] == settings.jarvis_client_id
    # /mcp answers native clients only: any Origin is refused, even with a valid token.
    access = token.json()["access_token"]
    async with _browser(app, forwarded=CLIENT) as http:
        headers = {"Authorization": "Bearer " + access, "Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json"}
        assert (await http.post("/mcp", json=TOOLS_LIST, headers={**headers, "Origin": PUBLIC})).status_code == 403


async def test_forged_forwarding_headers_cannot_dodge_the_address_lockout(app, deps, settings, enrolled):
    for n in range(5):
        async with _browser(app, forwarded=f"10.{n}.{n}.{n}, {CLIENT}") as http:   # a new forged hop each time
            txn_id, _ = await _open(http, settings)
            assert (await _password(http, txn_id, "guess")).status_code == 401
    async with _browser(app, forwarded="1.1.1.1, " + CLIENT) as http:
        txn_id, _ = await _open(http, settings)
        assert (await _password(http, txn_id)).status_code == 429        # the right password, refused unchecked
    async with _browser(app, forwarded=OTHER_CLIENT) as http:
        txn_id, _ = await _open(http, settings)
        assert (await _password(http, txn_id)).status_code == 303        # another client is not locked
    assert {"scope": "ip", "seconds": 60, "ip": CLIENT, "username": None} in _events(deps.db, "lockout")


async def test_an_untrusted_peer_is_keyed_on_its_own_address(app, deps, settings, enrolled):
    for n in range(5):
        async with _browser(app, peer=STRANGER, forwarded=f"203.0.113.{n}") as http:
            txn_id, _ = await _open(http, settings)
            assert (await _password(http, txn_id, "guess")).status_code == 401
    assert [e["ip"] for e in _events(deps.db, "lockout")] == [STRANGER[0]]


async def test_a_known_device_signs_in_through_an_address_lockout(app, deps, settings, enrolled, fake):
    authenticator, _ = enrolled
    async with _browser(app, forwarded=CLIENT) as http:
        txn_id, _ = await _open(http, settings)
        await _password(http, txn_id)
        options = await http.post("/login/passkey/options", json={"txn": txn_id}, headers={"Origin": PUBLIC})
        done = await http.post("/login/passkey", json={"txn": txn_id, "credential": authenticator.get(options.text)},
                               headers={"Origin": PUBLIC})
        assert done.status_code == 200
        device_cookie = http.cookies.get("mcp_device")
    assert device_cookie
    for _ in range(5):                                   # an attacker behind the same address
        async with _browser(app, forwarded=CLIENT) as attacker:
            txn_id, _ = await _open(attacker, settings)
            assert (await _password(attacker, txn_id, "guess")).status_code == 401
    async with _browser(app, forwarded=CLIENT) as http:
        http.cookies.set("mcp_device", device_cookie, domain="mcp.example.net", path="/login")
        txn_id, _ = await _open(http, settings)
        assert (await _password(http, txn_id)).status_code == 303
    # Only the known device's password check asks the API for its own bucket (api/mcp_routes.py).
    flags = [body.get("trusted_device", False) for body in fake.verify_bodies]
    assert flags == [False] * 6 + [True]


# -- the edge ------------------------------------------------------------------------------------------------


async def test_baseline_headers_robots_and_host_allowlist(app):
    async with _browser(app, forwarded=CLIENT) as http:
        page = await http.get("/.well-known/oauth-authorization-server")
        assert page.headers["strict-transport-security"].startswith("max-age=31536000")
        assert page.headers["x-robots-tag"] == "noindex, nofollow"
        assert page.headers["x-content-type-options"] == "nosniff"
        robots = await http.get("/robots.txt")
        assert robots.status_code == 200 and "Disallow: /" in robots.text
        assert (await http.get("/authorize", headers={"Host": "evil.example.net"})).status_code == 421
        big = await http.post("/token", content=b"x" * 1_048_577,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert big.status_code == 413


async def test_a_body_that_trickles_in_is_cut_off():
    async def inner(scope, receive, send):  # pragma: no cover - never reached
        raise AssertionError("reached the app")

    class _Policy:
        def signin_blocked(self, scope):
            return False

        def client_ip(self, scope):
            return "203.0.113.9"

    edge = EdgeMiddleware(inner, policy=_Policy(), body_deadline_s=0.05)
    import anyio
    sent = []

    async def receive():
        await anyio.sleep(1)
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await edge({"type": "http", "method": "POST", "path": "/token", "headers": [], "client": PROXY}, receive, send)
    assert sent[0]["status"] == 408


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(3, window_s=60, clock=lambda: now[0])
    assert [limiter.hit("a") for _ in range(4)] == [None, None, None, 60]
    assert limiter.hit("b") is None
    now[0] = 60.0
    assert limiter.hit("a") is None
