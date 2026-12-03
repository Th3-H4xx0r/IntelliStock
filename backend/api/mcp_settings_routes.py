"""The operator's MCP settings routes: the switch, sign-in settings, status and actions (web and iOS).

Human-only. Every route is class "never", so the gate refuses it on the MCP
listener, the gate's DENIED_PATH_PREFIXES refuses /mcp/settings* there whatever
the annotation says, and each handler refuses an MCP principal again. No route
returns a secret: mcp_settings.view reports only where each one comes from.

Turning MCP on, changing a sign-in setting (public address, extra hosts),
turning dynamic client registration on, adding (from a platform preset or by hand),
changing or approving an OAuth client, creating an enrolment link and clearing a
lockout each need the operator's password in the same request. The attempt is charged to the
login limiter keyed (username, "mcp-settings") before bcrypt runs and cleared on
success (the verify-password pattern), and every such request also counts
against SENSITIVE_PER_WINDOW per user. Each is written to McpAudit and relayed
as an MCP security notification, as is a wrong password. Turning MCP off,
turning a client off or removing it (both revoke its sessions), revoking
sessions and the chatbot expiry need no password: each only lowers what an
agent can do.

/internal/mcp/sync is the MCP container's one call for all of this: it reports
its state, acknowledges the commands it ran, and gets the settings in force and
the pending commands, the client registry and the registration switch. It is a
service-level route (gate SERVICE_LEVEL_ROUTES): on :8012 the service auth alone
admits it, and require_mcp_service answers 401 everywhere else. It never
returns a secret and changes no setting; the dynamic registrations it reports
enter the registry as pending clients, which only the operator can approve.

Never import api.main here (see api/mcp_routes.py).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

import auth_utils
import mcp_approvals
import mcp_proxy_guides
import mcp_settings
from api.mcp_gate import NOT_AVAILABLE_DETAIL, require_mcp_service
from api.mcp_routes import _relay_auth_event, schema_hash
from mcp_audit import summarize_args, write_audit
from mcp_policy import iso_utc, mcp_policy

_log = logging.getLogger("uvicorn.error")

SETTINGS_LIMITER_HOST = "mcp-settings"
SENSITIVE_PER_WINDOW = 20
SENSITIVE_WINDOW_S = 600
PASSWORD_MAX_CHARS = 1024
USERNAME_MAX_CHARS = 256
AUDIT_CLIENT = "operator"

PASSWORD_REQUIRED = "Enter your password to make this change."
PASSWORD_INCORRECT = "Password is incorrect."
UNAVAILABLE_DETAIL = "MCP settings are unavailable right now; try again."
NO_TOKEN_DETAIL = ("MCP cannot be turned on: there is no service token. Set MCP_SERVICE_TOKEN on the server, or "
                   "mount the MCP secrets volume (MCP_SECRETS_DIR) so the server can generate one.")
NOT_ON_DETAIL = "Turn MCP on and set its public address first."
UNKNOWN_USER_DETAIL = "No IntelliStock user has that name."
# Review finding A-2: on a public address an app session can make a link only for its own user, so a stolen
# session (with the password) cannot create a user and enrol it with no step-up. Others: the admin CLI.
OWN_LINK_ONLY_DETAIL = ("On a public address you can create an enrolment link only for yourself. Enrol other "
                        "users with the admin CLI in the mcp container.")
CONFLICT_DETAIL = "The MCP settings were changed elsewhere meanwhile; reload them and try again."
NO_CLIENT_DETAIL = "No MCP client has that id."
BUILTIN_CLIENT_DETAIL = "This client is set by the server's environment (MCP_JARVIS_CLIENT_ID)."
PROXY_GUIDE_ADDRESS_DETAIL = ("Public address must be https://host[:port] in lowercase, with no path, trailing slash, "
                              "query, credentials or default port")

_ACTIONS: dict = {}
_ACTIONS_LOCK = threading.Lock()


def _refuse_mcp_principal(current_user: dict) -> None:
    if current_user.get("via") == "mcp":
        raise HTTPException(status_code=403, detail=NOT_AVAILABLE_DETAIL)


def _audit(request: Request, current_user: dict | None, *, outcome: str, status: int, operation_id: str,
           summary: dict | None = None) -> None:
    """One McpAudit row for an operator action; never the password (it is never in summary)."""
    write_audit({
        "outcome": outcome,
        "status": status,
        "method": request.scope.get("method"),
        "path": request.scope.get("path"),
        "peer": request.client.host if request.client else None,
        "client": AUDIT_CLIENT,
        "user_id": (current_user or {}).get("id"),
        "username": (current_user or {}).get("username"),
        "operation_id": operation_id,
        "args_summary": summarize_args({}, summary or {}),
    })


def _alert(event: str, text: str) -> None:
    """The MCP security notification (Discord, through the api's outbox); best-effort."""
    _relay_auth_event(event, text)


def _error(status: int, detail: str, **extra: object) -> JSONResponse:
    return JSONResponse({"detail": detail, **extra}, status_code=status)


def _limited(retry_after_s: int) -> JSONResponse:
    return JSONResponse({"detail": f"Too many attempts. Try again in {retry_after_s} seconds.",
                         "retry_after_s": retry_after_s}, status_code=429,
                        headers={"Retry-After": str(retry_after_s)})


def _sensitive_limited(user_id: str) -> int | None:
    """Count one sensitive request for the user; the seconds to wait when over SENSITIVE_PER_WINDOW."""
    now = time.monotonic()
    with _ACTIONS_LOCK:
        times = _ACTIONS.setdefault(user_id, deque())
        while times and now - times[0] > SENSITIVE_WINDOW_S:
            times.popleft()
        if len(times) >= SENSITIVE_PER_WINDOW:
            return max(1, int(SENSITIVE_WINDOW_S - (now - times[0])) + 1)
        times.append(now)
    return None


def reset_limits() -> None:
    """Tests: forget every counted sensitive request."""
    with _ACTIONS_LOCK:
        _ACTIONS.clear()


def check_password(request: Request, current_user: dict, password: object, *, operation_id: str,
                   action: str) -> JSONResponse | None:
    """None when password is the signed-in operator's; else the 403 or 429 to answer.

    The attempt is charged before bcrypt runs and the charge cleared on success,
    so guesses sent together each take one slot of the limiter.
    """
    user_id = str(current_user.get("id") or "")
    username = str(current_user.get("username") or "").strip().lower()
    wait = _sensitive_limited(user_id)
    if wait is not None:
        _audit(request, current_user, outcome="settings_limited", status=429, operation_id=operation_id,
               summary={"action": action})
        return _limited(wait)
    if not isinstance(password, str) or not password:
        return _error(403, PASSWORD_REQUIRED, code="password_required")
    retry_after_s = auth_utils.login_rate_limit_config()[1]
    if auth_utils.login_is_rate_limited(username, SETTINGS_LIMITER_HOST, per_ip=False):
        _audit(request, current_user, outcome="settings_limited", status=429, operation_id=operation_id,
               summary={"action": action})
        return _limited(retry_after_s)
    max_attempts = auth_utils.login_rate_limit_config()[0]
    if auth_utils.record_failed_login(username, SETTINGS_LIMITER_HOST, per_ip=False) > max_attempts:
        _audit(request, current_user, outcome="settings_limited", status=429, operation_id=operation_id,
               summary={"action": action})
        return _limited(retry_after_s)
    user = auth_utils.get_user_by_id(None, user_id) if user_id else None
    stored = user.get("password_hash") if isinstance(user, dict) else None
    if isinstance(stored, str) and stored and len(password) <= PASSWORD_MAX_CHARS:
        ok = auth_utils.verify_password(password, stored)
    else:
        auth_utils.burn_password_check(password[:PASSWORD_MAX_CHARS])
        ok = False
    if not ok:
        _audit(request, current_user, outcome="settings_password_failed", status=403, operation_id=operation_id,
               summary={"action": action})
        _alert("settings_password_failed", f"wrong password for MCP settings ({action}) by "
                                            f"{current_user.get('username')}")
        return _error(403, PASSWORD_INCORRECT, code="password_incorrect")
    auth_utils.clear_login_attempts(username, SETTINGS_LIMITER_HOST)
    return None


def _approval_devices(current_user: dict | None) -> int | None:
    """How many approval devices the operator can sign with now; None when it cannot be read."""
    user_id = (current_user or {}).get("id")
    if not user_id:
        return None
    try:
        return sum(1 for row in mcp_approvals.list_devices(user_id)
                   if mcp_approvals.active_device(user_id=user_id, device_id=row.get("id")) is not None)
    except Exception:
        return None


def _view(request: Request, current_user: dict | None = None) -> dict:
    try:
        return mcp_settings.view(schema_hash=_schema_hash(request), approval_devices=_approval_devices(current_user))
    except mcp_settings.SettingsUnavailable:
        raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None


def _schema_hash(request: Request) -> str | None:
    try:
        return schema_hash(request.app)
    except Exception:
        return None


def _describe(plan: mcp_settings.Plan) -> str:
    """The alert text for a saved change: what changed, values that are not secrets."""
    parts = []
    for name in plan.changed:
        if name == "enabled":
            parts.append("MCP turned " + ("ON" if plan.after.enabled else "OFF"))
        elif name == "extra_allowed_hosts":
            parts.append("extra hosts: " + (", ".join(plan.after.extra_allowed_hosts) or "none"))
        elif name == "chatbot_approval_ttl_min":
            ttl = plan.after.chatbot_approval_ttl_min
            parts.append("chatbot approval expiry: " + (f"{ttl} min" if ttl else "never"))
        elif name == "dcr_enabled":
            parts.append("dynamic client registration " + ("ON" if plan.after.dcr_enabled else "OFF"))
        elif name in mcp_settings.POLICY_FIELDS:
            parts.append(f"{name}: {plan.after.policy.get(name, 'default')}")
        elif name == "public_confirmed_for":
            parts.append("public sign-in " + ("CONFIRMED for " + str(plan.after.public_base)
                                              if plan.after.public_confirmed else "PAUSED until confirmed again"))
        else:
            parts.append(f"{name}: {getattr(plan.after, name)}")
    return "; ".join(parts) or "no change"


def build_router(current_user_dependency: Callable) -> APIRouter:
    """The /mcp/settings routes over the API's session dependency, and /internal/mcp/sync."""
    router = APIRouter()
    authed = Depends(current_user_dependency)

    @router.get("/mcp/settings", operation_id="get_mcp_settings", openapi_extra=mcp_policy("never"))
    def api_get_mcp_settings(request: Request, current_user: dict = authed):
        """The MCP switch, sign-in settings, status and recent actions; never a secret."""
        _refuse_mcp_principal(current_user)
        return _view(request, current_user)

    @router.get("/mcp/settings/client-presets", operation_id="get_mcp_client_presets",
                openapi_extra=mcp_policy("never"))
    def api_get_mcp_client_presets(request: Request, current_user: dict = authed):
        """The AI apps that can connect, each with this server's setup steps, and whether it can connect as set up."""
        _refuse_mcp_principal(current_user)
        try:
            eff = mcp_settings.effective(mcp_settings.read_stored())
            clients, _rev, _migrated = mcp_settings.read_registry(eff)
        except mcp_settings.SettingsUnavailable:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        mcp_url = f"{eff.public_base}/mcp" if eff.public_base else None
        reach = mcp_settings.public_reach(eff)
        return {"presets": mcp_settings.presets.views(clients, public_base=eff.public_base, mcp_url=mcp_url,
                                                      dcr_enabled=eff.dcr_enabled, reach=reach),
                "public_reach": reach, "mcp_url": mcp_url}

    @router.get("/mcp/settings/proxy-guides", operation_id="get_mcp_proxy_guides", openapi_extra=mcp_policy("never"))
    def api_get_mcp_proxy_guides(request: Request, public_base: str | None = None, current_user: dict = authed):
        """How to put each supported reverse proxy in front of the MCP server on a public address: its steps with
        the host filled in, and the trusted proxies and client address header to save for it; never a secret.

        public_base: the address being set up (an https address); the saved one when left out.
        """
        _refuse_mcp_principal(current_user)
        if public_base is None:
            try:
                public_base = mcp_settings.effective(mcp_settings.read_stored()).public_base
            except mcp_settings.SettingsUnavailable:
                raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        elif mcp_proxy_guides.host_of(public_base) is None:
            return _error(400, PROXY_GUIDE_ADDRESS_DETAIL, errors=[PROXY_GUIDE_ADDRESS_DETAIL])
        return mcp_proxy_guides.view(public_base)

    @router.put("/mcp/settings", operation_id="update_mcp_settings", openapi_extra=mcp_policy("never"))
    def api_update_mcp_settings(request: Request, payload: dict = Body(...), current_user: dict = authed):
        """Change the MCP switch or settings; turning MCP on or changing sign-in needs the password."""
        _refuse_mcp_principal(current_user)
        operation_id = "update_mcp_settings"
        body = {key: value for key, value in payload.items() if key != "password"}
        try:
            stored = mcp_settings.read_stored()
            registry, _rev, migrated = mcp_settings.read_registry(mcp_settings.effective(stored))
            registry_ids = [item.get("client_id") for item in registry]
        except mcp_settings.SettingsUnavailable:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        try:
            plan = mcp_settings.plan_update(stored, body, registry_ids=registry_ids, migrated=migrated)
        except mcp_settings.SettingsInvalid as exc:
            _audit(request, current_user, outcome="settings_refused", status=400, operation_id=operation_id,
                   summary=body)
            return _error(400, exc.errors[0], errors=exc.errors)
        if plan.needs_password:
            action = ("turn on" if "enabled" in plan.changed and plan.after.enabled
                      else "turn on client registration" if plan.after.dcr_enabled and not plan.before.dcr_enabled
                      else "change public-exposure settings"
                      if any(name in mcp_settings.POLICY_FIELDS for name in plan.changed)
                      else "change sign-in settings")
            refused = check_password(request, current_user, payload.get("password"), operation_id=operation_id,
                                     action=action)
            if refused is not None:
                return refused
        if plan.after.enabled and not plan.before.enabled:
            sources = mcp_settings.ensure_secrets()
            if sources["service_token"] == "missing":
                _audit(request, current_user, outcome="settings_refused", status=409, operation_id=operation_id,
                       summary={"enabled": True, "reason": "no service token"})
                return _error(409, NO_TOKEN_DETAIL)
        if plan.changed:
            try:
                mcp_settings.save(plan, user=current_user)
            except mcp_settings.SettingsConflict:
                _audit(request, current_user, outcome="settings_refused", status=409, operation_id=operation_id,
                       summary={**body, "reason": "conflict"})
                return _error(409, CONFLICT_DETAIL, code="conflict")
            except Exception as exc:
                _log.warning("mcp settings not saved (%s)", type(exc).__name__)
                raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
            _audit(request, current_user, outcome="settings_changed", status=200, operation_id=operation_id,
                   summary=body)
            if [name for name in plan.changed if name != "chatbot_approval_ttl_min"]:
                _alert("settings_changed", f"{_describe(plan)} (by {current_user.get('username')})")
        return _view(request, current_user)

    @router.post("/mcp/settings/enrollment-link", operation_id="create_mcp_enrollment_link", status_code=201,
                 openapi_extra=mcp_policy("never"))
    def api_create_mcp_enrollment_link(request: Request, payload: dict = Body(...), current_user: dict = authed):
        """A single-use MCP sign-in enrolment link for a user, shown once; needs the password."""
        _refuse_mcp_principal(current_user)
        operation_id = "create_mcp_enrollment_link"
        username = payload.get("username")
        if not isinstance(username, str) or not username.strip() or len(username) > USERNAME_MAX_CHARS:
            return _error(400, "username is required", errors=["username is required"])
        username = username.strip()
        try:
            eff = mcp_settings.effective(mcp_settings.read_stored())
        except mcp_settings.SettingsUnavailable:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        if not eff.enabled or not eff.public_base:
            return _error(409, NOT_ON_DETAIL)
        caller = (current_user.get("username") or "").strip().lower()
        if username.lower() != caller and \
                mcp_settings.exposure_in_force(eff, mcp_settings.read_status()) == "public":
            return _error(403, OWN_LINK_ONLY_DETAIL, errors=[OWN_LINK_ONLY_DETAIL])
        refused = check_password(request, current_user, payload.get("password"), operation_id=operation_id,
                                 action="create an enrolment link")
        if refused is not None:
            return refused
        user = auth_utils.get_user_by_username(None, username.lower())
        if not isinstance(user, dict):
            return _error(400, UNKNOWN_USER_DETAIL, errors=[UNKNOWN_USER_DETAIL])
        token, token_hash = mcp_settings.new_enrollment_token()
        expires_at = time.time() + mcp_settings.ENROLL_TTL_S
        # A re-enrolment needs the user's existing factor or a phone approval (mcp_server/enroll.py). With an
        # approval device, the phone approval is held now and pushed; the container offers it on the page.
        try:
            approval = mcp_approvals.create_enrollment_approval(
                user=user, token_hash=token_hash, created_by=current_user.get("username"),
                cfg=mcp_settings.current_config())
        except Exception as exc:
            _log.warning("mcp: enrolment approval not held (%s)", type(exc).__name__)
            approval = None
        args = {"username": user.get("username") or username, "token_hash": token_hash, "expires_at": expires_at}
        if approval is not None:
            args["approval"] = True
        mcp_settings.queue_command("enroll", args, user=current_user)
        _audit(request, current_user, outcome="enrollment_link_created", status=201, operation_id=operation_id,
               summary={"username": user.get("username"), "phone_approval": approval is not None})
        _alert("enrollment_link_created", f"MCP enrolment link created for {user.get('username')} "
                                          f"by {current_user.get('username')}")
        return {"link": f"{eff.public_base}/enroll?t={token}", "username": user.get("username"),
                "expires_at": iso_utc(datetime.fromtimestamp(expires_at, tz=timezone.utc)),
                "approval_id": approval["id"] if approval is not None else None}

    @router.post("/mcp/settings/public-exposure/confirm", operation_id="confirm_mcp_public_exposure",
                 openapi_extra=mcp_policy("never"))
    def api_confirm_mcp_public_exposure(request: Request, payload: dict = Body(...), current_user: dict = authed):
        """Allow sign-in on the public address in force, once every readiness blocker passes; needs the password.

        Until this is given the MCP container answers 503 on /authorize, /login and /enroll of a public address.
        """
        _refuse_mcp_principal(current_user)
        operation_id = "confirm_mcp_public_exposure"
        try:
            stored = mcp_settings.read_stored()
            registry = mcp_settings.read_clients()[0]
        except mcp_settings.SettingsUnavailable:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        eff = mcp_settings.effective(stored)
        status = mcp_settings.read_status()
        clients = mcp_settings.other_clients(mcp_settings.client_views(registry, eff, status), eff)
        readiness = mcp_settings.public_readiness(eff, status, clients=clients,
                                                  approval_devices=_approval_devices(current_user),
                                                  reachable=mcp_settings.status_reachable(status))
        if readiness["exposure"] != "public" or not readiness["ready"]:
            detail = (mcp_settings.NOT_PUBLIC_DETAIL if readiness["exposure"] != "public"
                      else mcp_settings.NOT_READY_DETAIL)
            _audit(request, current_user, outcome="settings_refused", status=409, operation_id=operation_id,
                   summary={"reason": "not ready"})
            return _error(409, detail, public_readiness=readiness)
        refused = check_password(request, current_user, payload.get("password"), operation_id=operation_id,
                                 action="allow sign-in on a public address")
        if refused is not None:
            return refused
        try:
            after = mcp_settings.confirm_public(stored, readiness, user=current_user)
        except mcp_settings.SettingsConflict:
            return _error(409, CONFLICT_DETAIL, code="conflict")
        except mcp_settings.SettingsInvalid as exc:
            return _error(409, exc.errors[0], public_readiness=readiness)
        _audit(request, current_user, outcome="public_exposure_confirmed", status=200, operation_id=operation_id,
               summary={"public_base": after.public_base})
        _alert("public_exposure_confirmed", f"MCP sign-in ALLOWED on the public address {after.public_base} "
                                            f"(by {current_user.get('username')})")
        return _view(request, current_user)

    @router.post("/mcp/settings/public-exposure/withdraw", operation_id="withdraw_mcp_public_exposure",
                 openapi_extra=mcp_policy("never"))
    def api_withdraw_mcp_public_exposure(request: Request, current_user: dict = authed):
        """Stop sign-in on the public address (sessions already signed in are kept); no password needed."""
        _refuse_mcp_principal(current_user)
        operation_id = "withdraw_mcp_public_exposure"
        try:
            stored = mcp_settings.read_stored()
            withdrawn = mcp_settings.clear_public_confirmation(stored, user=current_user)
        except mcp_settings.SettingsUnavailable:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        except mcp_settings.SettingsConflict:
            return _error(409, CONFLICT_DETAIL, code="conflict")
        if withdrawn:
            _audit(request, current_user, outcome="public_exposure_withdrawn", status=200,
                   operation_id=operation_id, summary={})
            _alert("public_exposure_withdrawn", f"MCP sign-in on the public address STOPPED "
                                                f"(by {current_user.get('username')})")
        return _view(request, current_user)

    @router.post("/mcp/settings/sessions/revoke", operation_id="revoke_mcp_sessions", status_code=202,
                 openapi_extra=mcp_policy("never"))
    def api_revoke_mcp_sessions(request: Request, payload: dict = Body(...), current_user: dict = authed):
        """Revoke one MCP sign-in session, every session of one client, or all of them (optionally one
        user's); no password needed."""
        _refuse_mcp_principal(current_user)
        operation_id = "revoke_mcp_sessions"
        session_id, revoke_all, username = payload.get("session_id"), payload.get("all"), payload.get("username")
        client_id = payload.get("client_id")
        if client_id is not None:
            if session_id is not None or revoke_all not in (None, False) or not isinstance(client_id, str):
                detail = "Send client_id on its own"
                return _error(400, detail, errors=[detail])
            clients, _rev, _migrated = mcp_settings.read_registry()
            if client_id not in [item.get("client_id") for item in clients]:
                return _error(404, "No client with that id")
            row = mcp_settings.queue_command("revoke_client", {"client_id": client_id}, user=current_user)
        elif revoke_all is True and session_id is None:
            if username is not None and (not isinstance(username, str) or not username.strip()
                                         or len(username) > USERNAME_MAX_CHARS):
                return _error(400, "username must be a name", errors=["username must be a name"])
            args = {"username": username.strip()} if isinstance(username, str) else {}
            row = mcp_settings.queue_command("revoke_all", args, user=current_user)
        elif (isinstance(session_id, str) and mcp_settings.SESSION_ID_RE.fullmatch(session_id)
              and revoke_all in (None, False)):
            row = mcp_settings.queue_command("revoke_session", {"session_id": session_id}, user=current_user)
        else:
            detail = "Send session_id (8 or more hex characters) or all: true"
            return _error(400, detail, errors=[detail])
        _audit(request, current_user, outcome="admin_command_queued", status=202, operation_id=operation_id,
               summary={"kind": row["kind"], **{k: v for k, v in row["args"].items()}})
        _alert("sessions_revoked", f"{row['summary']} (by {current_user.get('username')})")
        return {"command": mcp_settings.command_public(row)}

    @router.post("/mcp/settings/lockouts/clear", operation_id="clear_mcp_lockouts", status_code=202,
                 openapi_extra=mcp_policy("never"))
    def api_clear_mcp_lockouts(request: Request, payload: dict = Body(...), current_user: dict = authed):
        """Clear an MCP sign-in lockout (one user's, or every one with username null); needs the password."""
        _refuse_mcp_principal(current_user)
        operation_id = "clear_mcp_lockouts"
        username = payload.get("username")
        if username is not None and (not isinstance(username, str) or not username.strip()
                                     or len(username) > USERNAME_MAX_CHARS):
            return _error(400, "username must be a name or null", errors=["username must be a name or null"])
        refused = check_password(request, current_user, payload.get("password"), operation_id=operation_id,
                                 action="clear a sign-in lockout")
        if refused is not None:
            return refused
        args = {"username": username.strip()} if isinstance(username, str) else {}
        row = mcp_settings.queue_command("clear_lockout", args, user=current_user)
        _audit(request, current_user, outcome="admin_command_queued", status=202, operation_id=operation_id,
               summary={"kind": row["kind"], **args})
        _alert("lockout_cleared", f"{row['summary']} (by {current_user.get('username')})")
        return {"command": mcp_settings.command_public(row)}

    def _client_state(request: Request) -> tuple:
        try:
            eff = mcp_settings.effective(mcp_settings.read_stored())
            clients, rev, migrated = mcp_settings.read_registry(eff)
        except mcp_settings.SettingsUnavailable:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        return eff, clients, rev, migrated

    def _save_clients(request: Request, current_user: dict, clients: list, rev: str | None, operation_id: str,
                      summary: dict, migrated: bool) -> JSONResponse | None:
        try:
            mcp_settings.save_clients(clients, rev, user=current_user, migrated=migrated)
        except mcp_settings.SettingsConflict:
            _audit(request, current_user, outcome="settings_refused", status=409, operation_id=operation_id,
                   summary={**summary, "reason": "conflict"})
            return _error(409, CONFLICT_DETAIL, code="conflict")
        except Exception as exc:
            _log.warning("mcp clients not saved (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        return None

    def _revoke_client_sessions(current_user: dict, client_id: str) -> None:
        try:
            mcp_settings.queue_command("revoke_client", {"client_id": client_id}, user=current_user)
        except Exception as exc:
            # The container already refuses the client's tokens; the command makes the revocation stick.
            _log.warning("mcp: revoke_client not queued (%s)", type(exc).__name__)

    @router.post("/mcp/settings/clients", operation_id="create_mcp_client", status_code=201,
                 openapi_extra=mcp_policy("never"))
    def api_create_mcp_client(request: Request, payload: dict = Body(...), current_user: dict = authed):
        """Add an OAuth client (pre-registration), by hand or from a platform preset ({"preset": key}): approved and
        enabled at once; needs the password."""
        _refuse_mcp_principal(current_user)
        operation_id = "create_mcp_client"
        body = {key: value for key, value in payload.items() if key != "password"}
        eff, clients, rev, migrated = _client_state(request)
        try:
            entry = mcp_settings.plan_client_create(body, clients, eff, user=current_user, migrated=migrated,
                                                    status=mcp_settings.read_status())
        except mcp_settings.SettingsInvalid as exc:
            _audit(request, current_user, outcome="settings_refused", status=400, operation_id=operation_id,
                   summary=body)
            return _error(400, exc.errors[0], errors=exc.errors)
        refused = check_password(request, current_user, payload.get("password"), operation_id=operation_id,
                                 action="add an MCP client")
        if refused is not None:
            return refused
        summary = {"client_id": entry["client_id"], "name": entry["name"], "redirect_uris": entry["redirect_uris"],
                   **({"preset": entry["preset"]} if entry.get("preset") else {}), "tier": entry["tier"]}
        failed = _save_clients(request, current_user, [*clients, entry], rev, operation_id, summary, migrated)
        if failed is not None:
            return failed
        _audit(request, current_user, outcome="client_created", status=201, operation_id=operation_id,
               summary=summary)
        _alert("client_added", f"MCP client {entry['name']} ({entry['client_id']}) added, tier {entry['tier']}, "
                               f"redirect {', '.join(entry['redirect_uris'])} (by {current_user.get('username')})")
        return _view(request, current_user)

    @router.put("/mcp/settings/clients/{client_id}", operation_id="update_mcp_client",
                openapi_extra=mcp_policy("never"))
    def api_update_mcp_client(client_id: str, request: Request, payload: dict = Body(...),
                              current_user: dict = authed):
        """Change, approve, or turn an OAuth client on or off; all but turning it off need the password."""
        _refuse_mcp_principal(current_user)
        operation_id = "update_mcp_client"
        body = {key: value for key, value in payload.items() if key != "password"}
        eff, clients, rev, migrated = _client_state(request)
        if not migrated and client_id == eff.jarvis_client_id:
            return _error(400, BUILTIN_CLIENT_DETAIL, errors=[BUILTIN_CLIENT_DETAIL])
        try:
            plan = mcp_settings.plan_client_update(client_id, body, clients, user=current_user)
        except mcp_settings.ClientNotFound:
            return _error(404, NO_CLIENT_DETAIL)
        except mcp_settings.SettingsInvalid as exc:
            _audit(request, current_user, outcome="settings_refused", status=400, operation_id=operation_id,
                   summary={"client_id": client_id, **body})
            return _error(400, exc.errors[0], errors=exc.errors)
        if plan.needs_password:
            refused = check_password(request, current_user, payload.get("password"), operation_id=operation_id,
                                     action="approve an MCP client" if plan.approves else "change an MCP client")
            if refused is not None:
                return refused
        if not plan.changed:
            return _view(request, current_user)
        summary = {"client_id": client_id, **{name: plan.after.get(name) for name in plan.changed}}
        failed = _save_clients(request, current_user, plan.clients, rev, operation_id, summary, migrated)
        if failed is not None:
            return failed
        if plan.revokes_sessions:
            _revoke_client_sessions(current_user, client_id)
        _audit(request, current_user, outcome="client_updated", status=200, operation_id=operation_id,
               summary=summary)
        what = ("approved" if plan.approves else "turned OFF" if plan.revokes_sessions
                else "turned ON" if "enabled" in plan.changed else "changed (" + ", ".join(plan.changed) + ")")
        _alert("client_changed", f"MCP client {plan.after.get('name')} ({client_id}) {what} "
                                 f"(by {current_user.get('username')})")
        return _view(request, current_user)

    @router.delete("/mcp/settings/clients/{client_id}", operation_id="delete_mcp_client",
                   openapi_extra=mcp_policy("never"))
    def api_delete_mcp_client(client_id: str, request: Request, current_user: dict = authed):
        """Remove an OAuth client and revoke its sessions; no password needed."""
        _refuse_mcp_principal(current_user)
        operation_id = "delete_mcp_client"
        eff, clients, rev, migrated = _client_state(request)
        if not migrated and client_id == eff.jarvis_client_id:
            return _error(400, BUILTIN_CLIENT_DETAIL, errors=[BUILTIN_CLIENT_DETAIL])
        try:
            remaining, removed = mcp_settings.plan_client_remove(client_id, clients)
        except mcp_settings.ClientNotFound:
            return _error(404, NO_CLIENT_DETAIL)
        summary = {"client_id": client_id, "name": removed.get("name")}
        failed = _save_clients(request, current_user, remaining, rev, operation_id, summary, migrated)
        if failed is not None:
            return failed
        _revoke_client_sessions(current_user, client_id)
        _audit(request, current_user, outcome="client_removed", status=200, operation_id=operation_id,
               summary=summary)
        _alert("client_removed", f"MCP client {removed.get('name')} ({client_id}) removed "
                                 f"(by {current_user.get('username')})")
        return _view(request, current_user)

    service = [Depends(require_mcp_service)]

    @router.post("/internal/mcp/sync", operation_id="mcp_internal_sync", openapi_extra=mcp_policy("never"),
                 include_in_schema=False, dependencies=service)
    def api_mcp_internal_sync(request: Request, payload: dict = Body(...)):
        """The MCP container's report and acknowledgements in; the settings in force and pending commands out."""
        try:
            settled = mcp_settings.ack_commands(payload.get("acks"))
        except Exception as exc:
            _log.warning("mcp sync: acknowledgements not stored (%s)", type(exc).__name__)
            settled = []
        for row in settled:
            write_audit({
                "outcome": "admin_command_done" if row.get("status") == "done" else "admin_command_failed",
                "status": 200, "method": "POST", "path": request.scope.get("path"),
                "peer": request.client.host if request.client else None, "client": AUDIT_CLIENT,
                "user_id": row.get("created_by"), "username": row.get("created_by_username"),
                "operation_id": f"admin_command:{row.get('kind')}",
                "args_summary": summarize_args({}, {"summary": row.get("summary"), "result": row.get("result")}),
            })
        try:
            mcp_settings.record_status(payload.get("status"))
        except Exception as exc:
            _log.warning("mcp sync: status not stored (%s)", type(exc).__name__)
        try:
            eff = mcp_settings.effective(mcp_settings.read_stored())
            commands = mcp_settings.pending_commands()
            # Moves the legacy built-in client into the registry the first time (same id and redirect URI).
            mcp_settings.read_registry(eff)
        except Exception:
            # Fail closed: the container reads a failed sync as "off".
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        status = payload.get("status") if isinstance(payload.get("status"), dict) else {}
        try:
            # A self-registered client starts at "read" whatever the address: the operator raises it on approval.
            received, added = mcp_settings.ingest_registrations(status.get("registrations"), eff, default_tier="read")
        except Exception as exc:
            _log.warning("mcp sync: registrations not stored (%s)", type(exc).__name__)
            received, added = [], []
        for entry in added:
            write_audit({
                "outcome": "client_registered", "status": 200, "method": "POST", "path": request.scope.get("path"),
                "peer": request.client.host if request.client else None, "client": AUDIT_CLIENT,
                "user_id": None, "username": None, "operation_id": "mcp_client_registration",
                "args_summary": summarize_args({}, {"client_id": entry["client_id"], "name": entry["name"],
                                                    "redirect_uris": entry["redirect_uris"]}),
            })
            _alert("client_registered", f"MCP client {entry['name']} ({entry['client_id']}) registered itself, "
                                        f"redirect {', '.join(entry['redirect_uris'])}; it stays off until "
                                        "you approve it in the app")
        try:
            clients, _rev, migrated = mcp_settings.read_registry(eff)
        except Exception:
            raise HTTPException(status_code=503, detail=UNAVAILABLE_DETAIL) from None
        # registry_only: the registry lists every client, the legacy built-in one too, so the container stops
        # using its built-in client. The sign-in settings keep the legacy fields so its fingerprint is unchanged.
        return {"enabled": eff.enabled, "settings": eff.signin_payload(), "commands": commands,
                "poll_s": mcp_settings.SYNC_POLL_S, "clients": mcp_settings.registry_payload(clients),
                "dcr_enabled": eff.dcr_enabled, "registrations_received": received, "registry_only": migrated,
                "policy": eff.policy_payload()}

    return router
