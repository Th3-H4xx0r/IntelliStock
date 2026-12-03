"""Sign-in: the IntelliStock password, then a passkey or a TOTP code, then an authorization code for the client.

/authorize stores a login transaction and sends the browser to GET /login?txn=.
That first visit binds the transaction to the browser with the mcp_login
cookie. Every later step must come from the same browser (the cookie's hash
matches the one stored on the transaction), and every POST from this server's
own pages (Origin is exactly the public origin, otherwise 403). The steps:

1. POST /login checks the username's lockout, then the password with the API.
   A right password for an enrolled user moves the transaction to stage
   second_factor and names the user. A wrong password and a user who never
   enrolled get the same "Sign-in failed." page, so the page never says which
   usernames exist; only the audit row's reason tells them apart.
2. GET /login/second offers a passkey (mcp-auth.js calls POST
   /login/passkey/options, then POST /login/passkey) and a TOTP form (POST
   /login/totp). These endpoints answer 400 before the password step.
3. A verified passkey or code completes the transaction: complete_login mints
   the code, and the browser goes to the client's callback with it and the state.

Both forms say which client is asking and where the sign-in goes back to
(pages.client_html), and every response about a transaction carries a CSP
whose form-action names that transaction's callback origin only.

Every failed step (password, passkey or TOTP) counts against the username in
LoginThrottle and against the transaction, which its fifth failure deletes. A
right password does not clear the username's count; only a completed sign-in
does, so a guesser who has the password still meets the lockout at the second
factor. An API outage, or the API's own rate limit, is nobody's failure and
counts against nothing.

Concurrent requests cannot outrun these limits. Every attempt takes its
username's turn: an asyncio.Lock per normalised username (the container is one
process with one event loop), held from the lockout check, across the
verify-password await, to the failure being recorded, with the transaction and
the lockout checked again once the lock is held. Under the lock, one of the
transaction's five attempts is reserved before the attempt runs, so parallel
requests on one transaction under different usernames stop at five as well. A
reservation is given back when the outcome is nobody's failure, and stays
counted when the attempt ends in an exception.

A passkey challenge is spent by the first assertion presented against it,
whatever its outcome, with a compare-and-swap on the transaction row. Synced
passkeys always report a signature counter of 0, so for them the challenge is
the only replay guard.

The audit records login_ok, login_failed, passkey_failed and totp_failed; the
throttle records lockout through its callback. The Tailscale-User-Login
header goes into login_ok as information only. It authenticates nothing.
"""
import asyncio
import contextlib
import math
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Mapping, Optional
from urllib.parse import quote

from mcp.server.transport_security import RequestBodyLimitMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route, request_response
from starlette.types import ASGIApp

from mcp_server.api_client import PasswordCheck
from mcp_server.config import LOGIN_TXN_TTL_S
from mcp_server.oauth_provider import MAX_BODY_BYTES, LoginTxn
from mcp_server.pages import (
    WebDeps,
    client_html,
    cookie_header,
    cookie_matches,
    login_password_html,
    login_second_factor_html,
    message_html,
    origin_allowed,
    redirect_origin_of,
    render_page,
    security_headers,
)
from mcp_server.throttle import DEVICE_COOKIE, DEVICE_TTL_S, normalize_username

LOGIN_COOKIE = "mcp_login"
LOGIN_PATH = "/login"
SECOND_FACTOR_PATH = "/login/second"
TAILNET_USER_HEADER = "Tailscale-User-Login"

SIGN_IN_TITLE = "Sign in"
SECOND_FACTOR_TITLE = "Confirm it's you"

EXPIRED = "This sign-in request expired. Start again from your app."
OTHER_BROWSER = "This sign-in link was opened in another browser. Start again from your app."
FAILED = "Sign-in failed."
LOCKED = "Too many attempts. Try again in {minutes} min."
UNAVAILABLE = "IntelliStock is unavailable. Try again shortly."
# The API refused this server itself (api_client logs which settings to check), so no password was checked.
MISCONFIGURED = ("Sign-in is unavailable because this server is misconfigured: IntelliStock refused its "
                 "credentials. Your password was not checked.")
WRONG_STEP = "This sign-in step is not available now. Start again from your app."
TOTP_OFF = "Authenticator codes are turned off at this address. Sign in with your passkey."
USER_AGENT_MAX_CHARS = 160
FOREIGN_ORIGIN = "This request did not come from the sign-in page."
BAD_REQUEST = "The request was not understood."


class _Refused(Exception):
    """A request turned away before any attempt: nothing is counted or spent."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def locked_message(seconds: Optional[int]) -> str:
    """The lockout copy, in whole minutes rounded up (at least 1)."""
    return LOCKED.format(minutes=max(1, math.ceil((seconds or 0) / 60)))


def _second_factor_url(txn_id: str) -> str:
    return SECOND_FACTOR_PATH + "?txn=" + quote(txn_id, safe="")


def _field(form: Mapping[str, Any], name: str) -> str:
    value = form.get(name)
    return value if isinstance(value, str) else ""


class _UserLocks:
    """One asyncio.Lock per normalised username, kept only while a request holds or awaits it.

    An entry is dropped when its last holder or waiter leaves, so the dict
    never holds more names than there are requests in flight.
    """

    def __init__(self) -> None:
        self._entries: Dict[str, List[Any]] = {}  # name -> [lock, holders and waiters]

    def __len__(self) -> int:
        return len(self._entries)

    @contextlib.asynccontextmanager
    async def hold(self, name: str) -> AsyncIterator[None]:
        entry = self._entries.get(name)
        if entry is None:
            entry = self._entries[name] = [asyncio.Lock(), 0]
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if entry[1] == 0:
                del self._entries[name]


class _LoginPages:
    """The /login endpoints over one WebDeps; see the module docstring for the flow."""

    def __init__(self, deps: WebDeps) -> None:
        self._deps = deps
        self._settings = deps.settings
        self._locks = _UserLocks()

    # --- Endpoints -----------------------------------------------------------------------------

    async def password_page(self, request: Request) -> Response:
        """GET /login?txn=: bind the transaction to this browser, then show the password form."""
        txn_id = request.query_params.get("txn", "")
        txn = self._deps.provider.get_txn(txn_id)
        if txn is None:
            return self._error_page(400, EXPIRED)
        cookie = self._deps.provider.bind_txn_cookie(txn_id)
        if cookie is None and not cookie_matches(request, LOGIN_COOKIE, txn.cookie_hash):
            return self._error_page(400, OTHER_BROWSER)
        if txn.stage == "second_factor":
            response = self._redirect(_second_factor_url(txn_id), txn)
        else:
            response = self._page(SIGN_IN_TITLE, login_password_html(txn_id, client=self._client(txn)), txn=txn)
        if cookie is not None:
            response.headers.append("set-cookie", cookie_header(LOGIN_COOKIE, cookie, path=LOGIN_PATH,
                                                                max_age=LOGIN_TXN_TTL_S))
        return response

    async def password(self, request: Request) -> Response:
        """POST /login (txn, username, password)."""
        if not origin_allowed(request, self._settings):
            return self._error_page(403, FOREIGN_ORIGIN)
        form = await request.form()
        txn_id, username, password = (_field(form, name) for name in ("txn", "username", "password"))
        try:
            self._txn(request, txn_id, "password")
            async with self._turn(request, txn_id, "password", username) as txn:
                return await self._check_password(request, txn_id, txn, username, password)
        except _Refused as refused:
            return self._error_page(refused.status, refused.message)

    async def second_factor_page(self, request: Request) -> Response:
        """GET /login/second?txn=: the passkey button and the TOTP form."""
        txn_id = request.query_params.get("txn", "")
        try:
            txn = self._txn(request, txn_id, "second_factor")
        except _Refused as refused:
            return self._error_page(refused.status, refused.message)
        return self._page(SECOND_FACTOR_TITLE, login_second_factor_html(txn_id, txn.username, client=self._client(txn),
                                                                        totp=self._totp_allowed(request)),
                          txn=txn)

    async def passkey_options(self, request: Request) -> Response:
        """POST /login/passkey/options {txn}: assertion options; their challenge is kept on the transaction."""
        try:
            body = await self._json_body(request)
            txn_id = body.get("txn")
            txn = self._txn(request, txn_id, "second_factor")
            self._check_lockout(txn.username, request)
        except _Refused as refused:
            return self._json({"error": refused.message}, refused.status)
        options, challenge = self._deps.passkeys.authentication_options(txn.user_id)
        self._deps.provider.update_txn(txn_id, webauthn_challenge=challenge)
        return Response(options, media_type="application/json",
                        headers=security_headers(self._settings, redirect_origin=redirect_origin_of(txn.redirect_uri)))

    async def passkey(self, request: Request) -> Response:
        """POST /login/passkey {txn, credential}: {"redirect": the client's callback with the code} on success."""
        try:
            body = await self._json_body(request)
            txn_id = body.get("txn")
            txn = self._txn(request, txn_id, "second_factor")
            self._check_lockout(txn.username, request)
        except _Refused as refused:
            return self._json({"error": refused.message}, refused.status)
        credential = body.get("credential")
        try:
            async with self._turn(request, txn_id, "second_factor", txn.username) as txn:
                challenge = self._spend_challenge(txn)
                if (challenge is not None and isinstance(credential, dict)
                        and self._deps.passkeys.verify_authentication(txn.user_id, credential, challenge)):
                    redirect, device = self._complete(request, txn_id, txn, "passkey")
                    return self._with_device(self._json({"redirect": redirect}, txn=txn), device)
                self._second_factor_failed(request, txn_id, txn, "passkey")
        except _Refused as refused:
            return self._json({"error": refused.message}, refused.status)
        return self._json({"error": FAILED}, 401, txn=txn)

    async def totp(self, request: Request) -> Response:
        """POST /login/totp (txn, code): a 303 to the client's callback with the code on success."""
        if not origin_allowed(request, self._settings):
            return self._error_page(403, FOREIGN_ORIGIN)
        if not self._totp_allowed(request):
            # A public address takes a passkey only, unless the operator turned the TOTP fallback on.
            return self._error_page(403, TOTP_OFF)
        form = await request.form()
        txn_id = _field(form, "txn")
        code = "".join(_field(form, "code").split())  # authenticator apps show "123 456"
        try:
            txn = self._txn(request, txn_id, "second_factor")
            async with self._turn(request, txn_id, "second_factor", txn.username) as txn:
                if self._deps.totp.verify_and_consume(txn.user_id, code):
                    redirect, device = self._complete(request, txn_id, txn, "totp")
                    return self._with_device(self._redirect(redirect, txn), device)
                alive = self._second_factor_failed(request, txn_id, txn, "totp")
        except _Refused as refused:
            return self._error_page(refused.status, refused.message)
        if alive:
            return self._page(SECOND_FACTOR_TITLE, login_second_factor_html(txn_id, txn.username, error=FAILED,
                                                                            client=self._client(txn),
                                                                            totp=self._totp_allowed(request)),
                              401, txn=txn)
        return self._page(SECOND_FACTOR_TITLE, message_html(FAILED, error=True), 401, txn=txn)

    # --- Steps -----------------------------------------------------------------------------------

    def _txn(self, request: Request, txn_id: Any, stage: str) -> LoginTxn:
        """The live transaction, bound to this browser and at stage; otherwise _Refused (400)."""
        txn = self._deps.provider.get_txn(txn_id)
        if txn is None:
            raise _Refused(400, EXPIRED)
        if not cookie_matches(request, LOGIN_COOKIE, txn.cookie_hash):
            raise _Refused(400, OTHER_BROWSER)
        if txn.stage != stage:
            raise _Refused(400, WRONG_STEP)
        return txn

    @contextlib.asynccontextmanager
    async def _turn(self, request: Request, txn_id: Any, stage: str, username: str) -> AsyncIterator[LoginTxn]:
        """An attempt's turn: username's lock held, the checks run again under it, one txn attempt reserved.

        A locked-out username is turned away before it queues. The caller
        settles the reservation, unless complete_login consumes the transaction.
        """
        self._check_lockout(username, request)
        async with self._locks.hold(normalize_username(username)):
            txn = self._txn(request, txn_id, stage)
            self._check_lockout(username, request)
            if not self._deps.provider.reserve_attempt(txn_id):
                raise _Refused(400, EXPIRED)
            yield txn

    async def _check_password(self, request: Request, txn_id: str, txn: LoginTxn, username: str,
                              password: str) -> Response:
        """The password step, inside the username's turn with its attempt reserved."""
        device = self._device(request, username)
        if username and password:
            check = await self._deps.api.verify_password(username, password, trusted_device=device is not None)
        else:
            check = PasswordCheck("invalid")
        if check.outcome == "throttled":
            self._deps.provider.settle_attempt(txn_id, failed=False)
            return self._error_page(429, locked_message(check.retry_after_s))
        if check.outcome == "unavailable":
            self._deps.provider.settle_attempt(txn_id, failed=False)
            return self._error_page(503, MISCONFIGURED if check.misconfigured else UNAVAILABLE)
        if check.outcome == "ok" and self._enrolled(check.user_id):
            self._deps.provider.settle_attempt(txn_id, failed=False)
            self._deps.provider.update_txn(txn_id, stage="second_factor", user_id=check.user_id,
                                           username=check.username)
            return self._redirect(_second_factor_url(txn_id), txn)
        self._deps.throttle.record_failure(username, "password", ip=self._ip(request), device=device)
        alive = self._deps.provider.settle_attempt(txn_id, failed=True)
        self._deps.audit.record("login_failed", username=username, ip=self._ip(request),
                                known_device=device is not None,
                                reason="not_enrolled" if check.outcome == "ok" else "invalid")
        if alive:
            return self._page(SIGN_IN_TITLE, login_password_html(txn_id, username=username, error=FAILED,
                                                                 client=self._client(txn)), 401, txn=txn)
        return self._page(SIGN_IN_TITLE, message_html(FAILED, error=True), 401, txn=txn)

    def _check_lockout(self, username: str, request: Request) -> None:
        seconds = self._deps.throttle.check(username, ip=self._ip(request), device=self._device(request, username))
        if seconds is not None:
            raise _Refused(429, locked_message(seconds))

    def _ip(self, request: Request) -> Optional[str]:
        """The client's address: the socket peer, or a trusted proxy's forwarding header (exposure.client_ip)."""
        return self._deps.policy.client_ip(request.scope)

    def _device(self, request: Request, username: str) -> Optional[str]:
        """The known device's token hash when this browser's mcp_device cookie belongs to username; else None."""
        return self._deps.devices.match(request.cookies.get(DEVICE_COOKIE), username)

    def _totp_allowed(self, request: Request) -> bool:
        return self._deps.policy.totp_allowed(request.scope)

    def _enrolled(self, user_id: Optional[str]) -> bool:
        return self._deps.db.query_one("SELECT 1 FROM users WHERE user_id = ?", (user_id,)) is not None

    def _spend_challenge(self, txn: LoginTxn) -> Optional[bytes]:
        """The transaction's passkey challenge, cleared so no second assertion can answer it; None if gone."""
        challenge = txn.webauthn_challenge
        if challenge is None:
            return None
        with self._deps.db.tx() as conn:
            spent = conn.execute(
                "UPDATE auth_txns SET webauthn_challenge = NULL "
                "WHERE txn_hash = ? AND webauthn_challenge = ? AND expires_at > ?",
                (txn.txn_hash, challenge, self._deps.clock()),
            )
            return challenge if spent.rowcount == 1 else None

    def _second_factor_failed(self, request: Request, txn_id: str, txn: LoginTxn, kind: str) -> bool:
        """Record a failed passkey or TOTP attempt and settle its reservation; False once that ended the txn."""
        self._deps.throttle.record_failure(txn.username, kind, ip=self._ip(request),
                                           device=self._device(request, txn.username))
        self._deps.audit.record(kind + "_failed", username=txn.username, user_id=txn.user_id, ip=self._ip(request))
        return self._deps.provider.settle_attempt(txn_id, failed=True)

    def _complete(self, request: Request, txn_id: str, txn: LoginTxn, method: str) -> tuple:
        """Trade the transaction for a code: (the client's callback URL, a new device cookie or None).

        _Refused (400) if it ran out meanwhile. A browser that is not yet a known device of the user becomes one.
        """
        ip = self._ip(request)
        user_agent = (request.headers.get("user-agent") or "")[:USER_AGENT_MAX_CHARS]
        try:
            redirect = self._deps.provider.complete_login(txn_id, txn.user_id, client_ip=ip, user_agent=user_agent)
        except LookupError:
            raise _Refused(400, EXPIRED) from None
        device = self._device(request, txn.username)
        self._deps.throttle.record_success(txn.username, device=device)
        new_device = None
        if device is not None:
            self._deps.devices.touch(device)
        else:
            new_device = self._deps.devices.issue(txn.user_id, txn.username)
        self._deps.audit.record("login_ok", username=txn.username, user_id=txn.user_id, method=method,
                                client_id=txn.client_id, ip=ip, user_agent=user_agent,
                                known_device=device is not None, public=self._deps.policy.is_public(request.scope),
                                tailnet_user=request.headers.get(TAILNET_USER_HEADER))
        return redirect, new_device

    @staticmethod
    def _with_device(response: Response, device: Optional[str]) -> Response:
        """response with the new known-device cookie, when there is one."""
        if device is not None:
            response.headers.append("set-cookie", cookie_header(DEVICE_COOKIE, device, path=LOGIN_PATH,
                                                                max_age=DEVICE_TTL_S))
        return response

    # --- Responses -------------------------------------------------------------------------------

    async def _json_body(self, request: Request) -> dict:
        """The JSON object a same-origin POST carries; _Refused (403 or 400) otherwise."""
        if not origin_allowed(request, self._settings):
            raise _Refused(403, FOREIGN_ORIGIN)
        try:
            body = await request.json()
        except (ValueError, RecursionError):  # RecursionError: a body nested too deeply for json.loads
            raise _Refused(400, BAD_REQUEST) from None
        if not isinstance(body, dict):
            raise _Refused(400, BAD_REQUEST)
        return body

    def _client(self, txn: LoginTxn) -> str:
        """The page's line about which client is asking and where its sign-in goes back to."""
        return client_html(self._deps.provider.client_name(txn.client_id), txn.redirect_uri)

    def _headers(self, txn: Optional[LoginTxn]) -> Dict[str, str]:
        return security_headers(self._settings,
                                redirect_origin=None if txn is None else redirect_origin_of(txn.redirect_uri))

    def _page(self, title: str, body_html: str, status: int = 200, *, txn: Optional[LoginTxn] = None) -> Response:
        return render_page(self._settings, title, body_html, status=status,
                           redirect_origin=None if txn is None else redirect_origin_of(txn.redirect_uri))

    def _error_page(self, status: int, message: str) -> Response:
        return self._page(SIGN_IN_TITLE, message_html(message, error=True), status)

    def _json(self, body: dict, status: int = 200, *, txn: Optional[LoginTxn] = None) -> Response:
        return JSONResponse(body, status_code=status, headers=self._headers(txn))

    def _redirect(self, url: str, txn: Optional[LoginTxn] = None) -> Response:
        return RedirectResponse(url, status_code=303, headers=self._headers(txn))


def _limited(endpoint: Callable[[Request], Awaitable[Response]]) -> ASGIApp:
    """The endpoint behind the same 16 KiB body limit as the authorization server's routes."""
    return RequestBodyLimitMiddleware(request_response(endpoint), MAX_BODY_BYTES)


def login_routes(deps: WebDeps) -> List[Route]:
    """GET and POST /login, GET /login/second, POST /login/passkey/options, /login/passkey and /login/totp."""
    pages = _LoginPages(deps)
    return [
        Route(LOGIN_PATH, endpoint=_limited(pages.password_page), methods=["GET"]),
        Route(LOGIN_PATH, endpoint=_limited(pages.password), methods=["POST"]),
        Route(SECOND_FACTOR_PATH, endpoint=_limited(pages.second_factor_page), methods=["GET"]),
        Route("/login/passkey/options", endpoint=_limited(pages.passkey_options), methods=["POST"]),
        Route("/login/passkey", endpoint=_limited(pages.passkey), methods=["POST"]),
        Route("/login/totp", endpoint=_limited(pages.totp), methods=["POST"]),
    ]
