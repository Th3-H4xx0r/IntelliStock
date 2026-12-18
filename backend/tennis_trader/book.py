"""The paper book's rule. Pure: no network, no store.

A bet is one YES contract position on the player the model favours more than
the price does. The price is the real Kalshi ask the forecaster captured, so
the book means something even when the demo exchange has no one to trade with.
"""
from __future__ import annotations

from datetime import datetime

from kalshi.fees import DEFAULT_FEE_RATE, fee_as_prob, fee_cents_for_order

QUOTE_MAX_AGE = 15 * 60    # seconds


def _seconds(later: str, earlier: str) -> float:
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.strptime(later, fmt) - datetime.strptime(earlier, fmt)).total_seconds()


def _skip(reason: str, **extra) -> dict:
    return {"action": "skip", "reason": reason, **extra}


def decide(*, forecast: dict, fixture: dict, quote, bankroll_cents: int, now: str, rules: dict,
           cash_cents: int | None = None, fee_rate: float = DEFAULT_FEE_RATE) -> dict:
    """What to do about one forecast under one strategy: a buy, or a skip with its reason."""
    if forecast.get("status") != "issued" or forecast.get("p_a") is None:
        return _skip("no_forecast")
    if _seconds(fixture["scheduled_start"], now) <= 0 or fixture.get("state", "open") != "open" \
            or fixture.get("status", "open") != "open":      # matches often go on court before their listed time
        return _skip("started")
    if forecast.get("tour") and forecast["tour"] not in rules["tours"]:
        return _skip("outside_strategy", why="tour")
    if max(forecast["p_a"], 1.0 - forecast["p_a"]) < rules["min_confidence"]:
        return _skip("outside_strategy", why="confidence")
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
    sides = {"a": (forecast["p_a"], quote["ask_a"], listing["a_index"] == 0),
             "b": (1.0 - forecast["p_a"], 1.0 - quote["bid_a"], listing["a_index"] == 1)}
    best = None
    for side, (p, price, yes) in sides.items():
        cents = int(round(price * 100))
        if not 1 <= cents <= 99:
            continue
        edge = p - cents / 100.0 - fee_as_prob(cents, fee_rate)
        if best is None or edge > best["edge"]:
            best = {"side": side, "p": p, "price_cents": cents, "ticker": seen, "edge": edge,
                    "order_action": "buy" if yes else "sell",
                    "order_limit_cents": cents if yes else 100 - cents}
    if best is None:
        return _skip("no_quote")
    shown = {k: best[k] for k in ("edge", "side", "price_cents")}
    if rules["side"] != "any" and (best["p"] > 0.5) != (rules["side"] == "favorite"):
        return _skip("outside_strategy", why="side", **shown)
    if not rules["min_price_cents"] <= best["price_cents"] <= rules["max_price_cents"]:
        return _skip("outside_strategy", why="price", **shown)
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


def summary(trades: list, start_cents: int) -> dict:
    bets = [t for t in trades if t.get("action") == "buy"]
    settled = [t for t in bets if t.get("status") == "settled"]
    pnl = sum(t.get("pnl_cents") or 0 for t in settled)
    staked = sum(t["stake_cents"] for t in settled)
    at_risk = sum(t["stake_cents"] + t["fee_cents"] for t in bets if t.get("status") == "open")
    return {"start_cents": start_cents, "equity_cents": start_cents + pnl, "pnl_cents": pnl,
            "at_risk_cents": at_risk, "cash_cents": start_cents + pnl - at_risk,
            "bets": len(bets), "settled": len(settled), "won": sum(1 for t in settled if t.get("won")),
            "open": sum(1 for t in bets if t.get("status") == "open"),
            "skipped": sum(1 for t in trades if t.get("action") == "skip"),
            "staked_cents": staked, "roi": pnl / staked if staked else None}
