"""Tournament lookup: surface, level and tier from recent history.

Venues name tournaments by city or sponsor; the result archives use tour
names. An unknown name does not resolve, and the fixture is skipped with a
reason rather than guessed at.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from tennis import names

SURFACES = ("Hard", "Clay", "Grass")
# Venue key -> archive names to try, in order.
ALIASES = {
    "french open": ("roland garros",),
    "us open wta": ("us open",),
    "atp world tour finals": ("tour finals", "atp finals"),
    "next gen atp finals": ("next gen finals",),
    "wta finals": ("wta finals", "riyadh finals"),
    "montreal": ("montreal", "canada masters"),
    "toronto": ("toronto", "canada masters"),
    "national bank open": ("canada masters", "montreal", "toronto"),
    "london": ("queen s club",),
    "china open": ("beijing",),
    "cincinnati open": ("cincinnati", "cincinnati masters"),
    "rolex paris masters": ("paris masters",),
    "wuhan tennis open": ("wuhan",),
    "pan pacific open": ("tokyo",),
    "korea open": ("seoul",),
    "japan women s open": ("osaka",),
    "prudential hong kong tennis open": ("hong kong",),
    "bnp paribas nordic open": ("stockholm",),
    "guadalajara open akron": ("guadalajara",),
}


@dataclass(frozen=True)
class Tournament:
    name: str
    surface: str
    level: str
    tier: str


class Table:
    def __init__(self, rows):
        """rows: (tour, name, surface, level, tier, last_day); the latest edition wins."""
        latest = {}
        for tour, name, surface, level, tier, last_day in rows:
            key = (tour, names.person(name))
            if key not in latest or last_day > latest[key][0]:
                latest[key] = (last_day, Tournament(str(name), str(surface).title(), str(level), tier))
        self._by_key = {k: t for k, (_, t) in latest.items() if t.surface in SURFACES}

    def __len__(self) -> int:
        return len(self._by_key)

    def resolve(self, tour: str, raw_name):
        key, stage = names.competition(raw_name)
        if stage == "excluded" or not key:
            return None
        bare = key[4:] if key.startswith(("atp ", "wta ")) else key
        tries = []
        for k in (key, bare):
            tries += [*ALIASES.get(k, ()), k]
        if bare.endswith(" open"):
            tries.append(bare[: -len(" open")])
        tries += [bare + " masters", bare + " ch", bare + " 125"]
        for candidate in tries:
            found = self._by_key.get((tour, candidate))
            if found:
                return replace(found, tier="aux") if stage == "qualifying" else found
        return None


def from_history(frames) -> Table:
    """frames: (tour, tier, DataFrame with tourney_name, surface, tourney_level, tourney_date)."""
    rows = []
    for tour, tier, frame in frames:
        grouped = frame.dropna(subset=["tourney_name", "surface"]).sort_values("tourney_date")
        for name, g in grouped.groupby("tourney_name"):
            last = g.iloc[-1]
            rows.append((tour, name, last.surface, last.tourney_level, tier, int(last.tourney_date)))
    return Table(rows)
