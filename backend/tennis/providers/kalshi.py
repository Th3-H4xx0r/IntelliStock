"""Kalshi public market data. Read only and unauthenticated.

This reader never imports backend/kalshi: that client signs requests and can
submit orders. Scheduled start, best-of and round come from the milestone;
the market's own occurrence_datetime is an expiry estimate.
"""
from __future__ import annotations

from tennis.providers import Listing, iso, price
from tennis.providers.http import get_json

BASE = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"atp": ("KXATPMATCH", "KXATPCHALLENGERMATCH"), "wta": ("KXWTAMATCH", "KXWTACHALLENGERMATCH")}
_GENERIC = {"atp challenger", "wta challenger"}        # a series label, not a tournament
MAX_PAGES = 20
_DONE = {"finalized", "settled", "determined", "closed"}
_LIVE = {"live", "inprogress", "in_progress", "ip", "started"}


def _milestones_by_event(milestones) -> dict:
    index = {}
    for m in (milestones or {}).get("milestones") or []:
        for ticker in m.get("related_event_tickers") or []:
            index[ticker] = m
    return index


def _whole(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _competition(event, details):
    """The tournament: Challenger events are labelled by series, so theirs comes from the milestone."""
    product = (event.get("product_metadata") or {}).get("competition")
    name = details.get("tournament_name")
    if product and name and str(product).lower() in _GENERIC:
        text = str(name)
        return text[len(product):].strip() if text.lower().startswith(str(product).lower()) else text
    return product or name


def parse_events(payload, milestones, tour: str, observed_at: str) -> list:
    """One Listing per event with exactly two 'player wins' markets."""
    by_event = _milestones_by_event(milestones)
    out = []
    for event in (payload or {}).get("events") or []:
        markets = sorted(event.get("markets") or [], key=lambda m: str(m.get("ticker")))
        names = tuple(str(m.get("yes_sub_title") or "").strip() for m in markets)
        if len(markets) != 2 or not all(names) or names[0] == names[1]:
            continue
        milestone = by_event.get(event.get("event_ticker")) or {}
        details = milestone.get("details") or {}
        results = [str(m.get("result") or "").lower() for m in markets]
        winner, void = None, False
        if all(str(m.get("status") or "").lower() in _DONE for m in markets):
            state = "closed"
            if sorted(results) == ["no", "yes"]:
                winner = results.index("yes")
            elif any(results):
                void = True                     # scalar, void, or two yes/no: not a clean win
            else:
                state = "live"                  # closed for trading, result not posted yet
        elif str(details.get("status") or "").lower() in _LIVE:
            state = "live"
        else:
            state = "open"
        first = markets[0]
        out.append(Listing(
            venue="kalshi", event_key=str(event.get("event_ticker")), tour=tour, names=names,
            competition=_competition(event, details),
            start=iso(milestone.get("start_date")), state=state,
            best_of=_whole(details.get("best_of")), round=details.get("round"),
            contracts=tuple(str(m.get("ticker")) for m in markets),
            bid=price(first.get("yes_bid_dollars")), ask=price(first.get("yes_ask_dollars")),
            last=price(first.get("last_price_dollars")),
            winner=winner, void=void, observed_at=observed_at))
    return out


def _pages(path: str, params: dict, key: str) -> list:
    rows, cursor = [], ""
    for _ in range(MAX_PAGES):
        reply = get_json(f"{BASE}/{path}", {**params, **({"cursor": cursor} if cursor else {})})
        rows += reply.get(key) or []
        cursor = reply.get("cursor")
        if not cursor:
            break
    return rows


def milestones_since(since: str) -> dict:
    return {"milestones": _pages("milestones", {
        "limit": 500, "category": "Sports", "type": "tennis_tournament_singles",
        "minimum_start_date": since}, "milestones")}


def fetch(tour: str, now: str, milestones) -> list:
    """Every open singles match listing for the tour."""
    events = []
    for series in SERIES[tour]:
        events += _pages("events", {
            "series_ticker": series, "status": "open",
            "with_nested_markets": "true", "limit": 200}, "events")
    return parse_events({"events": events}, milestones, tour, now)


def refresh(keys, tour: str, now: str, milestones) -> list:
    """Current state of specific events, settled or not."""
    events = []
    for key in keys:
        reply = get_json(f"{BASE}/events/{key}", {"with_nested_markets": "true"})
        event = dict(reply.get("event") or {})
        event.setdefault("markets", reply.get("markets") or [])
        events.append(event)
    return parse_events({"events": events}, milestones, tour, now)
