"""The OAuth clients this server signs in, and dynamic client registration held for the operator's approval.

Every client is an entry of the registry the operator keeps in the app
(backend/mcp_settings.py), which each settings sync delivers (settings_sync)
and which applies at once, without a restart. The api seeds that registry once
with the legacy built-in client (MCP_JARVIS_CLIENT_ID and
MCP_JARVIS_REDIRECT_URI, same id and redirect URI, so its sessions carry on)
and from then on says "registry_only" in every sync answer. Until a sync says
so (an api that predates the registry seed, or before the first sync), the
built-in client works exactly as it always did: one exact loopback redirect
URI, and a registry entry with its id is left out. All of them are public clients:
no secret, PKCE S256, scope mcp. A registry client's redirect URIs follow
RFC 8252: a loopback URI (http on 127.0.0.1, [::1] or localhost) matches the
same scheme, host and path on any port (section 7.3); an https URI matches only
itself (config.redirect_matches).

To the SDK's handlers only an approved, enabled client exists (lookup): an
unknown, pending or turned-off client cannot start a sign-in, redeem a code,
refresh, or have an access token accepted. A code and a refresh family carry
the client that started them, and the provider and the SDK check that the
client presenting one is that client.

Dynamic registration (RFC 7591, POST /register on the SDK's
RegistrationHandler) is off unless the operator turns it on in the app. A
registration is never trusted: register() keeps it here as pending, the next
sync reports it, the api adds it to the registry as a pending client, and it
can sign in only after the operator approves it there with their password. At
most MAX_PENDING registrations wait at once (here and in the registry together)
and at most REGISTRATIONS_PER_HOUR are taken in an hour. A registration must be
public (token_endpoint_auth_method "none"), ask for scope mcp at most, the code
and refresh grants and response type code only, and give 1 to MAX_REDIRECT_URIS
loopback or https redirect URIs.
"""
import json
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Tuple

from mcp.server.auth.provider import RegistrationError
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull
from pydantic import AnyUrl

from mcp_server.authdb import AuthDB
from mcp_server.config import (
    MAX_REDIRECT_URIS,
    SCOPE,
    Settings,
    canonical_redirect_uri,
    clean_client_name,
    redirect_matches,
    valid_registry_client_id,
)

GRANT_TYPES = ("authorization_code", "refresh_token")
JARVIS_NAME = "Jarvis"
UNNAMED_CLIENT = "Unnamed app"
MAX_PENDING = 10
REGISTRATIONS_PER_HOUR = 10
REGISTRATION_WINDOW_S = 3600
REGISTRATION_TTL_S = 86_400   # a registration the api has not taken within a day is dropped
MAX_REGISTRY_ENTRIES = 100
STATUSES = ("approved", "pending")


def jarvis_client(settings: Settings) -> Optional[OAuthClientInformationFull]:
    """The legacy built-in client: public, PKCE only, one exact redirect URI, scope mcp; None without a redirect URI."""
    if not settings.jarvis_redirect_uri:
        return None
    return OAuthClientInformationFull(
        client_id=settings.jarvis_client_id,
        redirect_uris=[AnyUrl(settings.jarvis_redirect_uri)],
        token_endpoint_auth_method="none",
        grant_types=list(GRANT_TYPES),
        response_types=["code"],
        scope=SCOPE,
        client_name=JARVIS_NAME,
    )


class RegistryClient(OAuthClientInformationFull):
    """A registry client as the SDK's handlers see it: redirect URIs matched by config.redirect_matches."""

    def redirect_allowed(self, uri: str) -> bool:
        return any(redirect_matches(str(registered), uri) for registered in self.redirect_uris or [])

    def validate_redirect_uri(self, redirect_uri: Optional[AnyUrl]) -> AnyUrl:
        # Never the SDK's fallback to a sole registered URI: the request must name the one it uses.
        if redirect_uri is not None and self.redirect_allowed(str(redirect_uri)):
            return redirect_uri
        raise InvalidRedirectUriError("redirect_uri is required and must be one this client registered")


@dataclass(frozen=True)
class ClientEntry:
    """One registry entry as a sync delivers it."""
    client_id: str
    name: str
    redirect_uris: Tuple[str, ...]
    enabled: bool
    status: str

    @property
    def active(self) -> bool:
        return self.enabled and self.status == "approved"


def parse_entry(item: Any) -> Optional[ClientEntry]:
    """A sync's registry entry, or None when any field breaks a rule (the entry is then left out)."""
    if not isinstance(item, dict):
        return None
    client_id, name, uris = item.get("client_id"), clean_client_name(item.get("name")), item.get("redirect_uris")
    if not valid_registry_client_id(client_id) or name is None or not isinstance(uris, list):
        return None
    if not 1 <= len(uris) <= MAX_REDIRECT_URIS or any(canonical_redirect_uri(uri) != uri for uri in uris):
        return None
    enabled, status = item.get("enabled"), item.get("status")
    if not isinstance(enabled, bool) or status not in STATUSES:
        return None
    return ClientEntry(client_id=client_id, name=name, redirect_uris=tuple(dict.fromkeys(uris)), enabled=enabled,
                       status=status)


def _sdk_client(entry: ClientEntry) -> RegistryClient:
    return RegistryClient(
        client_id=entry.client_id,
        redirect_uris=[AnyUrl(uri) for uri in entry.redirect_uris],
        token_endpoint_auth_method="none",
        grant_types=list(GRANT_TYPES),
        response_types=["code"],
        scope=SCOPE,
        client_name=entry.name,
    )


def _registration_problem(info: OAuthClientInformationFull) -> Optional[str]:
    """Why a registration request cannot be taken, or None."""
    if info.token_endpoint_auth_method != "none" or info.client_secret is not None:
        return "only public clients register here: token_endpoint_auth_method must be \"none\""
    if set(info.grant_types) - set(GRANT_TYPES) or "authorization_code" not in info.grant_types:
        return "grant_types may only be authorization_code and refresh_token"
    if list(info.response_types) != ["code"]:
        return "response_types must be [\"code\"]"
    if info.scope is not None and info.scope.split() != [SCOPE]:
        return f"scope must be {SCOPE}"
    if not info.redirect_uris or len(info.redirect_uris) > MAX_REDIRECT_URIS:
        return f"give 1 to {MAX_REDIRECT_URIS} redirect_uris"
    if info.client_name is not None and clean_client_name(info.client_name) is None:
        return "client_name must be 1 to 80 characters"
    return None


class ClientRegistry:
    """The registry the last sync delivered (and, until it says registry_only, the legacy built-in client),
    and the registrations waiting to reach the api."""

    def __init__(self, settings: Settings, db: Optional[AuthDB] = None, *, clock: Callable[[], float] = time.time,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self._settings = settings
        self._jarvis = jarvis_client(settings)
        self._db = db
        self._clock = clock
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._entries: Dict[str, ClientEntry] = {}
        self._clients: Dict[str, RegistryClient] = {}
        self._dcr_enabled = False
        self._registry_only = False
        self._taken: Deque[float] = deque()

    # --- what a sync delivers ---------------------------------------------------------------------

    def update(self, entries: Any, dcr_enabled: Any, registry_only: Any = False) -> None:
        """Replace the registry with a sync's; an invalid entry is left out.

        registry_only True: the registry lists every client, the built-in one too
        (seeded with its id and redirect URI), and the built-in client is not used.
        Otherwise the built-in client is in force and an entry naming its id is left out.
        """
        only = registry_only is True
        builtin_id = None if only or self._jarvis is None else self._settings.jarvis_client_id
        parsed: Dict[str, ClientEntry] = {}
        for item in (entries if isinstance(entries, list) else [])[:MAX_REGISTRY_ENTRIES]:
            entry = parse_entry(item)
            if entry is None or entry.client_id == builtin_id or entry.client_id in parsed:
                continue
            parsed[entry.client_id] = entry
        clients = {client_id: _sdk_client(entry) for client_id, entry in parsed.items() if entry.active}
        with self._lock:
            self._entries, self._clients = parsed, clients
            self._dcr_enabled = dcr_enabled is True
            self._registry_only = only
        self.forget(parsed)

    @property
    def dcr_enabled(self) -> bool:
        return self._dcr_enabled

    # --- lookups ------------------------------------------------------------------------------------

    @property
    def registry_only(self) -> bool:
        return self._registry_only

    def lookup(self, client_id: Any) -> Optional[OAuthClientInformationFull]:
        """The client if it may sign in now (an approved and enabled registry client, or the built-in one while it
        is in force), else None."""
        if self.is_builtin(client_id):
            return self._jarvis
        return self._clients.get(client_id) if isinstance(client_id, str) else None

    def is_active(self, client_id: Any) -> bool:
        return self.lookup(client_id) is not None

    def is_builtin(self, client_id: Any) -> bool:
        """True for the legacy built-in client's id while that client is in force (exact redirect URI)."""
        return (self._jarvis is not None and not self._registry_only
                and client_id == self._settings.jarvis_client_id)

    def name(self, client_id: Any) -> Optional[str]:
        """The name the sign-in page shows for a client, or None for one it does not know."""
        if self.is_builtin(client_id):
            return JARVIS_NAME
        entry = self._entries.get(client_id) if isinstance(client_id, str) else None
        if entry is not None:
            return entry.name
        row = self._registration_row(client_id)
        return None if row is None else row["name"]

    def inactive_reason(self, client_id: Any) -> Optional[str]:
        """"pending" or "disabled" for a client known here that may not sign in; None otherwise."""
        if not isinstance(client_id, str) or self.is_active(client_id):
            return None
        entry = self._entries.get(client_id)
        if entry is not None:
            return "pending" if entry.status == "pending" else "disabled"
        return "pending" if self._registration_row(client_id) is not None else None

    # --- dynamic registration -------------------------------------------------------------------------

    def admission(self) -> Optional[str]:
        """None when a registration may be taken now; "rate" or "full" when it may not."""
        if self._db is None or self._pending_count() >= MAX_PENDING:
            return "full"
        now = self._monotonic()
        with self._lock:
            while self._taken and now - self._taken[0] > REGISTRATION_WINDOW_S:
                self._taken.popleft()
            return "rate" if len(self._taken) >= REGISTRATIONS_PER_HOUR else None

    def register(self, info: OAuthClientInformationFull) -> None:
        """Keep a registration as pending (RegistrationError when it breaks a rule or no room is left)."""
        problem = _registration_problem(info)
        if problem is None and not valid_registry_client_id(info.client_id):
            problem = "client_id is not valid"
        if problem is not None:
            raise RegistrationError("invalid_client_metadata", problem)
        uris = [canonical_redirect_uri(str(uri)) for uri in info.redirect_uris or []]
        if None in uris or len(set(uris)) != len(uris):
            raise RegistrationError("invalid_redirect_uri", "each redirect URI must be http on 127.0.0.1, [::1] or "
                                    "localhost, or https, with a plain path and no query or fragment")
        if self.admission() is not None or self._db is None:
            raise RegistrationError("invalid_client_metadata", "registration is not available right now")
        name = clean_client_name(info.client_name or "") or UNNAMED_CLIENT
        with self._db.tx() as conn:
            waiting = conn.execute("SELECT COUNT(*) FROM client_registrations").fetchone()[0]
            if waiting + self._registry_pending() >= MAX_PENDING:
                raise RegistrationError("invalid_client_metadata", "registration is not available right now")
            conn.execute("INSERT INTO client_registrations (client_id, name, redirect_uris, registered_at) "
                         "VALUES (?, ?, ?, ?)", (info.client_id, name, json.dumps(uris), self._clock()))
        with self._lock:
            self._taken.append(self._monotonic())

    def registrations(self) -> List[dict]:
        """The registrations not yet in the registry, oldest first: what the next sync reports."""
        if self._db is None:
            return []
        rows = self._db.query("SELECT client_id, name, redirect_uris, registered_at FROM client_registrations "
                              "ORDER BY registered_at, client_id LIMIT ?", (MAX_PENDING,))
        return [{"client_id": row["client_id"], "name": row["name"], "redirect_uris": json.loads(row["redirect_uris"]),
                 "registered_at": row["registered_at"]} for row in rows]

    def forget(self, client_ids: Iterable[Any]) -> None:
        """Drop the registrations the api has taken (it lists them, or acknowledged them)."""
        ids = [client_id for client_id in client_ids if isinstance(client_id, str)] if client_ids else []
        if self._db is None or not ids:
            return
        with self._db.tx() as conn:
            conn.executemany("DELETE FROM client_registrations WHERE client_id = ?", [(item,) for item in ids])

    def purge(self) -> None:
        """Drop registrations the api has not taken within REGISTRATION_TTL_S."""
        if self._db is not None:
            self._db.query("DELETE FROM client_registrations WHERE registered_at < ?",
                           (self._clock() - REGISTRATION_TTL_S,))

    def _registry_pending(self) -> int:
        return sum(1 for entry in self._entries.values() if entry.status == "pending")

    def _pending_count(self) -> int:
        waiting = 0 if self._db is None else self._db.query_one("SELECT COUNT(*) AS n FROM client_registrations")["n"]
        return waiting + self._registry_pending()

    def _registration_row(self, client_id: Any):
        if self._db is None or not isinstance(client_id, str):
            return None
        return self._db.query_one("SELECT name FROM client_registrations WHERE client_id = ?", (client_id,))
