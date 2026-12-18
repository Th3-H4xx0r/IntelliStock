"""Forecasts against venue prices, on the matches where both exist.

A venue's probability for player A is the midpoint of a valid book. It is
compared with the model only on matches where that venue had such a quote,
so the two are always scored on identical matches.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from tennis import metrics

VENUES = ("kalshi", "polymarket")
MAX_AGE = timedelta(minutes=15)


def _t(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")


def _usable(quotes):
    return [q for q in quotes or () if q.get("valid") and q.get("mid_a") is not None]


def _latest(quotes) -> dict:
    out = {}
    for q in sorted(quotes, key=lambda q: q["observed_at"]):
        out[q["venue"]] = q
    return out


def at_forecast(forecast: dict, quotes) -> dict:
    """{venue: quote}: the latest valid quote no later than the forecast and at most 15 minutes older."""
    issued = _t(forecast["issued_at"])
    return _latest(q for q in _usable(quotes)
                   if issued - MAX_AGE <= _t(q["observed_at"]) <= issued)


def at_close(forecast: dict, quotes) -> dict:
    """{venue: quote}: the last valid quote before the scheduled start."""
    return _latest(q for q in _usable(quotes) if q["observed_at"] < forecast["scheduled_start"])


def _block(rows, names) -> dict:
    y = [r["y"] for r in rows]
    return {"n": len(rows), **{name: metrics.score([r[name] for r in rows], y) for name in names}}


def summary(triples, timing: str) -> dict:
    """triples: (forecast, latest grade or None, that fixture's quotes). timing: forecast | close."""
    if timing not in ("forecast", "close"):
        raise ValueError("timing must be forecast or close")
    pick = at_forecast if timing == "forecast" else at_close
    rows = []
    for forecast, grade, quotes in triples:
        if not (grade and grade.get("graded")):
            continue
        chosen = pick(forecast, quotes)
        rows.append({"y": grade["y"], "model": forecast["p_a"],
                     **{v: chosen[v]["mid_a"] for v in VENUES if v in chosen}})
    out = {"timing": timing, "graded": len(rows)}
    for venue in VENUES:
        matched = [{"y": r["y"], "model": r["model"], "venue": r[venue]} for r in rows if venue in r]
        out[venue] = {**_block(matched, ("model", "venue")), "missing": len(rows) - len(matched),
                      "coverage": len(matched) / len(rows) if rows else None}
    out["both"] = _block([r for r in rows if all(v in r for v in VENUES)], ("model", *VENUES))
    return out
