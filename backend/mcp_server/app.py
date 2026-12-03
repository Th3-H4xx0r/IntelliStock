"""The assembled service: dependencies, the Starlette app, its middleware, lifespan and housekeeping.

build_deps wires one of everything on one AuthDB and one ApiClient. build_app
asks the SDK for its Streamable HTTP app (stateless, JSON responses, /mcp
behind the SDK's bearer middleware with McpTokenVerifier, and the RFC 9728
protected-resource route) and mounts the authorization server, the sign-in and
enrollment pages, their static assets and /healthz beside it. Two middlewares
go outside everything:

- HostGuardMiddleware answers 421 to a Host header that is not one of
  Settings.allowed_hosts, on every path except /healthz (the container's own
  health check calls 127.0.0.1). Each distinct rejected Host is logged once,
  with the escape hatch, because tailscale serve can forward a Host that
  differs from MCP_PUBLIC_BASE and every request would otherwise fail silently.
- DisabledMiddleware answers 503 on /mcp, /authorize, /token, /register,
  /login* and /enroll* while the admin CLI's kill switch is set, and while MCP is off in
  the operator's app settings or the api has not confirmed it is on
  (settings_sync: no answer, no MCP).

The lifespan enters the SDK's own (its session manager), makes one settings
sync, and then runs the schema watcher, the audit flush loop, the settings sync
loop and housekeeping every 60 s beside the server; on shutdown it cancels them
and closes the API client.

Sign-in serialises attempts with in-process asyncio locks (login.py), so the
server must run as one process with one event loop: uvicorn with one worker.

build_unconfigured_app is what the container serves when the settings are
incomplete: /healthz, and 503 everywhere else, so a stack merged before its
configuration exists idles instead of crash-looping. When it can reach the api
it keeps syncing, so the settings saved in the app restart it configured.
"""
import contextlib
import logging
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Mapping, Optional, Sequence

import anyio
import httpx
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server.api_client import ApiClient
from mcp_server.audit import AuditSink
from mcp_server.authdb import AuthDB
from mcp_server.clients import ClientRegistry
from mcp_server.config import SCOPE, Settings
from mcp_server.edge import EdgeMiddleware, RateLimitedMcp, SecurityHeadersMiddleware
from mcp_server.enroll import enroll_routes
from mcp_server.exposure import ExposurePolicy
from mcp_server.login import login_routes
from mcp_server.oauth_provider import DISABLED_FLAG, IntelliStockOAuthProvider, SessionStarted, build_auth_routes
from mcp_server.pages import WebDeps, static_routes
from mcp_server.passkeys import PasskeyService
from mcp_server.schema_watcher import SchemaWatcher
from mcp_server.sessions import ReuseEvent, SessionService
from mcp_server.settings_sync import SettingsSync
from mcp_server.throttle import KnownDevices, LoginThrottle
from mcp_server.tokens import AccessTokenIssuer, McpTokenVerifier, SigningKeyring
from mcp_server.tools import ToolRegistry, make_server
from mcp_server.totp import TotpService

MCP_PATH = "/mcp"
HEALTHZ_PATH = "/healthz"
MAX_MCP_BODY_BYTES = 1_048_576
HOUSEKEEPING_INTERVAL_S = 60.0
SYNC_AT_START_TIMEOUT_S = 12.0
ENROLLMENT_RETENTION_S = 86_400
MAX_LOGGED_HOSTS = 256  # distinct rejected Host values logged; a scanner could send endless new ones
# One per-address lockout alert at most this often: an attacker rotating addresses would otherwise flood the
# operator's Discord. Every lockout still lands in the audit store's log line.
IP_LOCKOUT_ALERT_EVERY_S = 600.0
# The kill switch covers every path that signs in, issues a token or runs a tool.
DISABLED_PATHS = (MCP_PATH, "/authorize", "/token", "/register", "/login", "/enroll")

logger = logging.getLogger(__name__)


@dataclass
class Deps:
    settings: Settings
    db: AuthDB
    keyring: SigningKeyring
    issuer: AccessTokenIssuer
    sessions: SessionService
    verifier: McpTokenVerifier
    throttle: LoginThrottle
    totp: TotpService
    passkeys: PasskeyService
    audit: AuditSink
    api: ApiClient
    registry: ToolRegistry
    watcher: SchemaWatcher
    provider: IntelliStockOAuthProvider
    clock: Callable[[], float]
    sync: SettingsSync
    clients: Optional[ClientRegistry] = None
    policy: Optional[ExposurePolicy] = None
    devices: Optional[KnownDevices] = None

    def disabled(self) -> bool:
        """True while the CLI kill switch is set or the app's settings do not say MCP is on."""
        return self.db.get_flag(DISABLED_FLAG) or not self.sync.enabled_now()


def build_deps(settings: Settings, *, clock: Callable[[], float] = time.time,
               api_transport: Optional[httpx.AsyncBaseTransport] = None,
               base_env: Optional[Mapping[str, str]] = None, initial_sync: Optional[Mapping[str, Any]] = None,
               on_restart: Callable[[str], None] = lambda reason: None) -> Deps:
    """One of everything, on one auth store (the provider and its sessions must share it) and one API client.

    base_env is the environment the server was built from before the app's
    settings were merged in (settings_sync.merged_env); initial_sync the answer
    that built it, if any; on_restart is how the server leaves to be rebuilt.
    """
    db = AuthDB(settings.db_path)
    api = ApiClient(settings.api_base, settings.service_token, timeout_s=settings.api_timeout_s,
                    transport=api_transport)
    audit = AuditSink(db, api, clock=clock)

    def on_reuse(event: ReuseEvent) -> None:
        row = db.query_one("SELECT username FROM users WHERE user_id = ?", (event.user_id,))
        audit.record("refresh_reuse_revoked", session_id=event.family_id, user_id=event.user_id,
                     username=None if row is None else row["username"], client_id=event.client_id)

    last_ip_alert = [float("-inf")]

    def on_lockout(scope: str, key: Optional[str], seconds: int) -> None:
        if scope == "ip":
            if clock() - last_ip_alert[0] < IP_LOCKOUT_ALERT_EVERY_S:
                logger.info("Sign-in lockout for one address (%s s); alert already sent recently.", seconds)
                return
            last_ip_alert[0] = clock()
        if scope == "user":
            audit.record("lockout", scope=scope, username=key, seconds=seconds)
        elif scope in ("ip", "net"):
            audit.record("lockout", scope=scope, username=None, ip=key, seconds=seconds)
        else:
            audit.record("lockout", scope=scope, username=None, seconds=seconds)

    policy = ExposurePolicy(settings, base_env)
    keyring = SigningKeyring(db, settings.master_key, clock=clock)
    issuer = AccessTokenIssuer(keyring, settings, clock=clock)
    sessions = SessionService(db, issuer, settings.master_key, clock=clock, on_reuse=on_reuse,
                              lifetimes=policy.lifetimes)
    throttle = LoginThrottle(db, clock=clock, on_lockout=on_lockout)
    passkeys = PasskeyService(db, rp_id=settings.rp_id, origin=settings.public_origin, clock=clock)
    passkeys.backfill_rp_id()

    def on_session(started: SessionStarted) -> None:
        row = db.query_one("SELECT username FROM users WHERE user_id = ?", (started.user_id,))
        audit.record("session_started", session_id=started.family_id, user_id=started.user_id,
                     username=None if row is None else row["username"], client_id=started.client_id,
                     ip=started.client_ip, user_agent=started.user_agent, public=policy.is_public())
    registry = ToolRegistry(api)
    watcher = SchemaWatcher(api, registry.load, poll_s=settings.schema_poll_s)
    clients = ClientRegistry(settings, db, clock=clock)

    def schema_hash() -> Optional[str]:
        return None if watcher.current is None else watcher.current.schema_hash

    sync = SettingsSync(api, base_env=base_env, settings=settings, clock=clock,
                        on_restart=on_restart, db=db, sessions=sessions, throttle=throttle, audit=audit,
                        schema_hash=schema_hash, initial=initial_sync, registry=clients, policy=policy,
                        passkeys=passkeys)

    def disabled() -> bool:
        return db.get_flag(DISABLED_FLAG) or not sync.enabled_now()

    verifier = McpTokenVerifier(keyring, settings, clock=clock, session_active=sessions.is_active,
                                disabled=disabled, client_active=clients.is_active)
    return Deps(
        settings=settings,
        db=db,
        keyring=keyring,
        issuer=issuer,
        sessions=sessions,
        verifier=verifier,
        throttle=throttle,
        totp=TotpService(db, settings.master_key, clock=clock),
        passkeys=passkeys,
        audit=audit,
        api=api,
        registry=registry,
        watcher=watcher,
        provider=IntelliStockOAuthProvider(settings, db, sessions, verifier, clock=clock, disabled=disabled,
                                           registry=clients, on_session=on_session),
        clock=clock,
        sync=sync,
        clients=clients,
        policy=policy,
        devices=KnownDevices(db, clock=clock),
    )


async def healthz(request: Request) -> Response:
    """Liveness only: no version, no settings, no state."""
    return JSONResponse({"ok": True})


class HostGuardMiddleware:
    """421 for a Host header outside allowed_hosts, on every path but /healthz; each distinct Host logged once."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: Sequence[str]) -> None:
        self.app = app
        self._allowed = frozenset(allowed_hosts)
        self._allowed_text = ", ".join(allowed_hosts)
        self._logged: set = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == HEALTHZ_PATH:
            await self.app(scope, receive, send)
            return
        host = Headers(scope=scope).get("host", "")
        if host in self._allowed:
            await self.app(scope, receive, send)
            return
        if host not in self._logged and len(self._logged) < MAX_LOGGED_HOSTS:
            self._logged.add(host)
            logger.warning("Rejected Host header %r; allowed: %s. Set MCP_EXTRA_ALLOWED_HOSTS if tailscale serve "
                           "rewrites Host; to serve a public name, make it the public address instead (an extra "
                           "public host is treated as public but cannot be confirmed).", host[:200],
                           self._allowed_text)
        await JSONResponse({"error": "misdirected request"}, status_code=421)(scope, receive, send)


def _disabled_path(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in DISABLED_PATHS)


class DisabledMiddleware:
    """503 {"error": "disabled"} on the sign-in, token and /mcp paths while the kill switch is set."""

    def __init__(self, app: ASGIApp, *, disabled: Callable[[], bool]) -> None:
        self.app = app
        self._disabled = disabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _disabled_path(scope["path"]) and self._disabled():
            await JSONResponse({"error": "disabled"}, status_code=503)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _purge_enrollments(deps: Deps) -> None:
    """Delete enrollments, finished or not, whose link ran out more than a day ago."""
    deps.db.query("DELETE FROM enrollments WHERE expires_at < ?", (deps.clock() - ENROLLMENT_RETENTION_S,))


async def housekeeping(deps: Deps) -> None:
    """One pass: sessions, login transactions and codes, throttle rows, old enrollments, old audit rows.

    A step that fails is logged by its exception type (a message could quote
    stored data) and the pass goes on to the next.
    """
    steps = (
        ("sessions", deps.sessions.purge),
        ("login transactions", deps.provider.purge),
        ("throttle", deps.throttle.purge),
        ("enrollments", lambda: _purge_enrollments(deps)),
        ("audit events", deps.audit.purge),
        ("client registrations", deps.provider.registry.purge),
        ("known devices", deps.devices.purge if deps.devices is not None else (lambda: None)),
    )
    for name, step in steps:
        try:
            step()
        except Exception as exc:
            logger.warning("Housekeeping of %s failed (%s); it is retried on the next pass.", name,
                           type(exc).__name__)


async def _housekeeping_loop(deps: Deps) -> None:
    while True:
        await housekeeping(deps)
        await anyio.sleep(HOUSEKEEPING_INTERVAL_S)


def _web_deps(deps: Deps) -> WebDeps:
    return WebDeps(settings=deps.settings, db=deps.db, provider=deps.provider, api=deps.api, throttle=deps.throttle,
                   totp=deps.totp, passkeys=deps.passkeys, audit=deps.audit, sessions=deps.sessions,
                   clock=deps.clock, refresh_enrollments=deps.sync.sync_soon, policy=deps.policy,
                   devices=deps.devices)


def build_app(deps: Deps) -> Starlette:
    """The whole service on deps; see the module docstring."""
    settings = deps.settings
    web = _web_deps(deps)
    app = make_server(deps.registry).streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,
        max_request_body_size=MAX_MCP_BODY_BYTES,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(settings.allowed_hosts),
            allowed_origins=[settings.public_origin],
        ),
        auth=AuthSettings(issuer_url=settings.issuer, resource_server_url=settings.resource_url,
                          required_scopes=[SCOPE]),
        token_verifier=deps.verifier,
        custom_starlette_routes=(build_auth_routes(deps.provider, settings,
                                                   is_public=lambda request: web.policy.is_public(request.scope))
                                 + login_routes(web) + enroll_routes(web)
                                 + static_routes() + [Route(HEALTHZ_PATH, healthz, methods=["GET"])]),
    )
    # Per-session and per-client limits on /mcp, inside the SDK's authentication (it sets scope["user"]).
    for route in app.router.routes:
        if getattr(route, "path", None) == MCP_PATH and hasattr(route, "app"):
            route.app = RateLimitedMcp(route.app)
    # add_middleware puts each one outside the last: the baseline headers wrap everything; then the Host
    # check; then the edge (browser and public-exposure refusals, the /mcp address limit, the body deadline);
    # then the kill switch.
    app.add_middleware(DisabledMiddleware, disabled=deps.disabled)
    app.add_middleware(EdgeMiddleware, policy=web.policy)
    app.add_middleware(HostGuardMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(SecurityHeadersMiddleware)

    sdk_lifespan = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(scope_app: Starlette) -> AsyncIterator[object]:
        try:
            async with sdk_lifespan(scope_app) as state:
                # One sync before serving, so a server the api confirms is on answers at once.
                try:
                    with anyio.fail_after(SYNC_AT_START_TIMEOUT_S):
                        await deps.sync.tick()
                except Exception as exc:
                    logger.warning("First MCP settings sync failed (%s); serving as disabled until one succeeds.",
                                   type(exc).__name__)
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(deps.watcher.run)
                    tasks.start_soon(deps.audit.flush_loop)
                    tasks.start_soon(deps.sync.run)
                    tasks.start_soon(_housekeeping_loop, deps)
                    try:
                        yield state
                    finally:
                        tasks.cancel_scope.cancel()
        finally:
            await deps.api.aclose()

    app.router.lifespan_context = lifespan
    return app


class _NotConfiguredMiddleware:
    """503 {"error": "not configured"} for every HTTP path but /healthz."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] != HEALTHZ_PATH:
            await JSONResponse({"error": "not configured"}, status_code=503)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def build_unconfigured_app(errors: list[str], *, sync: Optional[SettingsSync] = None,
                           api: Optional[ApiClient] = None) -> Starlette:
    """/healthz and 503 elsewhere; at startup, one log line per settings error (they never quote a value).

    With a sync (the api reachable with a service token), it reports the problems
    to the app's settings page and restarts itself once the settings saved there
    make a valid server.
    """
    problems = list(errors)

    @contextlib.asynccontextmanager
    async def lifespan(scope_app: Starlette) -> AsyncIterator[None]:
        for problem in problems:
            logger.error("Invalid MCP settings: %s", problem)
        logger.error("The MCP server is not configured: it answers /healthz and 503 everywhere else until the "
                     "settings above are fixed%s.", " in the app or the environment" if sync is not None
                     else " and the container is restarted")
        if sync is None:
            yield
            return
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(sync.run)
                try:
                    yield
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            if api is not None:
                await api.aclose()

    return Starlette(routes=[Route(HEALTHZ_PATH, healthz, methods=["GET"])],
                     middleware=[Middleware(_NotConfiguredMiddleware)], lifespan=lifespan)
