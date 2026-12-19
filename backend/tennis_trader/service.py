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

With news_mode "adjust", a decision that is a bet or a near miss ("no_edge") is
made again after an LLM reads both players' recent headlines (news.py); what it
read and how far it moved the model is kept on the row under "news". A news or
LLM failure is recorded there and the decision stands as if there were no check.

An order is marked "sending" before it goes out, so a crash mid-send is found on
the next pass and looked up on the demo exchange by its client id. A settled bet
is settled again when a venue's provisional result is corrected; the match
record always wins over a venue.
"""
from __future__ import annotations

import functools
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta

from kalshi.fees import fee_cents_for_order
from tennis_trader import book
from tennis_trader import news as news_check

DEMO_HOST = "https://external-api.demo.kalshi.co"
LOOK_AHEAD_HOURS = 8        # quotes are kept from seven hours before the start
LOOK_BACK_HOURS = 24
UNSENT = "unsent"            # booked here, not yet handed to the exchange (never an exchange status)
SENDING = "sending"          # written just before the order goes out: a crash leaves it here
LOOKUP_PAGES = 20            # pages of the account's orders searched for one lost order
REVIEW_DAYS = 45             # a result can be corrected while the forecaster still grades it
CORRECTIONS_KEPT = 10
WAIT = {"no_quote", "stale_quote", "no_kalshi_market"}     # may still turn into a bet before the start
HEADLINES_KEPT = 3           # per player, on the row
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


SHARD_BUFFER_CENTS = 100     # moved with an order's cost, so rounding never leaves it a cent short
SHARD_WAIT = 10              # seconds to wait for a transfer between shards to land


def _shard_cents(client) -> dict:
    parts = client._request("GET", "/portfolio/balance").get("balance_breakdown") or []
    return {int(p["exchange_index"]): int(round(float(p["balance"]) * 100)) for p in parts}


def _fund(client, trade: dict, sleep=time.sleep) -> None:
    """Move an order's cost to the exchange shard its market trades on.

    Kalshi splits an account's cash across exchange shards and does not fund an
    API order from another shard, so an order on a market whose shard is empty
    is refused however much the account holds. This moves cash only between the
    shards of the one demo account the client is signed in to.
    """
    have = _shard_cents(client)
    if not have:
        return
    shard = int((client._request("GET", f"/markets/{trade['ticker']}").get("market") or {}).get("exchange_index") or 0)
    each = trade["order_limit_cents"] if trade["order_action"] == "buy" else 100 - trade["order_limit_cents"]
    need = trade["contracts"] * each + int(trade.get("fee_cents") or 0) + SHARD_BUFFER_CENTS
    short = need - have.get(shard, 0)
    others = {k: v for k, v in have.items() if k != shard and v > 0}
    if short <= 0 or not others:
        return
    source = max(others, key=others.get)
    client._request("POST", "/portfolio/intra_exchange_instance_transfer", body={
        "source": "event_contract", "destination": "event_contract", "amount": min(short, others[source]) * 100,
        "source_exchange_shard": source, "destination_exchange_shard": shard})      # amount is in 1/100 cent
    for _ in range(SHARD_WAIT):                               # the transfer lands asynchronously
        if _shard_cents(client).get(shard, 0) >= min(need, have.get(shard, 0) + others[source]):
            return
        sleep(1)


def _place(client, trade: dict) -> dict:
    if client is None:
        return {"status": "no_account"}
    try:
        _fund(client, trade)
    except Exception:                                         # the order below reports what the exchange says
        pass
    try:
        ref = client.submit_order(market_ticker=trade["ticker"], side="yes", action=trade["order_action"],
                                  contracts=trade["contracts"], limit_cents=trade["order_limit_cents"],
                                  client_order_id=order_id(trade["id"]))
        return {"status": ref.status, "order_id": ref.broker_order_id}
    except Exception as exc:                                  # the paper bet stands either way
        return {"status": "rejected", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _send(repo, client, trade: dict) -> dict:
    """Send a bet's order, recording the intent first: a crash mid-send leaves "sending", never silence."""
    if client is not None:
        repo.update_trade(trade["id"], {"demo": {"status": SENDING, "client_order_id": order_id(trade["id"])}})
    return repo.update_trade(trade["id"], {"demo": _place(client, trade)})


def _find_order(client, trade: dict):
    """The account's order with this bet's client id, or None when the exchange never got one.

    Raises when the exchange cannot say, so an order is never sent twice on a guess.
    """
    cid, cursor = order_id(trade["id"]), None
    for _ in range(LOOKUP_PAGES):
        params = {"ticker": trade["ticker"], "limit": 200, **({"cursor": cursor} if cursor else {})}
        reply = client._request("GET", "/portfolio/orders", params=params)       # listed here, written under /events
        for order in reply.get("orders") or []:
            if str(order.get("client_order_id") or "").lower() == cid:
                return order
        cursor = reply.get("cursor")
        if not cursor:
            return None
    raise RuntimeError(f"no answer within {LOOKUP_PAGES} pages of orders")


def _reconcile(client, trade: dict):
    """What became of an order left "sending": adopted, or unsent if the exchange never got it. None while unknown."""
    try:
        found = _find_order(client, trade)
    except Exception:                                         # ask again next cycle
        return None
    if found is None:
        return {"status": UNSENT}
    return {"status": found.get("status") or "resting", "order_id": found.get("order_id")}


def _news_for(forecast: dict, config: dict, fetch, ask) -> dict:
    """What the news says about one match, for its row: the reading, the shift and a few headlines. Never raises."""
    try:
        found = {side: fetch(name) if name else [] for side, name in
                 (("a", forecast.get("a_name")), ("b", forecast.get("b_name")))}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    try:
        reading = news_check.assess(forecast.get("a_name") or "", forecast.get("b_name") or "", found["a"], found["b"],
                                    model=config.get("news_model", ""), ask=ask)
        out = {"assessment": reading, "shift": news_check.shift(reading, config.get("news_max_shift", 0.0)),
               "headlines": {side: [{k: h.get(k) for k in ("title", "source", "published")}
                                    for h in found[side][:HEADLINES_KEPT] if isinstance(h, dict)] for side in found}}
    except Exception as exc:                                  # assess never raises; this is belt and braces
        return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    if reading.get("error"):
        out["error"] = reading["error"]
    return out


def _decide_new(repo, client, now: str, instance: dict, done: Counter, fetch=None, ask=None) -> None:
    fetch = fetch or news_check.fetch
    ask = ask or functools.partial(news_check.llm, instance_id=instance["id"])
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
        quote = _kalshi_quote(repo, fixture["id"])

        def decide(news_shift=0.0):
            return book.decide(forecast=forecast, fixture=fixture, quote=quote, bankroll_cents=money["equity_cents"],
                               cash_cents=money["cash_cents"], now=now, rules=instance["config"], news_shift=news_shift)

        decision, news = decide(), None
        if decision["action"] == "skip" and decision["reason"] in WAIT:
            continue
        if instance["config"].get("news_mode") == "adjust" and \
                (decision["action"] == "buy" or decision["reason"] == "no_edge"):
            news = _news_for(forecast, instance["config"], fetch, ask)       # once: the row below is never decided again
            if news.get("shift"):
                decision = decide(news["shift"])
        if decision["action"] == "skip" and decision["reason"] == "started":
            decision = {"action": "skip", "reason": "no_price"}       # it started with no usable Kalshi price
        doc = {"id": trade_id, "instance_id": instance["id"], "forecast_id": forecast["id"], "fixture_key": fixture["id"],
               "tour": forecast.get("tour"), "a_name": forecast.get("a_name"), "b_name": forecast.get("b_name"),
               "tournament": fixture.get("tournament"), "scheduled_start": fixture["scheduled_start"],
               "decided_at": now, "p_a": forecast["p_a"], **decision,
               "status": "open" if decision["action"] == "buy" else "skipped"}
        if news is not None:
            doc["news"] = news
        if decision["action"] == "buy":
            doc["demo"] = {"status": UNSENT}
        if not repo.insert_trade(doc):                         # another trader got there first
            continue
        if decision["action"] == "buy":
            _send(repo, client, doc)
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


def _grade_for(repo, forecast_id):
    """The grade a bet settles on: the latest from the match record, else the latest from a venue."""
    grades = repo.grades(forecast_id)
    final = [g for g in grades if g.get("final")]
    return (final or grades or [None])[-1]


def _verdict(grade):
    """("settled", winner) or ("void", None) once a grade decides the bet; None while it does not."""
    if not grade:
        return None
    if grade.get("graded"):
        return "settled", "a" if grade["y"] == 1 else "b"
    if grade.get("final") or grade.get("excluded") == "void":
        return "void", None
    return None


def _settled_on(trade: dict):
    """The verdict a closed bet was settled on."""
    if trade["status"] != "settled":
        return "void", None
    return "settled", trade["side"] if trade.get("won") else ("b" if trade["side"] == "a" else "a")


def _settlement(trade: dict, grade: dict, demo: dict, now: str) -> dict:
    """The fields that settle a bet on a grade: won or lost, or void with the stake returned."""
    status, winner = _verdict(grade)
    patch = {"status": status, "pnl_cents": book.settle(trade, winner), "settled_at": now,
             "grade_final": bool(grade.get("final")), "outcome_revision": grade.get("outcome_revision")}
    if status == "settled":
        patch["won"] = winner == trade["side"]
    else:
        patch["reason"] = grade.get("excluded")
    if demo.get("filled"):
        part = {**trade, "contracts": demo["filled"],
                "fee_cents": fee_cents_for_order(trade["price_cents"], demo["filled"])}
        patch["demo"] = {**demo, "pnl_cents": book.settle(part, winner)}
    return patch


def _settle_open(repo, client, now: str, instance: dict, done: Counter) -> None:
    for trade in repo.open_trades(instance["id"]):
        patch = {}
        if (trade.get("demo") or {}).get("status") == SENDING and client is not None:   # a crash mid-send
            found = _reconcile(client, trade)
            if found is not None:
                trade = repo.update_trade(trade["id"], {"demo": found})
        if (trade.get("demo") or {}).get("status") == UNSENT and client is not None \
                and now < trade["scheduled_start"]:          # booked, but the order never went out
            trade = _send(repo, client, trade)
        demo = _close_demo(client, trade, now)
        if demo is not None:
            patch["demo"] = demo
        grade = _grade_for(repo, trade["forecast_id"])
        verdict = _verdict(grade)
        if verdict is not None:
            patch.update(_settlement(trade, grade, dict(patch.get("demo") or trade.get("demo") or {}), now))
            if verdict[0] == "settled":
                done["settled"] += 1
        elif (repo.fixture(trade["fixture_key"]) or {}).get("status") == "expired":
            patch.update(status="void", pnl_cents=0, settled_at=now, reason="expired")   # never resolved
        if patch:
            repo.update_trade(trade["id"], patch)


def _correct_settled(repo, now: str, instance: dict, done: Counter) -> None:
    """Settle a closed bet again when its result changes: a venue's provisional result can be overturned."""
    since = _shift(now, -REVIEW_DAYS * 24)
    for trade in repo.trades(instance["id"]):
        if trade.get("action") != "buy" or trade.get("status") not in ("settled", "void") \
                or trade.get("grade_final") or trade["scheduled_start"] < since:
            continue                                          # the record's result is never overturned
        grade = _grade_for(repo, trade["forecast_id"])
        verdict = _verdict(grade)
        if verdict is None:
            continue
        if verdict == _settled_on(trade):                     # the same result, perhaps now confirmed
            seen = {"grade_final": bool(grade.get("final")), "outcome_revision": grade.get("outcome_revision")}
            if any(trade.get(k) != v for k, v in seen.items()):
                repo.update_trade(trade["id"], seen)
            continue
        was = {k: trade.get(k) for k in ("status", "won", "pnl_cents", "reason", "outcome_revision", "settled_at")}
        history = ((trade.get("corrections") or []) + [{"at": now, "was": was}])[-CORRECTIONS_KEPT:]
        repo.update_trade(trade["id"], {"won": None, "reason": None,
                                        **_settlement(trade, grade, dict(trade.get("demo") or {}), now),
                                        "corrections": history})
        done["corrected"] += 1


def cycle(repo, client, now: str, instance: dict, *, fetch=None, ask=None) -> dict:
    """One pass for one instance: {"id": ..., "config": a normalized strategy}.

    fetch and ask stand in for news.fetch and the LLM (news.llm), for tests.
    """
    done = Counter(bets=0, skips=0, settled=0)
    _decide_new(repo, client, now, instance, done, fetch, ask)
    _settle_open(repo, client, now, instance, done)
    _correct_settled(repo, now, instance, done)
    return dict(done)
