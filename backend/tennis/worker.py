"""The forward worker: capture listings, forecast at the cutoff, grade.

    python -m tennis.worker

Off unless TENNIS_WORKER_ENABLED=1; it then captures fixtures, quotes, ranking
snapshots and results. Forecasts are issued only when TENNIS_FORECASTS_ENABLED=1
as well. It reads public data with GET requests and writes only the Tennis*
tables. It holds no broker or venue credentials and cannot place an order.
"""
from __future__ import annotations

import os
import socket
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from tennis import forward
from tennis.providers import ProviderError

TOURS = ("atp", "wta")
QUOTE_WINDOW = 7 * 3600          # keep quotes from seven hours before the start
GRADE_WINDOW_DAYS = 45
EXPIRE_DAYS = 21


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


def cycle(repo, feeds, histories, now: str, forecasts_enabled: bool) -> Counter:
    """One pass. histories maps tour -> data.History, or None when it is not loaded."""
    done, providers = Counter(fixtures=0, quotes=0, forecasts=0, skips=0, grades=0), {}
    tracked = repo.open_fixtures()

    def attempt(name, read):
        try:
            value = read()
            providers[name] = {"ok": True, "at": now}
            return value
        except ProviderError as exc:
            providers[name] = {"ok": False, "at": now, "error": str(exc)[:300]}
            return None

    for tour in TOURS:
        page = attempt(f"espn:{tour}", lambda: feeds.rankings(tour))
        if page and page[1]:
            as_of, rows = page
            done["ranking_snapshots"] += repo.save_observation({
                "id": f"espn:{tour}:{as_of}", "provider": "espn", "tour": tour, "as_of": as_of,
                "rows": [list(r) for r in rows], "first_seen": now})

    approved = {(a["provider"], a["tour"], a["key"]): a.get("player") for a in repo.aliases("approved")}
    known, data_state = _Known(repo), {}
    for tour in TOURS:
        history = histories.get(tour)
        data_state[tour] = "missing" if history is None else history.fingerprint
        listings = []
        for venue, read in feeds.venues.items():
            keys = [f["listings"][venue]["event_key"] for f in tracked
                    if f["tour"] == tour and venue in f.get("listings", {})]
            listings += attempt(f"{venue}:{tour}", lambda: read(tour, now, keys)) or []
        if history is None:
            continue
        fixtures, held = forward.merge(listings, history.directory, history.table, known, approved)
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
                repo.add_quote(forward.quote_doc(listing, fixture, now))
                done["quotes"] += 1
            outcome = forward.outcome_from_listing(listing, fixture)
            if outcome and not _same(repo.latest_outcome(fixture["id"]), outcome):
                latest = repo.latest_outcome(fixture["id"])
                if not (latest and latest.get("final")):          # a venue never overrides the record
                    repo.add_outcome(fixture["id"], {**outcome, "at": now})

        if forecasts_enabled:
            _forecast(repo, history, tour, approved, now, done)
        _grade(repo, history, tour, now, done)

    for fixture in repo.open_fixtures():
        if fixture["scheduled_start"] < _shift(now, days=-EXPIRE_DAYS):
            repo.upsert_fixture({**fixture, "status": "expired"}, now)
    repo.set_health({"last_cycle": now, "forecasts_enabled": bool(forecasts_enabled),
                     "providers": providers, "data": data_state, "summary": dict(done)})
    return done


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
    history.rankings = forward.snapshot_releases(
        repo.observations("espn"), history.directory, tour, approved)
    clock, model = forward.Clock(history), repo.champion()
    for fixture, cohort in sorted(due, key=lambda d: d[0]["anchor_day"]):
        doc = forward.forecast(fixture, cohort, clock, history, model, now)
        if repo.insert_forecast(doc):
            done["forecasts" if doc["status"] == "issued" else "skips"] += 1


def _grade(repo, history, tour, now, done) -> None:
    window = repo.forecasts_between(_shift(now, days=-GRADE_WINDOW_DAYS), _shift(now, days=2))
    for doc in window:
        if doc.get("status") != "issued" or doc.get("tour") != tour:
            continue
        key = doc["fixture_key"]
        outcome = repo.latest_outcome(key)
        if not (outcome and outcome.get("final")):
            fixture = repo.fixture(key)
            anchor = fixture["anchor_day"]
            records = [r for r in history.results.get(frozenset((fixture["a"], fixture["b"])), ())
                       if anchor - 14 <= r["day"] <= anchor]
            if len(records) == 1:                 # two meetings in the window cannot be told apart
                repo.add_outcome(key, {**forward.outcome_from_record(records[0], fixture), "at": now})
                repo.upsert_fixture({**fixture, "status": "closed"}, now)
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


class LiveFeeds:
    """The real providers. Each call is a public GET."""

    def __init__(self):
        from tennis.providers import espn, kalshi, polymarket
        self._espn, self._kalshi, self._pm = espn, kalshi, polymarket
        self._milestones = (None, None)
        self.venues = {"polymarket": self._polymarket, "kalshi": self._kalshi_read}

    def rankings(self, tour):
        return self._espn.fetch(tour)

    def _polymarket(self, tour, now, tracked):
        found = self._pm.fetch(tour, now)
        have = {l.event_key for l in found}
        missing = [k for k in tracked if k not in have]
        return found + (self._pm.refresh(missing, tour, now) if missing else [])

    def _kalshi_read(self, tour, now, tracked):
        if self._milestones[0] != now:
            self._milestones = (now, self._kalshi.milestones_since(_shift(now, days=-3)))
        milestones = self._milestones[1]
        found = self._kalshi.fetch(tour, now, milestones)
        have = {l.event_key for l in found}
        missing = [k for k in tracked if k not in have]
        return found + (self._kalshi.refresh(missing, tour, now, milestones) if missing else [])


def load_histories(raw_dir, tml_dir) -> dict:
    """Refresh the season files (GET), fetch the archive if absent, and load both tours."""
    from tennis import archive, data
    from tennis.providers import tml

    try:
        archive.verify(raw_dir)
    except (ValueError, OSError):
        archive.download(raw_dir)
    try:
        for season in tml.files(tml.listing(), 2026):
            tml.download(season, tml_dir)
    except ProviderError as exc:
        print(f"tennis-worker: season files not refreshed: {exc}", flush=True)
    return {tour: data.load(raw_dir, tml_dir, tour) for tour in TOURS}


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
    histories, loaded_on = {}, None
    while True:
        started = time.time()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            if repo.acquire_lease(owner, started, 3 * pause):
                if loaded_on != now[:10]:
                    try:
                        histories, loaded_on = load_histories(raw_dir, tml_dir), now[:10]
                    except Exception as exc:              # keep capturing health; retry next cycle
                        histories = histories or {}
                        repo.set_health({"data_error": f"{type(exc).__name__}: {str(exc)[:300]}",
                                         "data_error_at": now})
                summary = cycle(repo, feeds, histories, now, enabled("TENNIS_FORECASTS_ENABLED"))
                print(f"tennis-worker: {now} {dict(summary)}", flush=True)
        except Exception as exc:                          # the loop must outlive any one failure
            print(f"tennis-worker: cycle failed: {type(exc).__name__}: {str(exc)[:300]}", flush=True)
            try:
                repo.set_health({"error": f"{type(exc).__name__}: {str(exc)[:300]}", "error_at": now})
            except Exception:
                pass
        time.sleep(max(5.0, pause - (time.time() - started)))


if __name__ == "__main__":
    main()
