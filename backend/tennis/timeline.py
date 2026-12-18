"""The data clock: which rankings and results a forecast on a given day may use.

One Timeline serves both the historical replay and the forward worker, so the
two cannot disagree about what was knowable. The rules are the benchmark's:

* a ranking release is usable from 10 days after its date, and for a forecast
  only while it is 10 to 35 days old, with both players on it;
* a result is released lag days after its event day, never earlier, and its
  outcome and statistics are not read until then;
* a match is queued before its own row is built, but cannot be released on the
  day it is played, so same-day matches never inform each other.

Forward use: build a fresh Timeline each cycle, push only results first seen at
or before the issue time (the caller must enforce that), then take fixtures in
anchor-day order, advance to each anchor and call row. A result is read once,
at release; one whose outcome is still unknown then is skipped for good, which
is why state is rebuilt rather than kept.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from tennis.history import FEATURES, State, ordinal

FIRST_FORECAST_DAY = ordinal(19940101)
RANK_MIN_AGE, RANK_MAX_AGE = 10, 35
_NO_MORE = (10**9, {})


class Timeline:
    def __init__(self, tour: str, dob: dict, lag: int, releases, labels, totals):
        """releases yields (day, {player: rank}) in date order.

        labels[k] is 1 when A won, 0 when B won, negative when ungraded;
        totals[k] is that match's minutes and box score. Both are indexed by
        the key given to push() and are read only at release.
        """
        if lag < 1:
            raise ValueError("lag must be at least one day")
        self.state = State(tour, dob)
        self.lag = lag
        self.labels, self.totals = labels, totals
        self._releases = iter(releases)
        self._next_day, self._next_table = next(self._releases, _NO_MORE)
        self.rank_day, self.ranks = 0, {}
        self.pending = deque()
        self.last_released = 0
        self.last_pushed = 0
        self.today = 0

    def advance(self, day: int) -> None:
        """Move the clock to day: adopt rankings and release results now due."""
        if day < self.today:
            raise ValueError("the clock cannot run backwards")
        self.today = day
        while self._next_day <= day - RANK_MIN_AGE:
            self.rank_day, self.ranks = self._next_day, self._next_table
            self._next_day, self._next_table = next(self._releases, _NO_MORE)
        while self.pending and self.pending[0][0] + self.lag <= day:
            old, a, b, surface, key = self.pending.popleft()
            y = self.labels[key]
            if y >= 0:
                winner, loser = (a, b) if y else (b, a)
                self.state.update(old, winner, loser, surface, self.totals[key])
                self.last_released = old

    def push(self, day: int, a, b, surface: str, key) -> None:
        """Queue a match. Its result stays unread until day + lag."""
        if day < self.last_pushed:
            raise ValueError("matches must be pushed in date order")
        self.last_pushed = day
        self.pending.append((day, a, b, surface, key))

    def row(self, a, b, surface: str, best_of: int):
        """The 18 features for A against B on the clock's day, or None when not forecastable.

        There is no day argument on purpose: a forecast anchored on an earlier
        day must come from a timeline advanced only that far, so it cannot see
        results released after its anchor.
        """
        day = self.today
        if (
            day < FIRST_FORECAST_DAY
            or not RANK_MIN_AGE <= day - self.rank_day <= RANK_MAX_AGE
            or a not in self.ranks
            or b not in self.ranks
        ):
            return None
        return self.state.features(day, a, b, surface, best_of, self.ranks)


def replay(tour: str, meta, labels, totals, lag: int, releases, dob: dict):
    """Features for every forecastable row of meta (columns day, a, b, surface, best_of).

    Returns (x, audit): x is NaN where no forecast was possible; audit holds the
    ranking date used, the latest released event day, and the smaller of the two
    players' usable box-score counts.
    """
    tl = Timeline(tour, dob, lag, releases, labels, totals)
    n = len(meta)
    x = np.full((n, len(FEATURES)), np.nan)
    audit = np.zeros((n, 3), dtype="int32")
    rows = meta[["day", "a", "b", "surface", "best_of"]].itertuples(index=False, name=None)
    for j, (day, a, b, surface, best_of) in enumerate(rows):
        tl.advance(day)
        tl.push(day, a, b, surface, j)
        row = tl.row(a, b, surface, best_of)
        if row is None:
            continue
        x[j] = row
        audit[j] = tl.rank_day, tl.last_released, min(tl.state.box_count(a), tl.state.box_count(b))
    return x, audit
