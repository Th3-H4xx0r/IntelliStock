"""Forward forecasting: from venue listings to one immutable forecast per match.

Pure functions over plain documents; the worker does the reading and writing.
Features are anchored on the Monday of the scheduled week, the same weekly
clock the benchmark used, so a result is used only once it is 28 days old.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timezone

import numpy as np

from tennis import names
from tennis.history import FEATURES, valid_result
from tennis.model import contributions, predict, probability, validate_artifact
from tennis.timeline import RANK_MAX_AGE, RANK_MIN_AGE, Timeline

LAG = 28
HORIZON = 6 * 3600          # forecast six hours before the scheduled start
GRACE = 30 * 60             # ... or within half an hour after that
QUOTE_MAX_AGE = 15 * 60
MAX_SPREAD = 0.10
SAME_MATCH = 36 * 3600      # two venues' start times for one match differ by less


def _t(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _seconds(later: str, earlier: str) -> int:
    return int((_t(later) - _t(earlier)).total_seconds())


def anchor_day(start: str) -> int:
    """Ordinal of the Monday on or before the scheduled UTC date."""
    day = _t(start).date()
    return day.toordinal() - day.weekday()


def fixture_key(tour: str, a, b, anchor: int) -> str:
    first, second = sorted((str(a), str(b)))
    return f"{tour}|{first}|{second}|{anchor}"


# fixtures -------------------------------------------------------------------
def _slot(tour: str, a, b, anchor: int, listing, known, batch, events):
    """The fixture this listing belongs to: an existing one, or the next free key.

    A venue's event stays with its fixture however far the start moves. Failing
    that, a fixture of the same pair starting within SAME_MATCH is the same
    match, in this week or the one either side (a start can cross a Monday).
    """
    mine = events.get((listing.venue, listing.event_key))
    if mine is not None and {mine.get("a", a), mine.get("b", b)} == {a, b}:     # not after a player was corrected
        return mine["id"]
    free = None
    for week in (anchor, anchor - 7, anchor + 7):
        base = fixture_key(tour, a, b, week)
        for n in range(1, 6):
            key = base if n == 1 else f"{base}|{n}"
            fixture = batch.get(key) or known.get(key)
            if fixture is None:
                if week == anchor and free is None:
                    free = key
                break
            if abs(_seconds(fixture["scheduled_start"], listing.start)) <= SAME_MATCH:
                return key
    return free


def _who(directory, provider: str, tour: str, raw, today: int, approved):
    """Resolve a provider's name: an operator-approved alias first, then the directory.

    The alias wins because the archive can hold two records for one player, and
    only the operator can say which one a venue's spelling means.
    """
    found = directory.resolve(tour, raw, today)
    if approved:
        player = directory.get(tour, approved.get((provider, tour, names.person(raw))))
        if player is not None:
            return type(found)("resolved", player, (player,))
    return found


def merge(listings, directory, table, known, approved=None, events=None):
    """(fixtures, quarantined). known maps fixture key -> stored fixture (.get is enough);
    approved maps (provider, tour, folded name) -> player key; events maps
    (venue, event key) -> the stored fixture that listing already belongs to."""
    batch, quarantined, events = {}, [], dict(events or {})

    def hold(listing, reason, raw, candidates=()):
        quarantined.append({
            "provider": listing.venue, "tour": listing.tour, "key": names.person(raw) or listing.event_key,
            "raw": raw, "reason": reason, "event_key": listing.event_key,
            "candidates": [p.key for p in candidates], "status": "quarantined",
            "seen_at": listing.observed_at})

    for listing in listings:
        if not listing.start:
            hold(listing, "start_unknown", " vs ".join(listing.names))
            continue
        today = _t(listing.observed_at).date().toordinal()
        found = [_who(directory, listing.venue, listing.tour, n, today, approved)
                 for n in listing.names]
        bad = [(n, r) for n, r in zip(listing.names, found) if r.status != "resolved"]
        if bad or found[0].player.key == found[1].player.key:
            for raw, r in bad:
                hold(listing, f"identity_{r.status}", raw, r.candidates)
            continue
        players = sorted((r.player for r in found), key=lambda p: str(p.key))
        anchor = anchor_day(listing.start)
        key = _slot(listing.tour, players[0].key, players[1].key, anchor, listing, known, batch, events)
        if key is None:
            hold(listing, "too_many_meetings", " vs ".join(listing.names))
            continue
        old = batch.get(key) or known.get(key) or {}
        venues = dict(old.get("listings") or {})
        venues[listing.venue] = {
            "event_key": listing.event_key, "names": list(listing.names),
            "a_index": 0 if found[0].player.key == players[0].key else 1,
            "contracts": list(listing.contracts), "start": listing.start, "state": listing.state,
            "competition": listing.competition, "winner": listing.winner, "void": listing.void}
        event = next((t for t in (table.resolve(listing.tour, v.get("competition"))
                                  for v in venues.values()) if t), None)
        states = {v["state"] for v in venues.values()}
        state = "closed" if states == {"closed"} else "open" if states == {"open"} else "live"
        batch[key] = {
            "id": key, "tour": listing.tour, "a": players[0].key, "b": players[1].key,
            "a_name": players[0].name, "b_name": players[1].name, "anchor_day": anchor,
            "scheduled_start": min(v["start"] for v in venues.values()),
            "first_seen": min(filter(None, (old.get("first_seen"), listing.observed_at))),
            "tournament": event.name if event else listing.competition,
            "surface": event.surface if event else None,
            "level": event.level if event else None, "tier": event.tier if event else None,
            "best_of": 5 if event and listing.tour == "atp" and event.level == "G"
            and event.tier == "main" else 3,
            "status": "closed" if state == "closed" else "open", "state": state, "listings": venues}
        events[listing.venue, listing.event_key] = batch[key]
    return list(batch.values()), quarantined


def decide(fixture: dict, now: str) -> str:
    """wait | h6 | late_listing | missed_cutoff | started."""
    start = fixture["scheduled_start"]
    to_start = _seconds(start, now)
    if fixture.get("state") != "open" or to_start <= 0:
        return "started"
    if to_start > HORIZON:
        return "wait"
    if _seconds(start, fixture["first_seen"]) < HORIZON:
        return "late_listing"
    return "h6" if to_start > HORIZON - GRACE else "missed_cutoff"


# features ---------------------------------------------------------------------
class Clock:
    """Walks a History forward in date order; at(day) must be called with rising days."""

    def __init__(self, history):
        self.h = history
        self.timeline = Timeline(history.tour, history.dob, LAG, iter(history.rankings),
                                 history.labels, history.totals)
        self._next = 0

    def at(self, day: int) -> Timeline:
        h, i = self.h, self._next
        while i < len(h.days) and h.days[i] <= day:
            self.timeline.advance(h.days[i])
            self.timeline.push(h.days[i], h.a[i], h.b[i], h.surface[i], i)
            i += 1
        self._next = i
        self.timeline.advance(day)
        return self.timeline


def snapshot_releases(observations, directory, tour: str, approved=None) -> list:
    """Stored ranking snapshots as (day, {player: rank}), oldest first. Names that do
    not resolve to exactly one player are left out, so those players go unranked."""
    out = []
    for obs in observations:
        if obs.get("tour") != tour:
            continue
        day = date.fromisoformat(obs["as_of"]).toordinal()
        ranks = {}
        for _, name, rank in obs["rows"]:
            found = _who(directory, obs.get("provider", "espn"), tour, name, day, approved)
            if found.status == "resolved":
                ranks[found.player.key] = int(rank)
        out.append((day, ranks))
    return sorted(out, key=lambda r: r[0])


RANK_WINDOW = RANK_MAX_AGE - RANK_MIN_AGE
RANK_HISTORY = 120          # days of rank sightings kept; nothing older can still be in use


def rank_releases(observations, seen, directory, tour: str, approved=None) -> list:
    """One (day, {player: rank}) table for every day, oldest first.

    A table holds each player's latest rank sighted in the RANK_WINDOW days to
    its date: on a stored ranking list, or in seen, the (day, player, rank)
    rows read from match files. The timeline adopts a table at RANK_MIN_AGE
    days old, so every rank in use is RANK_MIN_AGE to RANK_MAX_AGE days old.
    The last table, a day past the window, is empty: nothing is carried on.
    """
    by_day = {}
    for day, player, rank in seen:
        by_day.setdefault(int(day), {})[player] = int(rank)
    for day, ranks in snapshot_releases(observations, directory, tour, approved):
        by_day.setdefault(day, {}).update(ranks)                # a list beats a match row of its day
    if not by_day:
        return []
    days = sorted(by_day)
    out = []
    for day in range(max(days[0], days[-1] - RANK_HISTORY), days[-1] + RANK_WINDOW + 2):
        table = {}
        for d in days:
            if day - RANK_WINDOW <= d <= day:
                table.update(by_day[d])
        out.append((day, table))
    return out


# forecasts --------------------------------------------------------------------
def _iso_day(day: int):
    return date.fromordinal(int(day)).isoformat() if day else None


def forecast(fixture: dict, cohort: str, clock: Clock, history, artifact, now: str) -> dict:
    """The forecast document for a fixture: issued, or skipped with a reason."""
    base = {
        "fixture_key": fixture["id"], "run_type": "forward", "tour": fixture["tour"],
        "tier": fixture.get("tier"), "tournament": fixture.get("tournament"),
        "surface": fixture.get("surface"), "best_of": fixture.get("best_of"),
        "a": fixture["a"], "b": fixture["b"], "a_name": fixture.get("a_name"),
        "b_name": fixture.get("b_name"), "scheduled_start": fixture["scheduled_start"],
        "anchor_day": _iso_day(fixture["anchor_day"]), "issued_at": now, "cohort": cohort}

    def skip(reason):
        return {**base, "id": f"forward:{fixture['id']}:skip:{reason}", "status": "skipped",
                "reason": reason}

    if cohort == "started":
        return skip("started")
    if artifact is None:
        return skip("no_model")
    validate_artifact(artifact)
    if not fixture.get("surface"):
        return skip("surface_unknown")
    if {fixture["a"], fixture["b"]} & history.incomplete:
        return skip("history_incomplete")
    timeline = clock.at(fixture["anchor_day"])
    row = timeline.row(fixture["a"], fixture["b"], fixture["surface"], fixture["best_of"])
    if row is None:
        aged = RANK_MIN_AGE <= timeline.today - timeline.rank_day <= RANK_MAX_AGE
        return skip("missing_rank" if aged else "ranking_stale")
    x = np.asarray(row, dtype=float)
    if not np.isfinite(x).all():
        return skip("features_invalid")
    entry = artifact["tours"][fixture["tour"]]
    p = probability(entry, x, fixture.get("tier"))
    return {
        **base, "id": f"forward:{fixture['id']}:primary", "status": "issued",
        "p_a": p, "pick": "a" if p > 0.5 else "b",
        "p_rank": float(predict([entry["rank_weight"]], x[:1])),
        "p_elo": float(1 / (1 + 10 ** (-x[1] / 400))),
        "features": dict(zip(FEATURES, map(float, x))),
        "contributions": [[k, v] for k, v in contributions(entry["weights"], x)],
        "model_id": artifact["id"], "model_sha256": artifact["sha256"],
        "rank_day": _iso_day(timeline.rank_day), "last_released": _iso_day(timeline.last_released),
        "min_box": int(min(timeline.state.box_count(fixture["a"]),
                           timeline.state.box_count(fixture["b"]))),
        "history_fingerprint": history.fingerprint,
        "lead_seconds": _seconds(fixture["scheduled_start"], now)}


# quotes -----------------------------------------------------------------------
def quote_doc(listing, fixture: dict, now: str) -> dict:
    """A venue's book restated as the price of player A, with validity flags."""
    flip = fixture["listings"][listing.venue]["a_index"] == 1
    turn = (lambda v: None if v is None else 1 - v) if flip else (lambda v: v)
    bid, ask = (turn(listing.ask), turn(listing.bid)) if flip else (listing.bid, listing.ask)
    flags = []
    if bid is None or ask is None:
        flags.append("empty")
    elif bid >= ask:
        flags.append("crossed")
    elif ask - bid > MAX_SPREAD + 1e-9:
        flags.append("wide")
    if _seconds(now, listing.observed_at) > QUOTE_MAX_AGE:
        flags.append("stale")
    if listing.state != "open":
        flags.append("closed")
    return {"fixture_key": fixture["id"], "venue": listing.venue, "event_key": listing.event_key,
            "observed_at": listing.observed_at, "bid_a": bid, "ask_a": ask,
            "mid_a": (bid + ask) / 2 if bid is not None and ask is not None else None,
            "last_a": turn(listing.last), "flags": flags, "valid": not flags,
            "seconds_to_start": _seconds(fixture["scheduled_start"], listing.observed_at)}


# outcomes and grades ------------------------------------------------------------
def outcome_from_listing(listing, fixture: dict):
    """A venue's resolution: provisional until the match record confirms it."""
    if listing.state != "closed" or (listing.winner is None and not listing.void):
        return None
    if listing.void:
        return {"winner": None, "status": "void", "final": False, "source": listing.venue}
    a_index = fixture["listings"][listing.venue]["a_index"]
    return {"winner": "a" if listing.winner == a_index else "b", "status": "completed",
            "final": False, "source": listing.venue}


def outcome_from_record(record: dict, fixture: dict) -> dict:
    """The match record decides. Retirements and walkovers are not graded."""
    if not valid_result(record["score"], record["best_of"]):
        return {"winner": None, "status": "incomplete", "final": True, "source": "tml",
                "score": record["score"]}
    return {"winner": "a" if record["winner"] == fixture["a"] else "b", "status": "completed",
            "final": True, "source": "tml", "score": record["score"]}


def grade(forecast_doc: dict, outcome: dict) -> dict:
    base = {"final": bool(outcome.get("final")), "source": outcome.get("source"),
            "outcome_revision": outcome.get("revision")}
    if outcome.get("status") != "completed":
        return {**base, "graded": False, "excluded": outcome.get("status")}
    y = 1 if outcome["winner"] == "a" else 0
    p = forecast_doc["p_a"]
    hit = lambda q: (q > 0.5) == (y == 1)                     # noqa: E731 - 0.5 is a pick for B
    return {**base, "graded": True, "y": y, "correct": hit(p), "brier": (p - y) ** 2,
            "log_loss": -math.log(min(max(p if y else 1 - p, 1e-12), 1.0)),
            "rank_correct": hit(forecast_doc["p_rank"]), "elo_correct": hit(forecast_doc["p_elo"])}
