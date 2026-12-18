"""The forward worker: capture listings, forecast at the cutoff, grade.

    python -m tennis.worker

Off unless TENNIS_WORKER_ENABLED=1; it then captures fixtures, quotes, ranking
snapshots and results. Forecasts are issued only when TENNIS_FORECASTS_ENABLED=1
as well. It reads public data with GET requests and writes only the Tennis*
tables. It holds no broker or venue credentials and cannot place an order.
"""
from __future__ import annotations

import gc
import os
import signal
import socket
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from tennis import forward, names
from tennis.providers import ProviderError

TOURS = ("atp", "wta")
LOAD_ORDER = ("wta", "atp")      # the larger history first: the peak is then its load beside the smaller one
QUOTE_WINDOW = 7 * 3600          # keep quotes from seven hours before the start
GRADE_WINDOW_DAYS = 45
EXPIRE_DAYS = 21
RANK_LISTS = ("espn", "wta", "tennisabstract")      # providers whose stored ranking lists are read
DEEP_EVERY = 3600                                    # seconds between reads of a full-depth list


def enabled(name: str) -> bool:
    return os.environ.get(name, "0").strip().lower() in ("1", "true", "yes", "on")


def _shift(now: str, **delta) -> str:
    moved = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ") + timedelta(**delta)
    return moved.strftime("%Y-%m-%dT%H:%M:%SZ")


class _Known:
    """Stored fixtures by key, read once each per cycle."""

    def __init__(self, repo):
        self.repo, self.seen = repo, {}

    def get(self, key):
        if key not in self.seen:
            self.seen[key] = self.repo.fixture(key)
        return self.seen[key]


def _same(a, b) -> bool:
    keys = ("winner", "status", "final", "source")
    return a is not None and all(a.get(k) == b.get(k) for k in keys)


def _short(exc) -> str:
    return f"{type(exc).__name__}: {str(exc)[:300]}"


def cycle(repo, feeds, histories, now: str, forecasts_enabled: bool, renew=lambda: True) -> Counter:
    """One pass. histories maps tour -> data.History, or None when it is not loaded.

    A failing read costs only its source and a failing step only itself; both
    are recorded in health and the rest of the pass goes on. renew() keeps the
    lease before each tour; once it is lost the pass stops and writes nothing more.
    """
    done, providers, failed = Counter(fixtures=0, quotes=0, forecasts=0, skips=0, grades=0), {}, []
    tracked = repo.open_fixtures()

    def attempt(name, read):
        try:
            value = read()
            providers[name] = {"ok": True, "at": now}
            return value
        except Exception as exc:                          # an unexpected error, too, costs only this source
            message = str(exc)[:300] if isinstance(exc, ProviderError) else _short(exc)
            providers[name] = {"ok": False, "at": now, "error": message}
            return None

    def step(name, tour, work) -> None:
        try:
            work()
        except Exception as exc:                          # one step's failure costs only that step
            failed.append({"step": name, "tour": tour, "error": _short(exc)})
            print(f"tennis-worker: {name} {tour} failed: {_short(exc)}", flush=True)

    for tour in TOURS:
        page = attempt(f"espn:{tour}", lambda: feeds.rankings(tour))
        if page and page[1]:
            as_of, rows = page
            done["ranking_snapshots"] += repo.save_observation({
                "id": f"espn:{tour}:{as_of}", "provider": "espn", "tour": tour, "as_of": as_of,
                "rows": [list(r) for r in rows], "first_seen": now})

    for tour in getattr(feeds, "deep_tours", ()):
        page = attempt(f"ranks:{tour}", lambda: feeds.deep_rankings(tour))
        if page and page[1]:
            as_of, rows = page
            done["ranking_snapshots"] += repo.save_observation({
                "id": f"wta:{tour}:{as_of}", "provider": "wta", "tour": tour, "as_of": as_of,
                "rows": [list(r) for r in rows], "first_seen": now})

    approved = {(a["provider"], a["tour"], a["key"]): a.get("player") for a in repo.aliases("approved")}
    known, data_state = _Known(repo), {}
    events = {(venue, entry["event_key"]): f for f in tracked for venue, entry in f.get("listings", {}).items()}
    for tour in TOURS:
        if not renew():
            done["lease_lost"] += 1
            return done                                   # another worker holds the lease now
        history = histories.get(tour)
        data_state[tour] = "missing" if history is None else history.fingerprint
        listings = []
        for venue, read in feeds.venues.items():
            keys = [f["listings"][venue]["event_key"] for f in tracked
                    if f["tour"] == tour and venue in f.get("listings", {})]
            listings += attempt(f"{venue}:{tour}", lambda: read(tour, now, keys)) or []
        if history is None:
            continue
        step("capture", tour, lambda: _capture(repo, history, tour, listings, known, approved, events, now, done))
        if forecasts_enabled:
            step("forecast", tour, lambda: _forecast(repo, history, tour, approved, now, done))
        step("grade", tour, lambda: _grade(repo, history, tour, now, done))

    step("expire", None, lambda: _expire(repo, now))
    repo.set_health({"last_cycle": now, "forecasts_enabled": bool(forecasts_enabled),
                     "providers": providers, "data": data_state, "summary": dict(done),
                     "refresh_errors": sorted(getattr(feeds, "refresh_errors", {})),
                     "step_errors": failed, "error": None, "error_at": None})     # a clean pass clears the last failure
    return done


def _capture(repo, history, tour, listings, known, approved, events, now, done) -> None:
    """One tour's listings as fixtures, quotes and venue results."""
    fixtures, held = forward.merge(listings, history.directory, history.table, known, approved,
                                   {k: f for k, f in events.items() if f["tour"] == tour})
    for item in held:
        if repo.alias(item["provider"], item["tour"], item["key"]) is None:
            repo.save_alias(item)
            done["quarantined"] += 1
    by_event = {}
    for fixture in fixtures:
        known.seen[fixture["id"]] = repo.upsert_fixture(fixture, now)
        done["fixtures"] += 1
        for venue, entry in fixture["listings"].items():
            by_event[venue, entry["event_key"]] = fixture
    for listing in listings:
        fixture = by_event.get((listing.venue, listing.event_key))
        if fixture is None:
            continue
        ahead = forward._seconds(fixture["scheduled_start"], now)
        if listing.state == "open" and 0 < ahead <= QUOTE_WINDOW:
            done["quotes"] += repo.add_quote(forward.quote_doc(listing, fixture, now))
        outcome = forward.outcome_from_listing(listing, fixture)
        if outcome and not _same(repo.latest_outcome(fixture["id"]), outcome):
            latest = repo.latest_outcome(fixture["id"])
            if not (latest and latest.get("final")):          # a venue never overrides the record
                repo.add_outcome(fixture["id"], {**outcome, "at": now})


def _expire(repo, now) -> None:
    for fixture in repo.open_fixtures():
        if fixture["scheduled_start"] < _shift(now, days=-EXPIRE_DAYS):
            repo.upsert_fixture({**fixture, "status": "expired", "settled": True}, now)


def _forecast(repo, history, tour, approved, now, done) -> None:
    due = []
    for fixture in repo.open_fixtures():
        if fixture["tour"] != tour:
            continue
        cohort = forward.decide(fixture, now)
        if cohort != "wait" and repo.forecast(f"forward:{fixture['id']}:primary") is None:
            due.append((fixture, cohort))
    if not due:
        return
    lists = [o for provider in RANK_LISTS for o in repo.observations(provider)]
    history.rankings = forward.rank_releases(
        lists, getattr(history, "rank_obs", ()), history.directory, tour, approved)
    clock, model = forward.Clock(history), repo.champion()
    for fixture, cohort in sorted(due, key=lambda d: d[0]["anchor_day"]):
        if _already_forecast(repo, fixture):
            continue
        doc = forward.forecast(fixture, cohort, clock, history, model, now)
        if repo.insert_forecast(doc):
            done["forecasts" if doc["status"] == "issued" else "skips"] += 1


def _pair(fixture_key: str) -> list:
    return fixture_key.split("|")[1:3]


def _already_forecast(repo, fixture) -> bool:
    """True when this pair already has a forecast for a start within SAME_MATCH under another key."""
    start, hours = fixture["scheduled_start"], forward.SAME_MATCH / 3600
    near = repo.forecasts_between(_shift(start, hours=-hours), _shift(start, hours=hours))
    return any(d.get("status") == "issued" and d.get("tour") == fixture["tour"]
               and d["fixture_key"] != fixture["id"] and _pair(d["fixture_key"]) == _pair(fixture["id"])
               for d in near)


def _record_for(history, fixture, now):
    """The one match record that is this fixture's result, or None.

    Only after the scheduled start, only from the same tournament, and only when
    it is the single such record dated from two weeks before the scheduled day
    (a record may carry its tournament's first Monday) to three days after.
    """
    if now <= fixture["scheduled_start"]:
        return None
    day = forward._t(fixture["scheduled_start"]).date().toordinal()

    def event(raw):
        found = history.table.resolve(fixture["tour"], raw)
        return found.name if found else names.competition(raw)[0]

    mine = event(fixture.get("tournament"))
    records = [r for r in history.results.get(frozenset((fixture["a"], fixture["b"])), ())
               if day - 14 <= r["day"] <= day + 3 and r.get("tournament") and event(r["tournament"]) == mine]
    return records[0] if len(records) == 1 else None


def _grade(repo, history, tour, now, done) -> None:
    window = repo.forecasts_between(_shift(now, days=-GRADE_WINDOW_DAYS), _shift(now, days=2))
    for doc in window:
        if doc.get("status") != "issued" or doc.get("tour") != tour:
            continue
        key = doc["fixture_key"]
        outcome = repo.latest_outcome(key)
        if not (outcome and outcome.get("final")):
            fixture = repo.fixture(key)
            record = _record_for(history, fixture, now) if fixture else None
            if record is not None:
                repo.add_outcome(key, {**forward.outcome_from_record(record, fixture), "at": now})
                repo.upsert_fixture({**fixture, "status": "closed", "settled": True}, now)
                outcome = repo.latest_outcome(key)
        latest = repo.latest_grade(doc["id"])
        if outcome and (latest is None or latest.get("outcome_revision") != outcome["revision"]):
            repo.add_grade(doc["id"], {**forward.grade(doc, outcome), "at": now})
            done["grades"] += 1


def run_once(repo, feeds, histories, now: str, forecasts_enabled: bool, *, owner: str,
             clock: float, ttl: float):
    """A cycle if this worker holds the lease, else None."""
    if not repo.acquire_lease(owner, clock, ttl):
        return None
    return cycle(repo, feeds, histories, now, forecasts_enabled)


def tick(repo, feeds, state, now: str, *, owner: str, ttl: float, clock, load, forecasts_enabled: bool):
    """One pass of the loop: the day's history load, then a cycle. None without the lease.

    The lease is renewed after the load, which can take minutes, and before each
    tour, so a second worker cannot take over halfway through a pass.
    """
    def renew() -> bool:
        return repo.acquire_lease(owner, clock(), ttl)

    if not renew():
        return None
    if state["loaded_on"] != now[:10]:
        state["histories"] = {}                           # yesterday's go first: two days never share memory
        gc.collect()
        try:
            state["histories"], state["loaded_on"] = load(), now[:10]
            repo.set_health({"data_error": None, "data_error_at": None})
        except Exception as exc:                          # keep capturing health; retry next cycle
            repo.set_health({"data_error": _short(exc), "data_error_at": now})
        _prune_quotes(repo, now)
        if not renew():
            return None
    return cycle(repo, feeds, state["histories"], now, forecasts_enabled, renew=renew)


def _prune_quotes(repo, now: str) -> None:
    """Drop quotes older than the TennisQuotes retention window (db/schema.py)."""
    from db import schema

    days = schema.spec("TennisQuotes").retention.days()
    if days:
        repo.prune_quotes(_shift(now, days=-days))


class LiveFeeds:
    """The real providers. Each call is a public GET."""

    def __init__(self):
        from tennis.providers import espn, kalshi, polymarket, wta
        self._espn, self._kalshi, self._pm, self._wta = espn, kalshi, polymarket, wta
        self.deep_tours, self._deep_at = ("wta",), 0.0
        self._milestones, self.refresh_errors = (None, None), {}
        self.venues = {"polymarket": self._polymarket, "kalshi": self._kalshi_read}

    def rankings(self, tour):
        if tour == TOURS[0]:
            self.refresh_errors = {}                     # first read of a cycle
        return self._espn.fetch(tour)

    def deep_rankings(self, tour):
        """The WTA's full list, read at most once every DEEP_EVERY seconds; None in between."""
        if tour != "wta" or time.time() - self._deep_at < DEEP_EVERY:
            return None
        page = self._wta.fetch()
        self._deep_at = time.time()
        return page

    def _each(self, refresh, keys) -> list:
        """Refresh tracked keys; one dead key costs only itself, and is reported in health."""
        if not keys:
            return []
        try:
            return refresh(keys)
        except ProviderError:
            found = []
            for key in keys:
                try:
                    found += refresh([key])
                except ProviderError as exc:
                    self.refresh_errors[key] = str(exc)[:200]
            return found

    def _polymarket(self, tour, now, tracked):
        found = self._pm.fetch(tour, now)
        have = {l.event_key for l in found}
        missing = [k for k in tracked if k not in have]
        return found + self._each(lambda keys: self._pm.refresh(keys, tour, now), missing)

    def _kalshi_read(self, tour, now, tracked):
        if self._milestones[0] != now:
            self._milestones = (now, self._kalshi.milestones_since(_shift(now, days=-3)))
        milestones = self._milestones[1]
        found = self._kalshi.fetch(tour, now, milestones)
        have = {l.event_key for l in found}
        missing = [k for k in tracked if k not in have]
        return found + self._each(lambda keys: self._kalshi.refresh(keys, tour, now, milestones), missing)


def load_histories(raw_dir, tml_dir) -> dict:
    """Refresh the season files (GET), fetch the archive if absent, and load both tours."""
    from tennis import archive, data
    from tennis.providers import tml

    try:
        archive.verify(raw_dir)
    except (ValueError, OSError):
        archive.download(raw_dir)
    try:
        listing = tml.listing()
        for season in tml.files(listing, 2026) + tml.ongoing(listing):
            tml.download(season, tml_dir)
    except ProviderError as exc:
        print(f"tennis-worker: season files not refreshed: {exc}", flush=True)
    histories = {}
    for tour in LOAD_ORDER:                               # one tour at a time
        histories[tour] = data.load(raw_dir, tml_dir, tour)
        gc.collect()                                      # its frames go now, not at some later collection
    return histories


def _stop(signum, frame) -> None:
    raise SystemExit(0)


def until_stopped(repo, owner: str, loop) -> None:
    """Run loop until the process is told to stop, then give up the lease.

    A redeploy stops this container and starts another under a new name; without
    the release the new worker idles until the old lease runs out.
    """
    signal.signal(signal.SIGTERM, _stop)
    try:
        loop()
    finally:
        repo.release_lease(owner)


def main() -> None:
    if not enabled("TENNIS_WORKER_ENABLED"):
        print("tennis-worker: disabled (TENNIS_WORKER_ENABLED); idling", flush=True)
        while True:
            time.sleep(3600)
    from db import schema
    from tennis.repository import Repository

    schema.ensure_schema(tables=[t for t in schema.ALL_TABLES if t.startswith("Tennis")])
    repo, feeds = Repository(), LiveFeeds()
    raw_dir = os.environ.get("TENNIS_RAW_DIR", "/data/tennis/raw")
    tml_dir = os.environ.get("TENNIS_TML_DIR", "/data/tennis/tml")
    pause = max(60, int(os.environ.get("TENNIS_CYCLE_SECONDS", "300")))
    owner = f"{socket.gethostname()}:{os.getpid()}"
    state = {"histories": {}, "loaded_on": None}

    def loop() -> None:
        while True:
            started = time.time()
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                summary = tick(repo, feeds, state, now, owner=owner, ttl=3 * pause, clock=time.time,
                               load=lambda: load_histories(raw_dir, tml_dir),
                               forecasts_enabled=enabled("TENNIS_FORECASTS_ENABLED"))
                if summary is not None:
                    print(f"tennis-worker: {now} {dict(summary)}", flush=True)
            except Exception as exc:                      # the loop must outlive any one failure
                print(f"tennis-worker: cycle failed: {_short(exc)}", flush=True)
                try:
                    repo.set_health({"error": _short(exc), "error_at": now})
                except Exception:
                    pass
            time.sleep(max(5.0, pause - (time.time() - started)))

    until_stopped(repo, owner, loop)

if __name__ == "__main__":
    main()
