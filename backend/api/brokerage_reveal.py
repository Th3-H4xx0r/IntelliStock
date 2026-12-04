"""POST /brokerages/{brokerage_id}/reveal-credentials: one brokerage's stored key id
and secret, for the signed-in operator who types their own password again.

Every other brokerage read masks credentials (interactive_utils._mask_brokerage_doc)
and still does. This is the one route that decrypts them for display, so:

- Humans only. The route is class "never" (mcp_policy): the MCP gate answers 403
  before it runs, and build_internal_openapi leaves it out of the document the
  MCP server builds its tools from. It is also out of the public OpenAPI document
  (include_in_schema=False), so nothing generated from a schema can offer it, and
  a call that arrives with an MCP principal anyway is refused here. The chatbot's
  tools are a hand-written registry (chatbot/tools.py) with no entry for it.
  test_brokerage_reveal_credentials.py fails if any of that changes.
- A session AND the caller's own password, checked with the login route's bcrypt
  verify (auth_utils.verify_password; burn_password_check when the row has no
  hash, so timing does not tell the two apart). A missing password and a wrong
  one get the same 403 and the same words, and the password is checked before the
  brokerage id is looked at, so a wrong password says nothing about which ids
  exist. 403, not 401: the web and iOS clients read a 401 as an expired session.
- Failed passwords are limited per user over the login limiter, in a bucket of
  their own keyed (username, REVEAL_LIMITER_HOST): REVEAL_MAX_FAILURES inside the
  login window (LOGIN_RATE_LIMIT_WINDOW_SECONDS, 15 minutes by default), then 429.
  The attempt is charged before bcrypt runs and the charge cleared on success,
  so guesses sent together each take one slot; wrong guesses here never lock the
  caller out of POST /auth/login. In-process and per worker, like the login
  limiter it reuses.
- Every attempt writes one McpAudit row (client "operator", like the MCP settings
  routes) and one log line: who, which brokerage, the outcome. Neither ever sees
  the password or a credential value: args_summary is built from the brokerage
  id, its type and a reason word, and the log line from the user and the id.
- Cache-Control: no-store on every answer the route itself gives, errors too.

Alpaca and Binance.US rows are supported: each stores a key id and a secret,
both Fernet-encrypted (secret_store). Kalshi, and any other type, is a 400: a
Kalshi row's secret is the RSA key that signs live orders, and its key id is
already shown unmasked by GET /brokerages. A legacy plaintext value is returned
as stored, flagged encrypted_at_rest false, so the operator can copy it and
re-save the account encrypted; a value that will not decrypt is a 409 with no
value in it.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response

import auth_utils
import secret_store
from api.mcp_gate import NOT_AVAILABLE_DETAIL
from db import store
from mcp_audit import summarize_args, write_audit
from mcp_policy import mcp_policy

_log = logging.getLogger("uvicorn.error")

OPERATION_ID = "reveal_brokerage_credentials"
PATH = "/brokerages/{brokerage_id}/reveal-credentials"
BROKERAGE_TABLE = "BrokerageAccounts"

# The login limiter's bucket for this route, keyed (username, this): wrong
# passwords here never count against POST /auth/login.
REVEAL_LIMITER_HOST = "reveal-credentials"
REVEAL_MAX_FAILURES = 5
# A longer "password" is refused without hashing it (bcrypt reads 72 bytes anyway).
PASSWORD_MAX_CHARS = 1024
BROKERAGE_ID_MAX_CHARS = 128
AUDIT_CLIENT = "operator"

OUTCOME_REVEALED = "credentials_revealed"
OUTCOME_REFUSED = "credentials_reveal_refused"
OUTCOME_LIMITED = "credentials_reveal_limited"

PASSWORD_REFUSED_DETAIL = "Password check failed."
LIMITED_DETAIL = "Too many attempts. Try again in a few minutes."
NOT_FOUND_DETAIL = "Brokerage account not found."
UNDECRYPTABLE_DETAIL = ("The stored credentials could not be decrypted on this server. "
                        "Re-enter the key and secret and save the account.")

# brokerage_type -> (key id field, secret field), both Fernet at rest.
CREDENTIAL_FIELDS = {
    "alpaca": ("alpaca_key", "alpaca_secret"),
    "binanceus": ("binanceus_key", "binanceus_secret"),
}

NO_STORE_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _fail(status: int, detail: str, **headers: str) -> HTTPException:
    return HTTPException(status_code=status, detail=detail, headers={**NO_STORE_HEADERS, **headers})


def _audit(request: Request, current_user: dict, *, outcome: str, status: int, brokerage_id: str,
           reason: str, brokerage_type: Optional[str] = None) -> None:
    """One McpAudit row and one log line for an attempt. Only identifiers and a
    reason word are passed in: no password, no credential value, can reach either."""
    summary = {"brokerage_id": brokerage_id, "reason": reason}
    if brokerage_type:
        summary["brokerage_type"] = brokerage_type
    write_audit({
        "outcome": outcome,
        "status": status,
        "method": request.scope.get("method"),
        "path": request.scope.get("path"),
        "peer": request.client.host if request.client else None,
        "client": AUDIT_CLIENT,
        "user_id": current_user.get("id"),
        "username": current_user.get("username"),
        "operation_id": OPERATION_ID,
        "args_summary": summarize_args({}, summary),
    })
    # %r: the id comes from the URL and the name from a user row, so neither
    # can start a forged log line with a newline.
    if outcome == OUTCOME_REVEALED:
        _log.info("Brokerage credentials revealed: brokerage=%r user=%r",
                  brokerage_id, current_user.get("username"))
    else:
        _log.warning("Brokerage credential reveal refused (%s, HTTP %s): brokerage=%r user=%r",
                     reason, status, brokerage_id, current_user.get("username"))


def _check_password(request: Request, current_user: dict, password: object, brokerage_id: str) -> None:
    """Return when password is the caller's own; raise the 403 or 429 otherwise."""
    username = str(current_user.get("username") or "").strip().lower()
    user_id = str(current_user.get("id") or "")

    def refuse(reason: str) -> HTTPException:
        _audit(request, current_user, outcome=OUTCOME_REFUSED, status=403,
               brokerage_id=brokerage_id, reason=reason)
        return _fail(403, PASSWORD_REFUSED_DETAIL)

    def limited() -> HTTPException:
        window = auth_utils.login_rate_limit_config()[1]
        _audit(request, current_user, outcome=OUTCOME_LIMITED, status=429,
               brokerage_id=brokerage_id, reason="too_many_failures")
        return _fail(429, LIMITED_DETAIL, **{"Retry-After": str(window)})

    if not username or not user_id:
        raise refuse("no_user")
    if auth_utils.failed_login_count(username, REVEAL_LIMITER_HOST) >= REVEAL_MAX_FAILURES:
        raise limited()
    if not isinstance(password, str) or not password:
        raise refuse("missing_password")
    # Charged before bcrypt runs, cleared on success: concurrent guesses each take a slot.
    if auth_utils.record_failed_login(username, REVEAL_LIMITER_HOST, per_ip=False) > REVEAL_MAX_FAILURES:
        raise limited()
    caller = auth_utils.get_user_by_id(None, user_id)
    stored = caller.get("password_hash") if isinstance(caller, dict) else None
    if isinstance(stored, str) and stored and len(password) <= PASSWORD_MAX_CHARS:
        ok = auth_utils.verify_password(password, stored)
    else:
        auth_utils.burn_password_check(password[:PASSWORD_MAX_CHARS])
        ok = False
    if not ok:
        raise refuse("wrong_password")
    auth_utils.clear_login_attempts(username, REVEAL_LIMITER_HOST)


def _plain(stored: object) -> Optional[str]:
    """The decrypted value (a legacy plaintext one as it is), None when absent.
    Raises when a Fernet value will not decrypt (wrong or missing key)."""
    if stored is None or stored == "":
        return None
    if not isinstance(stored, str):
        raise ValueError("credential is not a string")
    value = secret_store.decrypt(stored)
    return value if isinstance(value, str) else None


def reveal_brokerage_credentials(request: Request, response: Response, brokerage_id: str,
                                 payload: Optional[dict], current_user: dict) -> dict:
    """The route's work, outside FastAPI so a test can call it with any principal."""
    brokerage_id = str(brokerage_id or "").strip()[:BROKERAGE_ID_MAX_CHARS]
    if current_user.get("via") == "mcp":
        _audit(request, current_user, outcome=OUTCOME_REFUSED, status=403,
               brokerage_id=brokerage_id, reason="mcp_principal")
        raise _fail(403, NOT_AVAILABLE_DETAIL)
    password = payload.get("password") if isinstance(payload, dict) else None
    _check_password(request, current_user, password, brokerage_id)
    del password, payload

    row = store.get(BROKERAGE_TABLE, brokerage_id) if brokerage_id else None
    if not isinstance(row, dict):
        _audit(request, current_user, outcome=OUTCOME_REFUSED, status=404,
               brokerage_id=brokerage_id, reason="not_found")
        raise _fail(404, NOT_FOUND_DETAIL)
    brokerage_type = str(row.get("brokerage_type") or "").strip().lower()
    fields = CREDENTIAL_FIELDS.get(brokerage_type)
    if fields is None:
        _audit(request, current_user, outcome=OUTCOME_REFUSED, status=400, brokerage_id=brokerage_id,
               reason="unsupported_type", brokerage_type=brokerage_type or None)
        raise _fail(400, f"Revealing stored credentials is not supported for this brokerage type "
                         f"({brokerage_type or 'unknown'}).")
    key_field, secret_field = fields
    try:
        key_id = _plain(row.get(key_field))
        secret = _plain(row.get(secret_field))
    except Exception:
        # Nothing from the exception is kept: its message could quote a value.
        _audit(request, current_user, outcome=OUTCOME_REFUSED, status=409, brokerage_id=brokerage_id,
               reason="undecryptable", brokerage_type=brokerage_type)
        raise _fail(409, UNDECRYPTABLE_DETAIL) from None
    encrypted = all(secret_store.is_encrypted(row.get(f)) for f in fields if row.get(f))

    _audit(request, current_user, outcome=OUTCOME_REVEALED, status=200, brokerage_id=brokerage_id,
           reason="ok", brokerage_type=brokerage_type)
    response.headers.update(NO_STORE_HEADERS)
    return {
        "brokerage_id": brokerage_id,
        "brokerage_type": brokerage_type,
        "key_id": key_id,
        "secret": secret,
        "encrypted_at_rest": encrypted,
    }


def build_router(current_user_dependency: Callable) -> APIRouter:
    """The reveal route, closed over the API's get_current_user (no import of api.main)."""
    router = APIRouter()

    @router.post(PATH, operation_id=OPERATION_ID, openapi_extra=mcp_policy("never"),
                 include_in_schema=False)
    def api_reveal_brokerage_credentials(
        brokerage_id: str,
        request: Request,
        response: Response,
        payload: Optional[dict] = Body(default=None),
        current_user: dict = Depends(current_user_dependency),
    ) -> dict:
        """Decrypt one brokerage's stored key id and secret for the signed-in operator.

        Needs the caller's own password in the body ({"password": "..."}). Never
        reachable over MCP and not offered to the chatbot.
        """
        return reveal_brokerage_credentials(request, response, brokerage_id, payload, current_user)

    return router
