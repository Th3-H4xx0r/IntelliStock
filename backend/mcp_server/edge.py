"""The edge of the service: what every request meets before the app, for an address the internet can reach.

EdgeMiddleware runs outside everything else (app.build_app adds it last):

- Baseline headers on every response that does not set its own: Strict-Transport-Security (a year), nosniff,
  X-Frame-Options DENY, Referrer-Policy no-referrer, Cross-Origin-Opener-Policy and -Resource-Policy same-origin,
  X-Robots-Tag noindex, a Permissions-Policy that turns off what the pages never use, a CSP of default-src
  'none' (the sign-in pages send their own, stricter one with script-src 'self'), and Cache-Control no-store.
- /robots.txt disallows everything; nothing here is for an index.
- Machine endpoints refuse browsers: /mcp, /token and /register answer 403 to any request with an Origin header
  (native MCP clients and Jarvis send none; a page in a browser always does on a cross-origin POST). The MCP
  spec asks a server to refuse an invalid Origin; here every Origin is invalid.
- Public exposure not confirmed: on a public request (exposure.ExposurePolicy.is_public) to sign-in, token,
  registration or /mcp paths, 503 until the operator confirms this address in the app with their password.
- A request body must arrive whole within BODY_DEADLINE_S (SIGNIN_BODY_DEADLINE_S on the sign-in paths, whose
  forms are tiny) and within MAX_BODY_BYTES (408 / 413), read before the app sees it, so a slow or endless body
  cannot hold a handler; and one client address may have at most MAX_BODY_READS_PER_ADDRESS bodies arriving at
  once (429), so a few slow uploads cannot fill uvicorn's connection slots (review finding P-1). Slow headers
  (slowloris) are the reverse proxy's to cut: the container publishes 8090 on 127.0.0.1 and mcp_net only, so
  nothing else reaches it.
- Per-address rate limits in this process, keyed by exposure.limit_key (an IPv6 client by its /64): /mcp (every
  request, signed in or not), the sign-in paths, and /authorize on its own, which stores a sign-in transaction
  (review finding A-3). Once the SDK has verified the bearer token, /mcp is limited per session and per OAuth
  client too (RateLimitedMcp). The API's caps (calls and writes per minute, cost routes and approvals per day)
  apply on top, across all clients. A request with no client address (no socket peer: an in-process test client)
  is limited on /mcp only.
- exposure.REQUEST_CLIENT_IP holds the client address while the request runs.
"""
import asyncio
import math
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mcp_server.exposure import REQUEST_CLIENT_IP, ExposurePolicy, limit_key

HSTS = "max-age=31536000; includeSubDomains"
BASELINE_HEADERS: Tuple[Tuple[bytes, bytes], ...] = (
    (b"strict-transport-security", HSTS.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"x-robots-tag", b"noindex, nofollow"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"),
    (b"cache-control", b"no-store"),
)
ROBOTS_TXT = "User-agent: *\nDisallow: /\n"
MACHINE_PATHS = ("/mcp", "/token", "/register")
# Refused on a public request until the operator confirms public exposure for this address.
GATED_PATHS = ("/mcp", "/authorize", "/token", "/register", "/login", "/enroll")
SIGNIN_PATHS = ("/authorize", "/token", "/register", "/login", "/enroll")
BODY_DEADLINE_S = 15.0
SIGNIN_BODY_DEADLINE_S = 5.0
MAX_BODY_BYTES = 1_048_576
MAX_BODY_READS_PER_ADDRESS = 8
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# /mcp requests per minute: per client address, then per session and per OAuth client once signed in.
MCP_PER_IP_PER_MIN = 300
MCP_PER_SESSION_PER_MIN = 120
MCP_PER_CLIENT_PER_MIN = 600
# Sign-in requests per minute per client address, and /authorize (which stores a transaction) on its own.
SIGNIN_PER_IP_PER_MIN = 60
AUTHORIZE_PER_IP_PER_MIN = 10
MAX_TRACKED_KEYS = 10_000


def _under(path: str, prefixes: Iterable[str]) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)


class RateLimiter:
    """Fixed-window counters per key, in memory (the server is one process); the oldest keys go past a bound."""

    def __init__(self, per_window: int, *, window_s: float = 60.0, clock: Callable[[], float] = time.monotonic,
                 max_keys: int = MAX_TRACKED_KEYS) -> None:
        self._per_window = per_window
        self._window_s = window_s
        self._clock = clock
        self._max_keys = max_keys
        self._counts: "OrderedDict[str, list]" = OrderedDict()

    def hit(self, key: str) -> Optional[int]:
        """Count one request; None while under the limit, else the whole seconds until the window ends."""
        now = self._clock()
        entry = self._counts.get(key)
        if entry is None or now - entry[0] >= self._window_s:
            entry = [now, 0]
            self._counts[key] = entry
        self._counts.move_to_end(key)
        while len(self._counts) > self._max_keys:
            self._counts.popitem(last=False)
        entry[1] += 1
        if entry[1] > self._per_window:
            return max(1, math.ceil(self._window_s - (now - entry[0])))
        return None


def _too_many(retry_after: int) -> JSONResponse:
    return JSONResponse({"error": "rate_limited", "error_description": "too many requests"}, status_code=429,
                        headers={"Retry-After": str(retry_after)})


class _BodyTooSlow(Exception):
    pass


class _BodyTooLarge(Exception):
    pass


class _ClientGone(Exception):
    pass


async def _read_body(receive: Receive, *, deadline_s: float, limit: int) -> bytes:
    body = bytearray()
    loop = asyncio.get_running_loop()
    ends = loop.time() + deadline_s
    while True:
        left = ends - loop.time()
        if left <= 0:
            raise _BodyTooSlow()
        try:
            message = await asyncio.wait_for(receive(), timeout=left)
        except asyncio.TimeoutError:
            raise _BodyTooSlow() from None
        if message["type"] == "http.disconnect":
            raise _ClientGone()
        body += message.get("body", b"")
        if len(body) > limit:
            raise _BodyTooLarge()
        if not message.get("more_body", False):
            return bytes(body)


def _replay(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replayed() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replayed


class SecurityHeadersMiddleware:
    """The baseline headers on every response that does not set its own, and /robots.txt; the outermost layer."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                headers.extend(item for item in BASELINE_HEADERS if item[0] not in present)
                message = {**message, "headers": headers}
            await send(message)

        if scope.get("path") == "/robots.txt":
            await PlainTextResponse(ROBOTS_TXT)(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)


class EdgeMiddleware:
    """Browser refusal on machine endpoints, the public-exposure gate, the /mcp address limit and the body
    deadline; inside the Host check (app.build_app). See the module docstring."""

    def __init__(self, app: ASGIApp, *, policy: ExposurePolicy, body_deadline_s: float = BODY_DEADLINE_S,
                 signin_body_deadline_s: float = SIGNIN_BODY_DEADLINE_S, max_body_bytes: int = MAX_BODY_BYTES,
                 mcp_per_ip: Optional[RateLimiter] = None, signin_per_ip: Optional[RateLimiter] = None,
                 authorize_per_ip: Optional[RateLimiter] = None,
                 max_body_reads: int = MAX_BODY_READS_PER_ADDRESS) -> None:
        self.app = app
        self._policy = policy
        self._deadline_s = body_deadline_s
        self._signin_deadline_s = min(signin_body_deadline_s, body_deadline_s)
        self._max_body = max_body_bytes
        self._mcp_per_ip = mcp_per_ip or RateLimiter(MCP_PER_IP_PER_MIN)
        self._signin_per_ip = signin_per_ip or RateLimiter(SIGNIN_PER_IP_PER_MIN)
        self._authorize_per_ip = authorize_per_ip or RateLimiter(AUTHORIZE_PER_IP_PER_MIN)
        self._max_body_reads = max_body_reads
        self._reading: Dict[str, int] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ip = self._policy.client_ip(scope)
        token = REQUEST_CLIENT_IP.set(ip)
        try:
            await self._handle(scope, receive, send, ip)
        finally:
            REQUEST_CLIENT_IP.reset(token)

    def _limited(self, path: str, key: Optional[str]) -> Optional[int]:
        """Seconds to wait when a per-address limit refuses this request; None to go on."""
        if _under(path, ("/mcp",)):
            return self._mcp_per_ip.hit("ip:" + (key or "-"))
        if key is None or not _under(path, SIGNIN_PATHS):
            return None
        wait = self._signin_per_ip.hit("ip:" + key)
        if wait is None and _under(path, ("/authorize",)):
            wait = self._authorize_per_ip.hit("ip:" + key)
        return wait

    async def _handle(self, scope: Scope, receive: Receive, send: Send, ip: Optional[str]) -> None:
        send_with_headers = send
        path = scope.get("path") or ""
        headers = Headers(scope=scope)
        key = limit_key(ip)
        if _under(path, MACHINE_PATHS) and "origin" in headers:
            await JSONResponse({"error": "forbidden", "error_description": "browser requests are not accepted"},
                               status_code=403)(scope, receive, send_with_headers)
            return
        if _under(path, GATED_PATHS) and self._policy.signin_blocked(scope):
            await JSONResponse({"error": "temporarily_unavailable",
                                "error_description": "public sign-in is not confirmed for this address"},
                               status_code=503, headers={"Retry-After": "300"})(scope, receive, send_with_headers)
            return
        wait = self._limited(path, key)
        if wait is not None:
            await _too_many(wait)(scope, receive, send_with_headers)
            return
        if scope.get("method") in _BODY_METHODS:
            reading = "ip:" + (key or "-")
            if key is not None and self._reading.get(reading, 0) >= self._max_body_reads:
                await _too_many(1)(scope, receive, send_with_headers)
                return
            deadline = self._signin_deadline_s if _under(path, SIGNIN_PATHS) else self._deadline_s
            self._reading[reading] = self._reading.get(reading, 0) + 1
            try:
                body = await _read_body(receive, deadline_s=deadline, limit=self._max_body)
            except _BodyTooSlow:
                await JSONResponse({"error": "request_timeout"}, status_code=408,
                                   headers={"Connection": "close"})(scope, receive, send_with_headers)
                return
            except _BodyTooLarge:
                await JSONResponse({"error": "payload_too_large"}, status_code=413,
                                   headers={"Connection": "close"})(scope, receive, send_with_headers)
                return
            except _ClientGone:
                return
            finally:
                left = self._reading.get(reading, 1) - 1
                if left > 0:
                    self._reading[reading] = left
                else:
                    self._reading.pop(reading, None)
            receive = _replay(body, receive)
        await self.app(scope, receive, send_with_headers)


class RateLimitedMcp:
    """/mcp behind per-session and per-client limits, read from the token the SDK verified (scope["user"])."""

    def __init__(self, app: ASGIApp, *, per_session: Optional[RateLimiter] = None,
                 per_client: Optional[RateLimiter] = None) -> None:
        self.app = app
        self._per_session = per_session or RateLimiter(MCP_PER_SESSION_PER_MIN)
        self._per_client = per_client or RateLimiter(MCP_PER_CLIENT_PER_MIN)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = getattr(scope.get("user"), "access_token", None)
        if scope["type"] == "http" and token is not None:
            claims: Dict[str, Any] = getattr(token, "claims", None) or {}
            sid = claims.get("sid")
            wait = None
            if isinstance(sid, str):
                wait = self._per_session.hit("sid:" + sid)
            if wait is None and isinstance(getattr(token, "client_id", None), str):
                wait = self._per_client.hit("client:" + token.client_id)
            if wait is not None:
                await _too_many(wait)(scope, receive, send)
                return
        await self.app(scope, receive, send)
