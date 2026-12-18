"""The result history a forward forecast is built from.

The pinned archive (to 2025) plus TennisMyLife season files (2026 on). ATP
season files use ATP's player codes, so those players are matched to the
archive by full name and age; a name the archive could assign to two people
is never guessed: the match is dropped and everyone involved is flagged, and
flagged players are not forecast.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

from tennis import archive, names, tournaments
from tennis.history import ORDER, ordinal, valid_result
from tennis.identity import Directory, Player

SURFACES = ("Hard", "Clay", "Grass")
_STAGE = {k: i for i, k in enumerate(ORDER)}
_SEASON = re.compile(r"^(\d{4})(_wta)?(_challenger|_qual|_qualifying|_itf|_125)?\.csv$")


@dataclass
class Season:
    days: list = field(default_factory=list)
    a: list = field(default_factory=list)            # the winner
    b: list = field(default_factory=list)            # the loser
    surface: list = field(default_factory=list)
    labels: list = field(default_factory=list)       # 1 completed, -1 not a standard result
    totals: list = field(default_factory=list)
    new_players: list = field(default_factory=list)
    incomplete: set = field(default_factory=set)
    suspects: list = field(default_factory=list)     # (new key, name, archive key it may be)
    linked: list = field(default_factory=list)       # (season id, name, archive key) by surname and birth date
    results: dict = field(default_factory=dict)
    ranks: list = field(default_factory=list)        # (day, player, official rank that week)


@dataclass
class History:
    tour: str
    days: object
    a: object
    b: object
    surface: object
    labels: object
    totals: object
    dob: dict
    directory: Directory
    table: object
    incomplete: set
    results: dict
    fingerprint: str
    rankings: list = field(default_factory=list)     # (day, {player: rank}) releases, oldest first
    rank_obs: list = field(default_factory=list)     # (day, player, rank) read from the season files


def merge_season(tour: str, directory: Directory, frame) -> Season:
    """Season-file rows as history rows keyed by archive players where they can be."""
    out = Season()
    d = frame.copy()
    d["surface"] = d.surface.astype(str).str.title()
    d = d[d.surface.isin(SURFACES) & d.best_of.isin([3, 5]) & d.winner_id.notna()
          & d.loser_id.notna() & (d.winner_id.astype(str) != d.loser_id.astype(str))].copy()
    d["day"] = d.tourney_date.map(ordinal)
    d["stage"] = d["round"].map(_STAGE).fillna(-1)
    d = d.sort_values(["day", "stage"], kind="stable")
    known, fresh = {}, {}

    def player(raw_id, name, age, day):
        if raw_id in known:
            return known[raw_id]
        born = int(round(day - float(age) * 365.25)) if pd.notna(age) else None
        mine = directory.get(tour, int(raw_id)) if tour == "wta" else None
        if tour == "wta" and mine is None:
            key = int(raw_id)
            fresh[key] = Player(key, tour, str(name), born, None)
        elif mine is not None and names.loose(mine.name) == names.loose(name):
            key = mine.key                             # the season id is the archive id, and names the same person
        else:
            found = directory.resolve(tour, name, day, dob_day=born)
            if found.status == "resolved":
                key = found.player.key
            elif found.status == "ambiguous":
                out.incomplete.update(p.key for p in found.candidates)
                key = None
            else:
                words = names.person(name).split()
                near = [p for p in (directory.born_near(tour, born, day) if born else ())
                        if set(words) & set(names.person(p.name).split())]
                same = [p for p in near if words and names.person(p.name).split()[-1] == words[-1]]
                if len(same) == 1 and len(near) == 1:
                    key = same[0].key                  # one surname, one birth date: a respelling
                    out.linked.append((raw_id, str(name), key))
                else:
                    key = f"tml:{raw_id}"
                    fresh[key] = Player(key, tour, str(name), born, None)
                    for other in near:
                        out.incomplete.update((key, other.key))
                        out.suspects.append((key, str(name), other.key))
        known[raw_id] = key
        return key

    box = ["minutes"] + archive.COLUMNS[9:]
    for row in d.itertuples(index=False):
        w = player(str(row.winner_id), row.winner_name, row.winner_age, row.day)
        l = player(str(row.loser_id), row.loser_name, row.loser_age, row.day)
        for key, rank in ((w, getattr(row, "winner_rank", None)), (l, getattr(row, "loser_rank", None))):
            if key is not None and pd.notna(rank) and float(rank) >= 1:
                out.ranks.append((int(row.day), key, int(float(rank))))
        if w is None or l is None:
            out.incomplete.update(k for k in (w, l) if k is not None)
            continue
        done = valid_result(row.score, row.best_of)
        out.days.append(int(row.day)); out.a.append(w); out.b.append(l)
        out.surface.append(row.surface); out.labels.append(1 if done else -1)
        out.totals.append([float(getattr(row, c)) for c in box])
        out.results.setdefault(frozenset((w, l)), []).append(
            {"day": int(row.day), "winner": w, "score": str(row.score), "best_of": int(row.best_of),
             "tournament": str(getattr(row, "tourney_name", "") or "")})
    out.new_players = list(fresh.values())
    return out


def season_files(tml_dir, tour: str, min_year: int = 2026) -> list:
    """(path, tier) for the tour's local season files, in a stable order."""
    found = []
    for path in sorted(Path(tml_dir).glob("*.csv")) if tml_dir else []:
        m = _SEASON.match(path.name)
        if m and int(m.group(1)) >= min_year and ("wta" if m.group(2) else "atp") == tour:
            found.append((path, "aux" if m.group(3) else "main"))
    return found


def ongoing_frames(tml_dir, tour: str) -> list:
    """(tour, tier, frame) for this week's tournament files, for the tournament table only."""
    from tennis.providers import tml

    found = []
    for name, (file_tour, tier) in sorted(tml.ONGOING.items()):
        path = Path(tml_dir) / name if tml_dir else None
        if file_tour != tour or path is None or not path.exists():
            continue
        try:
            frame = pd.read_csv(path, usecols=["tourney_name", "surface", "tourney_level", "tourney_date"],
                                dtype={"tourney_level": str})
        except (ValueError, pd.errors.EmptyDataError):
            continue
        if len(frame):
            found.append((tour, tier, frame))
    return found


def load(raw_dir, tml_dir, tour: str) -> History:
    """Archive plus local season files for one tour. Verifies the archive first."""
    from tennis.providers import tml

    archive.verify(raw_dir)
    raw_dir = Path(raw_dir)
    meta, labels, totals, _ = archive.fixtures(raw_dir, tour)
    last = pd.concat([meta[["a", "day"]].rename(columns={"a": "p"}),
                      meta[["b", "day"]].rename(columns={"b": "p"})]).groupby("p").day.max().to_dict()
    born = archive.birthdates(raw_dir, tour)
    people = pd.read_csv(raw_dir / f"{tour}_players.csv",
                         usecols=["player_id", "name_first", "name_last"], dtype=str).fillna("")
    base = [Player(int(i), tour, f"{first} {surname}".strip(), born.get(int(i)), last.get(int(i)))
            for i, first, surname in people.itertuples(index=False) if int(i) in last]
    directory = Directory(base)

    digest = hashlib.sha256(archive.MANIFEST.read_bytes())
    frames = [(tour, "aux" if tag else "main", pd.read_csv(
        raw_dir / f"{tour}_matches_{tag}{year}.csv",
        usecols=["tourney_name", "surface", "tourney_level", "tourney_date"],
        dtype={"tourney_level": str}))
        for year in (2023, 2024, 2025) for tag in ("", archive.AUX[tour])]
    seasons = []
    for path, tier in season_files(tml_dir, tour):
        digest.update(path.name.encode() + hashlib.sha256(path.read_bytes()).digest())
        frame = tml.frame(path, tier)
        frames.append((tour, tier, frame))
        seasons.append(merge_season(tour, directory, frame))
    frames += ongoing_frames(tml_dir, tour)

    days = list(meta.day) + [x for s in seasons for x in s.days]
    order = np.argsort(np.asarray(days), kind="stable")
    pick = lambda values: [values[i] for i in order]          # noqa: E731
    a = list(meta.a) + [x for s in seasons for x in s.a]
    b = list(meta.b) + [x for s in seasons for x in s.b]
    surface = list(meta.surface) + [x for s in seasons for x in s.surface]
    marks = list(labels) + [x for s in seasons for x in s.labels]
    extra = [x for s in seasons for x in s.totals]
    table = np.vstack([totals, np.asarray(extra, dtype=float)]) if extra else totals

    seen = dict(last)
    people_now = {p.key: p for p in base}
    results, incomplete = {}, set()
    for s in seasons:
        incomplete |= s.incomplete
        for pair, rows in s.results.items():
            results.setdefault(pair, []).extend(rows)
        for p in s.new_players:
            people_now.setdefault(p.key, p)
            if p.dob_day is not None:
                born.setdefault(p.key, p.dob_day)
        for day, w, l in zip(s.days, s.a, s.b):
            seen[w] = max(seen.get(w, 0), day)
            seen[l] = max(seen.get(l, 0), day)
    final = Directory([replace(p, last_day=seen.get(p.key)) for p in people_now.values()])
    return History(
        tour=tour, days=pick(days), a=pick(a), b=pick(b), surface=pick(surface), labels=pick(marks),
        totals=table[order], dob=born, directory=final, table=tournaments.from_history(frames),
        incomplete=incomplete, results=results, fingerprint=digest.hexdigest(),
        rank_obs=[r for s in seasons for r in s.ranks])
