"""Reconstruct dated fixtures, outcomes and independent rankings. Research only."""

from collections import defaultdict, deque
from datetime import date
from pathlib import Path
import math, re
import numpy as np
import pandas as pd

RAW = Path("raw")
FIELDS = "svpt 1stIn 1stWon 2ndWon ace df bpSaved bpFaced".split()
FEATURES = "rank elo court serve return_pts first_in first_won second_won ace df bp_save form minutes absence age experience h2h bo5".split()
ORDER = "Q1 Q2 Q3 Q4 R128 R64 R32 R16 RR QF SF BR F".split()


def ordinal(key):
    key = int(key)
    return date(key // 10000, key // 100 % 100, key % 100).toordinal()


def valid_result(score, best):
    # Conservative standard set validation. Require the recorded winner to
    # clinch the match in the last set. Reject walks, retirements and odd scores.
    if not isinstance(score, str) or re.search("[A-Za-z/]", score):
        return False
    target = best // 2 + 1
    w = l = 0
    for part in score.split():
        if max(w, l) >= target:
            return False
        match = re.fullmatch(r"\[?(\d+)-(\d+)(?:\(\d+\))?\]?", part)
        if not match:
            return False
        a, b = map(int, match.groups())
        high, low = max(a, b), min(a, b)
        if not (
            (high == 6 and low <= 4)
            or (high == 7 and low in (5, 6))
            or (high >= 8 and high - low == 2)
            or (high == 10 and low <= 8 and w == l == target - 1)
        ):
            return False
        w += int(a > b)
        l += int(b > a)
    return w == target


def fixtures(tour, end=2025):
    pieces = []
    aux = "qual_chall_" if tour == "atp" else "qual_itf_"
    columns = [
        "tourney_date",
        "tourney_id",
        "winner_id",
        "loser_id",
        "round",
        "score",
        "surface",
        "best_of",
        "minutes",
    ] + [side + f for side in ["w_", "l_"] for f in FIELDS]
    for year in range(1991, end + 1):
        for tag in ["", aux]:
            m = pd.read_csv(RAW / f"{tour}_matches_{tag}{year}.csv", usecols=columns)
            m["tier"] = "aux" if tag else "main"
            pieces.append(m)
    d = pd.concat(pieces, ignore_index=True)
    flow = {"source": len(d)}
    d["surface"] = d.surface.str.title()
    d = d[
        d.surface.isin(["Hard", "Grass", "Clay"])
        & d.best_of.isin([3, 5])
        & (d.winner_id > 0)
        & (d.loser_id > 0)
        & (d.winner_id != d.loser_id)
    ].copy()
    flow["metadata_ok"] = len(d)
    d["day"] = d.tourney_date.map({v: ordinal(v) for v in d.tourney_date.unique()})
    d["a"] = np.minimum(d.winner_id, d.loser_id)
    d["b"] = np.maximum(d.winner_id, d.loser_id)
    d = d.drop_duplicates(["day", "a", "b"], keep=False).copy()
    flow["unique"] = len(d)
    d["stage"] = d["round"].map({k: i for i, k in enumerate(ORDER)}).fillna(-1)
    d = d.sort_values(["day", "stage", "a", "b"]).reset_index(drop=True)
    # Current results go into a separate ledger. A match may be forecast even
    # if it turns out to have no usable outcome. No grade filter on the schedule.
    eligible = np.fromiter(
        (valid_result(s, n) for s, n in zip(d.score, d.best_of)), bool, len(d)
    )
    flow["complete"] = int(eligible.sum())
    labels = np.where(eligible, (d.winner_id == d.a).astype(int), -1).astype("int8")
    totals = d[["minutes"] + columns[9:]].to_numpy(dtype=float)
    meta = d[
        ["day", "a", "b", "surface", "best_of", "tier", "tourney_id", "round"]
    ].copy()
    return meta, labels, totals, flow


def birthdates(tour):
    d = pd.read_csv(
        RAW / f"{tour}_players.csv", usecols=["player_id", "dob"], dtype=str
    )
    days = pd.to_datetime(d.dob, format="%Y%m%d", errors="coerce")
    return {
        int(i): day.toordinal() for i, day in zip(d.player_id, days) if pd.notna(day)
    }


def rankings(tour, until):
    # Drop ambiguous rankings within each historical release. No backfilling.
    pages = []
    for dec in ["90s", "00s", "10s", "20s"]:
        r = pd.read_csv(
            RAW / f"{tour}_rankings_{dec}.csv",
            usecols=["ranking_date", "player", "rank"],
        )
        r["day"] = r.ranking_date.map({k: ordinal(k) for k in r.ranking_date.unique()})
        pages.append(r[r.day <= until])
    data = pd.concat(pages, ignore_index=True).drop_duplicates()
    data = data.drop_duplicates(["day", "player"], keep=False).sort_values("day")
    for day, rows in data.groupby("day", sort=True):
        yield int(day), dict(zip(rows.player, rows["rank"]))


class State:
    def __init__(self, tour):
        self.elo = defaultdict(lambda: 1500.0)
        self.n = defaultdict(int)
        self.stats = defaultdict(deque)
        self.form = defaultdict(lambda: deque(maxlen=10))
        self.work = defaultdict(deque)
        self.h2h = defaultdict(int)
        self.last = {}
        self.dob = birthdates(tour)
        self.prior = 0.64 if tour == "atp" else 0.58

    def update(self, day, w, l, s, t):
        for court in ("all", s):
            a, b = (w, court), (l, court)
            delta = 1 / (1 + 10 ** ((self.elo[a] - self.elo[b]) / 400))
            for k, sign in [(a, 1), (b, -1)]:
                self.elo[k] += sign * delta * 250 / (5 + self.n[k]) ** 0.4
                self.n[k] += 1
                if court == "all":
                    self.form[k[0]].append(sign * delta)
        self.h2h[w, l] += 1
        for name, k, o in [(w, 1, 9), (l, 9, 1)]:
            self.last[name] = day
            self.work[name].append((day, t[0] if 0 < t[0] < 800 else 100))
            sp, f, fw, sw, ace, df, saved, faced = t[k : k + 8]
            rp, _, ofw, osw = t[o : o + 4]
            if (
                0 < f < sp
                and 0 <= fw <= f
                and 0 <= sw <= sp - f
                and 0 <= ofw + osw <= rp
                and rp > 0
                and 0 <= ace <= sp
                and 0 <= df <= sp
                and 0 <= saved <= faced <= sp
            ):
                self.stats[name].append(
                    (
                        day,
                        np.array(
                            [sp, f, fw, sw, ace, df, rp, rp - ofw - osw, saved, faced]
                        ),
                    )
                )

    def profile(self, i, day, s, rank):
        h = self.stats[i]
        while h and day - h[0][0] > 365:
            h.popleft()
        work = self.work[i]
        while work and day - work[0][0] > 42:
            work.popleft()
        sp, f, fw, sw, ace, df, rp, rw, save, face = sum(
            (v for _, v in h), np.zeros(10)
        )
        age = (day - self.dob.get(i, day)) / 365.25
        return np.array(
            [
                -math.log(rank),
                self.elo[i, "all"],
                self.elo[i, s],
                (fw + sw + 200 * self.prior) / (sp + 200),
                (rw + 200 * (1 - self.prior)) / (rp + 200),
                (f + 126) / (sp + 200),
                (fw + 70) / (f + 100),
                (sw + 50) / (sp - f + 100),
                (ace + 12) / (sp + 200),
                (df + 8) / (sp + 200),
                (save + 18) / (face + 30),
                sum(self.form[i]) / (len(self.form[i]) + 3),
                sum(t for _, t in work),
                min(365, day - self.last[i]) if i in self.last else 365,
                age if 14 < age < 60 else 26,
                math.log1p(self.n[i, "all"]),
            ]
        )

    def features(self, day, a, b, s, best, ranks):
        dif = self.profile(a, day, s, ranks[a]) - self.profile(b, day, s, ranks[b])
        w, l = self.h2h[a, b], self.h2h[b, a]
        return (*dif, (w - l) / (w + l + 3), int(best == 5) * dif[1])


def replay(tour, meta, labels, totals, lag):
    state = State(tour)
    release = rankings(tour, int(meta.day.max()) - 10)
    next_day, table = next(release)
    rank_day = 0
    ranks = {}
    pending = deque()
    n = len(meta)
    x = np.full((n, len(FEATURES)), np.nan)
    audit = np.zeros((n, 3), dtype="int32")
    last = 0
    for j, (day, a, b, s, best) in enumerate(
        meta[["day", "a", "b", "surface", "best_of"]].itertuples(index=False, name=None)
    ):
        while next_day <= day - 10:
            rank_day, ranks = next_day, table
            next_day, table = next(release, (10**9, {}))
        while pending and pending[0][0] + lag <= day:
            old, u, v, court, k = pending.popleft()
            assert k < j and old + lag <= day
            y = labels[k]
            if y >= 0:
                state.update(old, u if y else v, v if y else u, court, totals[k])
                last = old
        pending.append((day, a, b, s, j))
        if (
            day < ordinal(19940101)
            or not 10 <= day - rank_day <= 35
            or a not in ranks
            or b not in ranks
        ):
            continue
        x[j] = state.features(day, a, b, s, best, ranks)
        audit[j] = rank_day, last, min(len(state.stats[a]), len(state.stats[b]))
    return x, audit
