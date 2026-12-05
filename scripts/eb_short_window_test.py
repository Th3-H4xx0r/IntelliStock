#!/usr/bin/env python3
"""Pre-registered short-window test of Strategy EB candidates (docs/superpowers/research/
2026-09-03-short-window-preregistration.md). Sequential engine runs on the LAB doc/instance
only; doc 200 is never touched.

    python3 scripts/eb_short_window_test.py            # all four candidates
    python3 scripts/eb_short_window_test.py K1 K3      # a subset
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "scripts"))
from _api import call  # noqa: E402
from outlier_engine_test import REGIME_WINDOWS, BASE as REGIME_BASE  # noqa: E402

INSTANCE = "strategy-eb-lab"
STOCKS = ["TQQQ", "SPY", "BIL", "QQQ", "GLD", "GDX", "XLE"]
WINDOWS = [("cyc", "2021-11-01", "2026-08-27"), ("rb1", "2022-01-01", "2022-06-30"),
           ("rb2", "2026-02-01", "2026-04-01"), ("rb3", "2025-02-15", "2025-04-15")]
BIL25_ON_BOOK = {"GLD": 0.5, "GDX": 0.25, "XLE": 0.25}
CANDIDATES = {
    "B0": {},  # control: the unchanged bil25 default on the current deployed code (must reproduce bt 785201)
    "K1": {"trend_on_book": {"QQQ": 0.5, "GLD": 0.25, "GDX": 0.125, "XLE": 0.125}},
    "K2": {"trend_on_book": {"QQQ": 0.25, "GLD": 0.375, "GDX": 0.1875, "XLE": 0.1875}},
    "K3": {"target_vol": 0.25},
    "K4": {"target_vol": 0.25, "trend_on_book": {"QQQ": 0.25, "GLD": 0.375, "GDX": 0.1875, "XLE": 0.1875}},
}
VTS_CANDIDATES = {
    "V1": {"vts_enabled": True, "vts_threshold": 1.00, "vts_median_bars": 250},
    "V2": {"vts_enabled": True, "vts_threshold": 1.05, "vts_median_bars": 250},
}
BIL25_3M = 0.616
OUT = os.path.join(_ROOT, "docs", "superpowers", "research", "2026-09-03-short-window-preregistration.md")
OUT_VTS = os.path.join(_ROOT, "docs", "superpowers", "research", "2026-09-04-vts-reentry-preregistration.md")


def maxdd(x):
    pk, m = x[0], 0.0
    for v in x:
        pk = max(pk, v)
        m = min(m, v / pk - 1)
    return m


def path(bid):
    import psycopg
    dsn = (f"host=prodhost port=5432 user=intellistock dbname=IntelliStock "
           f"password={os.environ['POSTGRES_PASSWORD']} options=-c\\ default_transaction_read_only=on")
    with psycopg.connect(dsn) as c, c.cursor() as cur:
        cur.execute('select doc from "BacktestSteps" where backtest_id=%s and kind=%s and doc is not null order by seq',
                    (str(bid), "pv"))
        rows = [r[0] for r in cur.fetchall() if isinstance(r[0], dict)]
    byday = {}
    for d in rows:
        if d.get("value") is not None and (d.get("prices") or {}).get("SPY"):
            byday[str(d["timestamp"])[:10]] = (float(d["value"]), float(d["prices"]["SPY"]))
    days = sorted(byday)
    nav = [byday[t][0] for t in days]
    spy = [byday[t][1] for t in days]
    f = lambda t: dt.date.fromisoformat(t)  # noqa: E731
    spytr = [v * (1.0125 ** ((f(days[i]) - f(days[0])).days / 365.25)) for i, v in enumerate(spy)]
    return days, nav, spytr


def beat(nav, spytr, W):
    n = len(nav)
    wins = sum(1 for i in range(W, n) if nav[i] / nav[i - W] > spytr[i] / spytr[i - W])
    return wins / max(1, n - W)


def lab_doc():
    _, inst = call("GET", f"/instances/{INSTANCE}")
    _, doc = call("GET", f"/strategies/{inst['strategy_id']}")
    return inst["strategy_id"], doc


def put_doc(doc_id, doc):
    call("PUT", f"/strategies/{doc_id}", {"name": doc["name"], "strategies": doc["strategies"]})


def restore_doc(doc_id, original):
    """PUT the original back and PROVE it landed: a silent restore failure once
    left vts_enabled=True on the lab doc and turned a bil25 control run into a
    replay of the candidate it was meant to control for."""
    for attempt in (1, 2):
        put_doc(doc_id, original)
        _, now = call("GET", f"/strategies/{doc_id}")
        want = {l["strategy"]: l.get("config") for l in original["strategies"]}
        got = {l["strategy"]: l.get("config") for l in now.get("strategies", [])}
        if got == want:
            print("lab doc restored (verified)", flush=True)
            return True
        print(f"RESTORE MISMATCH attempt {attempt}: " + ", ".join(
            f"{k}: {sorted(set((want.get(k) or {}).items()) ^ set((got.get(k) or {}).items()))[:6]}"
            for k in want if want.get(k) != got.get(k)), flush=True)
    return False


class EngineBusy(RuntimeError):
    """A run did not reach a terminal status: the container may still hold the
    engine slot, and posting the next window on top of it is exactly the
    parallel-backtests failure the user vetoed. Abort the battery instead."""


def running_on_instance():
    _, b = call("GET", "/backtests")
    rows = b.get("backtests", b) if isinstance(b, dict) else b
    return [x.get("id") for x in rows
            if x.get("instance_id") == INSTANCE and x.get("status") in ("running", "pending", "queued")]


def run_one(tag, s, e):
    busy = running_on_instance()
    if busy:
        raise EngineBusy(f"refusing to post {tag}: {busy} still running on {INSTANCE}")
    try:
        # ONE post. `_api.call` already retries 5xx internally; wrapping it in
        # another retry re-sent accepted-then-failed posts up to 12 times.
        _, r = call("POST", "/backtests", {"instance_id": INSTANCE, "stocks": STOCKS, "start_date": s,
                                           "end_date": e, "granularity": "86400", "initial_cash": 6000,
                                           "equity_cost_tiers": "etf-liquid"})
    except Exception as exc:
        print("post failed", tag, repr(exc)[:200], flush=True)
        return None, None
    bid = r["id"]
    print("posted", tag, bid, flush=True)
    for _ in range(400):
        time.sleep(20)
        try:
            _, b = call("GET", "/backtests")
        except Exception as exc:
            print("poll failed", tag, bid, repr(exc)[:120], flush=True)
            continue
        bts = {x.get("id"): x for x in (b.get("backtests", b) if isinstance(b, dict) else b)}
        st = bts.get(bid, {}).get("status")
        if st in ("finished", "error", "stopped"):
            print("done", tag, bid, st, bts[bid].get("pnl_percent"), flush=True)
            return bid, st
    raise EngineBusy(f"{tag} {bid} did not finish within the poll budget")


def regime_battery(wanted):
    """25 regime windows, sequential, per candidate; table of return vs SPY-TR and vs bil25."""
    doc_id, doc = lab_doc()
    original = copy.deepcopy(doc)
    lines = [f"\n### Regime battery {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%MZ} — {', '.join(wanted)}\n",
             "| cand | regime | window | bt | return | SPY-TR | Δ vs SPY | bil25 | Δ vs bil25 | DD |", "|---|---|---|---|---|---|---|---|---|---|"]
    try:
        for cand in wanted:
            d = copy.deepcopy(original)
            for l in d["strategies"]:
                if l["strategy"] == "strategy_eb":
                    l["config"]["trend_on_book"] = dict(BIL25_ON_BOOK); l["config"]["target_vol"] = 0.20
                    l["config"]["reserve_for_other_lanes_pct"] = 0.0; l["config"]["vts_enabled"] = False
                    l["config"].update(copy.deepcopy(CANDIDATES[cand]))
                if l["strategy"] == "outlier_sleeve":
                    l["config"]["outlier_sleeve_enabled"] = False
            put_doc(doc_id, d); print(cand, "configured for regime battery", flush=True)
            wins = 0; wins_base = 0; n = 0
            for reg, tag, s_, e_ in REGIME_WINDOWS:
                bid, st = run_one(tag, s_, e_)
                if bid is None or st != "finished":
                    lines.append(f"| {cand} | {reg} | {tag} | {bid} | RUN FAILED | | | | | |"); continue
                days, nav, spytr = path(bid)
                if len(nav) < 2:
                    lines.append(f"| {cand} | {reg} | {tag} | {bid} | NO PATH | | | | | |"); continue
                ret = nav[-1] / nav[0] - 1; s = spytr[-1] / spytr[0] - 1; base = REGIME_BASE.get(tag, (float("nan"), float("nan")))
                n += 1; wins += ret > s; wins_base += ret * 100 > base[0]
                lines.append(f"| {cand} | {reg} | {tag} | {bid} | {ret:+.2%} | {s:+.2%} | {(ret - s) * 100:+.2f} | {base[0]:+.2f}% | {ret * 100 - base[0]:+.2f} | {maxdd(nav):.1%} |")
                print(lines[-1], flush=True)
            lines.append(f"\n**{cand}: {wins}/{n} beat SPY-TR · {wins_base}/{n} beat bil25** (bil25 alone: 16/25 vs SPY-TR)\n")
    finally:
        restore_doc(doc_id, original)
        with open(OUT, "a") as fh:
            fh.write("\n".join(lines) + "\n")
        print("\n".join(lines), flush=True)
    return 0


def main(argv=None):
    global CANDIDATES, OUT
    args = list(argv or sys.argv[1:])
    def _flag(name, allowed):
        if name not in args:
            return None
        i = args.index(name)
        if i + 1 >= len(args) or args[i + 1] not in allowed:
            raise SystemExit(f"{name} needs one of {sorted(allowed)}")
        v = args[i + 1]; del args[i:i + 2]
        return v
    # Strict on purpose: a typo here used to run the WRONG experiment for hours.
    if _flag("--set", {"short", "vts"}) == "vts":
        CANDIDATES, OUT = VTS_CANDIDATES, OUT_VTS
    regime = _flag("--windows", {"regime", "short"}) == "regime"
    unknown = [a for a in args if a not in CANDIDATES]
    if unknown:
        raise SystemExit(f"unknown candidate(s) {unknown}; choose from {list(CANDIDATES)}")
    wanted = args or list(CANDIDATES)
    if regime:
        return regime_battery(wanted)
    doc_id, doc = lab_doc()
    original = copy.deepcopy(doc)
    eb = next(l for l in doc["strategies"] if l["strategy"] == "strategy_eb")
    assert eb["config"]["trend_off_book"] == {"GLD": 0.375, "GDX": 0.1875, "XLE": 0.1875}, "lab EB lane is not bil25"
    lines = [f"\n### Run {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%MZ} — candidates {', '.join(wanted)}\n",
             "| cand | cyc bt | beat 3m | beat 6m | beat 12m | rb1 | rb2 | rb3 | cycle | maxDD | T1 | T2 | T3 | T4 | T5 | T6 | verdict |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    try:
        for cand in wanted:
            d = copy.deepcopy(original)
            for l in d["strategies"]:
                if l["strategy"] == "strategy_eb":
                    l["config"]["trend_on_book"] = dict(BIL25_ON_BOOK)
                    l["config"]["target_vol"] = 0.20
                    l["config"]["reserve_for_other_lanes_pct"] = 0.0
                    l["config"]["vts_enabled"] = False      # every candidate starts from bil25, overlay OFF
                    l["config"].update(copy.deepcopy(CANDIDATES[cand]))
                if l["strategy"] == "outlier_sleeve":
                    l["config"]["outlier_sleeve_enabled"] = False
            put_doc(doc_id, d)
            print(cand, "configured", json.dumps(CANDIDATES[cand]), flush=True)
            res = {}
            for tag, s, e in WINDOWS:
                bid, st = run_one(tag, s, e)
                if bid is None or st != "finished":
                    res[tag] = (bid, None)
                    continue
                days, nav, spytr = path(bid)
                if len(nav) < 2:
                    res[tag] = (bid, None); continue
                res[tag] = (bid, (nav[-1] / nav[0] - 1, maxdd(nav), beat(nav, spytr, 63), beat(nav, spytr, 126), beat(nav, spytr, 252)))
            cyc = res["cyc"][1]
            if cyc is None:
                lines.append(f"| {cand} | {res['cyc'][0]} | — | — | — | — | — | — | — | — | — | — | — | — | — | — | RUN FAILED |")
                continue
            ret, dd, b3, b6, b12 = cyc
            bears = [res[t][1][0] if res[t][1] else float("nan") for t in ("rb1", "rb2", "rb3")]
            T = {"T1": b3 >= 0.70 and b3 >= BIL25_3M + 0.10, "T2": b6 >= 0.80, "T3": b12 >= 0.92,
                 "T4": all(x == x and x >= 0 for x in bears), "T5": ret >= 1.90, "T6": dd >= -0.24}
            verdict = "PASS" if all(T.values()) else "FAIL"
            lines.append(f"| {cand} | {res['cyc'][0]} | {b3:.1%} | {b6:.1%} | {b12:.1%} | {bears[0]:+.2%} | {bears[1]:+.2%} | {bears[2]:+.2%} | {ret:+.1%} | {dd:.1%} | "
                         + " | ".join("✓" if T[k] else "✗" for k in ("T1", "T2", "T3", "T4", "T5", "T6")) + f" | **{verdict}** |")
            print(lines[-1], flush=True)
    finally:
        restore_doc(doc_id, original)
        with open(OUT, "a") as fh:
            fh.write("\n".join(lines) + "\n")
        print("\n".join(lines), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
