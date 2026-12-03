"""Settings read from the environment, validated in one pass, and the service's fixed limits.

load_settings() checks every variable and reports every problem at once, so the
operator fixes the whole .env in one go. Messages name the variable and the rule
it broke; they never repeat a value, because several of these values are secrets
and a URL can carry credentials.
"""
import base64
import binascii
import hashlib
import ipaddress
import json
import math
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence
from urllib.parse import urlsplit

ACCESS_TOKEN_TTL_S = 900
REFRESH_ABS_LIFETIME_S = 2_592_000
REFRESH_REUSE_GRACE_S = 120
AUTH_CODE_TTL_S = 120
LOGIN_TXN_TTL_S = 600
ENROLL_TTL_S = 600
RESULT_CAP_BYTES = 102_400
ERROR_DETAIL_MAX_CHARS = 500
SCOPE = "mcp"
CLIENT_HEADER_VALUE = "jarvis"
API_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_DIRECT_TOOLS = 40
PORT = 8090

DB_FILENAME = "mcp_auth.sqlite3"
MASTER_KEY_BYTES = 32
SERVICE_TOKEN_MIN_BYTES = 32
# uvicorn's names, without "trace": at that level uvicorn logs every request's query string (the tokens in
# /enroll?t= and /login?txn=), which is the reason __main__ keeps the access log off.
LOG_LEVELS = ("critical", "error", "warning", "info", "debug")

_DEFAULTS = {
    "MCP_API_BASE": "http://api:8012",
    "MCP_DATA_DIR": "/data",
    "MCP_JARVIS_CLIENT_ID": "jarvis",
    "MCP_LOG_LEVEL": "info",
    "MCP_API_TIMEOUT_S": "60",
    "MCP_SCHEMA_POLL_S": "60",
}

# Jarvis's loopback callback (RFC 8252 section 7.3): the IPv4 literal, a fixed port, one path.
_REDIRECT_URI = re.compile(r"http://127\.0\.0\.1:([1-9]\d{1,4})/callback")
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOSTNAME = re.compile(_LABEL + r"(?:\." + _LABEL + r")*")
# A Host header value as the server compares it: lowercase host or [IPv6], optional port.
_HOST_PORT = re.compile(r"(?P<host>" + _HOSTNAME.pattern + r"|\[[0-9a-f:.]+\])(?::(?P<port>[1-9][0-9]{0,4}))?")
_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
# A registry client's id also starts with a letter or digit, so it is never "." or ".." in a URL path.
_REGISTRY_CLIENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# A registry client's redirect URI as registered: http(s), a lowercase host or [::1], an optional port and a
# path of unreserved characters; no query, fragment or credentials (canonical_redirect_uri).
_CLIENT_REDIRECT = re.compile(
    r"(?P<scheme>https?)://(?P<host>\[::1\]|" + _HOSTNAME.pattern + r")(?::(?P<port>[1-9][0-9]{0,4}))?"
    r"(?P<path>/[A-Za-z0-9._~/-]*)"
)
_VISIBLE_ASCII = re.compile(r"[\x21-\x7e]+")
_DEFAULT_PORTS = {"https": 443, "http": 80}


@dataclass(frozen=True)
class Settings:
    public_base: str
    rp_id: str
    api_base: str
    service_token: str = field(repr=False)
    data_dir: str
    jarvis_client_id: str
    # The legacy built-in client's exact callback (MCP_JARVIS_REDIRECT_URI); None when none is set. Once the app's
    # client registry holds every client (a sync's "registry_only"), the built-in client is no longer used.
    jarvis_redirect_uri: Optional[str]
    master_key: bytes = field(repr=False)
    extra_allowed_hosts: tuple[str, ...]
    log_level: str
    api_timeout_s: float
    schema_poll_s: float

    @property
    def issuer(self) -> str:
        """Byte-identical to MCP_PUBLIC_BASE: the SDK client compares the issuer exactly."""
        return self.public_base

    @property
    def resource_url(self) -> str:
        """The canonical /mcp URL: the access token audience and the required RFC 8707 resource."""
        return self.public_base + "/mcp"

    @property
    def public_origin(self) -> str:
        parts = urlsplit(self.public_base)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def allowed_hosts(self) -> tuple[str, ...]:
        """Host header values the server answers: the public base's netloc, then the extras."""
        return tuple(dict.fromkeys((urlsplit(self.public_base).netloc,) + self.extra_allowed_hosts))

    @property
    def redirect_origin(self) -> Optional[str]:
        """The legacy built-in client's callback origin, or None without one."""
        if not self.jarvis_redirect_uri:
            return None
        parts = urlsplit(self.jarvis_redirect_uri)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def db_path(self) -> str:
        return os.path.join(self.data_dir, DB_FILENAME)

    @property
    def signin_fingerprint(self) -> str:
        """signin_fingerprint() of this server's sign-in settings (see that function)."""
        return signin_fingerprint(self.public_base, self.rp_id, self.jarvis_client_id, self.jarvis_redirect_uri,
                                  self.extra_allowed_hosts)


class SettingsError(ValueError):
    """Every problem load_settings found, one message per entry in errors."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("invalid MCP settings: " + "; ".join(self.errors))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _is_loopback_ip(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _valid_host_port(value: str) -> bool:
    match = _HOST_PORT.fullmatch(value)
    return match is not None and (match.group("port") is None or int(match.group("port")) <= 65535)


def _public_base(value: str) -> Optional[str]:
    """The hostname of a valid public base URL, or None."""
    try:
        parts = urlsplit(value)
        if not _valid_host_port(parts.netloc) or value != f"{parts.scheme}://{parts.netloc}":
            return None  # catches path, query, fragment, userinfo, uppercase scheme or host, empty port
        host = parts.hostname or ""
        port = parts.port
    except ValueError:  # urlsplit and .hostname raise it for a malformed [bracketed] host
        return None
    if port == _DEFAULT_PORTS.get(parts.scheme):
        return None  # a browser leaves the default port out of Origin, which must equal this value's origin
    if parts.scheme == "https" or (parts.scheme == "http" and _is_loopback_ip(host)):
        return host
    return None


def _api_base(value: str) -> Optional[str]:
    """The normalised API base (no trailing slash), or None."""
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
            return None
    except ValueError:  # urlsplit and .hostname raise it for a malformed [bracketed] host
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment or value.endswith(("?", "#")):
        return None
    try:
        parts.port
    except ValueError:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _decode_key(value: str) -> Optional[bytes]:
    """Standard or URL-safe base64, padding optional; None when it is neither."""
    text = value
    if "-" in text or "_" in text:
        if "+" in text or "/" in text:
            return None
        text = text.translate(str.maketrans("-_", "+/"))
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None


def _positive_seconds(raw: str) -> Optional[float]:
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


# --- the sign-in rules, public so the API validates the app's settings with the very same code -----------------
# (backend/mcp_settings.py imports these; this module imports only the standard library).


def public_base_host(value: str) -> Optional[str]:
    """The host of a valid MCP_PUBLIC_BASE value, or None when the value breaks a rule."""
    return _public_base(value)


def rp_id_problem(rp_id: str, host: Optional[str]) -> Optional[str]:
    """None when rp_id is a valid passkey RP ID for host, else which rule it breaks ("format" or "host")."""
    if not (_HOSTNAME.fullmatch(rp_id) or _is_ip(rp_id)):
        return "format"
    if host is not None and rp_id != host and (_is_ip(host) or not host.endswith("." + rp_id)):
        return "host"
    return None


def derive_rp_id(host: str, preferred: Optional[str] = None) -> str:
    """The RP ID for a public base's host: preferred when it is still valid for host, else the host itself.

    A configured MCP_RP_ID that names the host or a parent domain of it keeps
    working when the same public address is saved again, so passkeys stay valid.
    """
    if preferred and rp_id_problem(preferred, host) is None:
        return preferred
    return host


def valid_client_id(value: str) -> bool:
    return _CLIENT_ID.fullmatch(value) is not None


def redirect_port(uri: str) -> Optional[int]:
    """The port of a valid Jarvis redirect URI (http://127.0.0.1:<port>/callback), or None."""
    match = _REDIRECT_URI.fullmatch(uri)
    if match is None or int(match.group(1)) > 65535:
        return None
    return int(match.group(1))


def redirect_uri_for(port: int) -> str:
    """The Jarvis redirect URI for a callback port; ValueError when no valid URI has that port."""
    uri = f"http://127.0.0.1:{port}/callback"
    if isinstance(port, bool) or not isinstance(port, int) or redirect_port(uri) != port:
        raise ValueError("callback port must be an integer from 10 to 65535")
    return uri


# --- the client registry's rules (mcp_server.clients and backend/mcp_settings.py both apply these) ----------

MAX_CLIENT_NAME_CHARS = 80
MAX_REDIRECT_URIS = 5
MAX_REDIRECT_URI_CHARS = 512
# RFC 8252 section 7.3: the loopback hosts a native app's redirect may name; "[::1]" as written in a URI.
LOOPBACK_REDIRECT_HOSTS = ("127.0.0.1", "[::1]", "localhost")


def valid_registry_client_id(value: object) -> bool:
    """True for a registry client's id: 1-64 of A-Z a-z 0-9 . _ -, starting with a letter or digit."""
    return isinstance(value, str) and _REGISTRY_CLIENT_ID.fullmatch(value) is not None


def clean_client_name(value: object) -> Optional[str]:
    """A client's display name, trimmed, or None when it is empty, too long or holds a control character."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or len(name) > MAX_CLIENT_NAME_CHARS:
        return None
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        return None
    return name


def canonical_redirect_uri(value: object) -> Optional[str]:
    """The registered form of a registry client's redirect URI, or None when it breaks a rule.

    Either a loopback URI, http on 127.0.0.1, [::1] or localhost with an optional
    port, or an https URI; always with a path of A-Z a-z 0-9 . _ ~ / - and no
    "." or ".." segment, query, fragment or credentials. Scheme and host are
    lowercased and a default port dropped, which is the form the SDK's URL parser
    gives a request's redirect_uri, so redirect_matches compares like with like.
    """
    if not isinstance(value, str) or len(value) > MAX_REDIRECT_URI_CHARS:
        return None
    text = value.strip()
    scheme, sep, rest = text.partition("://")
    if not sep:
        return None
    authority, slash, path = rest.partition("/")
    match = _CLIENT_REDIRECT.fullmatch(f"{scheme.lower()}://{authority.lower()}{slash}{path}")
    if match is None:
        return None
    scheme, host, port, path = match.group("scheme", "host", "port", "path")
    if any(segment in (".", "..") for segment in path.split("/")):
        return None
    if port is not None:
        if int(port) > 65535:
            return None
        if int(port) == _DEFAULT_PORTS[scheme]:
            port = None  # the SDK's URL parser drops a default port from a request's redirect_uri as well
    if scheme == "http" and host not in LOOPBACK_REDIRECT_HOSTS:
        return None
    return f"{scheme}://{host}{'' if port is None else ':' + port}{path}"


def redirect_is_loopback(uri: str) -> bool:
    """True for a canonical loopback redirect URI (http on 127.0.0.1, [::1] or localhost)."""
    match = _CLIENT_REDIRECT.fullmatch(uri or "")
    return match is not None and match.group("scheme") == "http" and match.group("host") in LOOPBACK_REDIRECT_HOSTS


def redirect_port_of(uri: str) -> Optional[int]:
    """The port a canonical redirect URI names, or None when it names none."""
    match = _CLIENT_REDIRECT.fullmatch(uri or "")
    return None if match is None or match.group("port") is None else int(match.group("port"))


def redirect_matches(registered: str, requested: str) -> bool:
    """Whether a request's redirect_uri may use a registry client's registered one (RFC 8252 sections 7.3, 8.4).

    requested is the URI as the SDK's parser normalised it. An https registration
    matches only itself. A loopback registration matches the same scheme, host and
    path on any port; a different host (localhost is not 127.0.0.1), path, a
    query, a fragment or credentials never match.
    """
    if not isinstance(requested, str) or canonical_redirect_uri(registered) != registered:
        return False
    if requested == registered:
        return True
    if not redirect_is_loopback(registered):
        return False
    ours, theirs = _CLIENT_REDIRECT.fullmatch(registered), _CLIENT_REDIRECT.fullmatch(requested)
    if theirs is None or (theirs.group("port") is not None and int(theirs.group("port")) > 65535):
        return False
    return ours.group("scheme", "host", "path") == theirs.group("scheme", "host", "path")


def valid_master_key(value: str) -> bool:
    """True for an MCP_TOTP_ENC_KEY value: base64 (standard or URL-safe) of exactly 32 bytes."""
    key = _decode_key(value.strip())
    return key is not None and len(key) == MASTER_KEY_BYTES


def valid_service_token(value: str) -> bool:
    """True for an MCP_SERVICE_TOKEN value: visible ASCII, no whitespace, at least 32 bytes."""
    return bool(_VISIBLE_ASCII.fullmatch(value)) and len(value.encode("ascii")) >= SERVICE_TOKEN_MIN_BYTES


def valid_extra_host(value: str) -> bool:
    """True for a lowercase host[:port] value MCP_EXTRA_ALLOWED_HOSTS accepts."""
    return _valid_host_port(value)


def signin_fingerprint(public_base: str, rp_id: str, client_id: str, redirect_uri: Optional[str],
                       extra_hosts: Sequence[str]) -> str:
    """sha256 hex over the settings a running server is built from; equal fingerprints, same server."""
    payload = json.dumps([public_base, rp_id, client_id, redirect_uri, list(extra_hosts)], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# --- public exposure (the operator's choice of address, and what it requires) -------------------------------
# A host that only a private network reaches: loopback, a private or Tailscale (CGNAT 100.64.0.0/10, ULA) IP
# literal, or a name under one of these suffixes. Anything else is public. A private-looking name can still be
# public (Tailscale Funnel serves a ts.net name to the internet), so the operator can declare "public"; a
# public-looking name can never be declared private.
# .test, .example and .invalid are reserved (RFC 6761): no public DNS ever answers for them.
PRIVATE_HOST_SUFFIXES = (".ts.net", ".local", ".internal", ".lan", ".home.arpa", ".localhost", ".test", ".example",
                         ".invalid")
EXPOSURES = ("auto", "public", "private")
_TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")

# The header a trusted reverse proxy puts the client's address in. Read only when the socket peer is inside
# MCP_TRUSTED_PROXIES; never from anyone else.
CLIENT_IP_HEADERS = ("x-forwarded-for", "cf-connecting-ip", "x-real-ip")
MAX_TRUSTED_PROXIES = 20

# What a signed-in client may do through the gate: read only; read, write and paper trading; or everything,
# with the phone approval for real money and irreversible actions (the gate holds those whatever the tier).
CLIENT_TIERS = ("read", "paper", "full")
TIER_RANK = {"read": 0, "paper": 1, "full": 2}

# Session lifetimes (refresh families), in days: idle = no refresh for that long ends the session; max = the
# absolute life from sign-in, which rotation never extends.
SESSION_IDLE_DAYS_DEFAULT = 14
SESSION_MAX_DAYS_DEFAULT = 30
SESSION_DAYS_MAX = 90
SECONDS_PER_DAY = 86_400


def host_is_private(host: Optional[str]) -> bool:
    """True for a host only a private network can reach (see PRIVATE_HOST_SUFFIXES); False for anything else."""
    if not isinstance(host, str) or not host:
        return False
    text = host.strip("[]").lower()
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return text == "localhost" or text.endswith(PRIVATE_HOST_SUFFIXES)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return (address.is_loopback or address.is_private or address.is_link_local
            or (isinstance(address, ipaddress.IPv4Address) and address in _TAILSCALE_V4))


def exposure_of(public_base: Optional[str], declared: Optional[str] = None) -> str:
    """"public" or "private" for a public base URL and the operator's declaration (auto, public or private).

    "private" holds only for a private-looking host (host_is_private); a declaration of "private" for any other
    host is ignored, and anything that is not a valid public base reads "public" (fail closed).
    """
    host = public_base_host(public_base) if isinstance(public_base, str) else None
    if host is None or declared == "public":
        return "public"
    return "private" if host_is_private(host) else "public"


MIN_PROXY_PREFIX = {4: 8, 6: 16}


def parse_trusted_proxies(values: object) -> Optional[tuple]:
    """The trusted-proxy networks for a list of IPs or CIDRs, or None when any entry breaks a rule.

    An entry must parse as an IP network with host bits clear. A network shorter than MIN_PROXY_PREFIX (/8 for
    IPv4, /16 for IPv6) is refused unless it is wholly private (fc00::/7 passes, 0.0.0.0/1 does not), since two
    halves of the internet would trust a forwarded address from anyone (review finding P-6). At most
    MAX_TRUSTED_PROXIES.
    """
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)) or len(values) > MAX_TRUSTED_PROXIES:
        return None
    out = []
    for item in values:
        if not isinstance(item, str) or not item.strip() or len(item) > 64:
            return None
        try:
            network = ipaddress.ip_network(item.strip(), strict=True)
        except ValueError:
            return None
        if network.prefixlen == 0 or (network.prefixlen < MIN_PROXY_PREFIX[network.version]
                                      and not network.is_private):
            return None
        out.append(network)
    return tuple(dict.fromkeys(out))


def valid_client_ip_header(value: object) -> bool:
    return value is None or value in CLIENT_IP_HEADERS


def valid_tier(value: object) -> bool:
    return isinstance(value, str) and value in CLIENT_TIERS


def valid_session_days(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= SESSION_DAYS_MAX


def load_settings(env: Mapping[str, str]) -> Settings:
    """Validate every MCP_* variable; raise SettingsError listing all problems."""
    errors: list[str] = []

    def get(name: str) -> Optional[str]:
        raw = env.get(name)
        if raw is None or not raw.strip():
            raw = _DEFAULTS.get(name)
        return None if raw is None else raw.strip()

    def require(name: str) -> Optional[str]:
        value = get(name)
        if value is None:
            errors.append(f"{name} is required")
        return value

    public_base = require("MCP_PUBLIC_BASE")
    host = None
    if public_base is not None:
        host = _public_base(public_base)
        if host is None:
            errors.append("MCP_PUBLIC_BASE must be https://host[:port] in lowercase, with no path, "
                          "trailing slash, query, fragment, credentials or default port (http only for a "
                          "loopback IP)")

    rp_id = require("MCP_RP_ID")
    if rp_id is not None:
        problem = rp_id_problem(rp_id, host)
        if problem == "format":
            errors.append("MCP_RP_ID must be a bare lowercase host name (no scheme, port or path)")
        elif problem == "host":
            errors.append("MCP_RP_ID must equal the host of MCP_PUBLIC_BASE or a parent domain of it")

    api_base = None
    raw_api_base = get("MCP_API_BASE")
    if raw_api_base is not None:
        api_base = _api_base(raw_api_base)
        if api_base is None:
            errors.append("MCP_API_BASE must be http(s)://host[:port] with no path, query or credentials")

    # Not stripped: the API compares this value byte for byte.
    service_token = env.get("MCP_SERVICE_TOKEN")
    if service_token is None or not service_token.strip():
        errors.append("MCP_SERVICE_TOKEN is required")
        service_token = None
    elif not _VISIBLE_ASCII.fullmatch(service_token):
        errors.append("MCP_SERVICE_TOKEN must be visible ASCII with no whitespace (it is sent in a header)")
    elif len(service_token.encode("ascii")) < SERVICE_TOKEN_MIN_BYTES:
        errors.append(f"MCP_SERVICE_TOKEN must be at least {SERVICE_TOKEN_MIN_BYTES} bytes")

    data_dir = get("MCP_DATA_DIR")
    if data_dir is not None and not os.path.isabs(data_dir):
        errors.append("MCP_DATA_DIR must be an absolute path")

    client_id = get("MCP_JARVIS_CLIENT_ID")
    if client_id is not None and not valid_client_id(client_id):
        errors.append("MCP_JARVIS_CLIENT_ID must be 1-64 characters from A-Z a-z 0-9 . _ -")

    # Optional: the legacy built-in client. Every other client comes from the app's registry.
    redirect_uri = get("MCP_JARVIS_REDIRECT_URI")
    if redirect_uri is not None:
        if redirect_port(redirect_uri) is None:
            errors.append("MCP_JARVIS_REDIRECT_URI must be exactly http://127.0.0.1:<port>/callback")

    master_key = None
    raw_key = require("MCP_TOTP_ENC_KEY")
    if raw_key is not None:
        master_key = _decode_key(raw_key)
        if master_key is None:
            errors.append("MCP_TOTP_ENC_KEY must be base64 (standard or URL-safe)")
        elif len(master_key) != MASTER_KEY_BYTES:
            errors.append(f"MCP_TOTP_ENC_KEY must decode to exactly {MASTER_KEY_BYTES} bytes "
                          "(generate with: openssl rand -base64 32)")

    extra_hosts = tuple(item.strip() for item in (get("MCP_EXTRA_ALLOWED_HOSTS") or "").split(",")
                        if item.strip())
    bad_hosts = [str(index) for index, item in enumerate(extra_hosts, 1) if not valid_extra_host(item)]
    if bad_hosts:
        errors.append("MCP_EXTRA_ALLOWED_HOSTS entries must be lowercase host[:port] values; "
                      f"rejected entry number {', '.join(bad_hosts)}")

    log_level = (get("MCP_LOG_LEVEL") or "").lower()
    if log_level not in LOG_LEVELS:
        errors.append(f"MCP_LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")

    seconds = {}
    for name in ("MCP_API_TIMEOUT_S", "MCP_SCHEMA_POLL_S"):
        seconds[name] = _positive_seconds(get(name) or "")
        if seconds[name] is None:
            errors.append(f"{name} must be a positive number of seconds")

    if errors:
        raise SettingsError(errors)
    return Settings(
        public_base=public_base,
        rp_id=rp_id,
        api_base=api_base,
        service_token=service_token,
        data_dir=data_dir,
        jarvis_client_id=client_id,
        jarvis_redirect_uri=redirect_uri,
        master_key=master_key,
        extra_allowed_hosts=extra_hosts,
        log_level=log_level,
        api_timeout_s=seconds["MCP_API_TIMEOUT_S"],
        schema_poll_s=seconds["MCP_SCHEMA_POLL_S"],
    )
