"""POST /brokerages/{brokerage_id}/reveal-credentials (api/brokerage_reveal.py).

The one route that decrypts a brokerage's stored key id and secret. What has to
hold, each tested here against the real app over the test store:

- a session AND the caller's own password; a missing or wrong one is the same
  403 with the same words, decided before the brokerage id is looked at;
- 404 for an unknown id (with the right password), 400 for a type it does not
  support, 409 for a value that will not decrypt, a legacy plaintext row
  returned as stored and flagged;
- Cache-Control: no-store; failed passwords limited per user in a bucket of
  their own;
- one audit row per attempt and never a password or a credential value in a
  log line, an audit row or the logger's output;
- never reachable by an LLM: class "never", out of both OpenAPI documents and the
  MCP catalogue, refused by the gate on the MCP listener and by the handler
  itself, absent from the chatbot's tool registry;
- GET /brokerages still masked exactly as before.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from unittest.mock import Mock

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from cryptography.fernet import Fernet  # noqa: E402
# Module level: the probe route below is resolved against this module's globals
# (from __future__ import annotations makes its annotations strings).
from fastapi import Body, Depends, FastAPI, Request, Response  # noqa: E402

import apns_sender  # noqa: E402
import auth_utils  # noqa: E402
import interactive_utils  # noqa: E402
import secret_store  # noqa: E402
from api import brokerage_reveal, main  # noqa: E402
from api.mcp_gate import flat_routes  # noqa: E402
from api.mcp_routes import build_internal_openapi  # noqa: E402
from mcp_helpers import mcp_client, mcp_env, public_client, seed_operator, use_store  # noqa: E402
from mcp_policy import mcp_policy, validate_policy  # noqa: E402

PASSWORD = "correct horse battery staple"
USERNAME = "reveal-operator"
PATH = "/brokerages/{}/reveal-credentials"

# Canary values: if one of these shows up anywhere it should not, a test names it.
ALPACA_KEY = "PK2CREVEALCANARY0FLQY"
ALPACA_SECRET = "CanaryAlpacaSecret0000000000000000000000x"
LEGACY_KEY = "PKLEGACYPLAINTEXT0001"
LEGACY_SECRET = "CanaryLegacyPlaintextSecret00000000000000"
BINANCE_KEY = "CanaryBinanceUsApiKey000000000000000000000000000000000000000000"
BINANCE_SECRET = "CanaryBinanceUsSecret00000000000000000000000000000000000000000"
KALSHI_PEM = "-----BEGIN RSA PRIVATE KEY-----\nCANARYKALSHIPEM\n-----END RSA PRIVATE KEY-----\n"
CANARIES = (ALPACA_KEY, ALPACA_SECRET, LEGACY_KEY, LEGACY_SECRET, BINANCE_KEY, BINANCE_SECRET,
            "CANARYKALSHIPEM", PASSWORD)


@pytest.fixture
def api(monkeypatch, store):
    """The real app over the test store, a signed-in operator and seeded brokerages.

    Yields (client, auth headers, store). No TestClient context manager: startup
    would reach for a database.
    """
    monkeypatch.setenv("JWT_SECRET", "j" * 40)
    monkeypatch.setenv(secret_store.ENV_KEY, Fernet.generate_key().decode())
    for name in [n for n in os.environ if n.startswith("MCP_")]:
        monkeypatch.delenv(name, raising=False)
    use_store(monkeypatch, store)
    monkeypatch.setattr(brokerage_reveal, "store", store)
    monkeypatch.setattr(auth_utils, "ensure_users_table", lambda conn=None: None)
    monkeypatch.setattr(interactive_utils, "_ensure_brokerage_accounts_table", lambda conn: None)
    monkeypatch.setattr(apns_sender, "send_to_user", Mock())
    auth_utils.reset_login_rate_limit()

    user = auth_utils.create_user(None, USERNAME, PASSWORD)
    enc = secret_store.encrypt
    store.insert("BrokerageAccounts", [
        {"id": "b-alpaca", "brokerage_type": "alpaca", "account_name": "Paper",
         "alpaca_key": enc(ALPACA_KEY), "alpaca_secret": enc(ALPACA_SECRET), "alpaca_paper": True},
        {"id": "b-legacy", "brokerage_type": "alpaca", "account_name": "Legacy",
         "alpaca_key": LEGACY_KEY, "alpaca_secret": LEGACY_SECRET, "alpaca_paper": True},
        {"id": "b-binance", "brokerage_type": "binanceus", "account_name": "Binance",
         "binanceus_key": enc(BINANCE_KEY), "binanceus_secret": enc(BINANCE_SECRET), "alpaca_paper": True},
        {"id": "b-kalshi", "brokerage_type": "kalshi", "account_name": "Kalshi",
         "kalshi_key_id": "kalshi-key-id", "kalshi_private_key": enc(KALSHI_PEM),
         "kalshi_environment": "demo"},
        {"id": "b-broken", "brokerage_type": "alpaca", "account_name": "Broken",
         "alpaca_key": "fernet:not-a-real-token", "alpaca_secret": enc(ALPACA_SECRET), "alpaca_paper": True},
    ])
    token = auth_utils.create_access_token(user["id"], user["username"], 0)
    main.app.dependency_overrides[main.conn_dependency] = lambda: None
    try:
        yield public_client(main.app), {"Authorization": f"Bearer {token}"}, store
    finally:
        main.app.dependency_overrides.pop(main.conn_dependency, None)
        auth_utils.reset_login_rate_limit()


def _reveal(client, headers, brokerage_id="b-alpaca", password=PASSWORD, **kwargs):
    body = kwargs.pop("json", {"password": password})
    return client.post(PATH.format(brokerage_id), headers=headers, json=body, **kwargs)


def _audit(store, outcome=None):
    rows = sorted(store.run("McpAudit"), key=lambda r: r["ts"])
    return [r for r in rows if outcome is None or r["outcome"] == outcome]


# --- success ------------------------------------------------------------------


def test_the_right_password_reveals_the_decrypted_alpaca_key_and_secret(api):
    client, headers, store = api

    res = _reveal(client, headers)

    assert res.status_code == 200, res.text
    assert res.json() == {"brokerage_id": "b-alpaca", "brokerage_type": "alpaca", "key_id": ALPACA_KEY,
                          "secret": ALPACA_SECRET, "encrypted_at_rest": True}
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["pragma"] == "no-cache"
    (row,) = _audit(store, "credentials_revealed")
    assert row["status"] == 200 and row["client"] == "operator"
    assert row["username"] == USERNAME and row["user_id"] and row["ts"]
    assert row["operation_id"] == "reveal_brokerage_credentials"
    assert "b-alpaca" in row["args_summary"] and row["path"] == "/brokerages/b-alpaca/reveal-credentials"


def test_binance_us_rows_reveal_the_same_way(api):
    client, headers, _store = api

    res = _reveal(client, headers, "b-binance")

    assert res.status_code == 200, res.text
    assert res.json()["key_id"] == BINANCE_KEY and res.json()["secret"] == BINANCE_SECRET
    assert res.json()["brokerage_type"] == "binanceus"


def test_a_legacy_plaintext_row_is_returned_as_stored_and_flagged(api):
    client, headers, store = api

    res = _reveal(client, headers, "b-legacy")

    assert res.status_code == 200, res.text
    assert res.json()["key_id"] == LEGACY_KEY and res.json()["secret"] == LEGACY_SECRET
    assert res.json()["encrypted_at_rest"] is False
    # Revealing is a read: the row is not rewritten.
    assert store.get("BrokerageAccounts", "b-legacy")["alpaca_secret"] == LEGACY_SECRET


# --- refusals -----------------------------------------------------------------


@pytest.mark.parametrize("body", [
    {"password": "wrong password"},
    {"password": ""},
    {},
    {"password": None},
    {"password": 12345678},
    {"password": "x" * 5000},
])
def test_a_wrong_or_missing_password_is_one_generic_403(api, body):
    client, headers, store = api

    res = _reveal(client, headers, json=body)

    assert res.status_code == 403, res.text
    assert res.json() == {"detail": "Password check failed."}
    assert res.headers["cache-control"] == "no-store"
    assert "key_id" not in res.text and ALPACA_KEY not in res.text and ALPACA_SECRET not in res.text
    (row,) = _audit(store, "credentials_reveal_refused")
    assert row["status"] == 403 and row["username"] == USERNAME
    assert not _audit(store, "credentials_revealed")


def test_no_body_at_all_is_the_same_403(api):
    client, headers, _store = api

    res = client.post(PATH.format("b-alpaca"), headers=headers)

    assert res.status_code == 403 and res.json() == {"detail": "Password check failed."}


def test_a_wrong_password_on_an_unknown_id_says_nothing_about_the_id(api):
    client, headers, _store = api

    unknown = _reveal(client, headers, "no-such-brokerage", password="wrong password")
    known = _reveal(client, headers, "b-alpaca", password="wrong password")

    assert unknown.status_code == known.status_code == 403
    assert unknown.json() == known.json()


def test_an_unauthenticated_caller_is_refused(api):
    client, _headers, store = api

    no_header = client.post(PATH.format("b-alpaca"), json={"password": PASSWORD})
    bad_token = client.post(PATH.format("b-alpaca"), json={"password": PASSWORD},
                            headers={"Authorization": "Bearer not-a-real-token"})

    assert no_header.status_code == 401, no_header.text
    assert bad_token.status_code == 401, bad_token.text
    for res in (no_header, bad_token):
        assert ALPACA_KEY not in res.text and ALPACA_SECRET not in res.text
    assert not _audit(store, "credentials_revealed")


def test_an_unknown_brokerage_is_404_with_the_right_password(api):
    client, headers, store = api

    res = _reveal(client, headers, "no-such-brokerage")

    assert res.status_code == 404 and res.json() == {"detail": "Brokerage account not found."}
    assert res.headers["cache-control"] == "no-store"
    (row,) = _audit(store, "credentials_reveal_refused")
    assert row["status"] == 404


def test_kalshi_is_a_clear_400_and_returns_no_key_material(api):
    client, headers, _store = api

    res = _reveal(client, headers, "b-kalshi")

    assert res.status_code == 400
    assert "not supported for this brokerage type (kalshi)" in res.json()["detail"]
    assert "CANARYKALSHIPEM" not in res.text and "kalshi-key-id" not in res.text


def test_a_value_that_will_not_decrypt_is_409_with_no_value(api):
    client, headers, store = api

    res = _reveal(client, headers, "b-broken")

    assert res.status_code == 409
    assert ALPACA_SECRET not in res.text and "not-a-real-token" not in res.text
    (row,) = _audit(store, "credentials_reveal_refused")
    assert row["status"] == 409 and "undecryptable" in row["args_summary"]


def test_failed_passwords_are_limited_per_user_and_do_not_lock_out_login(api):
    client, headers, store = api

    for _ in range(brokerage_reveal.REVEAL_MAX_FAILURES):
        assert _reveal(client, headers, password="wrong password").status_code == 403
    limited = _reveal(client, headers)       # even the right password, once the limit is spent

    assert limited.status_code == 429
    assert limited.headers["retry-after"] == str(auth_utils.login_rate_limit_config()[1])
    assert limited.headers["cache-control"] == "no-store"
    assert ALPACA_SECRET not in limited.text
    assert _audit(store, "credentials_reveal_limited")
    # A bucket of its own: the operator can still sign in.
    login = client.post("/auth/login", json={"username": USERNAME, "password": PASSWORD})
    assert login.status_code == 200, login.text


def test_the_right_password_clears_earlier_failures(api):
    client, headers, _store = api

    for _ in range(brokerage_reveal.REVEAL_MAX_FAILURES - 1):
        assert _reveal(client, headers, password="wrong password").status_code == 403
    assert _reveal(client, headers).status_code == 200
    for _ in range(brokerage_reveal.REVEAL_MAX_FAILURES - 1):
        assert _reveal(client, headers, password="wrong password").status_code == 403
    assert _reveal(client, headers).status_code == 200


# --- nothing secret is ever logged or audited ---------------------------------


def test_no_password_or_credential_reaches_a_log_line_or_an_audit_row(api, caplog, capsys):
    client, headers, store = api
    caplog.set_level(logging.DEBUG)

    for brokerage_id in ("b-alpaca", "b-legacy", "b-binance", "b-kalshi", "b-broken", "nope"):
        _reveal(client, headers, brokerage_id)
    _reveal(client, headers, password="wrong password")

    captured = capsys.readouterr()
    sinks = {"log records": caplog.text, "stdout": captured.out, "stderr": captured.err,
             "audit rows": repr(store.run("McpAudit"))}
    for sink, text in sinks.items():
        for canary in CANARIES:
            assert canary not in text, f"{canary[:12]}... reached {sink}"
    # Every attempt left a row, and the log lines are ones the redactor has nothing
    # to scrub from: they never depended on redaction in the first place.
    assert len(_audit(store)) == 7
    from intellistock_logger import _redact
    reveal_lines = [r.getMessage() for r in caplog.records if "Brokerage credential" in r.getMessage()]
    assert len(reveal_lines) == 7
    assert all(_redact(line) == line for line in reveal_lines)


def test_a_newline_in_the_id_cannot_forge_a_log_line(api, caplog):
    client, headers, _store = api
    caplog.set_level(logging.DEBUG)

    _reveal(client, headers, "x%0AINFO fake line")

    assert all("\n" not in r.getMessage() for r in caplog.records if "Brokerage credential" in r.getMessage())


# --- never reachable by an LLM ------------------------------------------------


def _reveal_routes():
    return [r for r in flat_routes(main.app.routes) if getattr(r, "path", None) == brokerage_reveal.PATH]


def test_the_route_is_class_never_and_out_of_every_openapi_document():
    (route,) = _reveal_routes()
    assert route.methods == {"POST"}
    assert validate_policy(route.openapi_extra["x-mcp"]) == {"class": "never"}
    assert route.include_in_schema is False
    assert brokerage_reveal.PATH not in main.app.openapi()["paths"]
    internal = build_internal_openapi(main.app)
    assert not [p for p in internal["paths"] if "reveal" in p.lower()]
    assert "reveal_brokerage_credentials" not in repr(internal)


def test_the_mcp_catalogue_has_no_reveal_operation():
    from mcp_server.catalog import build_catalog

    catalog = build_catalog(build_internal_openapi(main.app))
    assert "reveal_brokerage_credentials" not in catalog.operations
    assert not [op for op in catalog.operations.values() if "reveal" in (op.path + op.operation_id).lower()]
    found, _total = catalog.search("reveal brokerage credentials secret", limit=50)
    assert not [op for op in found if "reveal" in op.path]


def test_the_gate_refuses_it_on_the_mcp_listener(api, monkeypatch):
    _client, _headers, store = api
    mcp_env(monkeypatch)
    seed_operator(store)

    res = mcp_client(main.app).post(PATH.format("b-alpaca"), json={"password": PASSWORD},
                                    headers={"Idempotency-Key": "k-reveal"})

    assert res.status_code == 403
    assert res.json() == {"detail": "mcp: operation not available"}
    assert ALPACA_KEY not in res.text and ALPACA_SECRET not in res.text
    assert not _audit(store, "credentials_revealed")
    assert _audit(store, "forbidden")


def test_the_handler_refuses_an_mcp_principal_even_with_the_right_password(api, monkeypatch):
    """The second lock: were the route ever annotated "read", the gate would let an MCP
    call through with its principal, and the handler must still say no."""
    from api.mcp_gate import McpGateMiddleware

    _client, headers, store = api
    mcp_env(monkeypatch)
    seed_operator(store)
    app = FastAPI()
    app.add_middleware(McpGateMiddleware)

    @app.post(brokerage_reveal.PATH, operation_id="probe_reveal_as_read", openapi_extra=mcp_policy("read"))
    def probe(brokerage_id: str, request: Request, response: Response, payload: dict | None = Body(default=None),
              current_user: dict = Depends(main.get_current_user)):
        return brokerage_reveal.reveal_brokerage_credentials(request, response, brokerage_id, payload,
                                                             current_user)

    via_mcp = mcp_client(app).post(PATH.format("b-alpaca"), json={"password": PASSWORD})
    assert via_mcp.status_code == 403 and via_mcp.json() == {"detail": "mcp: operation not available"}
    assert ALPACA_SECRET not in via_mcp.text
    (refused,) = _audit(store, "credentials_reveal_refused")
    assert "mcp_principal" in refused["args_summary"]
    # The gate leaves humans alone, so the same probe works for the operator.
    human = public_client(app).post(PATH.format("b-alpaca"), json={"password": PASSWORD}, headers=headers)
    assert human.status_code == 200 and human.json()["secret"] == ALPACA_SECRET


def test_the_chatbot_has_no_tool_that_reveals_credentials(api):
    """The chatbot's tools are an allowlist; none reveals, and the one that lists
    brokerages hands the model the same masked rows GET /brokerages does."""
    from chatbot.tools import all_tools, get_tool, tool_catalog

    for tool in all_tools():
        assert not re.search(r"reveal|credential|secret", tool.name, re.IGNORECASE), tool.name
        assert "reveal" not in tool.description.lower(), tool.name
    assert not [t for t in tool_catalog() if "reveal" in repr(t).lower()]

    listing = get_tool("list_brokerages").executor({"conn": None, "user": {"id": "u", "username": USERNAME}}, {})
    assert "b-alpaca" in repr(listing)
    for canary in CANARIES:
        assert canary not in repr(listing)


def test_only_the_api_wires_the_reveal_module_and_no_llm_surface_names_it():
    backend = _BACKEND
    pattern = re.compile(r"brokerage_reveal|reveal_brokerage_credentials|reveal-credentials")
    importers, llm_mentions = set(), set()
    for dirpath, dirnames, filenames in os.walk(backend):
        dirnames[:] = [d for d in dirnames if d not in ("tests", "__pycache__", "node_modules")
                       and not d.startswith(".")]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = os.path.join(dirpath, filename)
            rel = os.path.relpath(path, backend)
            text = open(path, encoding="utf-8", errors="replace").read()
            if re.search(r"\bfrom api import brokerage_reveal\b|\bimport api\.brokerage_reveal\b"
                         r"|\bfrom api\.brokerage_reveal import\b", text):
                importers.add(rel)
            if rel.startswith(("chatbot" + os.sep, "mcp_server" + os.sep)) and pattern.search(text):
                llm_mentions.add(rel)
    assert importers == {os.path.join("api", "main.py")}
    assert not llm_mentions, f"an LLM surface names the reveal route: {sorted(llm_mentions)}"


# --- the masked reads are unchanged -------------------------------------------


def test_get_brokerages_stays_masked_before_and_after_a_reveal(api):
    client, headers, _store = api

    before = client.get("/brokerages", headers=headers)
    assert _reveal(client, headers).status_code == 200
    after = client.get("/brokerages", headers=headers)

    assert before.status_code == after.status_code == 200, before.text
    assert before.json() == after.json()
    accounts = {a["id"]: a for a in after.json()["accounts"]}
    assert accounts["b-alpaca"]["alpaca_key"] == ALPACA_KEY[:4] + "****" + ALPACA_KEY[-4:]
    assert accounts["b-alpaca"]["alpaca_secret"] == "****"
    assert accounts["b-binance"]["binanceus_secret"] == "****"
    assert accounts["b-kalshi"]["kalshi_private_key"] == "****"
    for canary in (ALPACA_SECRET, LEGACY_SECRET, BINANCE_SECRET, "CANARYKALSHIPEM", ALPACA_KEY):
        assert canary not in after.text
