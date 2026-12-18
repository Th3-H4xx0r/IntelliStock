"""Read-only readers for venues and public data. GET requests only.

Every venue reader returns Listing objects; nothing here can place an order,
and nothing here imports the trading stack.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


class ProviderError(Exception):
    """A provider could not be read or returned something unusable."""


def iso(value):
    """Any provider timestamp as UTC 'YYYY-MM-DDTHH:MM:SSZ', or None."""
    if not value:
        return None
    text = str(value).strip().replace(" ", "T", 1).replace("Z", "+00:00")
    if len(text) > 3 and text[-3] in "+-" and ":" not in text[-3:]:
        text += ":00"                                   # "+00" -> "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def price(value):
    """A probability-like price in (0, 1), or None."""
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    return p if 0.0 < p < 1.0 else None


@dataclass(frozen=True)
class Listing:
    venue: str
    event_key: str
    tour: str
    names: tuple            # two player names as the venue writes them
    competition: str | None
    start: str | None       # scheduled start, UTC
    state: str              # open | live | closed
    best_of: int | None
    round: str | None
    contracts: tuple        # the venue's contract id for each name
    bid: float | None       # best bid, best ask and last trade for names[0]
    ask: float | None
    last: float | None
    winner: int | None      # index into names once the venue has resolved
    void: bool
    observed_at: str
