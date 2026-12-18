"""Tennis instances: paper trading on tennis forecasts. Mounted only when TENNIS_ENABLED=1.

A tennis instance is an Instances row of kind "tennis" with a strategy
(tennis_config). It is started, stopped and deleted through the ordinary
/instances routes; these routes create it, edit its strategy and read its
book. It can be linked to a Kalshi DEMO account and to nothing else.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from mcp_policy import mcp_policy
from tennis_trader import book, runner, strategy

READ, WRITE = mcp_policy("read"), mcp_policy("write")
CURVE_DETAIL_DAYS = 14     # the value chart follows the price of bets this recent; older ones show only their result


class TennisInstanceBody(BaseModel):
    name: Optional[str] = None
    preset: Optional[str] = None
    config: Optional[dict] = None
    brokerage_id: Optional[str] = None


def _utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_table() -> None:
    from db import schema
    schema.ensure_table("TennisTrades")


def build_router(current_user_dependency: Callable, db=None, repo=None, clock: Callable = _utc_now,
                 new_id: Callable = lambda: str(uuid.uuid4()), ensure: Callable | None = None) -> APIRouter:
    router = APIRouter()
    authed = Depends(current_user_dependency)
    ensure = ensure or (_ensure_table if repo is None else (lambda: None))
    ready = []

    def store():
        if db is not None:
            return db
        from db import store as real
        return real

    def books():
        if not ready:                    # the table is new: make it before the first read, once
            ensure()
            ready.append(True)
        if repo is not None:
            return repo
        from tennis.repository import Repository
        return Repository()

    def demo_account(brokerage_id):
        """The linked account, checked: a Kalshi demo account or a 4xx."""
        if not brokerage_id:
            return None
        row = store().get("BrokerageAccounts", str(brokerage_id))
        if not row:
            raise HTTPException(status_code=404, detail="no such brokerage account")
        if row.get("brokerage_type") != "kalshi" or row.get("kalshi_environment") != "demo":
            raise HTTPException(status_code=400, detail="a tennis instance can only use a Kalshi demo account")
        return row

    def tennis_row(instance_id):
        row = store().get("Instances", str(instance_id))
        if not row or row.get("kind") != runner.KIND:
            raise HTTPException(status_code=404, detail="no such tennis instance")
        return row

    def live(trade):
        """An open bet with its live price and the state of its match; any other row as it is."""
        if trade.get("action") != "buy" or trade.get("status") != "open":
            return trade
        seen = [q for q in books().quotes(trade.get("fixture_key"))
                if q.get("venue") == "kalshi" and q.get("valid") and q.get("mid_a") is not None]
        fixture = books().fixture(trade.get("fixture_key")) or {}
        return {**trade, **book.mark(trade, seen[-1] if seen else None), "state": fixture.get("state")}

    def view(row):
        rules = strategy.normalize(row.get("tennis_config"))
        account = store().get("BrokerageAccounts", row["brokerage_id"]) if row.get("brokerage_id") else None
        trades = [live(t) for t in books().trades(row["id"])]
        return {"id": row["id"], "name": row.get("name"), "running": bool(row.get("runCommand")),
                "crashed": bool(row.get("crashed")), "preset": (row.get("tennis_config") or {}).get("preset"),
                "config": rules,
                "account": account and {"id": account["id"], "name": account.get("account_name")},
                "summary": book.summary(trades, int(round(rules["bankroll_dollars"] * 100))),
                "health": books().trader_health(row["id"])}, trades

    @router.get("/tennis/strategies", operation_id="tennis_strategies", openapi_extra=READ)
    def tennis_strategies(current_user: dict = authed):
        """Return the ready-made tennis strategies and the default settings an instance starts from."""
        return {"presets": strategy.PRESETS, "defaults": strategy.normalize({})}

    @router.get("/tennis/instances", operation_id="tennis_instances", openapi_extra=READ)
    def tennis_instances(current_user: dict = authed):
        """Return every tennis instance with its strategy, run state and paper results."""
        books()
        rows = store().run(store().filter("Instances", {"kind": runner.KIND}))
        return {"instances": [view(r)[0] for r in sorted(rows, key=lambda r: str(r.get("name") or ""))]}

    @router.post("/tennis/instances", operation_id="tennis_create_instance", openapi_extra=WRITE)
    def tennis_create_instance(body: TennisInstanceBody, current_user: dict = authed):
        """Create a stopped tennis paper-trading instance from a strategy. It never uses a live account."""
        if not (body.name or "").strip():
            raise HTTPException(status_code=400, detail="name is required")
        demo_account(body.brokerage_id)
        try:
            doc = runner.instance_doc(new_id(), name=body.name, preset=body.preset, config=body.config,
                                      brokerage_id=body.brokerage_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        store().insert("Instances", doc, conflict="error")
        return {"ok": True, "id": doc["id"], "name": doc["name"], "running": False}

    @router.patch("/tennis/instances/{instance_id}", operation_id="tennis_edit_instance", openapi_extra=WRITE)
    def tennis_edit_instance(instance_id: str, body: TennisInstanceBody, current_user: dict = authed):
        """Change a tennis instance's name, strategy settings or demo account. Applies on its next pass."""
        row = tennis_row(instance_id)
        sent = body.model_dump(exclude_unset=True)
        old = dict(row.get("tennis_config") or {})
        preset = sent.get("preset") or old.pop("preset", None)
        base = old if not sent.get("preset") else {"bankroll_dollars": old.get("bankroll_dollars")}
        if "brokerage_id" in sent:
            demo_account(sent["brokerage_id"])
        try:
            new = runner.instance_doc(row["id"], name=sent.get("name") or row.get("name"), preset=preset,
                                      config={**{k: v for k, v in base.items() if v is not None and k != "preset"},
                                              **(sent.get("config") or {})},
                                      brokerage_id=sent["brokerage_id"] if "brokerage_id" in sent else row.get("brokerage_id"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not sent.get("preset"):                       # keep the settings the row had, not the preset's
            new["tennis_config"] = {**strategy.normalize({**base, **(sent.get("config") or {})}), "preset": preset}
        store().update("Instances", row["id"], {"name": new["name"], "brokerage_id": new["brokerage_id"],
                                                "tennis_config": new["tennis_config"]})
        return {"ok": True, "id": row["id"]}

    @router.get("/tennis/instances/{instance_id}/trades", operation_id="tennis_instance_trades", openapi_extra=READ)
    def tennis_instance_trades(instance_id: str, limit: int = 200, current_user: dict = authed):
        """Return one tennis instance's bets and skips, newest first, with its paper results."""
        if not 1 <= limit <= 1000:
            raise HTTPException(status_code=400, detail="limit is 1 to 1000")
        instance, trades = view(tennis_row(instance_id))
        return {"instance": instance, "summary": instance["summary"], "trades": trades[::-1][:limit]}

    @router.get("/tennis/instances/{instance_id}/equity", operation_id="tennis_instance_equity", openapi_extra=READ)
    def tennis_instance_equity(instance_id: str, current_user: dict = authed):
        """Return one tennis instance's paper account value over time, open bets valued at the Kalshi price."""
        row = tennis_row(instance_id)
        now = clock()
        start = int(round(strategy.normalize(row.get("tennis_config"))["bankroll_dollars"] * 100))
        trades = books().trades(row["id"])
        recent = (datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ") - timedelta(days=CURVE_DETAIL_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        quotes = {t["fixture_key"]: books().quotes(t["fixture_key"]) for t in trades      # older bets keep only their result
                  if t.get("action") == "buy" and t.get("fixture_key") and t.get("decided_at", "") >= recent}
        return {"start_cents": start, "points": book.curve(trades, quotes, start, now)}

    return router
