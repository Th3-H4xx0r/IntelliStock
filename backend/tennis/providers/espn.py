"""ESPN's public ranking page data: the current top 150 for each tour.

Unofficial and undocumented; it carries the current list only, so each
snapshot is stored when first seen and never backfilled.
"""
from __future__ import annotations

from tennis.providers import ProviderError, iso
from tennis.providers.http import get_json

URL = "https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/rankings"


def parse_rankings(payload):
    """(as_of 'YYYY-MM-DD', [(espn_id, name, rank)]) or ProviderError."""
    try:
        page = payload["rankings"][0]
        as_of = iso(page["update"])
        rows = [(str(r["athlete"]["id"]), str(r["athlete"]["displayName"]), int(r["current"]))
                for r in page["ranks"]]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError(f"espn rankings: unexpected shape ({type(exc).__name__})") from exc
    if not as_of or not rows:
        raise ProviderError("espn rankings: empty or undated")
    if len({r[0] for r in rows}) != len(rows) or any(r[2] < 1 for r in rows):
        raise ProviderError("espn rankings: duplicate player or impossible rank")
    return as_of[:10], rows


def fetch(tour: str):
    return parse_rankings(get_json(URL.format(tour=tour)))
