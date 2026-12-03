"""Per-brokerage account reads for the routes that show many accounts at once.

GET /widget/accounts (the MCP tool get_account_summary, and the iOS widget) read
every instance in turn: the full instance (with its backtests), its brokerage's
portfolio history and a full broker live state, one instance after another.
Production has 24 instances linked to 6 brokerages, 17 of them on one account,
so one call made ~140 sequential broker requests and took 22-47 s.

SnapshotCache reads each distinct key (a brokerage) once, all keys at the same
time on one bounded pool, and waits for them together up to a deadline. A key
that misses the deadline comes back as Late, which the caller reports as
unavailable; its read keeps running and fills the cache when it lands, so the
next call is served. A successful read is kept and served while younger than
fresh_s; past refresh_after_s a hit also starts a background read
(stale-while-revalidate). A failed read is never stored, so a failure is never
served as data, and a key is read by at most one worker at a time
(single-flight), however many requests ask for it.

Thread safety: the pool's workers call fetch(key) concurrently for DIFFERENT
keys. Nothing here shares a connection across threads: the store takes its own
pooled connection per operation, and each broker read builds its own request.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any, Callable, Hashable, Iterable, Optional


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


FRESH_S = _env_float("ACCOUNT_SNAPSHOT_FRESH_SEC", 15.0)
REFRESH_AFTER_S = _env_float("ACCOUNT_SNAPSHOT_REFRESH_AFTER_SEC", 5.0)
# The whole call must answer in under a second, so a broker gets 0.8 s.
DEADLINE_S = _env_float("ACCOUNT_SNAPSHOT_DEADLINE_SEC", 0.8)
WORKERS = max(2, int(_env_float("ACCOUNT_SNAPSHOT_WORKERS", 16)))


@dataclass(frozen=True)
class Snapshot:
    """One successful read: what fetch returned and when the read started (epoch seconds)."""
    value: Any
    as_of: float


@dataclass(frozen=True)
class Late:
    """The read did not finish within the deadline; it may still land in the cache."""
    deadline_s: float


class SnapshotCache:
    """Successful reads by key, read concurrently, at most one read per key at a time."""

    def __init__(self, fetch: Callable[[Hashable], Any], *, pool: ThreadPoolExecutor,
                 fresh_s: float = FRESH_S, refresh_after_s: float = REFRESH_AFTER_S,
                 clock: Callable[[], float] = time.time) -> None:
        self._fetch = fetch
        self._pool = pool
        self.fresh_s = fresh_s
        self.refresh_after_s = refresh_after_s
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[Hashable, Snapshot] = {}
        self._inflight: dict[Hashable, Future] = {}

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def _start(self, key: Hashable, *, join: bool = True) -> Future:
        """The read in flight for key (join), else a new one."""
        with self._lock:
            running = self._inflight.get(key)
            if join and running is not None:
                return running
            started = self._clock()
            future = self._pool.submit(self._fetch, key)
            self._inflight[key] = future
        future.add_done_callback(lambda done: self._finish(key, done, started))
        return future

    def _finish(self, key: Hashable, future: Future, started: float) -> None:
        with self._lock:
            if self._inflight.get(key) is future:
                del self._inflight[key]
            if future.cancelled() or future.exception() is not None:
                return  # a failure is never stored
            current = self._entries.get(key)
            if current is None or current.as_of <= started:
                self._entries[key] = Snapshot(future.result(), started)

    def get_many(self, keys: Iterable[Hashable], *, fresh: bool = False,
                 deadline_s: Optional[float] = None) -> dict:
        """key -> Snapshot, the exception its read raised, or Late.

        Without fresh, a stored read younger than fresh_s is returned at once
        (and replaced in the background once older than refresh_after_s);
        anything else is read now. fresh=True reads every key now, joining no
        read that started before the call. All reads run at once; the call
        waits at most deadline_s for them together.
        """
        if deadline_s is None:
            deadline_s = DEADLINE_S
        out: dict = {}
        pending: dict[Hashable, Future] = {}
        now = self._clock()
        for key in dict.fromkeys(keys):
            with self._lock:
                entry = self._entries.get(key)
            age = None if entry is None else now - entry.as_of
            if not fresh and entry is not None and age < self.fresh_s:
                out[key] = entry
                if age >= self.refresh_after_s:
                    self._start(key)  # stale-while-revalidate
                continue
            pending[key] = self._start(key, join=not fresh)
        if pending:
            wait(pending.values(), timeout=max(0.0, deadline_s))
        for key, future in pending.items():
            if not future.done():
                out[key] = Late(deadline_s)
            elif future.exception() is not None:
                out[key] = future.exception()
            else:
                # The stored entry when this read landed; otherwise (a newer
                # read already replaced it) the result with this read's start.
                with self._lock:
                    entry = self._entries.get(key)
                out[key] = entry if entry is not None and entry.value is future.result() \
                    else Snapshot(future.result(), now)
        return out


_pool: Optional[ThreadPoolExecutor] = None
_pool_lock = threading.Lock()


def pool() -> ThreadPoolExecutor:
    """The process's bounded pool for account reads, created on first use (never at import)."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="account-read")
        return _pool
