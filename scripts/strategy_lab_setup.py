#!/usr/bin/env python3
"""Create the Strategy Lab document and its backtest-only instance.

    python3 scripts/strategy_lab_setup.py [--mode MODE]

MODE is one of noise_momentum (default), ibs_overlay, calendar_overlay,
trend_sleeve, blend. Idempotent: re-running finds the existing rows, PUTs the
lane back to enabled DEFAULTS with the chosen mode, and adds that mode's
symbols to the instance (it never removes any). --mode blend writes the
default sleeves (50% ibs_overlay + 50% noise_momentum) and adds every
sleeve's symbols; a custom blend_sleeves edited into the doc afterwards is
overwritten by a re-run, and its extra symbols must be added to the instance. Docs 200 (the live champion) and 201
(the EB lab) are REFUSED outright. Pattern copied from scripts/ht_lab_setup.py.

Nothing here starts the instance or posts a backtest. The lane itself refuses
any live tick (strategies/strategy_lab.py). Backtests on it must be posted one
at a time with granularity "900" (15-minute bars: the lane needs them), and
the cheapest cost the API accepts is equity_cost_tiers="etf-measured" (measured
for orders <= $5k: 0.6 bps one-way on SPY QQQ IWM, 2.0 bps on TQQQ SQQQ UPRO
SSO QLD TMF TLT GLD BIL IBIT; every other symbol pays the flat 23.2 bps). See
docs/superpowers/specs/2026-11-30-strategy-lab-lane.md, fact (e).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "scripts"))
sys.path.insert(0, os.path.join(_ROOT, "backend"))

from strategy_lab import DEFAULTS, MODES, strategy_lab_universe  # noqa: E402

DOC_NAME = "Strategy Lab"
INSTANCE_ID = "strategy-lab"
CLONE_FROM = "strategy-eb"
GRANULARITY = "900"
PROTECTED_DOC_IDS = frozenset({"200", "201"})
_DUPLICATE_CODES = ("400", "409", "422")


def _is_duplicate(error) -> bool:
    text = str(error).lower()
    return "already" in text and any(f"http {code}" in text for code in _DUPLICATE_CODES)


def assert_writable(doc_id):
    if str(doc_id).strip() in PROTECTED_DOC_IDS:
        raise SystemExit(f"REFUSING to write doc {doc_id}: 200 is the live champion and "
                         "201 is the EB lab. The lab runs in its own document or not at all.")
    return doc_id


def config_for(mode) -> dict:
    if mode not in MODES:
        raise SystemExit(f"unknown mode {mode!r}; one of {', '.join(MODES)}")
    return {**DEFAULTS, "mode": mode}


def stocks_for(cfg) -> list:
    """The mode's universe plus SPY (the benchmark). No broker-side universe
    hook exists for this lane, so a symbol that is not an instance stock gets
    no bars and no price."""
    return sorted(set(strategy_lab_universe(cfg)) | {"SPY"})


def lane(cfg) -> dict:
    return {"strategy": "strategy_lab", "weight": 1.0, "execution_position": 10,
            "decision_phase": "pre", "execution_scope": "run_once", "conditions": {},
            "config": {**cfg, "strategy_lab_enabled": True}}


def doc_payload(cfg) -> dict:
    return {"name": DOC_NAME, "strategies": [lane(cfg)]}


def _rows(payload):
    if isinstance(payload, list):
        return payload
    for key in ("strategies", "items", "rows"):
        if isinstance(payload, dict) and isinstance(payload.get(key), list):
            return payload[key]
    return []


def _safe_get(call, path):
    try:
        return call("GET", path)
    except BaseException as error:  # _api.call SystemExits on 4xx
        return (404 if "404" in str(error) else 500), None


def main(call=None, argv=None) -> int:
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--mode", default=DEFAULTS["mode"], choices=MODES)
    opts = args.parse_args(argv)
    if call is None:
        from _api import call as call  # noqa: PLW0127
    cfg = config_for(opts.mode)
    stocks = stocks_for(cfg)
    payload = doc_payload(cfg)

    _, docs = call("GET", "/strategies")
    existing = next((d for d in _rows(docs) if d.get("name") == DOC_NAME), None)
    if existing:
        doc_id = assert_writable(existing["id"])
        call("PUT", f"/strategies/{doc_id}", payload)
        print("lab doc updated:", doc_id, "mode", opts.mode)
    else:
        _, created = call("POST", "/strategies", payload)
        doc_id = assert_writable(created.get("id") or created.get("strategy_id") or created.get("new_id"))
        print("lab doc created:", doc_id, "mode", opts.mode)

    code, inst = _safe_get(call, f"/instances/{INSTANCE_ID}")
    if code == 404 or not inst:
        _, broker_row = call("GET", f"/instances/{CLONE_FROM}")
        # granularity, NOT granularity_time_increment (see hx_lab_setup.py).
        body = {"id": INSTANCE_ID, "name": "Strategy Lab (backtest only)",
                "strategy_id": doc_id, "granularity": GRANULARITY,
                "brokerage_id": broker_row.get("brokerage_id"), "stocks": list(stocks)}
        call("POST", "/instances", body)
        print("created instance", INSTANCE_ID)
    else:
        call("POST", f"/instances/{INSTANCE_ID}/link-strategy", {"strategy_id": int(doc_id)})
        print("instance exists; strategy linked to", doc_id)
        if str(inst.get("granularity_time_increment") or inst.get("granularity") or "") not in ("900", "900.0"):
            print("WARNING: the instance is not at granularity 900; the lane needs 15-minute bars "
                  "and returns {} on daily bars.")

    for symbol in stocks:
        try:
            call("POST", f"/instances/{INSTANCE_ID}/stocks", {"symbol": symbol})
        except SystemExit as error:
            if not _is_duplicate(error):
                raise

    _, check = call("GET", f"/instances/{INSTANCE_ID}")
    print("instance:", json.dumps({k: (check or {}).get(k) for k in
                                   ("id", "strategy_id", "runCommand", "granularity_time_increment", "stocks")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
