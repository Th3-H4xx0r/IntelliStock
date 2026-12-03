"""MCP settings the operator changes in the app (web and iOS), kept in Postgres.

The switch and the sign-in settings used to be environment variables on two
containers. They now live in the McpSettings table, saved through the
human-only routes in api/mcp_settings_routes.py:

- row "settings": what the operator saved. A key that is absent or null falls
  back to the api's environment (MCP_ENABLED, MCP_PUBLIC_BASE, MCP_RP_ID,
  MCP_JARVIS_CLIENT_ID, MCP_JARVIS_REDIRECT_URI, MCP_EXTRA_ALLOWED_HOSTS), so a
  deployment configured by environment keeps working untouched until someone
  saves a value in the app, which then wins.
- row "status": the MCP container's last report (POST /internal/mcp/sync).
- row "clients": the OAuth client registry (see "the client registry" below),
  with its own revision, so a registry change never races a settings save.

McpAdminCommands holds what the operator asked the MCP container to do
(enroll, revoke sessions, clear lockouts). The container owns that state in its
own SQLite store and cannot be reached from the api, so it pulls pending
commands on each sync and acknowledges them on the next one.

Secrets never enter Postgres. The service token and the TOTP encryption key
come from the environment when set there; otherwise ensure_secrets generates
them into MCP_SECRETS_DIR, a named volume the api mounts read-write and the MCP
container read-only. Nothing here returns a secret: the views say only where
each one comes from.

Fail closed: when the settings row cannot be read, MCP reads as off (the gate
refuses every service call and the listener stops), never as the environment's
value, which could turn back on something the operator turned off.

The sign-in rules are imported from mcp_server.config, the module the MCP
container validates its own settings with, so both apply the same code.

The client registry. Every client is a registry entry: name, client id, 1 to 5
redirect URIs (loopback ones match any port at sign-in, RFC 8252; https ones
match exactly), enabled, status "approved" or "pending", and the platform
preset it came from (mcp_client_presets), if any. The legacy built-in client
(MCP_JARVIS_CLIENT_ID and MCP_JARVIS_REDIRECT_URI, or the jarvis_* fields saved
in the app) is no longer special: read_registry() seeds it into the registry
once, with the same client id and redirect URI so its sessions carry on, and
marks the row migrated; from then on every sync answer says "registry_only" and
the MCP container stops using its built-in client. The jarvis_* keys stay in
the view, deprecated, for app builds that still read them. The
operator adds clients in the app (approved at once, with the password); a
client that registered itself (RFC 7591, only while dcr_enabled is on, which it
is not by default) arrives through the container's report as "pending" and
cannot sign in until the operator approves it, with the password. Turning a
client off or removing it needs no password and revokes its sessions (a
revoke_client command). The registry and the switch reach the container with
every sync and apply there at once, without a restart.
"""
from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone

from db import store
from db.store import P
import mcp_client_presets as presets
from mcp_policy import McpConfig, iso_utc, parse_iso_utc, utc_now
from mcp_server import config as signin

_log = logging.getLogger(__name__)

SETTINGS_TABLE = "McpSettings"
COMMANDS_TABLE = "McpAdminCommands"
SETTINGS_ID = "settings"
STATUS_ID = "status"
CLIENTS_ID = "clients"

# The four fields the MCP container is built from (a change restarts it), then the switch and the chatbot expiry.
SIGNIN_FIELDS = ("public_base", "jarvis_client_id", "jarvis_callback_port", "extra_allowed_hosts")
# Public exposure (docs/runbooks/mcp-public-exposure.md). Saved here, each is sent to the MCP container in the
# sync answer's "policy" object and wins over the container's own MCP_* environment.
POLICY_FIELDS = ("exposure", "trusted_proxies", "client_ip_header", "totp_fallback", "session_idle_days",
                 "session_max_days", "jarvis_tier")
# Written only by confirm_public() and clear_public_confirmation(), never from a PUT body.
CONFIRM_FIELDS = ("public_confirmed_for", "public_confirmed_at", "public_confirmed_by")
# A change to one of these withdraws the confirmation: the operator confirms an address with its proxies.
RECONFIRM_FIELDS = ("public_base", "exposure", "trusted_proxies", "client_ip_header", "totp_fallback")
# Why public sign-in last stopped, for the apps' banner: {"at", "reason", "fields"}, reason "settings_changed" (a
# RECONFIRM_FIELDS change withdrew the confirmation; fields names them) or "stopped" (the operator withdrew it).
# Written only by plan_update, confirm_public and clear_public_confirmation, never from a PUT body.
WITHDRAWN_FIELD = "public_withdrawn"
WITHDRAWN_REASONS = ("settings_changed", "stopped")
STORED_FIELDS = (("enabled",) + SIGNIN_FIELDS + ("chatbot_approval_ttl_min", "dcr_enabled") + POLICY_FIELDS
                 + CONFIRM_FIELDS + (WITHDRAWN_FIELD,))
BODY_FIELDS = tuple(name for name in STORED_FIELDS if name not in CONFIRM_FIELDS and name != WITHDRAWN_FIELD)
CLIENT_IP_HEADER_CHOICES = signin.CLIENT_IP_HEADERS + ("none",)   # "none": nothing in front; the socket peer
# Effective values whose change means a different sign-in server.
_SIGNIN_EFFECTIVE = ("public_base", "rp_id", "jarvis_client_id", "jarvis_redirect_uri", "extra_allowed_hosts")

DEFAULT_CLIENT_ID = "jarvis"
TTL_MAX_MIN = 10_080          # a week
MAX_EXTRA_HOSTS = 20
CACHE_TTL_S = 2.0             # how stale a request may read the switch; a local write invalidates at once
STALE_LIMIT_S = 10.0          # a copy the gate may still use for telling the listeners apart
SYNC_POLL_S = 5               # how often the MCP container syncs
REACHABLE_WITHIN_S = 30       # a report older than this: the container is not reachable
COMMAND_TTL_S = 600           # a command the container has not picked up by then expires
ENROLL_TTL_S = signin.ENROLL_TTL_S   # an enrolment link's life, as the MCP container enforces it
RECENT_COMMANDS = 20
RESULT_MAX_CHARS = 200
ENROLL_TOKEN_PREFIX = "mcpen_"   # mcp_server.admin.ENROLL_TOKEN_PREFIX
COMMAND_KINDS = ("enroll", "revoke_session", "revoke_all", "clear_lockout", "revoke_client", "approve_enrollment")
MAX_CLIENTS = 50              # registry entries the operator may add
MAX_PENDING_CLIENTS = 10      # self-registered clients waiting for approval (mcp_server.clients.MAX_PENDING)
JARVIS_NAME = "Jarvis"        # the legacy built-in client's name, and the name of its registry entry
MIGRATED_FIELD = "builtin_migrated"   # on the clients row: the legacy built-in client is in the registry
LEGACY_FIELDS = ("jarvis_client_id", "jarvis_callback_port")
LEGACY_MOVED = ("The client id and callback port are now set on the app itself, under Connected apps; "
                "this server no longer has a built-in client")

SECRETS_DIR_ENV = "MCP_SECRETS_DIR"
SERVICE_TOKEN_FILE = "service_token"
TOTP_KEY_FILE = "totp_enc_key"
# The MCP container's group (backend/mcp_server/Dockerfile): it reads the files, nobody else in the api does.
MCP_CONTAINER_GID = 10001
_SECRET_FILE_MAX_BYTES = 4096
_TOKEN_CACHE_TTL_S = 30.0

_TRUE_WORDS = frozenset({"1", "true", "yes"})
_HEX_ID = re.compile(r"[0-9a-f]{32}")
SESSION_ID_RE = re.compile(r"[0-9a-f]{8,64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class SettingsUnavailable(Exception):
    """The settings row could not be read; callers fail closed."""


class SettingsConflict(Exception):
    """The settings row changed between the read a change was planned on and its save."""


class ClientNotFound(LookupError):
    """No registry client has that id."""


class SettingsInvalid(ValueError):
    """A settings change broke a rule; errors lists every problem."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__(self.errors[0] if self.errors else "invalid settings")


@dataclass(frozen=True)
class Effective:
    """The settings in force: the saved value of each field, else the environment's, else the default."""
    enabled: bool
    public_base: str | None
    rp_id: str | None
    jarvis_client_id: str
    jarvis_callback_port: int | None
    jarvis_redirect_uri: str | None
    extra_allowed_hosts: tuple[str, ...]
    chatbot_approval_ttl_min: int | None
    dcr_enabled: bool = False
    sources: dict = field(default_factory=dict, compare=False)
    # "public" or "private" (mcp_server.config.exposure_of): the API's own reading; the container reports its own.
    exposure: str = "public"
    # The public-exposure values saved in the app (POLICY_FIELDS), only those saved.
    policy: dict = field(default_factory=dict, compare=False)
    public_confirmed_for: str | None = None
    # The exposure the operator declared (app value, else MCP_EXPOSURE): "auto", "public", "private" or None.
    declared_exposure: str | None = field(default=None, compare=False)

    @property
    def public_confirmed(self) -> bool:
        """The operator confirmed public exposure for the address in force (confirm_public)."""
        return self.public_base is not None and self.public_confirmed_for == self.public_base

    def policy_payload(self) -> dict:
        """The sync answer's "policy" object: the app's saved values and the confirmation; no secret.

        A field left out falls back to the container's MCP_* environment; the
        container clears every app value and the confirmation when the object
        is missing (fail closed).
        """
        out = {name: value for name, value in self.policy.items() if name != "jarvis_tier"}
        out["public_confirmed_for"] = self.public_confirmed_for
        return out

    def signin_payload(self) -> dict:
        """What the MCP container builds its server from (POST /internal/mcp/sync); no secret."""
        return {"public_base": self.public_base, "rp_id": self.rp_id, "jarvis_client_id": self.jarvis_client_id,
                "jarvis_redirect_uri": self.jarvis_redirect_uri,
                "extra_allowed_hosts": list(self.extra_allowed_hosts),
                # The container takes a value over its own environment only when it was saved in the app.
                "sources": {name: self.sources.get(name) for name in SIGNIN_FIELDS}}


# -- reading -------------------------------------------------------------------------


def read_stored() -> dict:
    """The saved settings row ({} when none was ever saved); SettingsUnavailable when it cannot be read."""
    try:
        doc = store.get(SETTINGS_TABLE, SETTINGS_ID)
    except Exception as exc:
        # The type only: a message can quote the store's connection string.
        raise SettingsUnavailable(type(exc).__name__) from None
    return dict(doc) if isinstance(doc, Mapping) else {}


def _env_text(env: Mapping[str, str], name: str) -> str | None:
    value = (env.get(name) or "").strip()
    return value or None


def _stored_text(stored: Mapping, name: str) -> str | None:
    value = stored.get(name)
    return value.strip() or None if isinstance(value, str) else None


def _stored_int(stored: Mapping, name: str) -> int | None:
    value = stored.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def effective(stored: Mapping, env: Mapping[str, str] | None = None) -> Effective:
    """The settings in force for a saved row and an environment (see the module docstring)."""
    env = os.environ if env is None else env
    sources: dict = {}

    if isinstance(stored.get("enabled"), bool):
        enabled, sources["enabled"] = stored["enabled"], "app"
    elif _env_text(env, "MCP_ENABLED") is not None:
        enabled, sources["enabled"] = _env_text(env, "MCP_ENABLED").lower() in _TRUE_WORDS, "env"
    else:
        enabled, sources["enabled"] = False, "default"

    public_base = _stored_text(stored, "public_base")
    if public_base is not None:
        sources["public_base"] = "app"
    else:
        public_base = _env_text(env, "MCP_PUBLIC_BASE")
        sources["public_base"] = "env" if public_base is not None else "default"
    host = signin.public_base_host(public_base) if public_base is not None else None
    env_rp_id = _env_text(env, "MCP_RP_ID")
    if host is None:
        rp_id = env_rp_id if sources["public_base"] == "env" else None
    elif sources["public_base"] == "app":
        rp_id = signin.derive_rp_id(host, env_rp_id)
    else:
        rp_id = env_rp_id or host

    client_id = _stored_text(stored, "jarvis_client_id")
    if client_id is not None:
        sources["jarvis_client_id"] = "app"
    else:
        client_id = _env_text(env, "MCP_JARVIS_CLIENT_ID")
        sources["jarvis_client_id"] = "env" if client_id is not None else "default"
        client_id = client_id or DEFAULT_CLIENT_ID

    port = _stored_int(stored, "jarvis_callback_port")
    if port is not None:
        sources["jarvis_callback_port"] = "app"
        redirect_uri = signin.redirect_uri_for(port)
    else:
        redirect_uri = _env_text(env, "MCP_JARVIS_REDIRECT_URI")
        sources["jarvis_callback_port"] = "env" if redirect_uri is not None else "default"
        port = signin.redirect_port(redirect_uri) if redirect_uri is not None else None

    hosts = stored.get("extra_allowed_hosts")
    if isinstance(hosts, list) and all(isinstance(item, str) for item in hosts):
        extra_hosts, sources["extra_allowed_hosts"] = tuple(hosts), "app"
    else:
        raw = _env_text(env, "MCP_EXTRA_ALLOWED_HOSTS") or ""
        extra_hosts = tuple(item.strip() for item in raw.split(",") if item.strip())
        sources["extra_allowed_hosts"] = "env" if extra_hosts else "default"

    ttl = _stored_int(stored, "chatbot_approval_ttl_min")
    ttl = ttl if ttl is not None and ttl > 0 else None
    sources["chatbot_approval_ttl_min"] = "app" if ttl is not None else "default"

    # Dynamic client registration: the app's value, else off. No environment fallback.
    dcr_enabled = stored.get("dcr_enabled") is True
    sources["dcr_enabled"] = "app" if isinstance(stored.get("dcr_enabled"), bool) else "default"

    policy = _stored_policy(stored)
    for name in POLICY_FIELDS:
        sources[name] = "app" if name in policy else "default"
    declared = policy.get("exposure") or _env_text(env, "MCP_EXPOSURE")
    exposure = signin.exposure_of(public_base, declared if declared in signin.EXPOSURES else None)

    return Effective(enabled=enabled, public_base=public_base, rp_id=rp_id, jarvis_client_id=client_id,
                     jarvis_callback_port=port, jarvis_redirect_uri=redirect_uri, extra_allowed_hosts=extra_hosts,
                     chatbot_approval_ttl_min=ttl, dcr_enabled=dcr_enabled, sources=sources, exposure=exposure,
                     policy=policy, public_confirmed_for=_stored_text(stored, "public_confirmed_for"),
                     declared_exposure=declared if declared in signin.EXPOSURES else None)


def _stored_policy(stored: Mapping) -> dict:
    """The saved POLICY_FIELDS that pass their rule; a value that does not is left out (its fallback applies)."""
    out: dict = {}
    if stored.get("exposure") in signin.EXPOSURES:
        out["exposure"] = stored["exposure"]
    proxies = stored.get("trusted_proxies")
    if isinstance(proxies, list) and signin.parse_trusted_proxies(proxies) is not None:
        out["trusted_proxies"] = list(proxies)
    if stored.get("client_ip_header") in CLIENT_IP_HEADER_CHOICES:
        out["client_ip_header"] = stored["client_ip_header"]
    if isinstance(stored.get("totp_fallback"), bool):
        out["totp_fallback"] = stored["totp_fallback"]
    for name in ("session_idle_days", "session_max_days"):
        if signin.valid_session_days(stored.get(name)):
            out[name] = stored[name]
    if signin.valid_tier(stored.get("jarvis_tier")):
        out["jarvis_tier"] = stored["jarvis_tier"]
    return out


# A request may read the switch from a copy at most CACHE_TTL_S old; the api's
# listener supervisor refreshes it every second off the event loop, so the
# gate's hot path almost never touches the store itself.
_cache_lock = threading.Lock()
_cache: dict = {"at": float("-inf"), "stored": None, "clients": None}


def invalidate_cache() -> None:
    with _cache_lock:
        _cache["at"] = float("-inf")


def refresh_cache() -> dict | None:
    """Read the row now and keep it; None (kept as such) when it cannot be read.

    An unreadable row is logged when it becomes unreadable, not on every retry.
    """
    try:
        stored = read_stored()
    except SettingsUnavailable as exc:
        if _cache.get("readable", True):
            _log.warning("mcp settings unreadable (%s); MCP reads as off until they can be read", exc)
        stored = None
    # The client registry rides along for the gate's tier check (client_tier); unreadable reads as empty,
    # so every client but Jarvis is held to "read".
    try:
        clients = read_clients()[0] if stored is not None else None
    except SettingsUnavailable:
        clients = None
    with _cache_lock:
        _cache.update(at=time.monotonic(), stored=stored, readable=stored is not None, clients=clients)
    return None if stored is None else dict(stored)


def cache_is_fresh(max_age_s: float = CACHE_TTL_S) -> bool:
    with _cache_lock:
        return time.monotonic() - _cache["at"] < max_age_s


_refresh_lock = threading.Lock()


def _refresh_if_stale() -> None:
    """One read for any number of callers that found the copy stale at once."""
    with _refresh_lock:
        if not cache_is_fresh():
            refresh_cache()


async def ensure_fresh() -> None:
    """Refresh a stale cached copy in a worker thread, so a caller on the event loop never blocks on the store."""
    if not cache_is_fresh():
        await asyncio.to_thread(_refresh_if_stale)


def cached_stored(max_age_s: float = CACHE_TTL_S, *, refresh: bool = True) -> dict | None:
    """The saved row from a copy at most max_age_s old; None when the last read failed.

    With refresh=False it never touches the store: a stale copy younger than
    STALE_LIMIT_S still answers, anything older (or none) reads as unreadable.
    """
    with _cache_lock:
        age = time.monotonic() - _cache["at"]
        if age < max_age_s or (not refresh and age < STALE_LIMIT_S):
            stored = _cache["stored"]
            return None if stored is None else dict(stored)
        if not refresh:
            return None
    return refresh_cache()


def current_enabled(env: Mapping[str, str] | None = None, *, refresh: bool = True) -> bool:
    """The switch in force; False when the settings cannot be read."""
    stored = cached_stored(refresh=refresh)
    return False if stored is None else effective(stored, env).enabled


def current_config(environ: Mapping[str, str] | None = None, *, refresh: bool = True) -> McpConfig:
    """McpConfig.from_env with the app's switch (fail closed) and the service token from env or the secrets volume.

    What the approval routes and the listener supervisor read (in worker
    threads: with refresh it may read the store).
    """
    env = os.environ if environ is None else environ
    cfg = McpConfig.from_env(env)
    return dataclasses.replace(cfg, enabled=current_enabled(env, refresh=refresh),
                               service_token=service_token(env))


def gate_config(environ: Mapping[str, str] | None = None) -> McpConfig:
    """current_config for the gate's event loop: never reads the store.

    The gate tells the listeners apart with it (port and service token need no
    store), and on the MCP listener awaits gate_config.prepare() (ensure_fresh)
    and reads it again, so the switch it acts on is at most CACHE_TTL_S old.
    A human request on the public listener never waits on the store.
    """
    return current_config(environ, refresh=False)


gate_config.prepare = ensure_fresh  # type: ignore[attr-defined]


def client_tier(client_id: object, env: Mapping[str, str] | None = None) -> str:
    """The tier an MCP client's calls run at (mcp_server.config.CLIENT_TIERS); never reads the store.

    Jarvis has the saved jarvis_tier, else "full". A registry client has its
    own tier; an entry saved before tiers existed reads "read" while the
    address is public and "full" otherwise. A client that is off, pending,
    unknown, or anything when the cached settings cannot be read, is "read"
    (fail closed). DEFAULT_CLIENT_ID, which the container sends for a call made
    outside a signed-in request, is Jarvis unless a registry client has that id.
    """
    stored = cached_stored(refresh=False)
    if stored is None or not isinstance(client_id, str):
        return "read"
    eff = effective(stored, env)
    jarvis_tier = eff.policy.get("jarvis_tier", "full")
    if client_id == eff.jarvis_client_id:
        return jarvis_tier
    with _cache_lock:
        clients = _cache.get("clients")
    for item in clients or []:
        if isinstance(item, Mapping) and item.get("client_id") == client_id:
            if item.get("enabled") is not True or item.get("status") != "approved":
                return "read"
            tier = item.get("tier")
            if signin.valid_tier(tier):
                return tier
            return "read" if eff.exposure == "public" else "full"
    # Only while the registry could be read: a registry client named DEFAULT_CLIENT_ID must never inherit
    # Jarvis's tier because the registry is down (review finding G-6).
    return jarvis_tier if client_id == DEFAULT_CLIENT_ID and clients is not None else "read"


# -- secrets -------------------------------------------------------------------------


_token_cache: dict = {}


def secrets_dir(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    value = (env.get(SECRETS_DIR_ENV) or "").strip()
    return value if value and os.path.isabs(value) else None


def _read_secret_file(directory: str | None, name: str) -> str | None:
    if directory is None:
        return None
    try:
        with open(os.path.join(directory, name), "rb") as handle:
            raw = handle.read(_SECRET_FILE_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > _SECRET_FILE_MAX_BYTES:
        return None
    try:
        return raw.decode("ascii").strip() or None
    except UnicodeDecodeError:
        return None


def _env_service_token(env: Mapping[str, str]) -> str | None:
    """MCP_SERVICE_TOKEN exactly as McpConfig has always read it (stripped, at least 32 bytes), else None."""
    return McpConfig.from_env(env).service_token


def service_token(env: Mapping[str, str] | None = None) -> str | None:
    """The service token: MCP_SERVICE_TOKEN when set and long enough, else the generated file, else None."""
    env = os.environ if env is None else env
    token = _env_service_token(env)
    if token is not None:
        return token
    directory = secrets_dir(env)
    if directory is None:
        return None
    now = time.monotonic()
    cached = _token_cache.get(directory)
    if cached is not None and now - cached[0] < _TOKEN_CACHE_TTL_S:
        return cached[1]
    token = _read_secret_file(directory, SERVICE_TOKEN_FILE)
    token = token if token is not None and signin.valid_service_token(token) else None
    _token_cache[directory] = (now, token)
    return token


def secret_sources(env: Mapping[str, str] | None = None) -> dict:
    """Where each secret comes from: "env", "generated" or "missing". Never a value."""
    env = os.environ if env is None else env
    directory = secrets_dir(env)
    if _env_service_token(env) is not None:
        token = "env"
    else:
        found = _read_secret_file(directory, SERVICE_TOKEN_FILE)
        token = "generated" if found is not None and signin.valid_service_token(found) else "missing"
    env_key = _env_text(env, "MCP_TOTP_ENC_KEY")
    if env_key is not None and signin.valid_master_key(env_key):
        key = "env"
    else:
        found = _read_secret_file(directory, TOTP_KEY_FILE)
        key = "generated" if found is not None and signin.valid_master_key(found) else "missing"
    return {"service_token": token, "totp_enc_key": key}


def _write_secret(directory: str, name: str, value: str) -> None:
    """Write one secret file atomically: mode 0640, group MCP_CONTAINER_GID when the api may set it."""
    path = os.path.join(directory, name)
    tmp = f"{path}.tmp-{secrets.token_hex(8)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        os.write(fd, (value + "\n").encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o640)
        os.chown(tmp, -1, MCP_CONTAINER_GID)
    except (OSError, AttributeError) as exc:
        _log.warning("mcp secret %s: group not set (%s); the MCP container may not read it", name,
                     type(exc).__name__)
    os.replace(tmp, path)


def ensure_secrets(env: Mapping[str, str] | None = None) -> dict:
    """Generate each secret the environment does not set and the volume does not hold yet; never replace one.

    Returns secret_sources(). A secret that stays "missing" (no MCP_SECRETS_DIR,
    an unwritable volume, or a file that is there but invalid) is logged by
    name only.
    """
    env = os.environ if env is None else env
    directory = secrets_dir(env)
    before = secret_sources(env)
    if directory is not None:
        wanted = []
        if before["service_token"] == "missing" and _read_secret_file(directory, SERVICE_TOKEN_FILE) is None:
            wanted.append((SERVICE_TOKEN_FILE, secrets.token_hex(32)))
        if before["totp_enc_key"] == "missing" and _read_secret_file(directory, TOTP_KEY_FILE) is None:
            wanted.append((TOTP_KEY_FILE, base64.b64encode(secrets.token_bytes(32)).decode("ascii")))
        for name, value in wanted:
            try:
                os.makedirs(directory, exist_ok=True)
                _write_secret(directory, name, value)
            except OSError as exc:
                _log.warning("mcp secret %s not generated (%s)", name, type(exc).__name__)
        _token_cache.pop(directory, None)
    after = secret_sources(env)
    for name, source in after.items():
        if source == "missing":
            _log.warning("mcp secret %s is missing: set it in the environment or mount %s", name, SECRETS_DIR_ENV)
    return after


# -- changing the settings -----------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """A validated change: the row to save, the settings before and after, and whether it needs the password."""
    stored: dict
    before: Effective
    after: Effective
    needs_password: bool
    changed: tuple[str, ...]
    rev: str | None = None        # the read row's revision; save() writes only over that one


def _check_public_base(value: object, errors: list[str]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or signin.public_base_host(value.strip()) is None:
        errors.append("Public address must be https://host[:port] in lowercase, with no path, trailing slash, "
                      "query, credentials or default port")
        return None
    return value.strip()


def plan_update(stored: Mapping, body: Mapping, env: Mapping[str, str] | None = None, *,
                registry_ids: Sequence[str] = (), migrated: bool = False) -> Plan:
    """Validate a PUT /mcp/settings body against the saved row; SettingsInvalid listing every problem.

    Only the fields present in body change. None clears a field (the
    environment's value applies again); for the chatbot expiry None and 0 both
    mean "never expire". The password is required when MCP goes from off to on,
    dynamic client registration goes from off to on, or a sign-in setting in
    force changes. The legacy built-in client's id may not be one a registry client has
    (registry_ids). Once that client is in the registry (migrated), its jarvis_* fields
    can no longer be changed here.
    """
    env = os.environ if env is None else env
    errors: list[str] = []
    unknown = sorted(str(key) for key in body if key not in BODY_FIELDS and key != "password")
    if unknown:
        errors.append("Unknown settings: " + ", ".join(unknown[:10]))
    changes: dict = {}
    if "enabled" in body:
        if isinstance(body["enabled"], bool):
            changes["enabled"] = body["enabled"]
        else:
            errors.append("enabled must be true or false")
    if "public_base" in body:
        before = len(errors)
        value = _check_public_base(body["public_base"], errors)
        if len(errors) == before:
            changes["public_base"] = value
    if migrated and any(name in body for name in LEGACY_FIELDS):
        errors.append(LEGACY_MOVED)
    elif "jarvis_client_id" in body:
        value = body["jarvis_client_id"]
        if value is None or (isinstance(value, str) and signin.valid_client_id(value.strip())):
            changes["jarvis_client_id"] = value.strip() if isinstance(value, str) else None
        else:
            errors.append("Client id must be 1-64 characters from A-Z a-z 0-9 . _ -")
    if not migrated and "jarvis_callback_port" in body:
        value = body["jarvis_callback_port"]
        try:
            if value is not None:
                signin.redirect_uri_for(value)
            changes["jarvis_callback_port"] = value
        except ValueError:
            errors.append("The callback port must be a whole number from 10 to 65535")
    if "extra_allowed_hosts" in body:
        value = body["extra_allowed_hosts"]
        if value is None:
            changes["extra_allowed_hosts"] = None
        elif (not isinstance(value, list) or len(value) > MAX_EXTRA_HOSTS
              or not all(isinstance(item, str) and signin.valid_extra_host(item.strip()) for item in value)):
            errors.append(f"Extra allowed hosts must be at most {MAX_EXTRA_HOSTS} lowercase host[:port] values")
        else:
            changes["extra_allowed_hosts"] = list(dict.fromkeys(item.strip() for item in value))
    if "chatbot_approval_ttl_min" in body:
        value = body["chatbot_approval_ttl_min"]
        if value is None or (isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= TTL_MAX_MIN):
            changes["chatbot_approval_ttl_min"] = value or None
        else:
            errors.append(f"Chatbot approval expiry must be a whole number of minutes from 0 to {TTL_MAX_MIN} "
                          "(0 or empty: never expire)")
    if "dcr_enabled" in body:
        if isinstance(body["dcr_enabled"], bool):
            changes["dcr_enabled"] = body["dcr_enabled"]
        else:
            errors.append("dcr_enabled must be true or false")
    _plan_policy(body, changes, errors)
    if errors:
        raise SettingsInvalid(errors)

    before = effective(stored, env)
    new_stored = {key: stored.get(key) for key in STORED_FIELDS if key in stored}
    new_stored.update(changes)
    after = effective(new_stored, env)
    if after.enabled:
        if after.public_base is None:
            errors.append("Set the public address before turning MCP on")
        host = signin.public_base_host(after.public_base) if after.public_base else None
        if after.public_base is not None and host is None:
            errors.append("The public address in force is not valid: set it here")
        elif host is not None and (after.rp_id is None or signin.rp_id_problem(after.rp_id, host) is not None):
            errors.append("The passkey host (MCP_RP_ID) does not match the public address: save the public "
                          "address here to derive it")
        # The legacy built-in client's settings, when the server still has them, must be valid: the MCP
        # container refuses to start on an invalid one.
        if after.jarvis_callback_port is None and after.jarvis_redirect_uri is not None:
            errors.append("MCP_JARVIS_REDIRECT_URI on the server is not valid: fix or remove it")
        if not signin.valid_client_id(after.jarvis_client_id):
            errors.append("MCP_JARVIS_CLIENT_ID on the server is not valid: fix or remove it")
        if not all(signin.valid_extra_host(item) for item in after.extra_allowed_hosts):
            errors.append("The extra allowed hosts in force are not valid: set them here")
    if after.jarvis_client_id != before.jarvis_client_id and after.jarvis_client_id in registry_ids:
        errors.append("Another MCP client already has that client id")
    if errors:
        raise SettingsInvalid(errors)
    changed = tuple(name for name in _SIGNIN_EFFECTIVE if getattr(before, name) != getattr(after, name))
    if before.enabled != after.enabled:
        changed = ("enabled",) + changed
    if before.chatbot_approval_ttl_min != after.chatbot_approval_ttl_min:
        changed += ("chatbot_approval_ttl_min",)
    if before.dcr_enabled != after.dcr_enabled:
        changed += ("dcr_enabled",)
    changed += tuple(name for name in POLICY_FIELDS if before.policy.get(name) != after.policy.get(name))
    needs_password = ((after.enabled and not before.enabled) or (after.dcr_enabled and not before.dcr_enabled)
                      or any(name in _SIGNIN_EFFECTIVE or name in POLICY_FIELDS for name in changed))
    if any(name in RECONFIRM_FIELDS for name in changed) and new_stored.get("public_confirmed_for"):
        # The confirmation named an address with its proxies; public sign-in pauses until it is given again.
        new_stored.update({name: None for name in CONFIRM_FIELDS})
        new_stored[WITHDRAWN_FIELD] = {"at": iso_utc(utc_now()), "reason": "settings_changed",
                                       "fields": [name for name in changed if name in RECONFIRM_FIELDS]}
        changed += ("public_confirmed_for",)
    rev = stored.get("rev") if isinstance(stored.get("rev"), str) else None
    return Plan(stored=new_stored, before=before, after=after, needs_password=needs_password, changed=changed,
                rev=rev)


def _plan_policy(body: Mapping, changes: dict, errors: list[str]) -> None:
    """Validate the POLICY_FIELDS in a PUT body into changes (None clears a field: its fallback applies)."""
    if "exposure" in body:
        if body["exposure"] is None or body["exposure"] in signin.EXPOSURES:
            changes["exposure"] = body["exposure"]
        else:
            errors.append("Exposure must be auto, public or private")
    if "trusted_proxies" in body:
        value = body["trusted_proxies"]
        parsed = signin.parse_trusted_proxies(value) if value is not None else ()
        if parsed is None:
            errors.append(f"Trusted proxies must be at most {signin.MAX_TRUSTED_PROXIES} IP addresses or networks "
                          "(CIDR with the host bits clear; never /0)")
        else:
            changes["trusted_proxies"] = [str(network) for network in parsed] if value is not None else None
    if "client_ip_header" in body:
        if body["client_ip_header"] is None or body["client_ip_header"] in CLIENT_IP_HEADER_CHOICES:
            changes["client_ip_header"] = body["client_ip_header"]
        else:
            errors.append("Client IP header must be " + ", ".join(CLIENT_IP_HEADER_CHOICES))
    if "totp_fallback" in body:
        if body["totp_fallback"] is None or isinstance(body["totp_fallback"], bool):
            changes["totp_fallback"] = body["totp_fallback"]
        else:
            errors.append("totp_fallback must be true or false")
    for name, label in (("session_idle_days", "Session idle limit"), ("session_max_days", "Session lifetime")):
        if name in body:
            if body[name] is None or signin.valid_session_days(body[name]):
                changes[name] = body[name]
            else:
                errors.append(f"{label} must be a whole number of days from 1 to {signin.SESSION_DAYS_MAX}")
    if "jarvis_tier" in body:
        if body["jarvis_tier"] is None or signin.valid_tier(body["jarvis_tier"]):
            changes["jarvis_tier"] = body["jarvis_tier"]
        else:
            errors.append("Tier must be " + ", ".join(signin.CLIENT_TIERS))


def save(plan: Plan, *, user: Mapping) -> None:
    """Write the planned row (every stored field, nulls included) over the revision it was planned on.

    A compare-and-swap on "rev": a change planned on a copy that another save
    has since replaced raises SettingsConflict and writes nothing, so a change
    that needed no password can never put back an older switch or address.
    """
    doc = {"id": SETTINGS_ID, **{key: plan.stored.get(key) for key in STORED_FIELDS},
           "updated_at": iso_utc(utc_now()), "updated_by": user.get("username"), "updated_by_id": user.get("id"),
           "rev": uuid.uuid4().hex}
    if store.get(SETTINGS_TABLE, SETTINGS_ID) is None:
        try:
            store.insert(SETTINGS_TABLE, {"id": SETTINGS_ID})   # an empty row reads exactly like no row
        except Exception:
            pass                                                 # another save created it first
    when = P.field("rev").is_null() if plan.rev is None else P.field("rev").eq(plan.rev)
    try:
        if store.replace_if(SETTINGS_TABLE, SETTINGS_ID, when=when, doc=doc) is None:
            raise SettingsConflict()
    finally:
        invalidate_cache()


# -- the client registry --------------------------------------------------------------


def read_clients() -> tuple[list[dict], str | None]:
    """(the registry's clients, the row's revision); SettingsUnavailable when it cannot be read."""
    try:
        doc = store.get(SETTINGS_TABLE, CLIENTS_ID)
    except Exception as exc:
        raise SettingsUnavailable(type(exc).__name__) from None
    if not isinstance(doc, Mapping):
        return [], None
    clients = [dict(item) for item in (doc.get("clients") or []) if isinstance(item, Mapping)]
    rev = doc.get("rev") if isinstance(doc.get("rev"), str) else None
    return clients, rev


def save_clients(clients: Sequence[Mapping], rev: str | None, *, user: Mapping | None,
                 migrated: bool = False) -> str:
    """Write the registry over the revision it was read at; the new revision. SettingsConflict when another save
    came first. migrated: the legacy built-in client is in the registry (read_registry)."""
    new_rev = uuid.uuid4().hex
    doc = {"id": CLIENTS_ID, "clients": [dict(item) for item in clients], "updated_at": iso_utc(utc_now()),
           "updated_by": (user or {}).get("username"), "rev": new_rev, MIGRATED_FIELD: bool(migrated)}
    if store.get(SETTINGS_TABLE, CLIENTS_ID) is None:
        try:
            store.insert(SETTINGS_TABLE, {"id": CLIENTS_ID})
        except Exception:
            pass                                                 # another save created it first
    when = P.field("rev").is_null() if rev is None else P.field("rev").eq(rev)
    if store.replace_if(SETTINGS_TABLE, CLIENTS_ID, when=when, doc=doc) is None:
        raise SettingsConflict()
    return new_rev


def _legacy_entry(eff: Effective, clients: Sequence[Mapping]) -> dict | None | bool:
    """The registry entry the legacy built-in client becomes: None when there is nothing to add (no callback set,
    or the registry has its id already), False when it cannot be one (an id or redirect URI the registry refuses)."""
    if eff.jarvis_redirect_uri is None:
        return None
    uri = signin.canonical_redirect_uri(eff.jarvis_redirect_uri)
    if uri is None or not signin.valid_registry_client_id(eff.jarvis_client_id):
        return False
    if any(item.get("client_id") == eff.jarvis_client_id for item in clients):
        return None
    now = iso_utc(utc_now())
    return {"client_id": eff.jarvis_client_id, "name": JARVIS_NAME, "redirect_uris": [uri], "enabled": True,
            "status": "approved", "origin": "migrated", "preset": "jarvis", "created_at": now, "created_by": None,
            "approved_at": now, "approved_by": None}


def read_registry(eff: Effective | None = None, env: Mapping[str, str] | None = None
                  ) -> tuple[list[dict], str | None, bool]:
    """(the registry's clients, its revision, migrated), seeding the legacy built-in client into it once.

    The seed keeps that client's id and exact redirect URI, approved and on, so
    its refresh tokens and sessions carry on. migrated False means the seed
    could not be made (the store refused it, or the legacy id or callback is one
    the registry refuses): the MCP container then keeps the built-in client.
    SettingsUnavailable when the row cannot be read.
    """
    for _attempt in range(3):
        try:
            doc = store.get(SETTINGS_TABLE, CLIENTS_ID)
        except Exception as exc:
            raise SettingsUnavailable(type(exc).__name__) from None
        doc = doc if isinstance(doc, Mapping) else {}
        clients = [dict(item) for item in (doc.get("clients") or []) if isinstance(item, Mapping)]
        rev = doc.get("rev") if isinstance(doc.get("rev"), str) else None
        if doc.get(MIGRATED_FIELD) is True:
            return clients, rev, True
        if eff is None:
            eff = effective(read_stored(), env)
        entry = _legacy_entry(eff, clients)
        if entry is False:
            return clients, rev, False
        seeded = [*clients, entry] if entry else clients
        try:
            new_rev = save_clients(seeded, rev, user=None, migrated=True)
        except SettingsConflict:
            continue
        except Exception as exc:
            _log.warning("mcp clients: the legacy client was not moved into the registry (%s)", type(exc).__name__)
            return clients, rev, False
        if entry:
            _log.info("mcp clients: moved the built-in client %s into the registry", entry["client_id"])
        return seeded, new_rev, True
    return clients, rev, False


def _redirect_uris(value: object, errors: list[str]) -> list[str] | None:
    if (not isinstance(value, list) or not 1 <= len(value) <= signin.MAX_REDIRECT_URIS
            or not all(isinstance(item, str) for item in value)):
        errors.append(f"Give 1 to {signin.MAX_REDIRECT_URIS} redirect URIs")
        return None
    uris = [signin.canonical_redirect_uri(item) for item in value]
    if None in uris:
        errors.append("Each redirect URI must be http://127.0.0.1, http://[::1] or http://localhost (any port), "
                      "or https://, followed by a plain path, with no query, fragment or credentials")
        return None
    return list(dict.fromkeys(uris))


def _client_name(value: object, errors: list[str]) -> str | None:
    name = signin.clean_client_name(value)
    if name is None:
        errors.append(f"Name must be 1 to {signin.MAX_CLIENT_NAME_CHARS} characters")
    return name


def plan_client_create(body: Mapping, clients: Sequence[Mapping], eff: Effective, *,
                       user: Mapping | None = None, migrated: bool = True,
                       status: Mapping | None = None) -> dict:
    """The registry entry a POST /mcp/settings/clients body makes (approved and enabled); SettingsInvalid.

    {"preset": key} adds that platform's client (mcp_client_presets): its name,
    client id and redirect URIs, unless the body gives its own. Until the legacy
    built-in client is in the registry (migrated False), its id stays taken.
    Its tier is the body's, else "read" on a public address and "full" on a private one.
    """
    errors: list[str] = []
    unknown = sorted(str(key) for key in body
                     if key not in ("name", "client_id", "redirect_uris", "preset", "tier"))
    tier = body.get("tier", _client_default_tier(eff, status or {}))
    if not signin.valid_tier(tier):
        errors.append("Tier must be " + ", ".join(signin.CLIENT_TIERS))
    if unknown:
        errors.append("Unknown fields: " + ", ".join(unknown[:10]))
    preset = None
    if "preset" in body:
        preset = presets.get(body["preset"])
        if preset is None or not presets.registerable(preset):
            errors.append("Unknown app preset" if preset is None else f"{preset['name']} is added by hand")
            preset = None
        elif presets.client_for(preset, clients) is not None:
            errors.append(f"{preset['name']} is already connected")
            preset = None
        else:
            body = {"name": preset["name"], "client_id": preset["client_id"],
                    "redirect_uris": list(preset["redirect_uris"]), **body}
    name = _client_name(body.get("name"), errors)
    client_id = body.get("client_id")
    client_id = client_id.strip() if isinstance(client_id, str) else client_id
    if not signin.valid_registry_client_id(client_id):
        errors.append("Client id must be 1-64 characters from A-Z a-z 0-9 . _ -, starting with a letter or digit")
    elif ((not migrated and client_id == eff.jarvis_client_id)
          or any(item.get("client_id") == client_id for item in clients)):
        errors.append("Another MCP client already has that client id")
    uris = _redirect_uris(body.get("redirect_uris"), errors)
    if len(clients) >= MAX_CLIENTS:
        errors.append(f"There can be at most {MAX_CLIENTS} clients; remove one first")
    if errors:
        raise SettingsInvalid(errors)
    now = iso_utc(utc_now())
    username = (user or {}).get("username")
    entry = {"client_id": client_id, "name": name, "redirect_uris": uris, "enabled": True, "status": "approved",
             "origin": "operator", "created_at": now, "created_by": username, "approved_at": now,
             "approved_by": username, "tier": tier}
    if preset is not None:
        entry["preset"] = preset["key"]
    return entry


@dataclass(frozen=True)
class ClientPlan:
    """A validated change to one registry client."""
    clients: list
    before: dict
    after: dict
    changed: tuple[str, ...]
    needs_password: bool
    revokes_sessions: bool

    @property
    def approves(self) -> bool:
        return self.before.get("status") == "pending" and self.after.get("status") == "approved"


def _find_client(client_id: object, clients: Sequence[Mapping]) -> int:
    for index, item in enumerate(clients):
        if item.get("client_id") == client_id:
            return index
    raise ClientNotFound()


def plan_client_update(client_id: str, body: Mapping, clients: Sequence[Mapping], *,
                       user: Mapping | None = None) -> ClientPlan:
    """Validate a PUT /mcp/settings/clients/{id} body; ClientNotFound or SettingsInvalid.

    enabled true on a pending client approves it. Every change needs the
    password except turning a client off, which also revokes its sessions.
    """
    index = _find_client(client_id, clients)
    before = dict(clients[index])
    errors: list[str] = []
    unknown = sorted(str(key) for key in body if key not in ("name", "redirect_uris", "enabled", "tier"))
    if unknown:
        errors.append("Unknown fields: " + ", ".join(unknown[:10]))
    after = dict(before)
    if "tier" in body:
        if signin.valid_tier(body["tier"]):
            after["tier"] = body["tier"]
        else:
            errors.append("Tier must be " + ", ".join(signin.CLIENT_TIERS))
    if "name" in body:
        after["name"] = _client_name(body["name"], errors)
    if "redirect_uris" in body:
        after["redirect_uris"] = _redirect_uris(body["redirect_uris"], errors)
    if "enabled" in body:
        if isinstance(body["enabled"], bool):
            after["enabled"] = body["enabled"]
        else:
            errors.append("enabled must be true or false")
    if errors:
        raise SettingsInvalid(errors)
    if after["enabled"] and before.get("status") == "pending":
        after["status"] = "approved"
        after["approved_at"] = iso_utc(utc_now())
        after["approved_by"] = (user or {}).get("username")
    changed = tuple(name for name in ("name", "redirect_uris", "enabled", "status", "tier")
                    if before.get(name) != after.get(name))
    # A lower tier, like turning the client off, only lowers what an agent can do: no password.
    tier_raised = "tier" in changed and (signin.TIER_RANK.get(after.get("tier"), 0)
                                         > signin.TIER_RANK.get(before.get("tier"), -1))
    raises = any(name in changed for name in ("name", "redirect_uris", "status")) or tier_raised or (
        "enabled" in changed and after["enabled"])
    new_clients = [dict(item) for item in clients]
    new_clients[index] = after
    return ClientPlan(clients=new_clients, before=before, after=after, changed=changed, needs_password=raises,
                      revokes_sessions="enabled" in changed and not after["enabled"])


def plan_client_remove(client_id: str, clients: Sequence[Mapping]) -> tuple[list, dict]:
    """(the registry without the client, the removed entry); ClientNotFound."""
    index = _find_client(client_id, clients)
    return [dict(item) for position, item in enumerate(clients) if position != index], dict(clients[index])


def ingest_registrations(items: object, eff: Effective, *,
                         default_tier: str = "read") -> tuple[list[str], list[dict]]:
    """Take the container's reported dynamic registrations: (every id it may forget, the entries added).

    Only while dcr_enabled is on, and only up to MAX_PENDING_CLIENTS waiting
    and MAX_CLIENTS in all; a registration that breaks a rule, names a taken id
    or arrives while registration is off is acknowledged and dropped. Each one
    added is pending and disabled until the operator approves it.
    """
    reported = [item for item in (items if isinstance(items, list) else [])[:MAX_PENDING_CLIENTS]
                if isinstance(item, Mapping) and signin.valid_registry_client_id(item.get("client_id"))]
    if not reported:
        return [], []
    received = [item["client_id"] for item in reported]
    if not eff.dcr_enabled:
        return received, []
    for _attempt in range(3):
        clients, rev, migrated = read_registry(eff)
        known = {item.get("client_id") for item in clients} | {eff.jarvis_client_id}
        waiting = sum(1 for item in clients if item.get("status") == "pending")
        added = []
        for item in reported:
            errors: list[str] = []
            uris = _redirect_uris(item.get("redirect_uris"), errors)
            name = signin.clean_client_name(item.get("name")) or "Unnamed app"
            if errors or item["client_id"] in known:
                continue
            # A self-registered client cannot pass for one the operator knows by name.
            taken_names = {JARVIS_NAME.lower()} | {str(entry.get("name") or "").lower() for entry in clients + added}
            if name.lower() in taken_names:
                name = (name[:signin.MAX_CLIENT_NAME_CHARS - len(" (self-registered)")] + " (self-registered)")
            if waiting + len(added) >= MAX_PENDING_CLIENTS or len(clients) + len(added) >= MAX_CLIENTS:
                break
            registered_at = _unix_iso(item.get("registered_at")) or iso_utc(utc_now())
            added.append({"client_id": item["client_id"], "name": name, "redirect_uris": uris, "enabled": False,
                          "status": "pending", "origin": "dcr", "created_at": registered_at, "created_by": None,
                          "approved_at": None, "approved_by": None, "tier": default_tier})
            known.add(item["client_id"])
        if not added:
            return received, []
        try:
            save_clients([*clients, *added], rev, user=None, migrated=migrated)
        except SettingsConflict:
            continue
        return received, added
    return [], []                                                # the container reports them again next sync


def registry_payload(clients: Sequence[Mapping]) -> list[dict]:
    """The registry as the container takes it (POST /internal/mcp/sync answer)."""
    return [{"client_id": item.get("client_id"), "name": item.get("name"),
             "redirect_uris": list(item.get("redirect_uris") or []), "enabled": item.get("enabled") is True,
             "status": item.get("status")} for item in clients]


def add_command(client_id: str, redirect_uris: Sequence[str], public_base: str | None) -> str | None:
    """The claude mcp add command for a client with an http://localhost[:port]/callback URI, else None."""
    if not public_base:
        return None
    for uri in redirect_uris:
        if (isinstance(uri, str) and signin.redirect_is_loopback(uri) and uri.startswith("http://localhost")
                and uri.endswith("/callback") and uri.count("/") == 3):
            port = signin.redirect_port_of(uri)
            callback = f" --callback-port {port}" if port is not None else ""
            return f"claude mcp add --transport http --client-id {client_id}{callback} intellistock {public_base}/mcp"
    return None


def client_views(clients: Sequence[Mapping], eff: Effective, status: Mapping, *, migrated: bool = True) -> list[dict]:
    """The registry as the apps show it: each client with its last use, sessions, platform and setup steps.

    Until the legacy built-in client is in the registry (migrated False) it is
    listed first, read-only, as it always was.
    """
    last_used = status.get("client_last_used") if isinstance(status.get("client_last_used"), Mapping) else {}
    sessions: dict = {}
    for item in status.get("sessions") or []:
        if isinstance(item, Mapping):
            sessions[item.get("client_id")] = sessions.get(item.get("client_id"), 0) + 1
    jarvis = {"client_id": eff.jarvis_client_id, "name": JARVIS_NAME,
              "redirect_uris": [eff.jarvis_redirect_uri] if eff.jarvis_redirect_uri else [], "enabled": True,
              "status": "approved", "origin": "builtin", "builtin": True, "loopback_any_port": False,
              "preset": "jarvis", "created_at": None, "created_by": None, "approved_at": None, "approved_by": None}
    mcp_url = f"{eff.public_base}/mcp" if eff.public_base else None
    reach = public_reach(eff)
    out = []
    for item in ([] if migrated else [jarvis]) + list(clients):
        uris = list(item.get("redirect_uris") or [])
        builtin = item is jarvis
        preset = presets.preset_of(item)
        out.append({
            "client_id": item.get("client_id"), "name": item.get("name"), "redirect_uris": uris,
            "enabled": item.get("enabled") is True, "status": item.get("status"),
            "origin": item.get("origin"), "builtin": builtin,
            "loopback_any_port": not builtin and any(signin.redirect_is_loopback(uri) for uri in uris),
            "created_at": item.get("created_at"), "created_by": item.get("created_by"),
            "approved_at": item.get("approved_at"), "approved_by": item.get("approved_by"),
            "last_used_at": last_used.get(item.get("client_id")),
            "active_sessions": sessions.get(item.get("client_id"), 0),
            # What its calls may do at the gate (client_tier): read, paper or full.
            # Jarvis (the built-in client, or its registry entry once migrated) runs at jarvis_tier.
            "tier": (eff.policy.get("jarvis_tier", "full") if builtin or item.get("client_id") == eff.jarvis_client_id
                     else item.get("tier") if signin.valid_tier(item.get("tier"))
                     else _client_default_tier(eff, status)),
            "add_command": None if builtin else add_command(item.get("client_id"), uris, eff.public_base),
            "preset": None if preset is None else preset["key"],
            "logo": None if preset is None else preset["logo"],
            "monogram": preset["monogram"] if preset is not None else _monogram(item.get("name")),
            "setup_steps": [] if preset is None else presets.render_steps(
                preset, client_id=item.get("client_id"), redirect_uris=uris, mcp_url=mcp_url, reach=reach),
        })
    return out


def other_clients(views: Sequence[Mapping], eff: Effective) -> list:
    """The client views besides Jarvis (the built-in entry, or the registry entry with its id)."""
    return [item for item in views if not item.get("builtin") and item.get("client_id") != eff.jarvis_client_id]


def _monogram(name: object) -> str:
    """One or two letters for a client without a platform logo."""
    words = [word for word in re.split(r"[^A-Za-z0-9]+", str(name or "")) if word]
    if not words:
        return "?"
    return (words[0][0] + (words[1][0] if len(words) > 1 else "")).upper()


# -- commands for the MCP container -------------------------------------------------


def _summary(kind: str, args: Mapping) -> str:
    if kind == "enroll":
        return f"Enrollment link for {_clean_text(args.get('username'), 64) or '?'}"
    if kind == "revoke_session":
        return f"Revoke session {_clean_text(args.get('session_id'), 12) or '?'}"
    if kind == "revoke_all":
        user = _clean_text(args.get("username"), 64)
        return f"Revoke every session of {user}" if user else "Revoke every session"
    if kind == "revoke_client":
        return f"Revoke every session of client {_clean_text(args.get('client_id'), 64) or '?'}"
    if kind == "approve_enrollment":
        return f"Phone-approved re-enrolment of {_clean_text(args.get('username'), 64) or '?'}"
    user = _clean_text(args.get("username"), 64)
    return f"Clear the sign-in lockout of {user}" if user else "Clear every sign-in lockout"


def queue_command(kind: str, args: Mapping, *, user: Mapping) -> dict:
    """Store a pending command for the container's next sync; the new row."""
    if kind not in COMMAND_KINDS:
        raise ValueError("unknown command")
    row = {"id": uuid.uuid4().hex, "kind": kind, "args": dict(args), "summary": _summary(kind, args),
           "status": "pending", "created_at": iso_utc(utc_now()), "created_by": user.get("id"),
           "created_by_username": user.get("username"), "done_at": None, "result": None}
    store.insert(COMMANDS_TABLE, row)
    return row


def _public_args(kind: str, args: Mapping) -> dict:
    """A finished command's args, without an enrollment's token hash."""
    return {key: value for key, value in args.items()
            if not (kind in ("enroll", "approve_enrollment") and key == "token_hash")}


def _settle(row: dict, status: str, result: str | None) -> dict | None:
    """Move a pending command to status (done, failed or expired) once; None when it was no longer pending."""
    new = {**row, "status": status, "done_at": iso_utc(utc_now()), "result": result,
           "args": _public_args(row.get("kind"), row.get("args") or {})}
    return store.replace_if(COMMANDS_TABLE, row["id"], when=P.field("status").eq("pending"), doc=new)


def _pending_rows() -> list[dict]:
    rows = store.run(store.filter(COMMANDS_TABLE, {"status": "pending"}))
    return sorted(rows, key=lambda row: (row.get("created_at") or "", row.get("id") or ""))


def pending_commands(now: datetime | None = None) -> list[dict]:
    """The commands the container should run now, oldest first.

    An enrolment older than COMMAND_TTL_S expires instead (its link has run
    out). A revoke or an unlock never expires: one queued while MCP was off
    runs on the container's first sync after it is turned on, before it serves
    again, and running either late is always safe.
    """
    now = utc_now() if now is None else now
    out = []
    for row in _pending_rows():
        try:
            age = (now - parse_iso_utc(row.get("created_at") or "")).total_seconds()
        except ValueError:
            age = COMMAND_TTL_S + 1
        if row.get("kind") == "enroll" and age > COMMAND_TTL_S:
            _settle(row, "expired", "Not picked up by the MCP server in time")
            continue
        out.append({"id": row["id"], "kind": row["kind"], "args": dict(row.get("args") or {})})
    return out


def ack_commands(acks: object) -> list[dict]:
    """Settle the commands the container reports as run; the settled rows. Malformed acks are skipped."""
    settled = []
    if not isinstance(acks, list):
        return settled
    for ack in acks[:100]:
        if not isinstance(ack, Mapping):
            continue
        command_id, ok = ack.get("id"), ack.get("ok")
        if not isinstance(command_id, str) or not _HEX_ID.fullmatch(command_id) or not isinstance(ok, bool):
            continue
        row = store.get(COMMANDS_TABLE, command_id)
        if not isinstance(row, Mapping) or row.get("status") != "pending":
            continue
        done = _settle(dict(row), "done" if ok else "failed", _clean_text(ack.get("result"), RESULT_MAX_CHARS))
        if done is not None:
            settled.append(done)
    return settled


def command_public(row: Mapping) -> dict:
    return {"id": row.get("id"), "kind": row.get("kind"), "summary": row.get("summary"),
            "status": row.get("status"), "created_at": row.get("created_at"), "done_at": row.get("done_at"),
            "result": row.get("result")}


def recent_commands(limit: int = RECENT_COMMANDS) -> list[dict]:
    newest = store.order_by(store.filter(COMMANDS_TABLE, {}), index="created_at", desc=True)
    return [command_public(row) for row in store.run(store.limit(newest, limit))]


def new_enrollment_token() -> tuple[str, str]:
    """(token, sha256 hex): the link carries the token, the command only its hash (mcp_server.crypto.hash_token)."""
    token = ENROLL_TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode("utf-8")).hexdigest()


# -- the container's report -----------------------------------------------------------


def _clean_text(value: object, limit: int) -> str | None:
    """Printable text cut to limit; None for anything else. Control and format characters go."""
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if unicodedata.category(ch)[0] not in ("C",))
    text = text.strip()[:limit]
    return text or None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000 else None


def _unix_iso(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return iso_utc(datetime.fromtimestamp(float(value), tz=timezone.utc))
    except (ValueError, OverflowError, OSError):
        return None


LOCKOUT_SCOPES = ("user", "global", "ip", "net")
FEED_EVENTS = ("login_ok", "login_failed", "passkey_failed", "totp_failed", "lockout", "session_started",
               "enrolled", "refresh_reuse_revoked", "session_revoked")      # mcp_server.settings_sync.FEED_EVENTS
_FEED_TEXT = {"username": 128, "ip": 64, "client_id": 64, "method": 16, "reason": 32, "scope": 8,
              "user_agent": 160, "session_id": 12, "via": 16}
_FEED_FLAGS = ("known_device", "public")


def _sanitize_feed(items: object) -> list[dict]:
    """The container's recent sign-in events, reduced to known fields of known types."""
    out = []
    for item in (items if isinstance(items, list) else [])[:50]:
        if not isinstance(item, Mapping) or item.get("event") not in FEED_EVENTS:
            continue
        entry: dict = {"at": _unix_iso(item.get("at")), "event": item["event"]}
        for name, limit in _FEED_TEXT.items():
            text = _clean_text(item.get(name), limit)
            if text is not None:
                entry[name] = text
        for name in _FEED_FLAGS:
            if isinstance(item.get(name), bool):
                entry[name] = item[name]
        if _count(item.get("seconds")) is not None:
            entry["seconds"] = item["seconds"]
        out.append(entry)
    return out


def _sanitize_exposure(value: object) -> dict | None:
    """The container's exposure block (mcp_server.exposure.ExposurePolicy.report), known fields only."""
    if not isinstance(value, Mapping) or value.get("exposure") not in ("public", "private"):
        return None
    proxies = value.get("trusted_proxies")
    parsed = signin.parse_trusted_proxies(proxies) if isinstance(proxies, list) else None
    header = value.get("client_ip_header")
    out: dict = {"exposure": value["exposure"],
                 "trusted_proxies": [str(network) for network in parsed] if parsed is not None else [],
                 "client_ip_header": header if header in signin.CLIENT_IP_HEADERS else None}
    for name in ("public_confirmed", "policy_received", "totp_fallback"):
        out[name] = value.get(name) if isinstance(value.get(name), bool) else None
    for name in ("session_idle_s", "session_max_s"):
        seconds = value.get(name)
        out[name] = seconds if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds > 0 else None
    return out


def sanitize_report(report: object) -> dict:
    """The container's status report reduced to known fields of known types; anything else is dropped."""
    report = report if isinstance(report, Mapping) else {}
    sessions = []
    for item in (report.get("sessions") if isinstance(report.get("sessions"), list) else [])[:50]:
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
            continue
        if not SESSION_ID_RE.fullmatch(item["id"]):
            continue
        sessions.append({"id": item["id"][:12], "username": _clean_text(item.get("username"), 128),
                         "client_id": _clean_text(item.get("client_id"), 64),
                         "created_at": _unix_iso(item.get("created_at")),
                         "last_used_at": _unix_iso(item.get("last_used_at")),
                         "expires_at": _unix_iso(item.get("expires_at"))})
    lockouts = []
    for item in (report.get("lockouts") if isinstance(report.get("lockouts"), list) else [])[:50]:
        if not isinstance(item, Mapping) or item.get("scope") not in LOCKOUT_SCOPES:
            continue
        # The container reports each lockout's key as "username": the user's name, or the address or network.
        key = _clean_text(item.get("username"), 128)
        lockouts.append({"scope": item["scope"],
                         "username": key if item["scope"] == "user" else None,
                         "address": key if item["scope"] in ("ip", "net") else None,
                         "until": _unix_iso(item.get("until"))})
    last_used = {}
    raw_last_used = report.get("client_last_used") if isinstance(report.get("client_last_used"), Mapping) else {}
    for client_id, at in list(raw_last_used.items())[:100]:
        stamp = _unix_iso(at)
        if isinstance(client_id, str) and signin.valid_client_id(client_id) and stamp is not None:
            last_used[client_id] = stamp
    schema_hash = report.get("schema_hash")
    fingerprint = report.get("fingerprint")
    passkeys_by_rp_id = {}
    raw_passkeys = report.get("passkeys_by_rp_id") if isinstance(report.get("passkeys_by_rp_id"), Mapping) else {}
    for rp_id, count in list(raw_passkeys.items())[:20]:
        if isinstance(rp_id, str) and _count(count) is not None and _clean_text(rp_id, 253) == rp_id:
            passkeys_by_rp_id[rp_id] = count
    return {
        "exposure": _sanitize_exposure(report.get("exposure")),
        "rp_id": _clean_text(report.get("rp_id"), 253),
        "passkeys_by_rp_id": passkeys_by_rp_id,
        "failures_last_hour": _count(report.get("failures_last_hour")),
        "recent_auth": _sanitize_feed(report.get("recent_auth")),
        "client_last_used": last_used,
        "enrolled_users": _count(report.get("enrolled_users")),
        "active_sessions": _count(report.get("active_sessions")),
        "sessions": sessions,
        "lockouts": lockouts,
        "kill_switch": report.get("kill_switch") if isinstance(report.get("kill_switch"), bool) else None,
        "applied": report.get("applied") if isinstance(report.get("applied"), bool) else None,
        "schema_hash": schema_hash if isinstance(schema_hash, str) and _SHA256.fullmatch(schema_hash) else None,
        "fingerprint": fingerprint if isinstance(fingerprint, str) and _SHA256.fullmatch(fingerprint) else None,
        "configured": report.get("configured") if isinstance(report.get("configured"), bool) else None,
        "problems": [text for text in (_clean_text(item, 200) for item in
                                       (report.get("problems") if isinstance(report.get("problems"), list)
                                        else [])[:10]) if text],
        "version": _clean_text(report.get("version"), 32),
    }


def record_status(report: object) -> None:
    doc = {"id": STATUS_ID, **sanitize_report(report), "reported_at": iso_utc(utc_now())}
    store.insert(SETTINGS_TABLE, doc, conflict="replace")


# -- public exposure: readiness and the operator's confirmation -----------------------

BLOCKER = "blocker"
WARNING = "warning"
MANUAL = "manual"
NOT_READY_DETAIL = "Public sign-in is not ready: fix every blocker in public_readiness first."
NOT_PUBLIC_DETAIL = "The address in force is private; there is nothing to confirm."


def exposure_in_force(eff: Effective, status: Mapping) -> str:
    """"public" when the API or the container reads the address as public (either one is enough)."""
    container = status.get("exposure") if isinstance(status.get("exposure"), Mapping) else {}
    return "public" if "public" in (eff.exposure, container.get("exposure")) else "private"


def _client_default_tier(eff: Effective, status: Mapping) -> str:
    """The tier a client the operator has not set one for gets: read on a public address."""
    return "read" if exposure_in_force(eff, status) == "public" else "full"


def public_readiness(eff: Effective, status: Mapping, *, clients: Sequence[Mapping] = (),
                     approval_devices: int | None = None, reachable: bool = True) -> dict:
    """What stands between this deployment and public sign-in (docs/runbooks/mcp-public-exposure.md).

    {"exposure", "confirmed", "ready", "checks"}: each check is {"id", "level", "ok", "text"}; level is
    "blocker" (confirm_public refuses while it fails), "warning" or "manual" (the operator checks it; the
    API cannot). ready: every blocker passes. A private address needs none of it.

    text says what the check found, never the requirement: the apps print it verbatim beside a pass or a
    fail icon, and how to fix a failing check is theirs to say. A manual check's text says what to check.
    """
    exposure = exposure_in_force(eff, status)
    if exposure == "private":
        return {"exposure": "private", "confirmed": False, "ready": True, "checks": []}
    container = status.get("exposure") if isinstance(status.get("exposure"), Mapping) else None
    header = eff.policy.get("client_ip_header")
    has_header = header in signin.CLIENT_IP_HEADERS
    proxies = eff.policy.get("trusted_proxies") or []
    passkeys = status.get("passkeys_by_rp_id") if isinstance(status.get("passkeys_by_rp_id"), Mapping) else {}
    rp_name = eff.rp_id or "the public address"
    full = [str(item.get("name") or item.get("client_id")) for item in clients
            if isinstance(item, Mapping) and item.get("enabled") is True and item.get("tier") == "full"]
    named = full[:5] + ([f"{len(full) - 5} more"] if len(full) > 5 else [])
    full_names = (", ".join(named[:-1]) + " and " if len(named) > 1 else "") + (named[-1] if named else "")
    # (id, level, ok, the sentence when it passes, the sentence when it fails).
    checks = [
        ("address", BLOCKER, eff.public_base is not None,
         "An https public address is set", "No https public address is set"),
        ("container", BLOCKER, reachable and container is not None and container.get("policy_received") is True,
         "The MCP server has taken these settings", "The MCP server hasn't confirmed these settings yet"),
        # Never "none" on a public address: the container listens on 127.0.0.1 and mcp_net only, so a proxy always
        # sits in front, and without its header every client shares one address (review finding P-4).
        ("client_ip", BLOCKER, has_header and bool(proxies),
         "Trusted proxies and the client address header are set",
         "No trusted proxies are set" if has_header
         else "The client address header is not set" if proxies
         else "Trusted proxies and the client address header are not set"),
        ("container_client_ip", BLOCKER,
         container is not None and container.get("client_ip_header") == header
         and bool(container.get("trusted_proxies")),
         "The MCP server uses the saved trusted proxies and header",
         "The MCP server isn't using the saved trusted proxies and header yet"),
        ("passkey", WARNING, bool(eff.rp_id) and (passkeys.get(eff.rp_id) or 0) > 0,
         f"A passkey is enrolled for {rp_name}", f"No passkey is enrolled for {rp_name} yet"),
        ("totp_fallback", WARNING, eff.policy.get("totp_fallback") is not True
         and not (container or {}).get("totp_fallback"),
         "Only passkeys can sign in on the public address", "Authenticator codes are allowed on the public address"),
        ("dcr", WARNING, not eff.dcr_enabled,
         "Apps can't register themselves", "Apps can register themselves, with your approval"),
        ("client_tiers", WARNING, not full,
         "No app besides Jarvis has full access", f"{full_names} {'has' if len(full) == 1 else 'have'} full access"),
        # None: the devices could not be read; the check passes rather than nag, and says so.
        ("approval_device", WARNING, approval_devices is None or approval_devices > 0,
         "An iPhone is registered for approvals" if approval_devices else "Approval devices couldn't be counted",
         "No iPhone is registered for approvals"),
        ("egress", MANUAL, None, None, "Check that the MCP server can reach only the API's MCP port"),
        ("edge", MANUAL, None, None, "Check that your proxy terminates TLS and rate-limits sign-in"),
    ]
    out = [{"id": check_id, "level": level, "ok": ok, "text": passed if ok else failed}
           for check_id, level, ok, passed, failed in checks]
    return {"exposure": "public", "confirmed": eff.public_confirmed,
            "ready": all(item["ok"] for item in out if item["level"] == BLOCKER), "checks": out}


def _confirmation_plan(stored: Mapping, fields: Mapping, env: Mapping[str, str] | None) -> Plan:
    new_stored = {key: stored.get(key) for key in STORED_FIELDS if key in stored}
    new_stored.update(fields)
    rev = stored.get("rev") if isinstance(stored.get("rev"), str) else None
    return Plan(stored=new_stored, before=effective(stored, env), after=effective(new_stored, env),
                needs_password=True, changed=("public_confirmed_for",), rev=rev)


def confirm_public(stored: Mapping, readiness: Mapping, *, user: Mapping,
                   env: Mapping[str, str] | None = None) -> Effective:
    """Record the operator's confirmation of public sign-in for the address in force; SettingsInvalid when the
    address is private or a blocker fails, SettingsConflict when the row changed meanwhile.

    The caller checks the password. The confirmation names the address: changing it, the exposure, the
    proxies, the header or the authenticator-code fallback withdraws it (plan_update).
    """
    eff = effective(stored, env)
    if readiness.get("exposure") != "public":
        raise SettingsInvalid([NOT_PUBLIC_DETAIL])
    if not readiness.get("ready") or eff.public_base is None:
        raise SettingsInvalid([NOT_READY_DETAIL])
    plan = _confirmation_plan(stored, {"public_confirmed_for": eff.public_base,
                                       "public_confirmed_at": iso_utc(utc_now()),
                                       "public_confirmed_by": user.get("username"), WITHDRAWN_FIELD: None}, env)
    save(plan, user=user)
    return plan.after


def clear_public_confirmation(stored: Mapping, *, user: Mapping, env: Mapping[str, str] | None = None) -> bool:
    """Withdraw the confirmation (public sign-in stops within one sync); False when there was none."""
    if not _stored_text(stored, "public_confirmed_for"):
        return False
    stopped = {"at": iso_utc(utc_now()), "reason": "stopped", "fields": []}
    save(_confirmation_plan(stored, {**{name: None for name in CONFIRM_FIELDS}, WITHDRAWN_FIELD: stopped}, env),
         user=user)
    return True


def withdrawn_view(stored: Mapping, eff: Effective) -> dict | None:
    """Why public sign-in last stopped ({"at", "reason", "fields"}), while it is not confirmed; else None."""
    value = stored.get(WITHDRAWN_FIELD)
    if eff.public_confirmed or not isinstance(value, Mapping) or value.get("reason") not in WITHDRAWN_REASONS:
        return None
    fields = value.get("fields") if isinstance(value.get("fields"), list) else []
    return {"at": value.get("at") if isinstance(value.get("at"), str) else None, "reason": value["reason"],
            "fields": [name for name in fields if name in RECONFIRM_FIELDS]}


def public_reach(eff: Effective) -> str | None:
    """Who can reach the public address: presets.address_reach, with an address declared public (Funnel) public."""
    return presets.address_reach(eff.public_base, declared=eff.declared_exposure)


def read_status() -> dict:
    """The container's last report ({} when none or unreadable)."""
    try:
        doc = store.get(SETTINGS_TABLE, STATUS_ID)
    except Exception:
        return {}
    return dict(doc) if isinstance(doc, Mapping) else {}


def status_reachable(status: Mapping, now: datetime | None = None) -> bool:
    age = _age_s(status.get("reported_at"), utc_now() if now is None else now)
    return age is not None and age <= REACHABLE_WITHIN_S


# -- the view the apps show --------------------------------------------------------


_listener = {"running": False}


def set_listener_running(running: bool) -> None:
    """Called by the api's listener supervisor (api.server_config)."""
    _listener["running"] = bool(running)


def listener_running() -> bool:
    return _listener["running"]


def _age_s(stamp: object, now: datetime) -> float | None:
    try:
        return (now - parse_iso_utc(stamp)).total_seconds() if isinstance(stamp, str) else None
    except ValueError:
        return None


def view(*, schema_hash: str | None = None, env: Mapping[str, str] | None = None,
         now: datetime | None = None, approval_devices: int | None = None) -> dict:
    """GET /mcp/settings: the settings in force, where each came from, the status and recent commands.

    Never a secret: the "secrets" block says only where each one comes from.
    SettingsUnavailable propagates (the route answers 503).
    """
    env = os.environ if env is None else env
    now = utc_now() if now is None else now
    stored = read_stored()
    eff = effective(stored, env)
    try:
        status = store.get(SETTINGS_TABLE, STATUS_ID) or {}
    except Exception:
        status = {}
    age = _age_s(status.get("reported_at"), now)
    reachable = age is not None and age <= REACHABLE_WITHIN_S
    applied = status.get("applied") if reachable else None
    updated_at = stored.get("updated_at")
    if applied is not None and isinstance(updated_at, str) and str(status.get("reported_at") or "") < updated_at:
        applied = None    # the report predates the last save
    try:
        commands = recent_commands()
    except Exception:
        commands = []
    registry, _rev, migrated = read_registry(eff, env)
    clients = client_views(registry, eff, status, migrated=migrated)
    names = {item["client_id"]: item["name"] for item in clients}
    readiness = public_readiness(eff, status, clients=other_clients(clients, eff), approval_devices=approval_devices,
                                 reachable=reachable)
    sessions = [{**item, "client_name": names.get(item.get("client_id"))} for item in status.get("sessions") or []
                if isinstance(item, Mapping)]
    mcp_url = f"{eff.public_base}/mcp" if eff.public_base else None
    return {
        "enabled": eff.enabled,
        "public_base": eff.public_base,
        "public_reach": public_reach(eff),
        "rp_id": eff.rp_id,
        # Deprecated: the legacy built-in client's settings, kept for app builds that still read them. That client
        # is now an entry of "clients" (registry_migrated), and these can no longer be changed.
        "jarvis_client_id": eff.jarvis_client_id,
        "jarvis_callback_port": eff.jarvis_callback_port,
        "jarvis_redirect_uri": eff.jarvis_redirect_uri,
        "registry_migrated": migrated,
        "extra_allowed_hosts": list(eff.extra_allowed_hosts),
        "chatbot_approval_ttl_min": eff.chatbot_approval_ttl_min,
        "dcr_enabled": eff.dcr_enabled,
        "mcp_url": mcp_url,
        "clients": clients,
        "client_presets": presets.views(registry, public_base=eff.public_base, mcp_url=mcp_url,
                                        dcr_enabled=eff.dcr_enabled, reach=public_reach(eff)),
        "exposure": {
            "in_force": readiness["exposure"],
            "declared": eff.policy.get("exposure", "auto"),
            "trusted_proxies": list(eff.policy.get("trusted_proxies") or []),
            "client_ip_header": eff.policy.get("client_ip_header"),
            "totp_fallback": eff.policy.get("totp_fallback", False),
            "session_idle_days": eff.policy.get("session_idle_days"),
            "session_max_days": eff.policy.get("session_max_days"),
            "jarvis_tier": eff.policy.get("jarvis_tier", "full"),
            "public_confirmed": eff.public_confirmed,
            "public_confirmed_at": stored.get("public_confirmed_at") if eff.public_confirmed else None,
            "public_confirmed_by": stored.get("public_confirmed_by") if eff.public_confirmed else None,
            "container": status.get("exposure") if reachable else None,
            "withdrawn": withdrawn_view(stored, eff),
        },
        "public_readiness": readiness,
        "sources": dict(eff.sources),
        "secrets": secret_sources(env),
        "status": {
            "listener_running": listener_running(),
            "mcp_reachable": reachable,
            "last_report_at": status.get("reported_at"),
            "settings_applied": applied,
            "kill_switch": status.get("kill_switch") if reachable else None,
            "enrolled_users": status.get("enrolled_users"),
            "active_sessions": status.get("active_sessions"),
            "sessions": sessions,
            "lockouts": list(status.get("lockouts") or []),
            "schema_hash": schema_hash,
            "mcp_schema_hash": status.get("schema_hash"),
            "configured": status.get("configured") if reachable else None,
            "problems": list(status.get("problems") or []) if reachable else [],
            "rp_id": status.get("rp_id"),
            "passkeys_by_rp_id": dict(status.get("passkeys_by_rp_id") or {}),
            "failures_last_hour": status.get("failures_last_hour"),
            "recent_auth": list(status.get("recent_auth") or []),
        },
        "commands": commands,
        "updated_at": updated_at,
        "updated_by": stored.get("updated_by"),
    }


# -- chatbot approvals (review finding C-10) ------------------------------------------


def chatbot_approval_ttl_s() -> int | None:
    """Seconds a chatbot approval stays approvable, or None (the default): never expires.

    SettingsUnavailable when the settings cannot be read, so the caller refuses
    rather than guessing.
    """
    stored = cached_stored()
    if stored is None:
        raise SettingsUnavailable("unreadable")
    ttl = effective(stored).chatbot_approval_ttl_min
    return None if ttl is None else ttl * 60


def chatbot_approval_expired(created_at: object, *, now: datetime | None = None) -> bool:
    """True when a pending chatbot tool call created at created_at may no longer be approved.

    created_at is the message's stamp (chatbot.conversations: naive UTC ISO
    with a "Z"). An unreadable stamp counts as expired once a limit is set;
    with no limit nothing expires. SettingsUnavailable propagates.
    """
    ttl = chatbot_approval_ttl_s()
    if ttl is None:
        return False
    now = utc_now() if now is None else now
    try:
        text = str(created_at).rstrip("Z")
        created = datetime.fromisoformat(text)
        created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created
    except (TypeError, ValueError):
        return True
    return (now - created).total_seconds() > ttl
