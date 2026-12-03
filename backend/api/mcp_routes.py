"""MCP approval routes (contract §5).

Built over the API's session dependency (``get_current_user`` in api/main.py),
the app_updates pattern, so this module never imports main: ``python
api/main.py`` runs main as __main__, and an import would build a second app.
The viewer is whatever that dependency resolves: a human JWT session on the
public listener, or the MCP principal the gate placed in the scope on :8012.

The two reads are MCP tools (class "read"). A human sees all of their own
approvals; an MCP principal sees only those its own client created. An unknown,
foreign or malformed id is a 404 either way. Handlers are plain ``def``, so
their store calls run in the threadpool.

The approval-device routes are class "never": only a human enrols, lists or
revokes a signing key. The gate already refuses them on :8012, and each handler
refuses an MCP principal again (defense in depth).

The decision route is class "never" too, and mcp_approvals.decide refuses an MCP
principal again. It is the one async handler: an approval is replayed through
the app in-process (api.mcp_replay) on the event loop, so its store calls go
through run_in_threadpool, and the replayed route runs as it always does.

The three /internal/mcp/* routes (contract §4) serve the MCP server itself. They
are class "never" and out of the schema; on :8012 the gate passes them with the
service auth alone (no acting user, no gate audit row), and require_mcp_service
answers 401 everywhere else, the public listener included, before the body is
validated. The OpenAPI route hands the MCP server the operations it may call,
with the schema hash /health also carries; verify-password checks a password
over the login limiter keyed (username, "mcp"); audit-event stores every auth
event and relays the security ones to Discord, since the MCP container has no
webhook of its own. Each writes its own McpAudit row, never with a password.
"""
from __future__ import annotations

import copy
import hashlib
import logging
import re
import secrets
import threading
from collections.abc import Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

import apns_sender
import auth_utils
import mcp_approvals
import mcp_settings
import notifications
from api.mcp_gate import (
    CLIENT_RE, NOT_AVAILABLE_DETAIL, UNPROCESSABLE_SUMMARY, match_route, require_mcp_service, route_policy,
)
from api.mcp_replay import replay_approved_request
from mcp_audit import redact_secrets, summarize_args, write_audit
from mcp_policy import (
    McpConfig, approval_reason, canonical_json, mcp_policy, resolve_money_state, validate_policy,
)

_log = logging.getLogger("uvicorn.error")

LIST_LIMIT_MIN = 1
LIST_LIMIT_MAX = 200
NOT_FOUND_DETAIL = mcp_approvals.NOT_FOUND_DETAIL
# The money states an approval's summary can show, lowest first.
_APPROVED_MONEY_RANK = {"protected": 0, "unknown": 1, "live": 2}
MONEY_STATE_ROSE_DETAIL = ("mcp: the target's money state is {now} now, above the {approved} this approval "
                           "showed; nothing ran")
TIER_LOWERED_DETAIL = "mcp: client {client} is at tier {tier} now, not full; nothing ran"
DEVICE_NOT_FOUND_DETAIL = "device not found"

# -- internal routes (contract §4) ------------------------------------------------

AUTH_EVENTS = frozenset({"login_ok", "login_failed", "passkey_failed", "totp_failed", "lockout",
                         "refresh_reuse_revoked", "session_revoked", "enrolled", "disabled", "enabled",
                         "session_started"})
DISCORD_RELAYED_EVENTS = frozenset({"refresh_reuse_revoked", "lockout", "disabled", "enrolled", "session_started"})
# The locked notification types (notification_types.py, finding G-17): a session cannot route them away.
SECURITY_CATEGORY = "mcp_security"
SESSION_CATEGORY = "mcp_session"
# A new sign-in's push: the iOS action revokes the session through POST /mcp/settings/sessions/revoke.
SESSION_PUSH_TITLE = "New MCP sign-in"
SESSION_PUSH_CATEGORY = "MCP_SESSION"
SESSION_ID_SHOWN = 12
SCHEMA_HASH_KEY = "x-mcp-schema-hash"
INVALID_CREDENTIALS_DETAIL = "invalid credentials"
TOO_MANY_ATTEMPTS_DETAIL = "mcp: too many attempts"
# The limiter's "host": every MCP login arrives through the one MCP server.
MCP_LIMITER_HOST = "mcp"
# A browser the MCP server knows (its known-device cookie: mcp_server.throttle.KnownDevices) counts in its own
# bucket, so guesses from elsewhere cannot lock the operator out of their own device (finding S-1).
MCP_DEVICE_LIMITER_HOST = "mcp-device"
AUTH_DETAIL_MAX = 2000
# Far above any account's name. A longer one, or one UTF-8 cannot encode (a lone
# surrogate), is refused before it reaches the limiter's memory, the Users
# lookup or an McpAudit row (kept 365 days): the request body on the service
# routes has no size cap of its own.
USERNAME_MAX_CHARS = 256
# Discord refuses a message over 2000 characters; the relay's summary is cut
# so the whole body stays under it.
RELAY_SUMMARY_MAX = 1900
# What the gate keeps of X-MCP-Correlation-Id.
_CORRELATION_ID_MAX = 128
_HTTP_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
_SCHEMA_REF_PREFIX = "#/components/schemas/"
# A sentence ends at . ! or ? followed by whitespace and a capital, digit or
# quote, so "e.g. the" does not end one.
_SENTENCE_END = re.compile(r"""(?<=[.!?])\s+(?=[A-Z0-9`"'(])""")
# bcrypt of a random string, made on first use: an unknown user is checked
# against it, so the time a check takes does not tell whether the user exists.
_DUMMY_BCRYPT_HASH: str | None = None


class VerifyPasswordBody(BaseModel):
    username: str
    password: str
    # The MCP server saw its known-device cookie for this username: the attempt counts in MCP_DEVICE_LIMITER_HOST.
    trusted_device: bool = False


def _schema_refs(node: object) -> set[str]:
    """The component schema names every $ref under node points at."""
    found: set[str] = set()
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            ref = item.get("$ref")
            if isinstance(ref, str) and ref.startswith(_SCHEMA_REF_PREFIX):
                found.add(ref[len(_SCHEMA_REF_PREFIX):])
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


def _is_exposed(op: object) -> bool:
    """True for an operation whose x-mcp is valid and of a class other than "never"."""
    policy = validate_policy(op.get("x-mcp")) if isinstance(op, dict) else None
    return policy is not None and policy["class"] != "never"


def _exposed_paths(paths: dict) -> dict:
    """The path items that keep at least one exposed operation, with every other
    operation dropped; a path left with none is dropped whole."""
    kept: dict = {}
    for path, item in paths.items():
        exposed = {method for method, op in item.items() if method in _HTTP_METHODS and _is_exposed(op)}
        if exposed:
            kept[path] = {k: v for k, v in item.items() if k not in _HTTP_METHODS or k in exposed}
    return kept


def _first_sentence(description: str) -> str:
    """The first sentence of a route's description, its first paragraph's lines joined."""
    paragraph = " ".join(description.strip().split("\n\n", 1)[0].split())
    return _SENTENCE_END.split(paragraph, 1)[0]


def _fill_summaries(app, paths: dict) -> None:
    """Give each operation in paths whose route sets no summary its docstring's first sentence.

    FastAPI otherwise publishes the function name title-cased ("Api Brokerage
    Positions"), and the MCP server lists the summary in find_endpoints and
    describe_endpoint. A route's description is its docstring up to a form
    feed, so developer notes after one stay out of both.
    """
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.summary or not route.description:
            continue
        item = paths.get(route.path_format)
        if not isinstance(item, dict):
            continue
        for method in route.methods or ():
            op = item.get(method.lower())
            if isinstance(op, dict):
                op["summary"] = _first_sentence(route.description)


def build_internal_openapi(app) -> dict:
    """The OpenAPI document the MCP server builds its tools from (contract §4).

    A deep copy of app.openapi() with only the operations an MCP caller may
    reach, each keeping its x-mcp object, and only the component schemas those
    operations reach, transitively; an operation whose route sets no summary
    takes its docstring's first sentence. SCHEMA_HASH_KEY holds the sha256 of the
    canonical JSON of {"paths", "components"} of this filtered document
    (contract §4): FastAPI keeps body and response models in components, so a
    hash of paths alone would miss a model change. Cached on
    app.state.mcp_internal_openapi: the routes cannot change under a running app.
    """
    cached = getattr(app.state, "mcp_internal_openapi", None)
    if cached is not None:
        return cached
    doc = copy.deepcopy(app.openapi())
    doc["paths"] = _exposed_paths(doc.get("paths") or {})
    _fill_summaries(app, doc["paths"])
    components = doc.get("components")
    if isinstance(components, dict) and isinstance(components.get("schemas"), dict):
        schemas = components["schemas"]
        reachable: set[str] = set()
        frontier = _schema_refs(doc["paths"])
        while frontier:
            name = frontier.pop()
            if name not in reachable and name in schemas:
                reachable.add(name)
                frontier |= _schema_refs(schemas[name])
        components["schemas"] = {name: schema for name, schema in schemas.items() if name in reachable}
    hashed = {"paths": doc["paths"], "components": doc.get("components") or {}}
    doc[SCHEMA_HASH_KEY] = hashlib.sha256(canonical_json(hashed)).hexdigest()
    app.state.mcp_internal_openapi = doc
    return doc


def schema_hash(app) -> str:
    """The x-mcp-schema-hash of build_internal_openapi(app); /health carries it."""
    return build_internal_openapi(app)[SCHEMA_HASH_KEY]


def _dummy_bcrypt_hash() -> str:
    global _DUMMY_BCRYPT_HASH
    if _DUMMY_BCRYPT_HASH is None:
        _DUMMY_BCRYPT_HASH = auth_utils.hash_password(secrets.token_urlsafe(32))
    return _DUMMY_BCRYPT_HASH


def _internal_audit(request: Request, *, outcome: str, status: int, operation_id: str,
                    **fields: object) -> None:
    """One McpAudit row for an internal route; the client is X-MCP-Client when it
    is well formed. Never raises (write_audit)."""
    client = request.headers.get("x-mcp-client")
    correlation_id = request.headers.get("x-mcp-correlation-id")
    write_audit({
        "outcome": outcome,
        "status": status,
        "method": request.scope.get("method"),
        "path": request.scope.get("path"),
        "peer": request.client.host if request.client else None,
        "client": client if client and CLIENT_RE.fullmatch(client) else None,
        "operation_id": operation_id,
        "correlation_id": correlation_id[:_CORRELATION_ID_MAX] if correlation_id else None,
        **fields,
    })


def _auth_detail_summary(detail: dict) -> str:
    """The redacted detail as canonical JSON, cut to AUTH_DETAIL_MAX characters.
    A detail that cannot be encoded is summarized as "[unprocessable]", so the
    event itself is never lost."""
    try:
        text = canonical_json(redact_secrets(detail)).decode("utf-8")
    except (ValueError, RecursionError):
        return UNPROCESSABLE_SUMMARY
    return text[:AUTH_DETAIL_MAX]


def _relay_auth_event(event: str, summary: str, *, category: str = SECURITY_CATEGORY) -> None:
    """Send a security event to Discord through the API's outbox; best-effort.

    Its category is locked (finding G-17): no preference saved by a session turns it off.
    """
    # The detail is whatever the MCP server saw, a stranger's username included.
    summary = mcp_approvals.discord_text(summary)
    if len(summary) > RELAY_SUMMARY_MAX:
        summary = summary[:RELAY_SUMMARY_MAX] + "…"
    try:
        notifications.notify(category=category, instance_id="mcp", title=f"MCP security: {event}",
                             body=f"MCP SECURITY [{event}] {summary}", discord_channel="notifications")
    except Exception as exc:
        # The type only: a message can quote the event.
        _log.warning("mcp: auth-event relay failed (%s)", type(exc).__name__)


def _push_new_session(detail: dict) -> None:
    """Push a new MCP sign-in to the user's iPhones with a revoke action; best-effort, on a daemon thread."""
    user_id = detail.get("user_id")
    session_id = detail.get("session_id")
    if not isinstance(user_id, str) or not isinstance(session_id, str) or not user_id:
        return
    client = mcp_approvals.discord_text(str(detail.get("client_id") or "an app"))[:64]
    where = mcp_approvals.discord_text(str(detail.get("ip") or "an unknown address"))[:64]
    body = f"{client} signed in from {where}. Not you? Revoke it now."

    def send() -> None:
        try:
            apns_sender.send_to_user(user_id, title=SESSION_PUSH_TITLE, body=body, category=SESSION_PUSH_CATEGORY,
                                     data={"session_id": session_id[:SESSION_ID_SHOWN]})
        except Exception as exc:
            _log.warning("mcp: new-session push failed (%s)", type(exc).__name__)

    threading.Thread(target=send, name="mcp-session-push", daemon=True).start()


def _utf8_encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _settle_enrollment_approval(row: dict, current_user: dict, cfg: McpConfig) -> dict:
    """Queue approve_enrollment for an approved re-enrolment and record the row executed; its public form."""
    body = row.get("body") if isinstance(row.get("body"), dict) else {}
    token_hash = body.get("token_hash")
    if isinstance(token_hash, str):
        mcp_settings.queue_command("approve_enrollment", {"token_hash": token_hash,
                                                          "username": body.get("username")}, user=current_user)
        status_code, result = 200, {"enrollment": "approved"}
    else:
        status_code, result = None, {"error": "malformed enrolment approval"}
    recorded = mcp_approvals.record_result(row["id"], status_code=status_code, result=result)
    _relay_auth_event("enrollment_approved", f"MCP re-enrolment of {body.get('username')} approved on the phone")
    if recorded is None:
        recorded = mcp_approvals.get_visible(row["id"], viewer=current_user, cfg=cfg)
    return mcp_approvals.approval_public(recorded or row)


def _money_state_rose(app, row: dict, cfg: McpConfig) -> str | None:
    """The money state of an approved money call's target now, when it is above
    the one its summary showed the human; else None.

    A target can change between the hold and the decision: an instance held as
    protected paper relinked to the live account would otherwise run live under
    a "— PROTECTED PAPER" approval. Only a call held for its money state is
    checked; the replay itself refuses a route that is gone or "never".
    """
    approved = row.get("money_state")
    if approved not in _APPROVED_MONEY_RANK:
        return None
    route, path_params = match_route(app, {"type": "http", "method": row.get("method"),
                                           "path": row.get("path"), "root_path": ""})
    policy = route_policy(route)
    if policy is None or policy["class"] != "money":
        return None
    now = approval_reason(policy, resolve_money_state(
        policy, path_params, row.get("body"), cfg, operation_id=row.get("operation_id")))
    if now not in _APPROVED_MONEY_RANK or _APPROVED_MONEY_RANK[now] <= _APPROVED_MONEY_RANK[approved]:
        return None
    return now


def _refuse_mcp_principal(current_user: dict) -> None:
    if current_user.get("via") == "mcp":
        raise HTTPException(status_code=403, detail=NOT_AVAILABLE_DETAIL)


def build_router(current_user_dependency: Callable) -> APIRouter:
    """The /mcp/approvals and /mcp/approval-devices routes, closed over the API's
    session dependency, and the /internal/mcp/* routes, which take the service
    auth instead."""
    router = APIRouter()
    authed = Depends(current_user_dependency)

    @router.get("/mcp/approvals", operation_id="list_pending_approvals",
                openapi_extra=mcp_policy("read", tool="list_pending_approvals"))
    def api_list_mcp_approvals(
        status: str = Query("pending", description="pending (the default) or all."),
        limit: int = Query(50, description=f"At most this many approvals ({LIST_LIMIT_MIN}-{LIST_LIMIT_MAX})."),
        current_user: dict = authed,
    ):
        """List MCP approval requests (pending by default)."""
        if status not in mcp_approvals.LIST_STATUSES:
            raise HTTPException(status_code=400, detail="status must be pending or all")
        limit = min(max(limit, LIST_LIMIT_MIN), LIST_LIMIT_MAX)
        rows = mcp_approvals.list_visible(viewer=current_user, status=status, limit=limit,
                                          cfg=mcp_settings.current_config())
        return {"approvals": [mcp_approvals.approval_public(row) for row in rows]}

    @router.get("/mcp/approvals/{approval_id}", operation_id="get_approval",
                openapi_extra=mcp_policy("read", tool="get_approval"))
    def api_get_mcp_approval(approval_id: str = Path(description="The id from a pending_approval result."),
                             current_user: dict = authed):
        """One MCP approval request and, once executed, its result."""
        row = mcp_approvals.get_visible(approval_id, viewer=current_user, cfg=mcp_settings.current_config())
        if row is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
        return mcp_approvals.approval_public(row)

    @router.post("/mcp/approvals/{approval_id}/decision", operation_id="decide_mcp_approval",
                 openapi_extra=mcp_policy("never"))
    async def api_mcp_approval_decision(approval_id: str, request: Request, payload: dict = Body(...),
                                        current_user: dict = authed):
        """Approve or deny a held MCP call with an approval device's signature; an approved call runs once."""
        cfg = await run_in_threadpool(mcp_settings.current_config)
        try:
            row = await run_in_threadpool(mcp_approvals.decide, approval_id, payload, user=current_user, cfg=cfg)
        except mcp_approvals.DecisionError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None
        if row["status"] == "approved" and row.get("operation_id") == mcp_approvals.ENROLLMENT_OPERATION:
            # A re-enrolment approval replays nothing: the container lets that link's enrolment past its
            # step-up (mcp_server/enroll.py), and the row settles here.
            return await run_in_threadpool(_settle_enrollment_approval, row, current_user, cfg)
        if row["status"] == "approved":
            # The client's tier now, not when it asked (review finding G-2): a client lowered or turned off while
            # its call waited gets nothing run.
            tier = await run_in_threadpool(mcp_settings.client_tier, row.get("client"))
            rose = None if tier != "full" else await run_in_threadpool(_money_state_rose, request.app, row, cfg)
            if tier != "full":
                status_code, body = None, {"detail": TIER_LOWERED_DETAIL.format(client=row.get("client"), tier=tier)}
            elif rose is not None:
                # Nothing runs: the approval showed a lower money state.
                status_code, body = None, {"detail": MONEY_STATE_ROSE_DETAIL.format(
                    now=rose, approved=row["money_state"])}
            else:
                principal = {"id": current_user["id"], "username": current_user.get("username"), "via": "mcp",
                             "client": row["client"]}
                result = await replay_approved_request(request.app, row, principal)
                status_code, body = result.status, result.body
            recorded = await run_in_threadpool(mcp_approvals.record_result, row["id"],
                                               status_code=status_code, result=body)
            if recorded is None:
                # A read settled the execution first (stale): answer the row as it stands.
                recorded = await run_in_threadpool(mcp_approvals.get_visible, row["id"],
                                                   viewer=current_user, cfg=cfg)
            row = recorded or row
        return mcp_approvals.approval_public(row)

    @router.post("/mcp/approval-devices", operation_id="register_mcp_approval_device", status_code=201,
                 openapi_extra=mcp_policy("never"))
    def api_register_mcp_approval_device(payload: dict = Body(...), current_user: dict = authed):
        """Enrol an approval device's P-256 public key; it can sign decisions 10 minutes later."""
        _refuse_mcp_principal(current_user)
        try:
            row = mcp_approvals.register_device(user=current_user, name=payload.get("name"),
                                                public_key_b64=payload.get("public_key"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        mcp_approvals.alert_device_registered(row, current_user.get("username"))
        return {"device_id": row["id"], "active_at": row["active_at"]}

    @router.get("/mcp/approval-devices", operation_id="list_mcp_approval_devices",
                openapi_extra=mcp_policy("never"))
    def api_list_mcp_approval_devices(current_user: dict = authed):
        """The caller's approval devices that are not revoked."""
        _refuse_mcp_principal(current_user)
        rows = mcp_approvals.list_devices(current_user.get("id"))
        return {"devices": [mcp_approvals.device_public(row) for row in rows]}

    @router.delete("/mcp/approval-devices/{device_id}", operation_id="revoke_mcp_approval_device",
                   status_code=204, openapi_extra=mcp_policy("never"))
    def api_revoke_mcp_approval_device(device_id: str, current_user: dict = authed) -> None:
        """Revoke one of the caller's approval devices; it can no longer sign decisions."""
        _refuse_mcp_principal(current_user)
        if not mcp_approvals.revoke_device(user_id=current_user.get("id"), device_id=device_id):
            raise HTTPException(status_code=404, detail=DEVICE_NOT_FOUND_DETAIL)
        # None, not a Response: FastAPI sends an empty 204 and keeps the session's
        # X-Refreshed-Token header (get_current_user).

    service = [Depends(require_mcp_service)]

    @router.get("/internal/mcp/openapi.json", operation_id="mcp_internal_openapi",
                openapi_extra=mcp_policy("never"), include_in_schema=False, dependencies=service)
    def api_mcp_internal_openapi(request: Request):
        """The OpenAPI document of the operations an MCP caller may reach, with its schema hash."""
        return build_internal_openapi(request.app)

    @router.post("/internal/mcp/verify-password", operation_id="mcp_internal_verify_password",
                 openapi_extra=mcp_policy("never"), include_in_schema=False, dependencies=service)
    def api_mcp_internal_verify_password(body: VerifyPasswordBody, request: Request):
        """Check a password for the MCP server's own login, over the login limiter keyed (username, "mcp").

        Failures do not count per host across usernames (per_ip=False): every MCP
        login shares the one "host", so that count would let a spray of made-up
        names lock out every real one. An attempt from a browser the MCP server
        knows (trusted_device) counts under MCP_DEVICE_LIMITER_HOST instead, so
        guesses from elsewhere cannot lock the operator out of their own device;
        the MCP server forgets a device after 10 failures of its own.
        """
        operation_id = "mcp_internal_verify_password"
        username = body.username.strip().lower()
        if len(username) > USERNAME_MAX_CHARS or not _utf8_encodable(username):
            shown = username[:USERNAME_MAX_CHARS].encode("utf-8", "replace").decode("utf-8")
            _internal_audit(request, outcome="verify_password_failed", status=401, operation_id=operation_id,
                            username=shown, args_summary=summarize_args({}, {"username": shown}))
            raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS_DETAIL)
        audit = {"username": username, "args_summary": summarize_args({}, {"username": username})}

        def too_many_attempts() -> JSONResponse:
            retry_after_s = auth_utils.login_rate_limit_config()[1]
            _internal_audit(request, outcome="verify_password_limited", status=429,
                            operation_id=operation_id, **audit)
            return JSONResponse({"detail": TOO_MANY_ATTEMPTS_DETAIL, "retry_after_s": retry_after_s},
                                status_code=429, headers={"Retry-After": str(retry_after_s)})

        limiter_host = MCP_DEVICE_LIMITER_HOST if body.trusted_device else MCP_LIMITER_HOST
        if auth_utils.login_is_rate_limited(username, limiter_host, per_ip=False):
            return too_many_attempts()
        # The attempt is charged before the password is checked, and the charge
        # cleared on success. Checked first and recorded after, guesses sent
        # together all passed the check above while bcrypt ran for each; a
        # charge is taken under the limiter's lock, so they get one slot each.
        max_attempts = auth_utils.login_rate_limit_config()[0]
        if auth_utils.record_failed_login(username, limiter_host, per_ip=False) > max_attempts:
            return too_many_attempts()
        user = auth_utils.get_user_by_username(None, username)
        stored = user.get("password_hash") if isinstance(user, dict) else None
        if isinstance(stored, str) and stored:
            ok = auth_utils.verify_password(body.password, stored)
        else:
            auth_utils.verify_password(body.password, _dummy_bcrypt_hash())
            ok = False
        if not ok:
            _internal_audit(request, outcome="verify_password_failed", status=401,
                            operation_id=operation_id, **audit)
            raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS_DETAIL)
        auth_utils.clear_login_attempts(username, limiter_host)
        _internal_audit(request, outcome="verify_password_ok", status=200, operation_id=operation_id,
                        user_id=user.get("id"), **audit)
        return {"user_id": user.get("id"), "username": user.get("username")}

    @router.post("/internal/mcp/audit-event", operation_id="mcp_internal_audit_event", status_code=204,
                 openapi_extra=mcp_policy("never"), include_in_schema=False, dependencies=service)
    def api_mcp_internal_audit_event(request: Request, payload: dict = Body(...)) -> None:
        """Store one auth event from the MCP server; relay the security ones to Discord."""
        event = payload.get("event")
        detail = payload.get("detail")
        if payload.get("kind") != "auth":
            raise HTTPException(status_code=400, detail="kind must be auth")
        if not isinstance(event, str) or event not in AUTH_EVENTS:
            raise HTTPException(status_code=400, detail="unknown auth event")
        if not isinstance(detail, dict):
            raise HTTPException(status_code=400, detail="detail must be an object")
        summary = _auth_detail_summary(detail)
        _internal_audit(request, outcome="auth_event", status=204, operation_id=f"auth_event:{event}",
                        args_summary=summary)
        if event in DISCORD_RELAYED_EVENTS:
            _relay_auth_event(event, summary,
                              category=SESSION_CATEGORY if event == "session_started" else SECURITY_CATEGORY)
        if event == "session_started":
            _push_new_session(detail)

    return router
