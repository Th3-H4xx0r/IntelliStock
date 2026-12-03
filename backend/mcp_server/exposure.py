"""Public exposure: which requests count as public, the client's address, and the live sign-in policy.

The sign-in address is the operator's choice (MCP_PUBLIC_BASE or the app's MCP settings). A host only a private
network reaches (config.host_is_private: loopback, a private or Tailscale address, a *.ts.net name) is "private";
anything else is "public". The operator can declare a private-looking host public (Tailscale Funnel serves a ts.net
name to the internet), never the reverse. A request that carries Tailscale's Tailscale-Funnel-Request header is
public whatever the setting, and so is one whose Host is not a private host (a public name added to
MCP_EXTRA_ALLOWED_HOSTS while the base is private: review finding P-2): both only ever make a request stricter.

On a public address:

- sign-in (/authorize, /login*, /enroll*), /token, /register and /mcp answer 503 until the operator has confirmed
  public exposure for this exact address in the app, with their password (public_confirmed_for);
- the second factor is a passkey with user verification; a TOTP code is accepted only while the operator has turned
  the TOTP fallback on;
- the client's address is read from the configured forwarding header, and only when the socket peer is one of the
  trusted proxies; otherwise it is the socket peer.

The policy arrives with every settings sync (the "policy" object of POST /internal/mcp/sync) and applies at once,
no restart. A value the app did not save falls back to this container's environment (MCP_EXPOSURE,
MCP_TRUSTED_PROXIES, MCP_CLIENT_IP_HEADER, MCP_TOTP_FALLBACK, MCP_SESSION_IDLE_DAYS, MCP_SESSION_MAX_DAYS), then to
the default. The confirmation never comes from the environment: an API that sends no policy (older than this
container) leaves a public address unconfirmed, so it fails closed.
"""
import contextvars
import ipaddress
import logging
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from mcp_server.config import (
    CLIENT_IP_HEADERS,
    EXPOSURES,
    SECONDS_PER_DAY,
    SESSION_IDLE_DAYS_DEFAULT,
    SESSION_MAX_DAYS_DEFAULT,
    Settings,
    exposure_of,
    host_is_private,
    parse_trusted_proxies,
    valid_session_days,
)

FUNNEL_HEADER = b"tailscale-funnel-request"
# The client address of the request being served, set by edge.EdgeMiddleware, so code the SDK calls without the
# request (OAuthProvider.authorize) can still cap work per address.
REQUEST_CLIENT_IP: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("mcp_client_ip", default=None)
_TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
MAX_FORWARDED_HOPS = 20  # an X-Forwarded-For longer than this is read only from its right end

logger = logging.getLogger(__name__)

Network = Any  # ipaddress.IPv4Network | ipaddress.IPv6Network


def _parse_ip(text: Any) -> Optional[Any]:
    """The address in text (an IPv4-mapped IPv6 address as IPv4), or None for anything that is not one."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if text.startswith("[") and "]" in text:  # "[2001:db8::1]:443"
        text = text[1:text.index("]")]
    elif text.count(":") == 1 and "." in text:  # "203.0.113.9:51000"
        text = text.split(":", 1)[0]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _in_networks(address: Any, networks: Sequence[Network]) -> bool:
    return any(address.version == network.version and address in network for network in networks)


def _header_values(scope: Mapping[str, Any], name: bytes) -> List[str]:
    return [value.decode("latin-1") for key, value in scope.get("headers") or () if key.lower() == name]


def client_ip(scope: Mapping[str, Any], trusted: Sequence[Network], header: Optional[str]) -> Optional[str]:
    """The client's address for an ASGI scope.

    The socket peer, unless it is a trusted proxy and header names where that proxy puts the client:
    x-forwarded-for is walked from the right, past every trusted hop, to the first address no trusted proxy
    holds (an entry that is not an address stops the walk at the last trusted hop); cf-connecting-ip and
    x-real-ip must appear exactly once and hold one address. Anything malformed falls back to the peer, so a
    spoofed header from an untrusted peer, or a garbled one, never names another client.
    """
    peer = scope.get("client")
    peer_ip = _parse_ip(peer[0]) if isinstance(peer, (tuple, list)) and peer else None
    if peer_ip is None:
        return None
    if not header or header not in CLIENT_IP_HEADERS or not _in_networks(peer_ip, trusted):
        return str(peer_ip)
    values = _header_values(scope, header.encode("ascii"))
    if header == "x-forwarded-for":
        hops = [hop.strip() for value in values for hop in value.split(",")]
        current = peer_ip
        for hop in reversed(hops[-MAX_FORWARDED_HOPS:]):
            address = _parse_ip(hop)
            if address is None:
                break
            current = address
            if not _in_networks(address, trusted):
                return str(address)
        return str(current)
    if len(values) != 1:
        return str(peer_ip)
    address = _parse_ip(values[0])
    return str(address) if address is not None else str(peer_ip)


def limit_key(ip: Optional[str]) -> Optional[str]:
    """What per-address limits count by: an IPv4 address itself, an IPv6 address's /64 (a host gets a whole /64,
    so counting single IPv6 addresses would let one client rotate past every limit). None for no address."""
    address = _parse_ip(ip) if ip else None
    if address is None:
        return None
    return str(address) if address.version == 4 else network_of(str(address))


def request_host(scope: Mapping[str, Any]) -> Optional[str]:
    """The request's Host without its port, lower-cased; None when absent or repeated."""
    values = _header_values(scope, b"host")
    if len(values) != 1:
        return None
    host = values[0].strip().lower()
    if host.startswith("["):
        host = host[1:host.index("]")] if "]" in host else ""
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host or None


def _host_reads_public(host: Optional[str]) -> bool:
    """A Host the internet could have sent: not a private host, and not a single-label name (mcp, localhost)."""
    if host is None or host_is_private(host):
        return False
    return "." in host or ":" in host


def network_of(ip: Optional[str]) -> Optional[str]:
    """The /24 (IPv4) or /64 (IPv6) an address belongs to, as text; None for no address."""
    address = _parse_ip(ip) if ip else None
    if address is None:
        return None
    prefix = 24 if address.version == 4 else 64
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


def _env_proxies(text: Optional[str]) -> Tuple[Network, ...]:
    items = [item.strip() for item in (text or "").split(",") if item.strip()]
    parsed = parse_trusted_proxies(items)
    if parsed is None:
        logger.warning("MCP_TRUSTED_PROXIES has an entry that is not an IP network (or is 0.0.0.0/0); "
                       "no proxy is trusted.")
        return ()
    return parsed


def _env_days(text: Optional[str], default: int) -> int:
    try:
        value = int((text or "").strip())
    except ValueError:
        return default
    return value if valid_session_days(value) else default


class ExposurePolicy:
    """The live public-exposure policy of one server; see the module docstring."""

    def __init__(self, settings: Settings, env: Optional[Mapping[str, str]] = None) -> None:
        env = env or {}
        self._public_base = settings.public_base
        declared = (env.get("MCP_EXPOSURE") or "auto").strip().lower()
        self._env = {
            "exposure": declared if declared in EXPOSURES else "auto",
            "trusted_proxies": _env_proxies(env.get("MCP_TRUSTED_PROXIES")),
            "client_ip_header": ((env.get("MCP_CLIENT_IP_HEADER") or "").strip().lower() or None),
            "totp_fallback": (env.get("MCP_TOTP_FALLBACK") or "").strip().lower() in _TRUE_WORDS,
            "session_idle_days": _env_days(env.get("MCP_SESSION_IDLE_DAYS"), SESSION_IDLE_DAYS_DEFAULT),
            "session_max_days": _env_days(env.get("MCP_SESSION_MAX_DAYS"), SESSION_MAX_DAYS_DEFAULT),
        }
        if self._env["client_ip_header"] not in (None, *CLIENT_IP_HEADERS):
            logger.warning("MCP_CLIENT_IP_HEADER must be one of %s; the socket peer is used.",
                           ", ".join(CLIENT_IP_HEADERS))
            self._env["client_ip_header"] = None
        self._app: dict = {}
        self._confirmed_for: Optional[str] = None
        self.received = False

    # --- reading ----------------------------------------------------------------------------------

    def _get(self, name: str) -> Any:
        return self._app[name] if name in self._app else self._env[name]

    @property
    def declared(self) -> str:
        return self._get("exposure")

    @property
    def exposure(self) -> str:
        """"public" or "private" for this server's address and the operator's declaration."""
        return exposure_of(self._public_base, self.declared)

    @property
    def confirmed(self) -> bool:
        """True when the operator confirmed public exposure for exactly this server's address."""
        return self._confirmed_for is not None and self._confirmed_for == self._public_base

    @property
    def trusted_proxies(self) -> Tuple[Network, ...]:
        return self._get("trusted_proxies")

    @property
    def client_ip_header(self) -> Optional[str]:
        return self._get("client_ip_header")

    @property
    def totp_fallback(self) -> bool:
        return bool(self._get("totp_fallback"))

    def lifetimes(self) -> Tuple[int, int]:
        """(idle, absolute) session lifetimes in seconds; the idle one never longer than the absolute one."""
        max_s = self._get("session_max_days") * SECONDS_PER_DAY
        return min(self._get("session_idle_days") * SECONDS_PER_DAY, max_s), max_s

    def is_public(self, scope: Optional[Mapping[str, Any]] = None) -> bool:
        """True for a public address, for any request Tailscale Funnel delivered, and for any request whose Host is
        a public name (an extra allowed host): a private base never makes a public name private."""
        if self.exposure == "public":
            return True
        if scope is None:
            return False
        return bool(_header_values(scope, FUNNEL_HEADER)) or _host_reads_public(request_host(scope))

    def signin_blocked(self, scope: Optional[Mapping[str, Any]] = None) -> bool:
        """True while a public request meets an address the operator has not confirmed for public exposure."""
        return self.is_public(scope) and not self.confirmed

    def totp_allowed(self, scope: Optional[Mapping[str, Any]] = None) -> bool:
        """TOTP as a second factor: always on a private address; on a public one only with the fallback on."""
        return not self.is_public(scope) or self.totp_fallback

    def client_ip(self, scope: Mapping[str, Any]) -> Optional[str]:
        return client_ip(scope, self.trusted_proxies, self.client_ip_header)

    def report(self) -> dict:
        """What the app shows: the exposure in force and whether this server holds the confirmation."""
        idle_s, max_s = self.lifetimes()
        return {"exposure": self.exposure, "public_confirmed": self.confirmed, "policy_received": self.received,
                "trusted_proxies": [str(network) for network in self.trusted_proxies],
                "client_ip_header": self.client_ip_header, "totp_fallback": self.totp_fallback,
                "session_idle_s": idle_s, "session_max_s": max_s}

    # --- the app's settings -----------------------------------------------------------------------

    def update(self, payload: Any) -> List[str]:
        """Take the sync answer's "policy" object; the problems found (a bad value keeps its fallback).

        A missing or malformed payload clears the app's values and the confirmation (fail closed).
        """
        problems: List[str] = []
        app: dict = {}
        confirmed_for = None
        if isinstance(payload, Mapping):
            exposure = payload.get("exposure")
            if exposure in EXPOSURES:
                app["exposure"] = exposure
            elif exposure is not None:
                problems.append("exposure")
            proxies = payload.get("trusted_proxies")
            if proxies is not None:
                parsed = parse_trusted_proxies(proxies)
                if parsed is None:
                    problems.append("trusted_proxies")
                else:
                    app["trusted_proxies"] = parsed
            header = payload.get("client_ip_header")
            if header in CLIENT_IP_HEADERS:
                app["client_ip_header"] = header
            elif header == "none":
                app["client_ip_header"] = None
            elif header is not None:
                problems.append("client_ip_header")
            if isinstance(payload.get("totp_fallback"), bool):
                app["totp_fallback"] = payload["totp_fallback"]
            for name in ("session_idle_days", "session_max_days"):
                if valid_session_days(payload.get(name)):
                    app[name] = payload[name]
                elif payload.get(name) is not None:
                    problems.append(name)
            if isinstance(payload.get("public_confirmed_for"), str):
                confirmed_for = payload["public_confirmed_for"]
            self.received = True
        else:
            self.received = False
        self._app = app
        self._confirmed_for = confirmed_for
        return problems
