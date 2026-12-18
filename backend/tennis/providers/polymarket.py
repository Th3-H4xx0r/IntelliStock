"""Polymarket public market data (Gamma API). Read only."""
from __future__ import annotations

import json

from tennis.providers import Listing, ProviderError, iso, price
from tennis.providers.http import get_json

BASE = "https://gamma-api.polymarket.com"
SERIES = {"atp": "10365", "wta": "10366"}
PAGE = 100
MAX_PAGES = 20


def _pair(text):
    try:
        values = json.loads(text)
    except (TypeError, ValueError):
        return None
    return tuple(values) if isinstance(values, list) and len(values) == 2 else None


def parse_events(events, tour: str, observed_at: str) -> list:
    """One Listing per event that has a two-player match-winner market."""
    out = []
    for event in events or []:
        market = next((m for m in event.get("markets") or []
                       if m.get("sportsMarketType") == "moneyline"), None)
        names = _pair(market.get("outcomes")) if market else None
        if not names or any(not isinstance(n, str) or "/" in n or n.strip().lower() in ("yes", "no")
                            for n in names):
            continue
        tokens = _pair(market.get("clobTokenIds")) or (None, None)
        settled = _pair(market.get("outcomePrices")) or (None, None)
        winner, void = None, False
        if market.get("closed"):
            state = "closed"
            if settled in (("1", "0"), ("0", "1")):
                winner = settled.index("1")
            else:
                void = True
        elif event.get("live") or event.get("ended"):
            state = "live"
        else:
            state = "open"
        out.append(Listing(
            venue="polymarket", event_key=str(event.get("id")), tour=tour,
            names=tuple(n.strip() for n in names),
            competition=(event.get("eventMetadata") or {}).get("league"),
            start=iso(event.get("startTime") or market.get("gameStartTime")),
            state=state, best_of=None, round=None, contracts=tuple(tokens),
            bid=price(market.get("bestBid")), ask=price(market.get("bestAsk")),
            last=price(market.get("lastTradePrice")),
            winner=winner, void=void, observed_at=observed_at))
    return out


def fetch(tour: str, now: str) -> list:
    """Every unresolved singles match listing for the tour."""
    events = []
    for page in range(MAX_PAGES):
        batch = get_json(f"{BASE}/events", {
            "series_id": SERIES[tour], "closed": "false", "limit": PAGE, "offset": page * PAGE})
        if not isinstance(batch, list):
            raise ProviderError(f"polymarket events: unexpected reply {str(batch)[:120]}")
        events += batch
        if len(batch) < PAGE:
            break
    return parse_events(events, tour, now)


def refresh(keys, tour: str, now: str) -> list:
    """Current state of specific events, resolved or not."""
    keys, events = list(keys), []
    for i in range(0, len(keys), 20):
        batch = get_json(f"{BASE}/events", [("id", k) for k in keys[i:i + 20]])
        if not isinstance(batch, list):
            raise ProviderError(f"polymarket events: unexpected reply {str(batch)[:120]}")
        events += batch
    return parse_events(events, tour, now)
