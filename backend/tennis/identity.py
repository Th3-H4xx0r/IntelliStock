"""Player identity across providers.

A provider's name links to a player only when the folded full name is unique
among players of that tour who have played recently and, when a birth date is
offered, it agrees. Anything else is unknown or ambiguous and is quarantined
by the caller. Surnames and initials never resolve.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from tennis import names

ACTIVE_DAYS = 1826        # five years
DOB_TOLERANCE_DAYS = 40
SAME_PERSON_DAYS = 3


@dataclass(frozen=True)
class Player:
    key: object           # the id used in player state: archive int or a provider string
    tour: str
    name: str
    dob_day: int | None
    last_day: int | None  # last recorded match, as an ordinal day


@dataclass(frozen=True)
class Resolution:
    status: str           # resolved | unknown | ambiguous
    player: Player | None
    candidates: tuple


class Directory:
    def __init__(self, players):
        self._by_name = defaultdict(list)
        self._by_loose = defaultdict(list)
        self._by_key = {}
        for p in players:
            self._by_name[p.tour, names.person(p.name)].append(p)
            self._by_loose[p.tour, names.loose(p.name)].append(p)
            self._by_key[p.tour, p.key] = p

    def born_near(self, tour: str, dob_day: int, today: int, tolerance: int = 3) -> list:
        """Recently active players of the tour born within tolerance days of dob_day."""
        return [p for (t, _), p in self._by_key.items()
                if t == tour and p.dob_day is not None and abs(p.dob_day - dob_day) <= tolerance
                and p.last_day is not None and today - p.last_day <= ACTIVE_DAYS]

    def players(self) -> list:
        return list(self._by_key.values())

    def get(self, tour: str, key):
        return self._by_key.get((tour, key))

    def resolve(self, tour: str, raw_name, today: int, dob_day: int | None = None) -> Resolution:
        def active(group):
            return [p for p in group
                    if p.last_day is not None and today - p.last_day <= ACTIVE_DAYS]

        found = active(self._by_name.get((tour, names.person(raw_name)), ()))
        if not found and " " in names.person(raw_name):
            found = active(self._by_loose.get((tour, names.loose(raw_name)), ()))
        if dob_day is not None:
            found = [p for p in found
                     if p.dob_day is None or abs(p.dob_day - dob_day) <= DOB_TOLERANCE_DAYS]
            dated = [p for p in found if p.dob_day is not None]
            if dated:
                found = dated
        births = [p.dob_day for p in found if p.dob_day is not None]
        if len(found) > 1 and len(births) == len(found) and max(births) - min(births) <= SAME_PERSON_DAYS:
            # The archive holds some players under two ids with one birth date:
            # one person, so take the record still being added to.
            found = [max(found, key=lambda p: p.last_day)]
        if len(found) == 1:
            return Resolution("resolved", found[0], tuple(found))
        return Resolution("ambiguous" if found else "unknown", None, tuple(found))
