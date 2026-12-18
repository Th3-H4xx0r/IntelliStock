"""The process behind one tennis instance.

    python -m tennis_trader.runner <instance_id>

server.py starts it when the instance's runCommand is set, the same way it
starts every other instance, and stops the container when it is cleared. The
row is re-read every pass, so an edited strategy applies on the next one.
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timezone

from tennis_trader import service, strategy

KIND = "tennis"
PAUSE = 60           # seconds between passes


def instance_doc(instance_id: str, *, name: str, preset: str | None, config: dict | None, brokerage_id) -> dict:
    """The Instances row for a tennis instance. Created stopped, like every instance."""
    preset = preset or strategy.PRESETS[0]["id"]
    chosen = next((p for p in strategy.PRESETS if p["id"] == preset), None)
    if chosen is None:
        raise ValueError(f"no such tennis strategy: {preset}")
    return {"id": str(instance_id), "name": (name or "").strip() or "Tennis instance", "kind": KIND,
            "brokerage_id": str(brokerage_id) if brokerage_id else None, "runCommand": False,
            "created_by": "user",
            "tennis_config": {**strategy.normalize({**chosen["config"], **(config or {})}), "preset": preset}}


def step(repo, store, instance_id: str, now: str, client_for=service.demo_client) -> dict:
    """One pass: read the row, bet by its strategy, settle, report health."""
    row = store.get("Instances", str(instance_id)) or {}
    if row.get("kind") != KIND:
        raise ValueError(f"instance {instance_id} is not a tennis instance")
    instance = {"id": row["id"], "config": strategy.normalize(row.get("tennis_config"))}
    account = store.get("BrokerageAccounts", row["brokerage_id"]) if row.get("brokerage_id") else None
    client, error = None, None
    try:
        client = client_for(account)
    except Exception as exc:                     # a wrong or broken account: carry on, on paper only
        error = f"{type(exc).__name__}: {str(exc)[:200]}"
    done = service.cycle(repo, client, now, instance)
    repo.set_trader_health(instance["id"], {
        "last_cycle": now, "error": error, "last": done,
        "account": (account or {}).get("account_name") if client is not None else None})
    return done


def _logger(instance_id: str):  # pragma: no cover - file and logger wiring
    try:
        import live_state
        from intellistock_logger import intellistock_logger
        handle, _path = live_state.open_live_log(instance_id)
        intellistock_logger.set_context_log_file("live_trading", handle)
        return lambda msg, color="white": intellistock_logger.log(msg, color, service="TENNIS")
    except Exception:
        return lambda msg, color="white": print(f"[TENNIS] {msg}", flush=True)


def main(argv=None) -> int:  # pragma: no cover - the long-running loop
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print("usage: python -m tennis_trader.runner <instance_id>", file=sys.stderr)
        return 2
    from db import schema, store
    from tennis.repository import Repository

    instance_id = argv[0]
    if (store.get("Instances", instance_id) or {}).get("kind") != KIND:
        print(f"instance {instance_id} is not a tennis instance", file=sys.stderr)
        return 1
    schema.ensure_table("TennisTrades")
    repo, log = Repository(), _logger(instance_id)
    log(f"Tennis instance {instance_id} started: paper bets at real Kalshi prices, orders to the demo exchange only.")
    while True:
        now = datetime.now(timezone.utc).strftime(service.FMT)
        try:
            done = step(repo, store, instance_id, now)
            if any(done.values()):
                fixed = f", {done['corrected']} re-settled on a corrected result" if done.get("corrected") else ""
                log(f"{done['bets']} bet(s), {done['skips']} skip(s), {done['settled']} settled{fixed}", "green")
        except Exception as exc:                 # the loop outlives any one failure
            log(f"pass failed: {type(exc).__name__}: {str(exc)[:300]}", "red")
            try:
                repo.set_trader_health(instance_id, {"last_cycle": now, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            except Exception:
                pass
        time.sleep(PAUSE)


if __name__ == "__main__":
    raise SystemExit(main())
