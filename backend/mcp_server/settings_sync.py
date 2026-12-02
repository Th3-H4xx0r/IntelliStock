"""Following the operator's MCP settings, saved in the IntelliStock app, from inside this container.

The api holds the switch and the sign-in settings (backend/mcp_settings.py).
This container cannot reach Postgres, so it asks the api: every poll SettingsSync
posts /internal/mcp/sync with a status report and acknowledgements for the
commands it ran, and gets back whether MCP is on, the sign-in settings in force
with where each came from, and the commands waiting for it (enroll, revoke
sessions, clear lockouts), which it runs on its own auth store.

- The switch. enabled_now() is True only while the last sync said "on" and it
  is at most STALE_S old. A 401 or 403 from the api (MCP off there, or this
  server refused) turns it off at once; an api that cannot be reached turns it
  off once the last good sync is STALE_S old. No answer, no MCP.
- Sign-in settings. A field the operator saved in the app ("app") overrides
  this container's environment; a field the api has from its own environment
  leaves this container's environment in charge, exactly as before. When the
  result differs from what this server was built from, it delivers its
  acknowledgements and asks to be restarted (on_restart), and Docker's restart
  policy brings it back on the new settings.
- Commands run once each; a command id already run is acknowledged again, never
  run twice. An enrollment command carries the hash of a link token the api
  made and showed the operator once; this server stores the hash as the admin
  CLI's enroll does. revoke_client revokes every session of one client (the
  operator turned it off or removed it).
- The client registry (mcp_server.clients) and the dynamic registration switch
  come with every answer and apply at once, without a restart. registry_only
  says the registry lists every client, so the legacy built-in one is not used. The report
  carries the registrations waiting for the api to take them, and each client's
  last use; the answer's registrations_received (or the registry itself) says
  which ones the api took, and they are dropped here.

Bootstrap: before the server is built, startup_sync() makes one attempt so the
first server is built on the app's settings; with_secret_files() fills a
missing MCP_SERVICE_TOKEN or MCP_TOTP_ENC_KEY from the files the api generated
in the shared secrets volume (MCP_SECRETS_DIR), read-only here.
"""
import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

import httpx

from mcp_server import __version__
from mcp_server.admin import DISABLED_FLAG, add_enrollment
from mcp_server.api_client import ApiClient
from mcp_server.audit import AuditSink
from mcp_server.authdb import AuthDB
from mcp_server.clients import ClientRegistry
from mcp_server.config import Settings, SettingsError, load_settings, public_base_host, valid_registry_client_id
from mcp_server.exposure import ExposurePolicy
from mcp_server.passkeys import PasskeyService
from mcp_server.sessions import SessionService
from mcp_server.throttle import LoginThrottle, normalize_username

POLL_S = 5.0
# The app's sign-in feed: these events, newest first, with only these detail fields.
FEED_EVENTS = ("login_ok", "login_failed", "passkey_failed", "totp_failed", "lockout", "session_started",
               "enrolled", "refresh_reuse_revoked", "session_revoked")
FEED_FIELDS = ("username", "ip", "client_id", "method", "reason", "scope", "seconds", "known_device", "public",
               "user_agent", "session_id", "via")
MIN_POLL_S = 1.0
MAX_POLL_S = 60.0
STALE_S = 15.0
SOON_MIN_INTERVAL_S = 2.0
SESSION_ID_REPORTED_CHARS = 12
MAX_REPORTED = 50
MAX_COMMANDS = 50
RESTART_REASON = "settings changed"
APP_SOURCE = "app"
AUDIT_SOURCE = "app_settings"
ADMIN_REVOKE_REASON = "admin"

SECRET_FILES = {"MCP_SERVICE_TOKEN": "service_token", "MCP_TOTP_ENC_KEY": "totp_enc_key"}
SECRETS_DIR_ENV = "MCP_SECRETS_DIR"
_SECRET_FILE_MAX_BYTES = 4096
_COMMAND_ID = re.compile(r"[0-9a-f]{32}")
_HEX = re.compile(r"[0-9a-f]{8,64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

logger = logging.getLogger(__name__)


def with_secret_files(env: Mapping[str, str]) -> Dict[str, str]:
    """env, with MCP_SERVICE_TOKEN and MCP_TOTP_ENC_KEY read from MCP_SECRETS_DIR when the environment has none."""
    out = dict(env)
    directory = (env.get(SECRETS_DIR_ENV) or "").strip()
    if not directory or not os.path.isabs(directory):
        return out
    for name, filename in SECRET_FILES.items():
        if (out.get(name) or "").strip():
            continue
        try:
            with open(os.path.join(directory, filename), "rb") as handle:
                raw = handle.read(_SECRET_FILE_MAX_BYTES + 1)
        except OSError:
            continue
        if len(raw) > _SECRET_FILE_MAX_BYTES:
            continue
        try:
            value = raw.decode("ascii").strip()
        except UnicodeDecodeError:
            continue
        if value:
            out[name] = value
    return out


def merged_env(env: Mapping[str, str], answer: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """env with the sign-in settings the operator saved in the app (source "app" in a sync answer) in place."""
    out = dict(env)
    settings = answer.get("settings") if isinstance(answer, Mapping) else None
    if not isinstance(settings, Mapping):
        return out
    sources = settings.get("sources") if isinstance(settings.get("sources"), Mapping) else {}

    def text(name: str) -> Optional[str]:
        value = settings.get(name)
        return value if isinstance(value, str) and value else None

    if sources.get("public_base") == APP_SOURCE and text("public_base") and text("rp_id"):
        out["MCP_PUBLIC_BASE"], out["MCP_RP_ID"] = text("public_base"), text("rp_id")
    if sources.get("jarvis_client_id") == APP_SOURCE and text("jarvis_client_id"):
        out["MCP_JARVIS_CLIENT_ID"] = text("jarvis_client_id")
    if sources.get("jarvis_callback_port") == APP_SOURCE and text("jarvis_redirect_uri"):
        out["MCP_JARVIS_REDIRECT_URI"] = text("jarvis_redirect_uri")
    hosts = settings.get("extra_allowed_hosts")
    if (sources.get("extra_allowed_hosts") == APP_SOURCE and isinstance(hosts, list)
            and all(isinstance(item, str) and "," not in item for item in hosts)):
        out["MCP_EXTRA_ALLOWED_HOSTS"] = ",".join(hosts)
    return out


def with_derived_rp_id(env: Mapping[str, str]) -> Dict[str, str]:
    """env with MCP_RP_ID set to the host of MCP_PUBLIC_BASE when it has none, as the api derives it."""
    out = dict(env)
    if not (out.get("MCP_RP_ID") or "").strip():
        host = public_base_host((out.get("MCP_PUBLIC_BASE") or "").strip())
        if host is not None:
            out["MCP_RP_ID"] = host
    return out


def desired_settings(env: Mapping[str, str], answer: Optional[Mapping[str, Any]]) -> tuple:
    """(Settings, []) for env merged with a sync answer, or (None, the problems) when they are not valid."""
    try:
        return load_settings(with_derived_rp_id(merged_env(env, answer))), []
    except SettingsError as exc:
        return None, list(exc.errors)


async def startup_sync(env: Mapping[str, str], *, attempts: int = 3, delay_s: float = 2.0,
                       transport: Optional[httpx.AsyncBaseTransport] = None) -> Optional[dict]:
    """One sync before the server is built: the api's answer, or None when it cannot be had.

    Needs MCP_SERVICE_TOKEN (environment or secrets file) and reports only that
    the server is starting; commands are left for the running server's first sync.
    """
    token = (env.get("MCP_SERVICE_TOKEN") or "")
    base = (env.get("MCP_API_BASE") or "http://api:8012").strip()
    if not token.strip():
        return None
    try:
        api = ApiClient(base, token, timeout_s=10.0, transport=transport)
    except Exception:
        return None
    try:
        for attempt in range(attempts):
            status, body = await api.sync({"status": {"configured": False, "version": __version__,
                                                      "starting": True}, "acks": []})
            if body is not None:
                return body
            if status in (401, 403):
                return None
            if attempt + 1 < attempts:
                await asyncio.sleep(delay_s)
        return None
    finally:
        await api.aclose()


class SettingsSync:
    """The running server's link to the app's MCP settings; see the module docstring."""

    def __init__(self, api: ApiClient, *, base_env: Optional[Mapping[str, str]], settings: Optional[Settings],
                 clock: Callable[[], float], on_restart: Callable[[str], None],
                 db: Optional[AuthDB] = None, sessions: Optional[SessionService] = None,
                 throttle: Optional[LoginThrottle] = None, audit: Optional[AuditSink] = None,
                 schema_hash: Callable[[], Optional[str]] = lambda: None, problems: Optional[List[str]] = None,
                 initial: Optional[Mapping[str, Any]] = None, monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 registry: Optional[ClientRegistry] = None, policy: Optional[ExposurePolicy] = None,
                 passkeys: Optional[PasskeyService] = None) -> None:
        self._api = api
        self._policy = policy
        self._passkeys = passkeys
        self._policy_problems: List[str] = []
        self._registry = registry
        # None: the environment this server was built from is unknown (a test's build_deps), so the
        # sign-in settings are not compared and nothing restarts.
        self._base_env = None if base_env is None else dict(base_env)
        self._settings = settings
        self._clock = clock
        self._on_restart = on_restart
        self._db = db
        self._sessions = sessions
        self._throttle = throttle
        self._audit = audit
        self._schema_hash = schema_hash
        self._problems = list(problems or [])
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._acks: List[dict] = []
        self._done: Dict[str, dict] = {}
        self._enabled = False
        self._last_ok: Optional[float] = None
        self._last_attempt = float("-inf")
        self._applied: Optional[bool] = None
        self._restart_requested = False
        self.poll_s = POLL_S
        if initial is not None:
            self._accept(initial, run_commands=False)

    # --- the switch ---------------------------------------------------------------------------

    def enabled_now(self) -> bool:
        """True while the api's last answer said MCP is on and is at most STALE_S old."""
        return (self._enabled and self._last_ok is not None
                and self._monotonic() - self._last_ok <= STALE_S)

    @property
    def restart_requested(self) -> bool:
        return self._restart_requested

    # --- one round --------------------------------------------------------------------------------

    def report(self) -> dict:
        """What the app shows about this server: counts, sessions, lockouts, schema; no secret, no token."""
        out: Dict[str, Any] = {"version": __version__, "configured": self._settings is not None,
                               "applied": self._applied}
        if self._settings is not None:
            out["fingerprint"] = self._settings.signin_fingerprint
        if self._problems:
            out["problems"] = self._problems[:10]
        schema_hash = self._schema_hash()
        if isinstance(schema_hash, str) and _SHA256.fullmatch(schema_hash):
            out["schema_hash"] = schema_hash
        if self._db is None:
            return out
        out["enrolled_users"] = self._db.query_one("SELECT COUNT(*) AS n FROM users")["n"]
        out["kill_switch"] = self._db.get_flag(DISABLED_FLAG)
        if self._sessions is not None:
            active = self._sessions.list()
            out["active_sessions"] = len(active)
            out["sessions"] = [{"id": info.family_id[:SESSION_ID_REPORTED_CHARS], "username": info.username,
                                "client_id": info.client_id, "created_at": info.created_at,
                                "last_used_at": info.last_used_at, "expires_at": info.abs_expires_at}
                               for info in active[:MAX_REPORTED]]
        if self._throttle is not None:
            out["lockouts"] = [{"scope": scope, "username": name, "until": until}
                               for scope, name, until in self._throttle.active_lockouts()[:MAX_REPORTED]]
        if self._sessions is not None:
            out["client_last_used"] = self._sessions.last_used_by_client(MAX_REPORTED * 2)
        if self._registry is not None:
            out["registrations"] = self._registry.registrations()
        if self._policy is not None:
            out["exposure"] = self._policy.report()
        if self._passkeys is not None:
            out["rp_id"] = self._passkeys.rp_id
            out["passkeys_by_rp_id"] = self._passkeys.count_by_rp_id()
        if self._throttle is not None:
            out["failures_last_hour"] = self._throttle.recent_failures()
        out["recent_auth"] = self._recent_auth()
        return out

    def _recent_auth(self) -> List[dict]:
        """The latest sign-in events, newest first, for the app's feed: who, from where, how; never a secret."""
        rows = self._db.query(
            f"SELECT at, event, detail FROM auth_events WHERE event IN ({', '.join('?' * len(FEED_EVENTS))}) "
            "ORDER BY id DESC LIMIT ?", (*FEED_EVENTS, MAX_REPORTED))
        out = []
        for row in rows:
            try:
                detail = json.loads(row["detail"]) if row["detail"] else {}
            except ValueError:
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            out.append({"at": row["at"], "event": row["event"],
                        **{key: detail.get(key) for key in FEED_FIELDS if detail.get(key) is not None}})
        return out

    async def tick(self) -> bool:
        """One sync: report, acknowledge, take the answer, run its commands. True when the api answered."""
        async with self._lock:
            return await self._tick_locked()

    async def _tick_locked(self) -> bool:
        self._last_attempt = self._monotonic()
        try:
            payload = {"status": self.report(), "acks": list(self._acks)}
        except Exception as exc:
            logger.warning("MCP settings sync: status report failed (%s)", type(exc).__name__)
            payload = {"status": {"version": __version__}, "acks": list(self._acks)}
        status, body = await self._api.sync(payload)
        if body is None:
            if status in (401, 403):
                if self._enabled:
                    logger.warning("The api refused the settings sync (%s): MCP is off there, or this server's "
                                   "service token or address is not admitted. Serving as disabled.", status)
                self._enabled = False
            elif self._enabled and self._last_ok is not None and self._monotonic() - self._last_ok > STALE_S:
                logger.warning("The api has not answered a settings sync for %.0f s: serving as disabled.",
                               self._monotonic() - self._last_ok)
            return False
        sent = {ack["id"] for ack in payload["acks"]}
        self._acks = [ack for ack in self._acks if ack["id"] not in sent]
        self._accept(body, run_commands=True)
        return True

    def _accept(self, body: Mapping[str, Any], *, run_commands: bool) -> None:
        enabled = body.get("enabled") is True
        if run_commands:
            for command in (body.get("commands") if isinstance(body.get("commands"), list) else [])[:MAX_COMMANDS]:
                self._run(command)
        if self._registry is not None:
            self._registry.update(body.get("clients"), body.get("dcr_enabled"), body.get("registry_only"))
            received = body.get("registrations_received")
            self._registry.forget(received[:MAX_COMMANDS] if isinstance(received, list) else [])
        poll = body.get("poll_s")
        if isinstance(poll, (int, float)) and not isinstance(poll, bool):
            self.poll_s = min(max(float(poll), MIN_POLL_S), MAX_POLL_S)
        desired, problems = (None, []) if self._base_env is None else desired_settings(self._base_env, body)
        if self._base_env is None:
            pass
        elif desired is None:
            self._problems = problems
            self._applied = False if self._settings is not None else None
        else:
            self._problems = []
            self._applied = (self._settings is not None
                             and desired.signin_fingerprint == self._settings.signin_fingerprint)
            if not self._applied and not self._restart_requested:
                self._restart_requested = True
                logger.warning("The sign-in settings saved in the app differ from the ones this server runs; "
                               "restarting to apply them.")
        if self._policy is not None:
            problems = self._policy.update(body.get("policy"))
            if problems != self._policy_problems and problems:
                logger.warning("The app's MCP exposure settings have values this server cannot use (%s); their "
                               "fallbacks apply.", ", ".join(problems))
            self._policy_problems = problems
        if enabled != self._enabled:
            logger.info("MCP turned %s in the app's settings.", "on" if enabled else "off")
        self._enabled = enabled
        self._last_ok = self._monotonic()

    # --- commands --------------------------------------------------------------------------------

    def _run(self, command: Any) -> None:
        if not isinstance(command, Mapping) or not isinstance(command.get("id"), str):
            return
        command_id = command["id"]
        if not _COMMAND_ID.fullmatch(command_id):
            return
        if command_id in self._done:
            ack = self._done[command_id]
        else:
            try:
                ok, result = self._execute(command.get("kind"), command.get("args"))
            except Exception as exc:
                logger.warning("MCP settings command %s failed (%s)", command.get("kind"), type(exc).__name__)
                ok, result = False, "The MCP server could not run it"
            ack = {"id": command_id, "ok": ok, "result": result[:200]}
            self._done[command_id] = ack
            if len(self._done) > 500:
                self._done.pop(next(iter(self._done)))
        if all(item["id"] != command_id for item in self._acks):
            self._acks.append(ack)

    def _execute(self, kind: Any, args: Any) -> tuple:
        args = args if isinstance(args, Mapping) else {}
        if self._db is None or self._sessions is None or self._throttle is None:
            return False, "The MCP server is not configured yet"
        if kind == "enroll":
            username, token_hash = args.get("username"), args.get("token_hash")
            expires_at = args.get("expires_at")
            if (not isinstance(username, str) or not username.strip() or len(username) > 256
                    or not isinstance(token_hash, str) or not _SHA256.fullmatch(token_hash)
                    or isinstance(expires_at, bool) or not isinstance(expires_at, (int, float))):
                return False, "Malformed enrollment"
            add_enrollment(self._db, username.strip(), token_hash, clock=self._clock, expires_at=expires_at,
                           phone_approval=args.get("approval") is True)
            return True, "Enrollment link ready"
        if kind == "approve_enrollment":
            # The operator approved this link's re-enrolment on the phone (Face ID, signed by an approval device).
            token_hash = args.get("token_hash")
            if not isinstance(token_hash, str) or not _SHA256.fullmatch(token_hash):
                return False, "Malformed enrollment"
            now = self._clock()
            with self._db.tx() as conn:
                updated = conn.execute(
                    "UPDATE enrollments SET stepped_up_at = ?, stepup_via = 'phone' WHERE token_hash = ? "
                    "AND completed_at IS NULL AND expires_at > ? AND stepped_up_at IS NULL "
                    "AND stepup_via = 'phone_offered'",
                    (now, token_hash, now)).rowcount
            return (True, "Enrollment approved") if updated else (False, "No open enrollment has that link")
        if kind == "revoke_session":
            prefix = args.get("session_id")
            if not isinstance(prefix, str) or not _HEX.fullmatch(prefix):
                return False, "Malformed session id"
            matches = [info for info in self._sessions.list() if info.family_id.startswith(prefix)]
            if len(matches) != 1:
                return False, "No active session has that id" if not matches else "That id matches several sessions"
            info = matches[0]
            if not self._sessions.revoke(info.family_id, ADMIN_REVOKE_REASON):
                return False, "The session is no longer active"
            self._record("session_revoked", session_id=info.family_id, user_id=info.user_id,
                         username=info.username, client_id=info.client_id, source=AUDIT_SOURCE)
            return True, "Revoked 1 session"
        if kind == "revoke_client":
            client_id = args.get("client_id")
            if not valid_registry_client_id(client_id):
                return False, "Malformed client id"
            count = self._sessions.revoke_all(ADMIN_REVOKE_REASON, client_id=client_id)
            if count:
                self._record("session_revoked", count=count, client_id=client_id, source=AUDIT_SOURCE)
            return True, f"Revoked {count} session(s) of {client_id}"
        if kind == "revoke_all":
            username = args.get("username")
            user_id = None
            if username is not None:
                if not isinstance(username, str):
                    return False, "Malformed username"
                name = normalize_username(username)
                rows = [row for row in self._db.query("SELECT user_id, username FROM users")
                        if normalize_username(row["username"] or "") == name]
                if not rows:
                    return False, "No enrolled user has that name"
                user_id = rows[0]["user_id"]
            count = self._sessions.revoke_all(ADMIN_REVOKE_REASON, user_id=user_id)
            if count:
                detail = {} if user_id is None else {"user_id": user_id, "username": username}
                self._record("session_revoked", count=count, source=AUDIT_SOURCE, **detail)
            return True, f"Revoked {count} session(s)"
        if kind == "clear_lockout":
            username = args.get("username")
            if username is not None and not isinstance(username, str):
                return False, "Malformed username"
            lifted = self._throttle.clear(username)
            return True, f"Lifted {lifted} lockout(s)"
        return False, "Unknown command"

    def _record(self, event: str, **detail: Any) -> None:
        if self._audit is not None:
            self._audit.record(event, **detail)

    # --- loops --------------------------------------------------------------------------------------

    async def sync_soon(self) -> None:
        """A sync now, unless one ran in the last SOON_MIN_INTERVAL_S (a link opened just after it was made)."""
        if self._monotonic() - self._last_attempt < SOON_MIN_INTERVAL_S:
            return
        try:
            await self.tick()
        except Exception as exc:
            logger.warning("MCP settings sync failed (%s)", type(exc).__name__)

    async def run(self) -> None:
        """Sync every poll_s; once a restart is asked for, deliver the acknowledgements and call on_restart."""
        while True:
            try:
                await self.tick()
                if self._acks:
                    await self.tick()   # acknowledge at once, so the app shows the result without a poll's wait
            except Exception as exc:
                logger.warning("MCP settings sync failed (%s)", type(exc).__name__)
            if self._restart_requested:
                self._on_restart(RESTART_REASON)
                return
            await self._sleep(self.poll_s)
