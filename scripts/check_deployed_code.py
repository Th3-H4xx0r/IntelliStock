#!/usr/bin/env python3
"""Is the deployed backend actually running the commit I pushed?

Twice this project has pushed a fix, redeployed, run a backtest, and drawn
conclusions from code that was never live. Both times it cost a paid run to
find out. This asks the same question for free:

    python3 scripts/check_deployed_code.py            # vs working tree
    python3 scripts/check_deployed_code.py HEAD~3     # vs any commit

It hashes the trade-deciding source files locally and compares them against
`GET /health`'s `code` block, which hashes the same files as they exist inside
the container. Exit 0 = deployed code matches. Exit 1 = it does not; do not
trust any backtest you run until you redeploy.
"""
import hashlib
import json
import subprocess
import sys
import urllib.request

# The API address comes from INTELLISTOCK_API_URL (.env), the same as scripts/_api.py.
import os  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _api import API  # noqa: E402

if not API:
    sys.exit("INTELLISTOCK_API_URL is not set (see .env.example).")

# Repo-relative paths. The container sees these without the `backend/` prefix
# (the image is built with `context: ./backend`), which is why the API keys its
# response by basename.
FILES = (
    "backend/broker.py",
    # 2026-09-16: the order-submitting adapter was missing, so the check passed
    # instantly on a push that changed only this file.
    "backend/broker_adapters/alpaca.py",
    "backend/strategies/graph_nexus_analysis.py",
    "backend/core_sleeve.py",
    "backend/llm_utils.py",
    # 2026-11-06: every claude-cli spawn builds its env here (long-lived
    # subscription token); a push that changes only this file must not read
    # as deployed.
    "backend/chatbot/claude_cli_provider.py",
    "backend/model_resolver.py",
    "backend/api/main.py",
    "backend/strategy_x.py",
    "backend/strategies/strategy_x.py",
    "backend/price_utils.py",
    # The backtest engine itself (swing port, spec 12): a push that changes
    # only the simulator must not read as deployed before its image exists.
    "backend/simulated_execution.py",
    "backend/portfolio_emulator.py",
    "backend/backtest_bar_events.py",
    # 2026-09-03: the EB pair was missing, so a push that changed only
    # strategy_eb.py reported "deployed" instantly and a pre-registered engine
    # run started on the OLD image.
    "backend/strategy_eb.py",
    "backend/strategies/strategy_eb.py",
    "backend/strategy_etf_allocation.py",
    "backend/strategies/strategy_etf_allocation.py",
    "backend/strategy_etf_allocation_live.py",
    "backend/outlier_sleeve.py",
    "backend/strategies/outlier_sleeve.py",
    "backend/outlier_features.py",
    # 2026-09-10: HX, for the same reason the EB pair is here. A push that
    # changes only the strategy pair must not report "deployed" before the
    # image carrying it exists.
    "backend/strategy_hx.py",
    "backend/strategies/strategy_hx.py",
    # 2026-09-24 swing port: the live and paper order path (types, gate,
    # service, reconcile, adapter contract, guards), both strategies with
    # their ported package, the new tables and notification types, and the
    # approval API. (The backtest simulator files are plan A-backtest's, and
    # broker.py, alpaca.py, llm_utils.py and api/main.py are listed above.) A
    # push that changed only one of these must not read as deployed. The two
    # `__init__.py` entries share a basename, so both sides key them by path.
    "backend/live_orders/__init__.py",
    "backend/live_orders/types.py",
    "backend/live_orders/store.py",
    "backend/live_orders/gate.py",
    "backend/live_orders/service.py",
    "backend/live_orders/reconcile.py",
    "backend/broker_adapters/base.py",
    "backend/broker_adapters/errors.py",
    "backend/live_pending_orders.py",
    "backend/live_risk_state.py",
    "backend/live_broker_fetch.py",
    "backend/strategies/strategy_swing.py",
    "backend/strategies/strategy_wheel.py",
    "backend/swing_trader/__init__.py",
    "backend/swing_trader/account.py",
    "backend/swing_trader/clock.py",
    "backend/swing_trader/constants.py",
    "backend/swing_trader/indicators.py",
    "backend/swing_trader/signals.py",
    "backend/swing_trader/regime.py",
    "backend/swing_trader/universe.py",
    "backend/swing_trader/sectors.py",
    "backend/swing_trader/wheel_rules.py",
    "backend/swing_trader/ai_analyst.py",
    "backend/swing_trader/market_data.py",
    "backend/swing_trader/iv.py",
    "backend/swing_trader/calibration.py",
    "backend/swing_trader/approvals.py",
    "backend/swing_trader/notify.py",
    "backend/swing_trader/refdata.py",
    "backend/swing_trader/signals_store.py",
    "backend/swing_trader/wheel_manual.py",
    "backend/swing_trader/refdata_build.py",
    "backend/swing_trader/refdata_sync.py",
    "backend/swing_trader/backtest_bars.py",
    "backend/db/schema.py",
    "backend/notification_types.py",
    "backend/interactive_utils.py",
    # 2026-11-05 TR (deep-research trend picker): the engine lane and the
    # package it replays and builds the ledger with.
    "backend/strategies/strategy_trend_research.py",
    "backend/trend_research/__init__.py",
    "backend/trend_research/book.py",
    "backend/trend_research/build_ledger.py",
    "backend/trend_research/calendar_data.py",
    "backend/trend_research/digest.py",
    "backend/trend_research/filings.py",
    "backend/trend_research/ingest_alpaca_news.py",
    "backend/trend_research/ingest_gdelt.py",
    "backend/trend_research/ingest_gkg.py",
    "backend/trend_research/ingest_macro.py",
    "backend/trend_research/jobs.py",
    "backend/trend_research/ledger.py",
    "backend/trend_research/llm.py",
    "backend/trend_research/market_tape.py",
    "backend/trend_research/pit_store.py",
    "backend/trend_research/prompts.py",
    "backend/trend_research/regime_windows.py",
    "backend/trend_research/schemas.py",
    "backend/trend_research/scorecard.py",
)


def local_hashes(ref=None):
    out = {}
    # Mirror the server's keying exactly: basename, widened to the full relative
    # path when two entries share one. `strategy_x.py` exists twice, and keying
    # both to the basename dropped one file from the comparison entirely.
    seen = {}
    for rel in FILES:
        seen[rel.split("/")[-1]] = seen.get(rel.split("/")[-1], 0) + 1
    for rel in FILES:
        if ref:
            blob = subprocess.run(["git", "show", f"{ref}:{rel}"],
                                  capture_output=True, check=True).stdout
        else:
            with open(rel, "rb") as fh:
                blob = fh.read()
        base = rel.split("/")[-1]
        key = base if seen.get(base, 0) == 1 else rel
        # The server hashes paths relative to the BACKEND root, not the repo
        # root, so strip the leading "backend/" to match its keys.
        out[key[len("backend/"):] if key.startswith("backend/") else key] = \
            hashlib.sha256(blob).hexdigest()[:12]
    return out


def main():
    ref = sys.argv[1] if len(sys.argv) > 1 else None
    mine = local_hashes(ref)

    # The edge in front of the API 403s urllib's default User-Agent.
    req = urllib.request.Request(
        f"{API}/health", headers={"User-Agent": "intellistock-deploy-check/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            health = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        # A push triggers an auto-rebuild, and the edge answers 404/502/503
        # while the container is being replaced. That is "deploying", not
        # "mismatch" — reporting it as a failure would be a false alarm, and
        # exiting 0 would be worse. Say what it is and exit 2.
        print(f"API not serving yet (HTTP {exc.code}) — the container is most "
              f"likely still rebuilding after a push. Re-run in a minute.")
        return 2
    except urllib.error.URLError as exc:
        print(f"could not reach {API}: {exc.reason}")
        return 2
    theirs = health.get("code")
    if not theirs:
        print("FAIL: /health has no `code` block — the API itself is running "
              "code older than this check. Redeploy the backend first.")
        return 1

    label = ref or "working tree"
    print(f"comparing {label}  vs  {API} (container {health.get('host')})\n")
    bad = 0
    for name, want in mine.items():
        got = theirs.get(name, "<missing>")
        mark = "ok  " if got == want else "DIFF"
        if got != want:
            bad += 1
        print(f"  {mark}  {name:32} local {want}   deployed {got}")

    if bad:
        print(f"\n{bad} file(s) differ. The deployed backend is NOT running {label}.")
        print("Do not draw conclusions from a backtest until this is clean.")
        return 1
    print(f"\nAll {len(mine)} files match. Deployed backend is running {label}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
