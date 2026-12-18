"""The WTA's public ranking feed: the full singles list for a given week.

Unofficial and undocumented. One page is 100 players; a list is stored when
first seen under its own date, so nothing is backdated.
"""
from __future__ import annotations

from tennis.providers import ProviderError, iso
from tennis.providers.http import get_json

URL = "https://api.wtatennis.com/tennis/players/ranked"
PAGE, DEPTH = 100, 1500


def parse(pages):
    """(as_of 'YYYY-MM-DD', [(wta_id, name, rank)]) from the feed's pages, or ProviderError."""
    try:
        flat = [row for page in pages for row in page]
        as_of = iso(flat[0]["rankedAt"])
        rows = [(str(r["player"]["id"]), str(r["player"]["fullName"]), int(r["ranking"])) for r in flat]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError(f"wta rankings: unexpected shape ({type(exc).__name__})") from exc
    if not as_of or not rows:
        raise ProviderError("wta rankings: empty or undated")
    if len({r[0] for r in rows}) != len(rows) or any(r[2] < 1 for r in rows):
        raise ProviderError("wta rankings: duplicate player or impossible rank")
    return as_of[:10], rows


def fetch(at: str | None = None):
    """The list for the week of at ('YYYY-MM-DD'), or the current one."""
    pages = []
    for n in range(DEPTH // PAGE):
        params = {"page": n, "pageSize": PAGE, "type": "rankSingles", "sort": "asc", "name": "",
                  "metric": "SINGLES"}
        if at:
            params["at"] = at
        page = get_json(URL, params=params)
        if not isinstance(page, list):
            raise ProviderError("wta rankings: unexpected shape (page)")
        pages.append(page)
        if len(page) < PAGE:
            break
    return parse(pages)
