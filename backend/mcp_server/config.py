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
    jarvis_redirect_uri: str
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
    def redirect_origin(self) -> str:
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


def signin_fingerprint(public_base: str, rp_id: str, client_id: str, redirect_uri: str,
                       extra_hosts: Sequence[str]) -> str:
    """sha256 hex over the settings a running server is built from; equal fingerprints, same server."""
    payload = json.dumps([public_base, rp_id, client_id, redirect_uri, list(extra_hosts)], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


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

    redirect_uri = require("MCP_JARVIS_REDIRECT_URI")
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
