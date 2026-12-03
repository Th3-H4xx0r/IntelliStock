"""Login throttling (review finding S-1): layered, soft limits that no attacker can turn into a hard lockout.

Every failed sign-in step (password, passkey or TOTP; an enrolment's password or step-up) is one login_failures
row, counted four ways: the client's address, its network (the /24 of an IPv4 address, the /64 of an IPv6 one),
the normalised username (strip().lower()[:128], so " Operator" and "operator" share one count), and everyone
(global). A scope locks when its failures inside its window reach its limit:

    scope    limit / window      first lockout   doubling, capped at
    ip       5 / 15 min          60 s            1 h
    net      20 / 15 min         300 s           1 h
    user     10 / 15 min         60 s            15 min
    global   50 / 10 min         600 s           600 s (fixed)

A lockout's level is the previous level + 1 when that scope's previous lockout is still running or ended no more
than 24 h ago, else 1, and it lasts min(first * 2 ** (level - 1), cap). The user cap is 15 minutes, not a day: a
guesser spread over many networks can only ever delay the operator, never lock them out (the old 24 h username
lockout was finding S-1). A request without an address (no socket peer) is counted under user and global only.

A known device skips all four. KnownDevices issues the mcp_device cookie (HttpOnly, Secure, SameSite=Strict,
Path=/login, 90 days, stored hashed and bound to the user) to a browser that completes a full sign-in. That
browser's password attempt for the same username is checked against the device alone: its failures count only
there, and DEVICE_MAX_FAILURES of them in a row forget the device. So a stolen cookie is worth ten guesses, and
the operator's own browser signs in through any lockout an attacker sets. The API's own password limiter has a
separate bucket for it too (contract section 4: trusted_device).

A lockout spends the failures that set it: only failures after a scope's last lockout count toward its next one,
so the first attempt after a lockout ends never re-locks at once. record_success spends the username's failures
for the user scope only (it moves that scope's set_at to now, keeping its level, so a success does not reset the
backoff); the address, network and global scopes still count them, so the operator signing in never hands a
guesser fresh attempts (review finding A-5). A known device's failures are deleted.

An enrolment (a 256-bit single-use link already in hand) is checked and counted in the ip and user scopes only
(ENROLL_SCOPES): a guesser spraying the global or a network lockout cannot keep the operator from enrolling
(review finding A-4).

record_failure is one BEGIN IMMEDIATE transaction, so two processes on the file never both set the same lockout.
on_lockout(scope, key, seconds) runs once per lockout set, after the transaction commits and outside it: scope
"ip", "net", "user" or "global", with the address, the network, the normalised username, or None.
"""
import hmac
import math
import sqlite3
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from mcp_server.authdb import AuthDB
from mcp_server.crypto import hash_token, new_token
from mcp_server.exposure import network_of

USERNAME_MAX_CHARS = 128
LEVEL_MEMORY_S = 86_400
FAILURE_RETENTION_S = 86_400
GLOBAL_SCOPE = "global"
SCOPES = ("ip", "net", "user", "global")
ENROLL_SCOPES = ("ip", "user")
_USER_SCOPE_PREFIX = "user:"  # keeps a username "global" off the global row
_IP_SCOPE_PREFIX = "ip:"
_NET_SCOPE_PREFIX = "net:"

DEVICE_COOKIE = "mcp_device"
DEVICE_COOKIE_PREFIX = "mcpdv_"
DEVICE_TTL_S = 90 * 86_400
DEVICE_MAX_FAILURES = 10
MAX_DEVICES_PER_USER = 10


def normalize_username(username: str) -> str:
    """The form failures and lockouts are keyed by: stripped, lower-cased, at most 128 characters."""
    return username.strip().lower()[:USERNAME_MAX_CHARS]


def _user_scope(name: str) -> str:
    return _USER_SCOPE_PREFIX + name


@dataclass(frozen=True)
class ScopeLimit:
    limit: int
    window_s: int
    first_s: int
    cap_s: int


DEFAULT_LIMITS = {
    "ip": ScopeLimit(limit=5, window_s=900, first_s=60, cap_s=3_600),
    "net": ScopeLimit(limit=20, window_s=900, first_s=300, cap_s=3_600),
    "user": ScopeLimit(limit=10, window_s=900, first_s=60, cap_s=900),
    "global": ScopeLimit(limit=50, window_s=600, first_s=600, cap_s=600),
}


class KnownDevices:
    """The mcp_device cookie: a browser that finished a full sign-in, bound to the user it signed in."""

    def __init__(self, db: AuthDB, *, clock, ttl_s: int = DEVICE_TTL_S) -> None:
        self._db = db
        self._clock = clock
        self._ttl_s = ttl_s

    def issue(self, user_id: str, username: str) -> str:
        """A new device token for the user; the user's oldest devices beyond MAX_DEVICES_PER_USER go."""
        token = new_token(DEVICE_COOKIE_PREFIX)
        with self._db.tx() as conn:
            now = self._clock()
            conn.execute("INSERT INTO known_devices (token_hash, user_id, username, created_at, expires_at, "
                         "last_used_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (hash_token(token), user_id, normalize_username(username), now, now + self._ttl_s, now))
            conn.execute("DELETE FROM known_devices WHERE user_id = ? AND token_hash NOT IN (SELECT token_hash FROM "
                         "known_devices WHERE user_id = ? ORDER BY created_at DESC LIMIT ?)",
                         (user_id, user_id, MAX_DEVICES_PER_USER))
        return token

    def match(self, token: Optional[str], username: str) -> Optional[str]:
        """The device's token hash when token is a live device of this username; else None."""
        if not isinstance(token, str) or not token.startswith(DEVICE_COOKIE_PREFIX) or len(token) > 128:
            return None
        row = self._db.query_one("SELECT token_hash, username, expires_at FROM known_devices WHERE token_hash = ?",
                                 (hash_token(token),))
        if row is None or row["expires_at"] <= self._clock():
            return None
        if not hmac.compare_digest(row["username"].encode("utf-8"), normalize_username(username).encode("utf-8")):
            return None
        return row["token_hash"]

    def touch(self, token_hash: str) -> None:
        self._db.query("UPDATE known_devices SET last_used_at = ? WHERE token_hash = ?", (self._clock(), token_hash))

    def forget(self, token_hash: str) -> None:
        self._db.query("DELETE FROM known_devices WHERE token_hash = ?", (token_hash,))

    def forget_user(self, user_id: str) -> int:
        """Forget every device of the user (a re-enrolment); how many."""
        with self._db.tx() as conn:
            return conn.execute("DELETE FROM known_devices WHERE user_id = ?", (user_id,)).rowcount

    def purge(self) -> None:
        self._db.query("DELETE FROM known_devices WHERE expires_at < ?", (self._clock(),))


class LoginThrottle:
    """Failure counts and lockouts on the auth store; see the module docstring for the rules."""

    def __init__(self, db: AuthDB, *, clock, on_lockout: Callable[[str, Optional[str], int], None],
                 limits: Optional[dict] = None, device_max_failures: int = DEVICE_MAX_FAILURES) -> None:
        self._db = db
        self._clock = clock
        self._on_lockout = on_lockout
        self._limits = {**DEFAULT_LIMITS, **(limits or {})}
        self._device_max_failures = device_max_failures

    def _scopes(self, name: str, ip: Optional[str],
                 kinds: Sequence[str] = SCOPES) -> List[Tuple[str, str, Optional[str], str, tuple]]:
        """(kind, lockout row key, reported key, failure filter, its parameters) for every scope that applies."""
        out = []
        net = network_of(ip)
        if ip is not None and net is not None:
            out.append(("ip", _IP_SCOPE_PREFIX + ip, ip, " AND ip = ?", (ip,)))
            out.append(("net", _NET_SCOPE_PREFIX + net, net, " AND net = ?", (net,)))
        out.append(("user", _user_scope(name), name, " AND username = ?", (name,)))
        out.append(("global", GLOBAL_SCOPE, None, "", ()))
        return [item for item in out if item[0] in kinds]

    def check(self, username: str, *, ip: Optional[str] = None, device: Optional[str] = None,
              scopes: Sequence[str] = SCOPES) -> Optional[int]:
        """Whole seconds left on the longest lockout that applies; None if none does, or for a known device."""
        if device is not None:
            return None
        now = self._clock()
        keys = [key for _, key, _, _, _ in self._scopes(normalize_username(username), ip, scopes)]
        rows = self._db.query(f"SELECT until FROM lockouts WHERE scope IN ({', '.join('?' * len(keys))})", keys)
        left = max((row["until"] - now for row in rows), default=0)
        return math.ceil(left) if left > 0 else None  # rounded up: never 0 while still locked

    def record_failure(self, username: str, kind: str, *, ip: Optional[str] = None,
                       device: Optional[str] = None, scopes: Sequence[str] = SCOPES) -> Optional[int]:
        """Count one failed step; the longest lockout it set, in seconds, or None.

        A known device's failure counts against the device alone; DEVICE_MAX_FAILURES in a row forget it.
        """
        name = normalize_username(username)
        if device is not None:
            with self._db.tx() as conn:
                now = self._clock()
                conn.execute("INSERT INTO login_failures (username, kind, at, device) VALUES (?, ?, ?, ?)",
                             (name, kind, now, device))
                count = conn.execute("SELECT COUNT(*) FROM login_failures WHERE device = ?", (device,)).fetchone()[0]
                if count >= self._device_max_failures:
                    conn.execute("DELETE FROM known_devices WHERE token_hash = ?", (device,))
                    conn.execute("DELETE FROM login_failures WHERE device = ?", (device,))
            return None
        triggered = []
        with self._db.tx() as conn:
            now = self._clock()
            conn.execute("INSERT INTO login_failures (username, kind, at, ip, net) VALUES (?, ?, ?, ?, ?)",
                         (name, kind, now, ip, network_of(ip)))
            for scope, key, shown, where, params in self._scopes(name, ip, scopes):
                seconds = self._maybe_lock(conn, now, key, where + " AND device IS NULL", params,
                                           self._limits[scope])
                if seconds is not None:
                    triggered.append((scope, shown, seconds))
        for scope, shown, seconds in triggered:
            self._on_lockout(scope, shown, seconds)
        return max((seconds for _, _, seconds in triggered), default=None)

    def record_success(self, username: str, *, device: Optional[str] = None) -> None:
        """Spend the username's failures for its user scope (set_at = now; the level stays) and delete the device's.

        The failures themselves stay, so the address, network and global scopes keep counting them.
        """
        with self._db.tx() as conn:
            now = self._clock()
            conn.execute("INSERT INTO lockouts (scope, until, level, set_at) VALUES (?, ?, 0, ?) "
                         "ON CONFLICT (scope) DO UPDATE SET set_at = MAX(lockouts.set_at, excluded.set_at)",
                         (_user_scope(normalize_username(username)), now, now))
            if device is not None:
                conn.execute("DELETE FROM login_failures WHERE device = ?", (device,))

    def active_lockouts(self) -> list:
        """(scope, key, until) for each lockout still running: key the address, network, username or None."""
        rows = self._db.query("SELECT scope, until FROM lockouts WHERE until > ? ORDER BY until DESC",
                              (self._clock(),))
        out = []
        for row in rows:
            scope = row["scope"]
            if scope == GLOBAL_SCOPE:
                out.append(("global", None, row["until"]))
            else:
                for kind, prefix in (("user", _USER_SCOPE_PREFIX), ("ip", _IP_SCOPE_PREFIX),
                                     ("net", _NET_SCOPE_PREFIX)):
                    if scope.startswith(prefix):
                        out.append((kind, scope[len(prefix):], row["until"]))
                        break
        return out

    def clear(self, username: Optional[str] = None) -> int:
        """Lift lockouts: one username's (its lockout and failures), or with None every lockout and failure.

        The lockout rows go too, so the next lockout starts again at level 1. Returns how many running lockouts
        were lifted. The operator's unlock: from the app's MCP settings or the admin CLI.
        """
        with self._db.tx() as conn:
            now = self._clock()
            if username is None:
                lifted = conn.execute("SELECT COUNT(*) FROM lockouts WHERE until > ?", (now,)).fetchone()[0]
                conn.execute("DELETE FROM lockouts")
                conn.execute("DELETE FROM login_failures")
                return lifted
            name = normalize_username(username)
            scope = _user_scope(name)
            lifted = conn.execute("SELECT COUNT(*) FROM lockouts WHERE scope = ? AND until > ?",
                                  (scope, now)).fetchone()[0]
            conn.execute("DELETE FROM lockouts WHERE scope = ?", (scope,))
            conn.execute("DELETE FROM login_failures WHERE username = ?", (name,))
            return lifted

    def recent_failures(self, since_s: float = 3_600) -> int:
        """How many failures were counted in the last since_s seconds (the app's sign-in feed)."""
        row = self._db.query_one("SELECT COUNT(*) AS n FROM login_failures WHERE at > ?", (self._clock() - since_s,))
        return row["n"]

    def purge(self) -> None:
        """Delete failures older than a day, and lockouts that ended over a day ago (they no longer raise a level)."""
        with self._db.tx() as conn:
            now = self._clock()
            conn.execute("DELETE FROM login_failures WHERE at < ?", (now - FAILURE_RETENTION_S,))
            conn.execute("DELETE FROM lockouts WHERE until < ?", (now - LEVEL_MEMORY_S,))

    def _maybe_lock(self, conn: sqlite3.Connection, now: float, key: str, where: str, params: tuple,
                    rule: ScopeLimit) -> Optional[int]:
        """Lock key if rule.limit failures matching where (a fixed clause, never caller text) fall in its window."""
        prev = conn.execute("SELECT level, set_at, until FROM lockouts WHERE scope = ?", (key,)).fetchone()
        since = now - rule.window_s if prev is None else max(now - rule.window_s, prev["set_at"])
        count = conn.execute(f"SELECT COUNT(*) FROM login_failures WHERE at > ?{where}",
                             (since,) + params).fetchone()[0]
        if count < rule.limit:
            return None
        # Remembered from the previous lockout's end (negative while it still runs), so the cap holds.
        level = prev["level"] + 1 if prev is not None and now - prev["until"] <= LEVEL_MEMORY_S else 1
        seconds = min(rule.first_s * 2 ** min(level - 1, 30), rule.cap_s)
        conn.execute(
            "INSERT INTO lockouts (scope, until, level, set_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (scope) DO UPDATE SET "
            "until = excluded.until, level = excluded.level, set_at = excluded.set_at",
            (key, now + seconds, level, now),
        )
        return seconds
