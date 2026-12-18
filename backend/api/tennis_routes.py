"""Read-only API for tennis forecasts. Mounted only when TENNIS_ENABLED=1.

Every route is a GET that reads the Tennis* tables through the repository.
Nothing here changes a row, starts a job or talks to a venue.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException

from mcp_policy import mcp_policy
from tennis import compare, report

MAX_WINDOW_DAYS = 400
READ = mcp_policy("read")


def enabled() -> bool:
    return os.environ.get("TENNIS_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day(value: Optional[str], default: datetime) -> datetime:
    if value is None:
        return default
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="dates are YYYY-MM-DD")


def _window(now: str, date_from, date_to, back: int, ahead: int):
    today = datetime.strptime(now[:10], "%Y-%m-%d")
    lo = _day(date_from, today - timedelta(days=back))
    hi = _day(date_to, today + timedelta(days=ahead)) + (timedelta(days=1) if date_to else timedelta())
    if hi <= lo or (hi - lo).days > MAX_WINDOW_DAYS:
        raise HTTPException(status_code=400, detail=f"date range must be 1 to {MAX_WINDOW_DAYS} days")
    return lo.strftime("%Y-%m-%dT00:00:00Z"), hi.strftime("%Y-%m-%dT00:00:00Z")


def _filters(tour, tier, tournament, surface, cohort, min_confidence) -> dict:
    if tour not in (None, "atp", "wta"):
        raise HTTPException(status_code=400, detail="tour must be atp or wta")
    if tier not in (None, "main", "aux"):
        raise HTTPException(status_code=400, detail="tier must be main or aux")
    if min_confidence is not None and not 0.5 <= min_confidence <= 1:
        raise HTTPException(status_code=400, detail="min_confidence must be between 0.5 and 1")
    return {"tour": tour, "tier": tier, "tournament": tournament, "surface": surface,
            "cohort": None if cohort == "all" else cohort, "min_confidence": min_confidence}


def _brief(row: dict) -> dict:
    f, g = row["forecast"], row["grade"]
    keep = ("id", "fixture_key", "tour", "tier", "tournament", "surface", "best_of", "a_name", "b_name",
            "scheduled_start", "issued_at", "cohort", "status", "reason", "p_a", "pick", "p_rank",
            "p_elo", "model_id", "rank_day", "min_box")
    # A venue that listed the match after the forecast still shows its price (the last
    # one before the start), marked late; scoring only ever uses the price at the forecast.
    issued = f.get("status") == "issued"
    timely = compare.at_forecast(f, row["quotes"]) if issued else {}
    quotes = {**(compare.at_close(f, row["quotes"]) if issued else {}), **timely}
    return {**{k: f.get(k) for k in keep},
            "top_contributors": (f.get("contributions") or [])[:5],
            "grade": g and {k: g.get(k) for k in ("graded", "correct", "y", "final", "excluded", "source")},
            "quotes": {v: quotes[v] and {"mid_a": quotes[v]["mid_a"], "observed_at": quotes[v]["observed_at"],
                                         "late": v not in timely}
                       if v in quotes else None for v in compare.VENUES}}


def build_router(current_user_dependency: Callable, repo=None, clock: Callable = _utc_now) -> APIRouter:
    """The routes, closed over the API's session dependency so this module never imports main."""
    router = APIRouter()
    authed = Depends(current_user_dependency)

    def store():
        if repo is not None:
            return repo
        from tennis.repository import Repository
        return Repository()

    @router.get("/tennis/health", operation_id="tennis_health", openapi_extra=READ)
    def tennis_health(current_user: dict = authed):
        """Return whether tennis forecasting is on, the worker's last cycle and the model in use."""
        r = store()
        champion = r.champion()
        return {"enabled": True, "now": clock(), "worker": r.health(),
                "champion": champion and champion["id"]}

    @router.get("/tennis/forecasts", operation_id="tennis_forecasts", openapi_extra=READ)
    def tennis_forecasts(when: str = "upcoming", tour: Optional[str] = None, tier: Optional[str] = None,
                         tournament: Optional[str] = None, surface: Optional[str] = None,
                         cohort: str = "all", min_confidence: Optional[float] = None,
                         date_from: Optional[str] = None, date_to: Optional[str] = None,
                         limit: int = 50, offset: int = 0, current_user: dict = authed):
        """Return a page of tennis forecasts: upcoming matches, or results newest first."""
        if when not in ("upcoming", "results"):
            raise HTTPException(status_code=400, detail="when must be upcoming or results")
        if not 1 <= limit <= 200 or offset < 0:
            raise HTTPException(status_code=400, detail="limit is 1 to 200 and offset is not negative")
        filters = _filters(tour, tier, tournament, surface, cohort, min_confidence)
        now = clock()
        back, ahead = (1, 14) if when == "upcoming" else (30, 1)
        lo, hi = _window(now, date_from, date_to, back, ahead)
        rows = report.select(report.collect(store(), lo, hi), **filters)
        issued = {r["forecast"]["fixture_key"] for r in rows if r["forecast"].get("status") == "issued"}
        latest = {}                         # a match's newest reason for having no forecast
        for r in rows:
            f = r["forecast"]
            rank = (f.get("reason") != "started", f.get("issued_at") or "", f["id"])    # "it began" says least
            if f.get("status") != "issued" and rank >= latest.get(f["fixture_key"], (False, "", "")):
                latest[f["fixture_key"]] = rank
        kept = []
        for r in rows:                      # one row per match: its forecast, else its latest skip
            f = r["forecast"]
            if f.get("status") != "issued" and (f["fixture_key"] in issued
                                                or latest[f["fixture_key"]][2] != f["id"]):
                continue
            if (f["scheduled_start"] >= now) == (when == "upcoming"):
                kept.append(r)
        kept.sort(key=lambda r: (r["forecast"]["scheduled_start"], r["forecast"]["id"]),
                  reverse=(when == "results"))
        page = kept[offset:offset + limit]
        briefs = [{**_brief(r), "state": (store().fixture(r["forecast"]["fixture_key"]) or {}).get("state")}
                  for r in page]        # open, live or closed: what the venue says the match is doing now
        return {"rows": briefs, "total": len(kept),
                "next_offset": offset + limit if offset + limit < len(kept) else None}

    @router.get("/tennis/forecasts/{forecast_id}", operation_id="tennis_forecast", openapi_extra=READ)
    def tennis_forecast(forecast_id: str, current_user: dict = authed):
        """Return one tennis forecast with its inputs, quotes, outcomes and every grade revision."""
        r = store()
        doc = r.forecast(forecast_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="no such forecast")
        key = doc["fixture_key"]
        return {"forecast": doc, "fixture": r.fixture(key), "grades": r.grades(forecast_id),
                "outcomes": r.outcomes(key), "quotes": r.quotes(key)}

    @router.get("/tennis/metrics", operation_id="tennis_metrics", openapi_extra=READ)
    def tennis_metrics(tour: Optional[str] = None, tier: Optional[str] = None,
                       tournament: Optional[str] = None, surface: Optional[str] = None,
                       cohort: str = "h6", min_confidence: Optional[float] = None,
                       date_from: Optional[str] = None, date_to: Optional[str] = None,
                       final_only: bool = False, current_user: dict = authed):
        """Return accuracy, Brier score, log loss, calibration and venue comparison for stored forecasts."""
        filters = _filters(tour, tier, tournament, surface, cohort, min_confidence)
        lo, hi = _window(clock(), date_from, date_to, 365, 1)
        rows = report.select(report.collect(store(), lo, hi), final_only=final_only, **filters)
        return {**report.build(rows), "window": {"from": lo, "to": hi},
                "filters": {**filters, "cohort": cohort, "final_only": final_only}}

    @router.get("/tennis/models", operation_id="tennis_models", openapi_extra=READ)
    def tennis_models(current_user: dict = authed):
        """List stored tennis model versions and which one is in use."""
        r = store()
        champion = r.champion()
        return {"champion": champion and champion["id"],
                "models": [{k: v for k, v in m.items() if k != "tours"}
                           | {"trained_on": {t: e.get("trained_on") for t, e in (m.get("tours") or {}).items()}}
                           for m in r.models()]}

    @router.get("/tennis/runs", operation_id="tennis_runs", openapi_extra=READ)
    def tennis_runs(current_user: dict = authed):
        """List stored historical replay runs, newest first."""
        rows = sorted(store().runs(), key=lambda d: d["id"], reverse=True)
        return {"runs": [{k: v for k, v in d.items() if k != "summary"} for d in rows]}

    @router.get("/tennis/runs/{run_id}", operation_id="tennis_run", openapi_extra=READ)
    def tennis_run(run_id: str, current_user: dict = authed):
        """Return one historical replay run with its full summary."""
        doc = store().run(run_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="no such run")
        return doc

    return router
