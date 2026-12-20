"""The paper book's rule. Pure: no network, no store.

A bet is one YES contract position on the player the model favours more than
the price does. The price is the real Kalshi ask the forecaster captured, so
the book means something even when the demo exchange has no one to trade with.
"""
from __future__ import annotations

import math
from datetime import datetime

from kalshi.fees import DEFAULT_FEE_RATE, fee_as_prob, fee_cents_for_order

QUOTE_MAX_AGE = 15 * 60    # seconds


def _seconds(later: str, earlier: str) -> float:
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.strptime(later, fmt) - datetime.strptime(earlier, fmt)).total_seconds()


def _skip(reason: str, **extra) -> dict:
    return {"action": "skip", "reason": reason, **extra}


def decide(*, forecast: dict, fixture: dict, quote, bankroll_cents: int, now: str, rules: dict,
           cash_cents: int | None = None, fee_rate: float = DEFAULT_FEE_RATE, news_shift: float = 0.0) -> dict:
    """What to do about one forecast under one strategy: a buy, or a skip with its reason.

    news_shift moves the model's probability of player A (kept within 1% to 99%) before the market
    blend and the edge. A bet records the model's own "p", and "p_news" when the news moved it.
    """
    if forecast.get("status") != "issued" or forecast.get("p_a") is None:
        return _skip("no_forecast")
    if _seconds(fixture["scheduled_start"], now) <= 0 or fixture.get("state", "open") != "open" \
            or fixture.get("status", "open") != "open":      # matches often go on court before their listed time
        return _skip("started")
    if forecast.get("tour") and forecast["tour"] not in rules["tours"]:
        return _skip("outside_strategy", why="tour")
    if max(forecast["p_a"], 1.0 - forecast["p_a"]) < rules["min_confidence"]:
        return _skip("outside_strategy", why="confidence")
    if forecast.get("p_elo") is not None and forecast.get("p_rank") is not None:
        view_gap = abs(forecast["p_elo"] - forecast["p_rank"])
        if view_gap > rules.get("max_view_gap", 1.0):
            return _skip("outside_strategy", why="views", view_gap=view_gap)
    listing = (fixture.get("listings") or {}).get("kalshi")
    if not listing or len(listing.get("contracts") or ()) != 2:
        return _skip("no_kalshi_market")
    if not quote or not quote.get("valid") or quote.get("bid_a") is None or quote.get("ask_a") is None:
        return _skip("no_quote")
    if _seconds(now, quote["observed_at"]) > QUOTE_MAX_AGE:
        return _skip("stale_quote")

    # Only the first market's book is captured, so both players are bought on it: its own player with
    # Yes, the other with No. Kalshi keeps one Yes book, where No at c cents is selling Yes at 100 - c.
    seen = listing["contracts"][0]
    shift = float(news_shift or 0.0)
    shift = shift if math.isfinite(shift) else 0.0
    used_a = min(0.99, max(0.01, forecast["p_a"] + shift)) if shift else forecast["p_a"]     # no news: untouched
    sides = {"a": (forecast["p_a"], used_a, quote["ask_a"], listing["a_index"] == 0),
             "b": (1.0 - forecast["p_a"], 1.0 - used_a, 1.0 - quote["bid_a"], listing["a_index"] == 1)}
    weight = rules.get("market_weight", 0.0)
    mid_a = (quote["bid_a"] + quote["ask_a"]) / 2.0
    market = {"a": mid_a, "b": 1.0 - mid_a}
    best = None
    for side, (p, used, price, yes) in sides.items():
        cents = int(round(price * 100))
        if not 1 <= cents <= 99:
            continue
        cost = cents / 100.0 + fee_as_prob(cents, fee_rate)
        edge = (1.0 - weight) * used + weight * market[side] - cost
        if best is None or edge > best["edge"]:
            best = {"side": side, "p": p, "price_cents": cents, "ticker": seen, "edge": edge, "model_edge": used - cost,
                    "order_action": "buy" if yes else "sell",
                    "order_limit_cents": cents if yes else 100 - cents}
            if shift:
                best["p_news"] = used
    if best is None:
        return _skip("no_quote")
    shown = {k: best[k] for k in ("edge", "side", "price_cents")}
    if rules["side"] != "any" and (best["p"] > 0.5) != (rules["side"] == "favorite"):
        return _skip("outside_strategy", why="side", **shown)
    if not rules["min_price_cents"] <= best["price_cents"] <= rules["max_price_cents"]:
        return _skip("outside_strategy", why="price", **shown)
    model_edge = best.pop("model_edge")
    if model_edge > rules.get("max_edge", 1.0):
        return _skip("outside_strategy", why="edge", **{**shown, "edge": model_edge})
    if best["edge"] < rules["min_edge"]:
        return _skip("no_edge", edge=best["edge"], side=best["side"], price_cents=best["price_cents"])

    price = best["price_cents"] / 100.0
    fraction = min(rules["max_stake_frac"], rules["kelly_fraction"] * best["edge"] / (1.0 - price))       # binary Kelly is edge / (1 - price)
    contracts = int(bankroll_cents * fraction // best["price_cents"])
    if cash_cents is not None:                                      # never stake money already at risk
        while contracts > 0 and contracts * best["price_cents"] + fee_cents_for_order(
                best["price_cents"], contracts, fee_rate) > cash_cents:
            contracts = min(contracts - 1, int(cash_cents // best["price_cents"]))
    if contracts < 1:
        return _skip("too_small", edge=best["edge"], side=best["side"], price_cents=best["price_cents"])
    return {"action": "buy", **best, "contracts": contracts,
            "stake_cents": contracts * best["price_cents"],
            "fee_cents": fee_cents_for_order(best["price_cents"], contracts, fee_rate),
            "quote_observed_at": quote["observed_at"]}


def settle(trade: dict, winner) -> int:
    """Profit in cents once the match is decided. winner is "a", "b" or None for a void match."""
    if winner is None:
        return 0
    cost = trade["contracts"] * trade["price_cents"]
    if winner == trade["side"]:
        return trade["contracts"] * 100 - cost - trade["fee_cents"]
    return -cost - trade["fee_cents"]


def _side_cents(trade: dict, mid_a: float) -> float:
    """What one contract of the backed side is worth at the market's mid price, in cents."""
    return round((mid_a if trade["side"] == "a" else 1.0 - mid_a) * 100, 1)


def mark(trade: dict, quote) -> dict:
    """A bet's live figures: the backed side's price now, what the bet is worth, and what it can win."""
    cost = trade["stake_cents"] + trade["fee_cents"]
    out = {"mark_cents": None, "mark_at": None, "value_cents": None, "unrealized_cents": None,
           "to_win_cents": trade["contracts"] * 100 - cost}
    if quote and quote.get("mid_a") is not None:
        cents = _side_cents(trade, quote["mid_a"])
        value = int(round(trade["contracts"] * cents))
        out.update(mark_cents=cents, mark_at=quote["observed_at"], value_cents=value, unrealized_cents=value - cost)
    return out


def curve(trades: list, quotes: dict, start_cents: int, now: str, limit: int = 400) -> list:
    """The book's value over time: [{"t", "equity_cents"}], oldest first, ending at now.

    An open bet is worth its contracts at the Kalshi mid price of the time (its
    entry price until a price is seen); a settled bet is worth its result.
    quotes maps a fixture key to that fixture's stored quotes.
    """
    events = []                                           # (time, order, bet index, kind, value)
    bets = [t for t in trades if t.get("action") == "buy"]
    for n, t in enumerate(bets):
        end = t.get("settled_at") if t.get("status") == "settled" else None
        events.append((t["decided_at"], 0, n, "open", None))
        for q in quotes.get(t.get("fixture_key")) or ():
            if q.get("venue") == "kalshi" and q.get("valid") and q.get("mid_a") is not None \
                    and t["decided_at"] < q["observed_at"] < (end or now):
                events.append((q["observed_at"], 1, n, "price", _side_cents(t, q["mid_a"])))
        if t.get("status") == "settled":
            events.append((end or t["decided_at"], 2, n, "settle", t.get("pnl_cents") or 0))
    settled, open_value, points = 0, {}, []
    for at, _, n, kind, value in sorted(events, key=lambda e: e[:3]):
        t = bets[n]
        if kind == "settle":
            open_value.pop(n, None)
            settled += value
        elif kind == "open" or n in open_value:
            price = t["price_cents"] if kind == "open" else value
            open_value[n] = int(round(t["contracts"] * price)) - t["stake_cents"] - t["fee_cents"]
        point = {"t": at, "equity_cents": start_cents + settled + sum(open_value.values())}
        if points and points[-1]["t"] == at:
            points[-1] = point
        else:
            points.append(point)
    last = points[-1]["equity_cents"] if points else start_cents
    if not points or points[-1]["t"] < now:
        points.append({"t": now, "equity_cents": last})
    if len(points) > limit:                               # thin the middle, keep both ends
        step = -(-(len(points) - 2) // (limit - 2))
        points = [points[0]] + points[1:-1][::step] + [points[-1]]
    return points


def summary(trades: list, start_cents: int) -> dict:
    """The book's totals. A bet that carries unrealized_cents (see mark) counts towards the marked value."""
    bets = [t for t in trades if t.get("action") == "buy"]
    settled = [t for t in bets if t.get("status") == "settled"]
    live = [t for t in bets if t.get("status") == "open"]
    pnl = sum(t.get("pnl_cents") or 0 for t in settled)
    staked = sum(t["stake_cents"] for t in settled)
    at_risk = sum(t["stake_cents"] + t["fee_cents"] for t in live)
    unrealized = sum(t.get("unrealized_cents") or 0 for t in live)
    edges = [t["edge"] for t in bets if t.get("edge") is not None]
    hoped = [round(t["p"] * t["contracts"] * 100 - t["stake_cents"] - t["fee_cents"])
             for t in live if t.get("p") is not None and t.get("contracts")]
    return {"start_cents": start_cents, "equity_cents": start_cents + pnl, "pnl_cents": pnl,
            "unrealized_cents": unrealized, "marked_equity_cents": start_cents + pnl + unrealized,
            "win_rate": sum(1 for t in settled if t.get("won")) / len(settled) if settled else None,
            "avg_edge": sum(edges) / len(edges) if edges else None,
            "expected_cents": sum(hoped) if hoped else None,
            "at_risk_cents": at_risk, "cash_cents": start_cents + pnl - at_risk,
            "bets": len(bets), "settled": len(settled), "won": sum(1 for t in settled if t.get("won")),
            "open": sum(1 for t in bets if t.get("status") == "open"),
            "skipped": sum(1 for t in trades if t.get("action") == "skip"),
            "staked_cents": staked, "roi": pnl / staked if staked else None}
