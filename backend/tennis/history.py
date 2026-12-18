"""Player state for the 18-feature pre-match model.

A faithful port of the verified benchmark (research/tennis-2026-12-17-benchmark/
history.py). Formulas, priors and windows must not change: parity against the
benchmark ledger depends on them. This module does no I/O and never sees a
result before the caller releases it.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict, deque
from datetime import date

import numpy as np

FIELDS = tuple("svpt 1stIn 1stWon 2ndWon ace df bpSaved bpFaced".split())
FEATURES = tuple(
    "rank elo court serve return_pts first_in first_won second_won ace df "
    "bp_save form minutes absence age experience h2h bo5".split())
ORDER = tuple("Q1 Q2 Q3 Q4 R128 R64 R32 R16 RR QF SF BR F".split())

_SET = re.compile(r"\[?(\d+)-(\d+)(?:\(\d+\))?\]?")


def ordinal(key) -> int:
    """A yyyymmdd integer as a proleptic ordinal day."""
    key = int(key)
    return date(key // 10000, key // 100 % 100, key % 100).toordinal()


def valid_result(score, best_of: int) -> bool:
    """True when the score is a standard completed match won in the last set.

    Conservative: walkovers, retirements, defaults and unusual formats are
    rejected, so they are never trained on or graded.
    """
    if not isinstance(score, str) or re.search("[A-Za-z/]", score):
        return False
    target = best_of // 2 + 1
    w = l = 0
    for part in score.split():
        if max(w, l) >= target:
            return False
        match = _SET.fullmatch(part)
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


class State:
    """Ratings and rolling statistics built only from released results."""

    def __init__(self, tour: str, dob: dict[int, int]):
        self.elo = defaultdict(lambda: 1500.0)
        self.n = defaultdict(int)
        self.stats = defaultdict(deque)
        self.form = defaultdict(lambda: deque(maxlen=10))
        self.work = defaultdict(deque)
        self.h2h = defaultdict(int)
        self.last = {}
        self.dob = dob
        self.prior = 0.64 if tour == "atp" else 0.58

    def update(self, day: int, w, l, s: str, t) -> None:
        """Fold one released result in. t is minutes, then 8 winner and 8 loser fields."""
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
                    (day, np.array([sp, f, fw, sw, ace, df, rp, rp - ofw - osw, saved, faced])))

    def box_count(self, player) -> int:
        """Usable box scores currently held for a player."""
        return len(self.stats[player])

    def profile(self, i, day: int, s: str, rank) -> np.ndarray:
        h = self.stats[i]
        while h and day - h[0][0] > 365:
            h.popleft()
        work = self.work[i]
        while work and day - work[0][0] > 42:
            work.popleft()
        sp, f, fw, sw, ace, df, rp, rw, save, face = sum((v for _, v in h), np.zeros(10))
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

    def features(self, day: int, a, b, s: str, best_of: int, ranks) -> tuple:
        """The 18 differences A minus B, in FEATURES order."""
        dif = self.profile(a, day, s, ranks[a]) - self.profile(b, day, s, ranks[b])
        w, l = self.h2h[a, b], self.h2h[b, a]
        return (*dif, (w - l) / (w + l + 3), int(best_of == 5) * dif[1])
