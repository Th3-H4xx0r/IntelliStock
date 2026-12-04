"""McpAudit writer, secret redaction and the argument summary (contract §6).

One McpAudit row per MCP call, allowed or not. Secrets never reach a row or a
log line: the argument summary is built from a redacted copy of the query and
body (every value under a secret-named key becomes "[redacted]") before it is
cut, write_audit drops any Authorization key, and a failed write logs only the
exception's type, since a message can quote the row.

write_audit never raises: losing an audit row must not fail the call it records.
"""
from __future__ import annotations

import copy
import logging
import re
import uuid
from collections.abc import Mapping

from db import store
from mcp_policy import canonical_json, iso_utc, utc_now

_log = logging.getLogger("uvicorn.error")

AUDIT_TABLE = "McpAudit"
REDACTED = "[redacted]"

# Matched against the normalized name (see _normalize_key). "_private_key" covers
# kalshi_private_key, the PEM key in POST /brokerages; "_auth_key" covers
# secret_auth_key in POST /auth/signup.
SECRET_KEY_NAMES = frozenset({
    "api_key", "secret", "secret_key", "key", "token", "access_token", "refresh_token",
    "oauth_token", "password", "password_hash", "passphrase", "private_key", "privatekey",
    "dsn", "odds_api_key", "oddspapi_api_key",
})
SECRET_KEY_SUFFIXES = ("_api_key", "_secret", "_token", "_private_key", "_auth_key", "_dsn")
# Names of other credential-bearing keys, also matched as a "_<name>" suffix.
SECRET_KEY_TAILS = ("access_key", "signing_key", "encryption_key", "hmac_key", "ssh_key",
                    "client_key", "database_url", "connection_string")
# A name with any of these among its snake_case words is secret (new_password,
# alpaca_secret_key, Proxy-Authorization, discord_webhook, webhook_url).
SECRET_WORDS = frozenset({
    "secret", "password", "passwd", "pwd", "passphrase", "credential", "credentials",
    "authorization", "auth", "cookie", "mnemonic", "pem", "jwt", "bearer", "otp", "totp", "webhook",
})
# Matched in the name with every separator removed (apikey, APCA-API-SECRET-KEY, secretKey).
SECRET_COMPACT_PARTS = ("apikey", "apisecret", "secretkey", "privatekey", "accesskey", "password",
                        "passphrase")

_CAMEL_ACRONYM = re.compile(r"([A-Z]+)([A-Z][a-z])")   # APIKey -> API_Key
_CAMEL_WORD = re.compile(r"([a-z0-9])([A-Z])")         # apiKey -> api_Key

OUTCOMES = frozenset({
    "ok", "error", "unauthenticated", "forbidden", "approval_required",
    "idempotency_required", "idempotency_conflict", "idempotent_replay", "capped",
    "too_large", "unsupported_media", "rejected", "executed_approved", "replay_refused", "auth_event",
    "verify_password_ok", "verify_password_failed", "verify_password_limited",
    # The operator's MCP settings (api/mcp_settings_routes.py).
    "settings_changed", "settings_refused", "settings_password_failed", "settings_limited",
    "enrollment_link_created", "admin_command_queued", "admin_command_done", "admin_command_failed",
    # The OAuth client registry (the same routes, and the container's dynamic registrations on its sync).
    "client_created", "client_updated", "client_removed", "client_registered",
    # Public exposure: a client refused by its tier at the gate, and the operator's public sign-in switch.
    "tier", "public_exposure_confirmed", "public_exposure_withdrawn",
    # POST /brokerages/{id}/reveal-credentials (api/brokerage_reveal.py), a human-only route.
    "credentials_revealed", "credentials_reveal_refused", "credentials_reveal_limited",
})


class _InsertRejected(Exception):
    """The store answered errors > 0 instead of raising (ReQL partial-success)."""


def _normalize_key(name: str) -> str:
    """snake_case, lower: kalshiPrivateKey, kalshi-private-key and X-Api-Key become
    kalshi_private_key, kalshi_private_key and x_api_key."""
    snake = _CAMEL_WORD.sub(r"\1_\2", _CAMEL_ACRONYM.sub(r"\1_\2", name))
    return snake.replace("-", "_").lower()


def is_secret_key(name: str) -> bool:
    """True for a secret-named key: after normalizing case, camelCase and hyphens,
    an exact name in SECRET_KEY_NAMES, a suffix in SECRET_KEY_SUFFIXES, a name or
    suffix in SECRET_KEY_TAILS, or a word in SECRET_WORDS. The lower-cased name
    is tried as well, so passWord (normalized pass_word) is caught, and so is
    the name with its separators removed (SECRET_COMPACT_PARTS)."""
    for n in (_normalize_key(name), name.replace("-", "_").lower()):
        if n in SECRET_KEY_NAMES or n.endswith(SECRET_KEY_SUFFIXES):
            return True
        if n in SECRET_KEY_TAILS or n.endswith(tuple("_" + tail for tail in SECRET_KEY_TAILS)):
            return True
        if not SECRET_WORDS.isdisjoint(n.split("_")):
            return True
    compact = re.sub(r"[^a-z0-9]", "", name.lower())
    return any(part in compact for part in SECRET_COMPACT_PARTS)


def redact_secrets(value: object) -> object:
    """A deep copy of ``value`` with every dict value under a secret key replaced
    by "[redacted]", at any depth (a whole subtree under such a key included)."""
    if isinstance(value, Mapping):
        return {k: REDACTED if isinstance(k, str) and is_secret_key(k) else redact_secrets(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets(v) for v in value)
    return copy.deepcopy(value)


def replace_nul(value: object) -> object:
    """A deep copy of ``value`` with U+0000 in any string or dict key replaced by
    U+FFFD. Postgres jsonb cannot hold U+0000 and db.json.dumps refuses a
    document carrying one, so a row with one would not be written at all."""
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd")
    if isinstance(value, Mapping):
        return {replace_nul(k): replace_nul(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [replace_nul(v) for v in value]
    return value


def summarize_args(query: Mapping, body: object, limit: int = 500) -> str:
    """The canonical JSON of {"query", "body"} after redaction, cut to ``limit``
    characters with "…" appended when cut."""
    text = canonical_json({"query": redact_secrets(dict(query)),
                           "body": redact_secrets(body)}).decode("utf-8")
    return text if len(text) <= limit else text[:limit] + "…"


def write_audit(row: dict) -> None:
    """Insert one McpAudit row; never raises.

    Fills ``id`` (uuid4 hex) and ``ts`` when absent, refuses an outcome outside
    OUTCOMES, drops any key named authorization (in any case) and replaces
    U+0000, which the store cannot hold, by U+FFFD. The caller's dict is not
    modified.
    """
    try:
        doc = {k: v for k, v in row.items()
               if not (isinstance(k, str) and k.lower() == "authorization")}
        if doc.get("outcome") not in OUTCOMES:
            raise ValueError("unknown audit outcome")
        if not doc.get("id"):
            doc["id"] = uuid.uuid4().hex
        if not doc.get("ts"):
            doc["ts"] = iso_utc(utc_now())
        # A NUL anywhere (GET /x%00 puts one in the path) must not cost the row.
        result = store.insert(AUDIT_TABLE, replace_nul(doc))
        if getattr(result, "errors", 0):
            raise _InsertRejected()
    except Exception as e:
        # The type only: a message (a store error included) can quote the row.
        _log.warning("mcp audit write failed: %s", type(e).__name__)
