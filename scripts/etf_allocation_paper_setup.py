#!/usr/bin/env python3
"""Create the ETF allocation PAPER document and instance (Slow 2x).

    python3 scripts/etf_allocation_paper_setup.py

Runbook: docs/runbooks/etf-allocation-paper.md.
Idempotent. Refuses docs 200/201/212 and never touches alpaca-main. The
instance is created STOPPED; the operator starts it.
"""
from __future__ import annotations

import json
import os
import re
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "scripts"))
sys.path.insert(0, os.path.join(_ROOT, "backend"))

from strategy_etf_allocation import etf_universe  # noqa: E402
from strategy_etf_allocation_live import DEFAULTS, ENABLE_FLAG, LIVE_FLAG  # noqa: E402

DOC_NAME = "ETF Allocation · Slow 2x paper"
INSTANCE_ID = "slow2x-etf-paper"
#: "Alpaca Paper" (PA3IBY5S84PG); chosen by the operator 2026-12-15, to be
#: used alone: lab-blend-paper is stopped first.
BROKERAGE_ID = "bf78ad0c-3073-4aac-97a5-a29c7b043404"
REAL_MONEY_BROKERAGE_ID = "08f683af-76f6-404d-872c-37baa45711ee"
#: 200 live champion, 201 EB lab, 212 the backtest-only ETF allocation lab.
PROTECTED_DOC_IDS = frozenset({"200", "201", "212"})
SEED_USD = 6000.0
PROFILE = "slow_2x"
#: The live launcher passes the stocks as positional arguments and broker.py
#: reads the first two as its optional key and secret (unused live), so they
#: never reach the lane. Two funds the profile does not use take that place.
#: First live tick, 2026-12-15: BIL and GLD were dropped and the lane refused.
ARGV_PADS = ["UPRO", "TQQQ"]
STOCKS = ARGV_PADS + list(etf_universe(PROFILE))

PAPER_CONFIG = {**DEFAULTS, ENABLE_FLAG: True, LIVE_FLAG: True, "profile": PROFILE,
                "live_seed_usd": SEED_USD}


def lineage_key(instance_id) -> str:
    """Alpaca order lineage keys on the first 8 letters and digits of the
    instance id. Two instances on one account must not share them."""
    return re.sub(r"[^a-z0-9]", "", str(instance_id).lower())[:8]


def assert_writable(doc_id):
    if str(doc_id).strip() in PROTECTED_DOC_IDS:
        raise SystemExit(f"REFUSING to write doc {doc_id}: it is a protected document.")
    return doc_id


def lane(cfg) -> dict:
    return {"strategy": "strategy_etf_allocation", "weight": 1.0, "execution_position": 10,
            "decision_phase": "pre", "execution_scope": "run_once", "conditions": {}, "config": cfg}


def _rows(payload, *keys):
    if isinstance(payload, list):
        return payload
    for key in keys:
        if isinstance(payload, dict) and isinstance(payload.get(key), list):
            return payload[key]
    return []


def _safe(call, method, path, body=None):
    try:
        return call(method, path, body) if body is not None else call(method, path)
    except BaseException as error:  # _api.call SystemExits on 4xx
        return (404 if "404" in str(error) else 500), str(error)


def main(call=None) -> int:
    if call is None:
        from _api import call as call  # noqa: PLW0127
    if BROKERAGE_ID == REAL_MONEY_BROKERAGE_ID:
        raise SystemExit("REFUSING: this lane never runs on the real-money brokerage.")

    _, instances = call("GET", "/instances")
    for other in _rows(instances, "instances", "items", "rows"):
        if (other.get("id") != INSTANCE_ID and other.get("brokerage_id") == BROKERAGE_ID
                and lineage_key(other.get("id")) == lineage_key(INSTANCE_ID)):
            raise SystemExit(f"REFUSING: {other.get('id')} shares the order lineage key "
                             f"{lineage_key(INSTANCE_ID)!r} on this account.")

    _, docs = call("GET", "/strategies")
    existing = next((d for d in _rows(docs, "strategies", "items", "rows")
                     if d.get("name") == DOC_NAME), None)
    payload = {"name": DOC_NAME, "strategies": [lane(PAPER_CONFIG)]}
    if existing:
        doc_id = assert_writable(existing["id"])
        call("PUT", f"/strategies/{doc_id}", payload)
        print("paper doc updated:", doc_id)
    else:
        _, created = call("POST", "/strategies", payload)
        doc_id = assert_writable(created.get("id") or created.get("strategy_id")
                                 or created.get("new_id"))
        print("paper doc created:", doc_id)

    code, inst = _safe(call, "GET", f"/instances/{INSTANCE_ID}")
    if code == 404 or not isinstance(inst, dict):
        call("POST", "/instances", {"id": INSTANCE_ID, "name": "ETF Allocation · Slow 2x paper",
                                    "strategy_id": doc_id, "granularity": "86400",
                                    "brokerage_id": BROKERAGE_ID, "stocks": list(STOCKS)})
        print("created instance", INSTANCE_ID)
    else:
        if inst.get("brokerage_id") != BROKERAGE_ID:
            raise SystemExit(f"REFUSING: {INSTANCE_ID} is linked to another brokerage.")
        if str(inst.get("strategy_id")) != str(doc_id):
            call("POST", f"/instances/{INSTANCE_ID}/link-strategy", {"strategy_id": int(doc_id)})
            print("instance re-linked to", doc_id)
    # Clean room: the account's other books must not count as this instance's.
    # The stocks are written as one ordered list: the order matters (ARGV_PADS).
    call("PATCH", f"/instances/{INSTANCE_ID}", {"initial_value": SEED_USD, "clean_room_mode": True,
                                                "stocks": list(STOCKS)})

    _, check = call("GET", f"/instances/{INSTANCE_ID}")
    print("instance:", json.dumps({k: check.get(k) for k in
                                   ("id", "strategy_id", "brokerage_id", "runCommand",
                                    "granularity_time_increment", "initial_value",
                                    "clean_room_mode", "stocks")}))
    print("NOT started. Start it from the Instances tab when ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
