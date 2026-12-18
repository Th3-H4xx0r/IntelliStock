"""One tennis instance's paper book: decide, send to the demo exchange, settle.

An instance is an Instances row of kind "tennis" carrying a strategy
(tennis_config, see strategy.py). Every issued forecast gets one decision per
instance, written once: a bet at the real Kalshi price the forecaster
captured, or a skip with its reason. A bet is also sent as a limit order to
the Kalshi DEMO exchange (play money) when the instance is linked to a demo
account. The paper result never depends on the demo fill, because the demo
book may have no one to trade with.

It never talks to the real exchange: the client is built for the demo host or
not at all.
"""
from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timedelta

from kalshi.fees import fee_cents_for_order
from tennis_trader import book

DEMO_HOST = "https://external-api.demo.kalshi.co"
LOOK_AHEAD_HOURS = 8        # quotes are kept from seven hours before the start
LOOK_BACK_HOURS = 24
UNSENT = "unsent"            # booked here, not yet handed to the exchange (never an exchange status)
WAIT = {"no_quote", "stale_quote", "no_kalshi_market"}     # may still turn into a bet before the start
FMT = "%Y-%m-%dT%H:%M:%SZ"


def _shift(now: str, hours: float) -> str:
    return (datetime.strptime(now, FMT) + timedelta(hours=hours)).strftime(FMT)


def demo_client(row):
    """A client for the linked demo account; None when the instance has none (paper only)."""
    if not row:
        return None
    if row.get("brokerage_type") != "kalshi" or row.get("kalshi_environment") != "demo":
        raise ValueError("a tennis instance trades a Kalshi demo account only")
    from kalshi.client import KalshiClient
    from secret_store import decrypt
    client = KalshiClient(key_id=(row.get("kalshi_key_id") or "").strip(),
                          private_key_pem=decrypt(row.get("kalshi_private_key")) or "",
                          environment="demo")
    if client.host != DEMO_HOST:
        raise ValueError(f"refusing a non-demo Kalshi host: {client.host}")
    return client


def order_id(trade_id: str) -> str:
    """The demo order's client id: the same for a retry of the same bet, and plain enough for any venue."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, trade_id))


def start_cents(instance: dict) -> int:
    return int(round(instance["config"]["bankroll_dollars"] * 100))


def equity(repo, instance: dict) -> int:
    return book.summary(repo.trades(instance["id"]), start_cents(instance))["equity_cents"]


def _kalshi_quote(repo, fixture_key):
    rows = [q for q in repo.quotes(fixture_key) if q.get("venue") == "kalshi"]
    return rows[-1] if rows else None


def _place(client, trade: dict) -> dict:
    if client is None:
        return {"status": "no_account"}
    try:
        ref = client.submit_order(market_ticker=trade["ticker"], side="yes", action=trade["order_action"],
                                  contracts=trade["contracts"], limit_cents=trade["order_limit_cents"],
                                  client_order_id=order_id(trade["id"]))
        return {"status": ref.status, "order_id": ref.broker_order_id}
    except Exception as exc:                                  # the paper bet stands either way
        return {"status": "rejected", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _decide_new(repo, client, now: str, instance: dict, done: Counter) -> None:
    for forecast in repo.forecasts_between(_shift(now, -LOOK_BACK_HOURS), _shift(now, LOOK_AHEAD_HOURS)):
        if forecast.get("run_type") != "forward" or forecast.get("status") != "issued":
            continue
        trade_id = f"trade:{instance['id']}:{forecast['id']}"
        if repo.trade(trade_id) is not None:
            continue
        fixture = repo.fixture(forecast["fixture_key"])
        if fixture is None:
            continue
        money = book.summary(repo.trades(instance["id"]), start_cents(instance))
        decision = book.decide(forecast=forecast, fixture=fixture, quote=_kalshi_quote(repo, fixture["id"]),
                               bankroll_cents=money["equity_cents"], cash_cents=money["cash_cents"],
                               now=now, rules=instance["config"])
        if decision["action"] == "skip" and decision["reason"] in WAIT:
            continue
        if decision["action"] == "skip" and decision["reason"] == "started":
            decision = {"action": "skip", "reason": "no_price"}       # it started with no usable Kalshi price
        doc = {"id": trade_id, "instance_id": instance["id"], "forecast_id": forecast["id"], "fixture_key": fixture["id"],
               "tour": forecast.get("tour"), "a_name": forecast.get("a_name"), "b_name": forecast.get("b_name"),
               "tournament": fixture.get("tournament"), "scheduled_start": fixture["scheduled_start"],
               "decided_at": now, "p_a": forecast["p_a"], **decision,
               "status": "open" if decision["action"] == "buy" else "skipped"}
        if decision["action"] == "buy":
            doc["demo"] = {"status": UNSENT}
        if not repo.insert_trade(doc):                         # another trader got there first
            continue
        if decision["action"] == "buy":
            repo.update_trade(trade_id, {"demo": _place(client, doc)})
            done["bets"] += 1
        else:
            done["skips"] += 1


def _close_demo(client, trade: dict, now: str):
    """After the start: cancel what is still resting and count what filled."""
    demo = dict(trade.get("demo") or {})
    if client is None or not demo.get("order_id") or demo.get("closed") or now < trade["scheduled_start"]:
        return None
    try:
        client.cancel_order(demo["order_id"])
    except Exception:                                         # already filled or gone
        pass
    try:                                                      # this order's fills only: instances can share an account
        reply = client._request("GET", "/portfolio/fills", params={"order_id": demo["order_id"], "limit": 200})
        filled = int(round(sum(float(f.get("count_fp", f.get("count", 0)) or 0) for f in reply.get("fills") or [])))
    except Exception:
        return None                                           # try again next cycle
    return {**demo, "filled": min(filled, trade["contracts"]), "closed": True}


def _settle_open(repo, client, now: str, instance: dict, done: Counter) -> None:
    for trade in repo.open_trades(instance["id"]):
        patch = {}
        if (trade.get("demo") or {}).get("status") == UNSENT and client is not None \
                and now < trade["scheduled_start"]:          # booked, but the order never went out
            trade = repo.update_trade(trade["id"], {"demo": _place(client, trade)})
        demo = _close_demo(client, trade, now)
        if demo is not None:
            patch["demo"] = demo
        grade = repo.latest_grade(trade["forecast_id"])
        if grade and grade.get("graded"):
            winner = "a" if grade["y"] == 1 else "b"
            patch.update(status="settled", won=winner == trade["side"], pnl_cents=book.settle(trade, winner),
                         settled_at=now, grade_final=bool(grade.get("final")))
            demo = dict(patch.get("demo") or trade.get("demo") or {})
            if demo.get("filled"):
                part = {**trade, "contracts": demo["filled"],
                        "fee_cents": fee_cents_for_order(trade["price_cents"], demo["filled"])}
                patch["demo"] = {**demo, "pnl_cents": book.settle(part, winner)}
            done["settled"] += 1
        elif grade and (grade.get("final") or grade.get("excluded") == "void"):
            patch.update(status="void", pnl_cents=0, settled_at=now, reason=grade.get("excluded"))
        elif (repo.fixture(trade["fixture_key"]) or {}).get("status") == "expired":
            patch.update(status="void", pnl_cents=0, settled_at=now, reason="expired")   # never resolved
        if patch:
            repo.update_trade(trade["id"], patch)


def cycle(repo, client, now: str, instance: dict) -> dict:
    """One pass for one instance: {"id": ..., "config": a normalized strategy}."""
    done = Counter(bets=0, skips=0, settled=0)
    _decide_new(repo, client, now, instance, done)
    _settle_open(repo, client, now, instance, done)
    return dict(done)
