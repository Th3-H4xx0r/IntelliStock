"""Alpaca live broker adapter.

Wraps alpaca-py TradingClient + TradingStream for order submission + fill
confirmation. Exposes PortfolioEmulator-compatible private attrs so strategy
code in graph_nexus_analysis.py and broker.py reads through transparently.

Order path:
1. record_intent() in LiveOrderWAL (before any broker API call)
2. submit_order() via TradingClient
3. mark_submitted() in WAL with broker_order_id
4. trade_updates stream -> on_trade_update() -> WAL state transitions +
   _positions / _trades mirror updates under a threading.Lock

Crash safety:
- If submit_order raises after Alpaca may have accepted the order, we call
  get_order_by_client_id() before surfacing the error. This is the core
  idempotency guarantee.
- Restart reconciliation lives in broker.py startup; it reads WAL open rows
  and asks Alpaca about each one.
"""

from __future__ import annotations

import copy
from dataclasses import replace
import concurrent.futures
import hashlib
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from broker_adapters.base import (
    BrokerAdapter,
    OrderRef,
    PositionDTO,
    CashDTO,
    AccountDTO,
    HealthStatus,
    OptionActivityDTO,
    OptionContractDTO,
    OptionPositionDTO,
    OptionSnapshotDTO,
    is_bracket_child_order,
)
from market_marks import (
    MarkQuality,
    MarkSource,
    MarketMark,
    MarketMarkBook,
    classify_session,
)
from broker_adapters.errors import (
    BrokerError,
    BrokerPreflightBlocked,
    InsufficientBuyingPower,
    PDTRestricted,
    AssetHalted,
    AssetNotTradable,
    WashSale,
    FractionalNotAllowed,
    BrokerRateLimited,
    OptionsNotPermitted,
)
from broker_adapters._client_order_id import make_client_order_id


def _ny_session_day() -> str:
    """Today's date in New York (the session the order counts belong to)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date().isoformat()
    except Exception:
        return datetime.now(timezone.utc).date().isoformat()

from broker_adapters._wal import LiveOrderWAL


def _alog(service: str, msg: str, color: str = "white") -> None:
    """Thin wrapper around intellistock_logger so adapter modules don't
    have to re-import it at every call site. Falls back to plain print on
    import failure so logging never becomes a blocker during boot.
    """
    try:
        from intellistock_logger import intellistock_logger
        intellistock_logger.log(msg, color, service=service)
    except Exception:
        print(f"[{service}] {msg}")


def _parse_error(exc: Exception) -> BrokerError:
    """Classify raw Alpaca SDK exceptions into typed broker errors."""
    msg = str(exc).lower()
    if "insufficient" in msg or "buying power" in msg:
        return InsufficientBuyingPower(str(exc))
    if "pattern day trader" in msg or "pdt" in msg:
        return PDTRestricted(str(exc))
    if "halted" in msg:
        return AssetHalted(str(exc))
    if "not tradable" in msg or "asset not found" in msg:
        return AssetNotTradable(str(exc))
    if "wash" in msg:
        return WashSale(str(exc))
    # 2026-04-30 fix: broaden the fractional-rejection match. Production
    # log on 2026-04-30 23:29 showed BBGI/XNDU rejections with body
    # `{"code":40310000,"message":"asset \"BBGI\" is not fractionable"}`
    # but our retry path didn't fire — meaning _parse_error didn't
    # classify these as FractionalNotAllowed. Most likely alpaca-py's
    # APIError.__str__ returns just the JSON repr or a truncated form
    # whose lowercased text didn't contain literal "fractional"
    # (or the substring matched a previous branch). Add the explicit
    # Alpaca error code 40310000 + the verbatim message phrase so the
    # match is robust regardless of how the SDK formats the exception.
    if (
        "fractional" in msg
        or "fractionable" in msg
        or "40310000" in msg
        or "not fractionable" in msg
    ):
        return FractionalNotAllowed(str(exc))
    if "429" in msg or "rate limit" in msg:
        # 2026-04-22 Fix 2: parse Retry-After header when Alpaca exposes it
        # via `exc.response.headers`. alpaca-py's APIError sometimes exposes
        # `.response` (a requests.Response); not always. Fall back to None
        # which callers interpret as "use default cooldown" (60s).
        _retry_after = None
        try:
            _resp = getattr(exc, "response", None)
            if _resp is not None:
                _hdrs = getattr(_resp, "headers", None) or {}
                _ra = _hdrs.get("Retry-After") or _hdrs.get("retry-after")
                if _ra is not None:
                    _retry_after = float(_ra)
        except Exception:
            _retry_after = None
        _err = BrokerRateLimited(str(exc), retry_after_sec=_retry_after)
        # Loud log so operators see the hint even if the caller's exception
        # handler doesn't surface it.
        try:
            _alog(
                "BROKER",
                f"Alpaca 429 rate-limit: retry_after={_retry_after}s "
                f"(next cycle will naturally throttle). Full error: {exc}",
                "red",
            )
        except Exception:
            pass
        return _err
    return BrokerError(str(exc))


class AlpacaAdapter(BrokerAdapter):
    """Alpaca live broker adapter."""

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        paper: bool,
        instance_id: str,
        wal: LiveOrderWAL,
        initial_value: Optional[float] = None,
        seed_trades_from_broker: bool = True,
        # Clean-room mode (2026-05-28): when True, broker state is reconciled
        # against this-instance's LiveOrderWAL. Broker positions matched to a
        # filled WAL row are strategy-owned; everything else is quarantined
        # in self._external_positions and the strategy never reads it.
        # Backward-compatible: defaults False -> existing legacy behavior.
        clean_room_mode: bool = False,
        cid_prefix: Optional[str] = None,
        clean_room_retention_days: int = 180,
        defer_ownership_reconciliation: bool = False,
        # Test-only injection points. Production callers leave these None.
        # When provided, the adapter skips the lazy alpaca-py import (which
        # is heavy and may not be installed in the test environment).
        _test_client: Optional[Any] = None,
        _test_stream_cls: Optional[Any] = None,
    ):
        if _test_client is not None:
            self._TradingClient = type(_test_client) if not isinstance(_test_client, type) else _test_client
            self._TradingStreamCls = _test_stream_cls or type(_test_client)
            self._client = _test_client
        else:
            try:
                from alpaca.trading.client import TradingClient
                from alpaca.trading.stream import TradingStream
            except ImportError as e:
                raise BrokerError(
                    "alpaca-py not installed. pip install alpaca-py to enable live trading."
                ) from e

            self._TradingClient = TradingClient
            self._TradingStreamCls = TradingStream
            self._client = TradingClient(api_key=api_key, secret_key=api_secret, paper=paper)
        # 2026-05-03 live-hang investigation: alpaca-py uses requests.Session
        # without a default timeout; half-open TCP through Docker NAT after
        # idle periods wedges get_account/get_all_positions forever. Inject
        # a 30s default timeout on every session call. Caller-provided
        # timeouts are preserved.
        try:
            _session = getattr(self._client, "_session", None)
            if _session is not None and not getattr(_session, "_intellistock_timeout_patched", False):
                _orig_request = _session.request
                # Accept *args so a positional timeout (8th positional arg in
                # requests.Session.request signature) is preserved if any future
                # alpaca-py version passes it that way.
                def _request_with_timeout(method, url, *args, **kwargs):
                    if not args and kwargs.get("timeout") is None:
                        kwargs["timeout"] = 30
                    return _orig_request(method, url, *args, **kwargs)
                _session.request = _request_with_timeout
                _session._intellistock_timeout_patched = True
        except Exception as _to_exc:
            _alog("BROKER", f"alpaca-py timeout patch failed: {type(_to_exc).__name__}: {_to_exc}", "yellow")
        self._api_key = api_key
        self._api_secret = api_secret
        self._paper = paper
        self._account_equity = None
        # Day-trade facts for the pre-submit PDT guard. None means "never
        # read"; the guard refuses to judge on an unknown count rather than
        # inventing one.
        self._daytrade_count: Optional[int] = None
        self._pattern_day_trader = False
        self._account_facts_at: float = 0.0

        self._instance_id = instance_id
        self._wal = wal
        # Clean-room state (always populated; only used when clean_room_mode=True).
        self._clean_room_mode = bool(clean_room_mode)
        self._defer_ownership_reconciliation = bool(
            defer_ownership_reconciliation
        )
        self._cid_prefix = cid_prefix or ""
        self._clean_room_retention_days = int(clean_room_retention_days)
        self._external_positions: dict[str, dict] = {}
        self._unresolved_positions: dict[str, dict] = {}
        self._pending_broker_positions: tuple[dict, ...] = ()
        self._reconciliation_healthy = not self._clean_room_mode
        self._reconciliation_evidence_hash = ""

        # 2026-04-22 Discord alert function refs cached at construction so
        # (a) we don't re-import per trade event, and (b) an ImportError is
        # visible ONCE at startup instead of silently swallowed forever.
        self._alert_submit = None
        self._alert_fill = None
        self._alert_reject = None
        self._alert_retry = None
        try:
            from live_alerts import (
                alert_order_submit as _alert_submit,
                alert_order_fill as _alert_fill,
                alert_order_reject as _alert_reject,
                alert_order_retry as _alert_retry,
            )
            self._alert_submit = _alert_submit
            self._alert_fill = _alert_fill
            self._alert_reject = _alert_reject
            self._alert_retry = _alert_retry
        except Exception as _imp_e:
            _alog(
                "BROKER",
                f"Discord live-alerts DISABLED: live_alerts import failed "
                f"({type(_imp_e).__name__}: {_imp_e})",
                "red",
            )

        # Deadlock defense-in-depth: use an RLock because snapshot helpers can
        # call other helpers that acquire the same lock.
        # RLock makes same-thread re-entrance survivable. Cross-thread
        # mutual-exclusion semantics unchanged.
        self._lock = threading.RLock()
        self._stream = None
        self._stream_thread: Optional[threading.Thread] = None
        self._last_heartbeat_utc: Optional[datetime] = None
        self._trade_updates_connected = False
        self._mark_stream = None
        # Instances.<id>.market_data_stream = false clears this at live boot
        # (disable_market_data_stream). True keeps today's behaviour.
        self._market_data_stream_enabled = True
        self._order_event_sink = None
        self._order_event_account_id = ""
        self._order_event_executor: Optional[
            concurrent.futures.ThreadPoolExecutor
        ] = None

        # PortfolioEmulator-compatible mirror
        self._positions: dict[str, float] = {}
        self._trades: list[dict] = []
        self._cash: float = 0.0
        self._last_prices: dict[str, float] = {}
        # Typed current-mark truth (Task 4). ``_last_prices`` is only a
        # compatibility mirror of the newest mark price per symbol.
        self._market_marks = MarketMarkBook()
        self._portfolio_snapshots: list[dict] = []
        # 2026-04-22 Round 4 Fix 5: track when positions snapshot went stale
        # due to a REST outage. When non-None, downstream gates know the
        # cached `_positions` dict is older than the last successful REST
        # refresh. Readers (e.g. SELL branch) use it to differentiate
        # "position truly 0" from "cache stale, quantity unknown".
        self._positions_stale_since: Optional[float] = None
        self._positions_stale_max_sec: float = float(
            os.environ.get("ALPACA_POSITIONS_STALE_MAX_SEC", "600")
        )
        # 2026-04-22 Fix B: cache of `{symbol: set(sides)}` for orders
        # submitted today. Populated by refresh_orders_today() at broker
        # boot. Broker buy-loop gates on ordered_today() to skip
        # duplicate submissions after a restart (complements Fix A's
        # date-keyed cid idempotency at the Alpaca API layer).
        self._orders_today: dict[str, set[str]] = {}
        # 2026-12-02: the same orders COUNTED per symbol and side
        # ({symbol: {side: n}}). Read only by the Strategy Lab paper
        # same-day gate (broker._strategy_lab_same_day_gate).
        self._orders_today_counts: dict[str, dict[str, int]] = {}
        # The NY session date those counts belong to. refresh_orders_today
        # resets them to Alpaca truth; every accepted submit adds one
        # (_note_order_accepted), so they are current mid-session too.
        self._orders_today_counts_day: Optional[str] = None
        # 2026-12-02: set per tick by broker._strategy_lab_paper_exemptions,
        # True only for a Strategy Lab paper forward-test document on a paper
        # account. Skips the PDT branch of _preflight_buy (FINRA retired the
        # rule 2026-06-04); the cash check stays.
        self._pdt_preflight_exempt: bool = False
        # F3: NY-midnight rollover for _orders_today cache.
        self._last_orders_refresh_ny_date: Optional[str] = None
        # Cached buying-power. Refreshed by refresh_cash().
        self._buying_power: float = 0.0

        # 2026-04-30 v2 Task D: cached `fractionable` flag per symbol with
        # negative TTL so failed lookups don't re-hit Alpaca every submit.
        # Cache value: (Optional[bool], expires_at_epoch). None=unknown.
        self._fractionable_cache: dict[str, tuple[Optional[bool], float]] = {}
        self._fractionable_negative_ttl_sec: float = 60.0

        # swing-port: option positions (signed; a short put is negative) live
        # apart from the equity mirror, which stays long-only. refresh_positions
        # fills them; EB's account holds none, so both stay empty there.
        # Incomplete until one positions read succeeds: a failed first read
        # must not report "no options" on an account holding a short put.
        self._option_positions: dict[str, OptionPositionDTO] = {}
        self._option_positions_complete = False
        #: Fix wave round 2: every confirmed option fill applied to the map,
        #: numbered, so refresh_positions can reconcile the fills that landed
        #: while its GET was in flight. EB's account never has one: 0 forever.
        self._option_fill_seq = 0
        self._option_fill_journal: list[tuple[int, str, int, int]] = []
        self._option_contract_cache: dict[str, OptionContractDTO] = {}
        self._option_contract_misses: dict[str, float] = {}
        self._last_option_misses: frozenset = frozenset()
        #: Contract symbols seen in the last reconciliation snapshot.
        self._reconciliation_option_symbols: frozenset = frozenset()

        # Seed from Alpaca
        self.refresh_cash()
        _seeded_broker_positions = self.refresh_positions()

        if self._clean_room_mode:
            # Clean-room: broker positions just populated by refresh_positions
            # are the FULL broker view. Reconcile against this-instance's
            # LiveOrderWAL to split into strategy-owned (_positions) and
            # external (_external_positions). _trades is rebuilt from WAL,
            # not from the broker-history fetch.
            # Convert the dict[ticker->qty] in self._positions into PositionDTO-like
            # entries for the classifier. Use _last_prices (seeded by refresh_positions)
            # for market_value where available.
            _broker_view = []
            if self._defer_ownership_reconciliation:
                for _position in _seeded_broker_positions or ():
                    if getattr(_position, "asset_class", None) == "us_option":
                        # swing-port: a contract lives in _option_positions;
                        # it is never an equity position awaiting ownership,
                        # nor "-1sh external" in the boot audit.
                        continue
                    _broker_view.append(
                        {
                            "symbol": _position.symbol,
                            "qty": float(_position.qty),
                            "market_value": float(_position.market_value),
                        }
                    )
            else:
                for _sym, _qty in (self._positions or {}).items():
                    _broker_view.append({
                        "symbol": _sym,
                        "qty": float(_qty),
                        "market_value": float(self._last_prices.get(_sym, 0.0) or 0.0) * float(_qty),
                    })
            if self._defer_ownership_reconciliation:
                # Production Task 9 path: no quantity becomes strategy-owned
                # until one coherent broker snapshot has been reconciled into
                # the append-only lifecycle.
                self._pending_broker_positions = tuple(
                    dict(row) for row in _broker_view
                )
                self._positions = {}
                self._external_positions = {
                    str(row["symbol"]): {
                        "qty": float(row["qty"]),
                        "market_value": float(row["market_value"]),
                        "note": "startup reconciliation pending",
                        "first_seen_utc": datetime.now(timezone.utc).isoformat(),
                    }
                    for row in _broker_view
                }
                self._trades = []
                self._reconciliation_healthy = False
            else:
                from ._classifier import (
                    classify_broker_positions,
                    derive_cid_prefix,
                )
                _now = datetime.now(timezone.utc)
                _prefix = self._cid_prefix or derive_cid_prefix(self._instance_id)
                # Legacy reconciliation path for non-deferred callers.
                _wal_rows = self._wal.list_filled_for_prefix(
                    _prefix, since_utc=None
                )
                _owned, _external, _wal_trades = classify_broker_positions(
                    positions=_broker_view,
                    wal_rows=_wal_rows,
                    instance_id=self._instance_id,
                    cid_prefix=_prefix,
                    retention_days=self._clean_room_retention_days,
                    now_utc=_now,
                )
                self._positions = dict(_owned)
                self._external_positions = dict(_external)
                self._trades = list(_wal_trades)
                self._reconciliation_healthy = True

            # initial_value is REQUIRED in clean_room_mode; broker equity is
            # NOT a safe fallback (it includes external/bad-test positions).
            if initial_value is None:
                raise BrokerError(
                    "AlpacaAdapter clean_room_mode=True requires an explicit "
                    "initial_value (configure Instances.<id>.initial_value or "
                    "pass LIVE_INITIAL_VALUE env)."
                )
            self._initial_value = float(initial_value)
        else:
            # Legacy path: seed _trades from broker history; equity from broker.
            if seed_trades_from_broker:
                try:
                    self._seed_trades_from_broker(limit=500)
                except Exception:
                    # Seeding is best-effort; never block adapter construction on it.
                    pass

            # Use Alpaca's authoritative `account.equity` (cash + positions valued
            # at live market) for _initial_value rather than reconstructing it from
            # cash + positions_value({}), which evaluates positions at $0 since the
            # empty prices dict returns 0 for every holding.
            if initial_value is not None:
                self._initial_value = float(initial_value)
            else:
                try:
                    acct_dto = self.refresh_account()
                    self._initial_value = float(acct_dto.equity)
                except Exception:
                    self._initial_value = self._cash + self.get_positions_value({})

        if self._initial_value <= 0:
            raise BrokerError(
                "AlpacaAdapter init: account equity <= 0. "
                "Check credentials and that the account is funded."
            )

    def _seed_trades_from_broker(self, limit: int = 500) -> None:
        """Fetch filled orders from Alpaca and seed ``_trades``.

        This lets strategies that replay trade history (V32 entry-price lookups,
        trailing stops, HC break-glass, V28 rotation `days_held`) work correctly
        across broker restarts.

        2026-04-23 F2: paginate backwards through order history until every
        currently-held position has at least one BUY fill in the seeded list
        (or we hit the hard cap of ``page_cap × limit`` orders). Previously
        we fetched exactly 500 closed orders, which on a high-churn account
        didn't reach far enough back to find the original BUY for older
        positions → `_get_open_position_held_days` returned 0/1 → V28
        rotation gate blocked every candidate with `mode=min_hold
        allowed=False`. Without correct ``days_held``, the strategy's
        rotation logic (correct in backtest) refuses to rotate in live.
        """
        try:
            from alpaca.trading.requests import GetOrdersRequest
            from alpaca.trading.enums import QueryOrderStatus
        except Exception:
            return

        # Snapshot of held symbols we need entry dates for. Use Alpaca's
        # authoritative positions list (not our cached `_positions` which
        # may be empty on fresh boot).
        held_symbols: set[str] = set()
        try:
            for p in self._client.get_all_positions() or []:
                try:
                    if float(getattr(p, "qty", 0.0) or 0.0) > 0:
                        held_symbols.add(str(getattr(p, "symbol", "") or "").upper())
                except Exception:
                    continue
        except Exception:
            held_symbols = set()

        page_cap = 10  # 10 pages × 500 = 5000 orders hard limit
        seeded_by_symbol: dict[str, dict] = {}  # symbol -> earliest BUY fill dict
        all_fills: list[dict] = []
        seen_order_ids: set[str] = set()  # bug-sweep: dedupe boundary (until is inclusive)
        remaining_held = set(held_symbols)
        until_ts: Optional[datetime] = None

        for page in range(page_cap):
            try:
                req_kwargs = {
                    "status": QueryOrderStatus.CLOSED,
                    "limit": limit,
                }
                if until_ts is not None:
                    req_kwargs["until"] = until_ts
                req = GetOrdersRequest(**req_kwargs)
                orders = self._client.get_orders(filter=req) or []
            except Exception:
                break
            if not orders:
                break
            page_min_submitted: Optional[datetime] = None  # bug-sweep: cursor on submitted_at not filled_at
            for o in orders:
                try:
                    # Dedupe: alpaca-py's `until` is inclusive, so page 2 re-emits
                    # the page-1 boundary order. Tracking order.id catches that.
                    _oid = str(getattr(o, "id", "") or "")
                    if _oid and _oid in seen_order_ids:
                        continue
                    if _oid:
                        seen_order_ids.add(_oid)
                    status = str(
                        getattr(o.status, "value", o.status) if getattr(o, "status", None) else ""
                    ).lower()
                    if status != "filled":
                        # Still update cursor so we don't get stuck on non-filled orders.
                        _sub_ts = getattr(o, "submitted_at", None)
                        if _sub_ts is not None and (page_min_submitted is None or _sub_ts < page_min_submitted):
                            page_min_submitted = _sub_ts
                        continue
                    filled_qty = float(o.filled_qty or 0.0)
                    filled_avg = float(o.filled_avg_price) if o.filled_avg_price else 0.0
                    side = str(getattr(o.side, "value", o.side)).lower()
                    # bug-sweep: bare equality, not substring — avoids misclassifying
                    # hypothetical "sell_short" / "buy_to_cover" variants. Alpaca's
                    # OrderSide enum today is just BUY/SELL but defensive is cheap.
                    action = "buy" if side == "buy" else "sell"
                    ts = getattr(o, "filled_at", None) or getattr(o, "submitted_at", None)
                    sym = str(getattr(o, "symbol", "") or "").upper()
                    rec = {
                        "timestamp": ts,
                        "action": action,
                        "ticker": sym,
                        "shares": filled_qty,
                        "price": filled_avg,
                        "total": filled_qty * filled_avg,
                        "cash_after": None,
                    }
                    all_fills.append(rec)
                    # Track earliest BUY per held symbol for fast
                    # days-held lookups.
                    if action == "buy" and sym in remaining_held:
                        prior = seeded_by_symbol.get(sym)
                        if prior is None or (ts is not None and prior.get("timestamp") and ts < prior["timestamp"]):
                            seeded_by_symbol[sym] = rec
                    # bug-sweep: cursor on submitted_at (alpaca-py `until` filters
                    # on submitted_at, not filled_at). Using filled_at for paging
                    # silently skips limit orders that sat open for days before
                    # filling — we'd never find their actual order rows.
                    _sub_ts = getattr(o, "submitted_at", None) or ts
                    if _sub_ts is not None and (page_min_submitted is None or _sub_ts < page_min_submitted):
                        page_min_submitted = _sub_ts
                except Exception:
                    continue
            # Recompute remaining held symbols that still need a BUY.
            remaining_held = {
                s for s in held_symbols
                if s not in seeded_by_symbol
            }
            if not remaining_held:
                break
            if page_min_submitted is None or (until_ts is not None and page_min_submitted >= until_ts):
                # Can't page backwards further.
                break
            # Next page: orders submitted strictly before this page's earliest.
            until_ts = page_min_submitted

        if remaining_held:
            try:
                _alog(
                    "BROKER",
                    f"_seed_trades: paginated {page + 1} page(s); "
                    f"still missing BUY history for {len(remaining_held)} "
                    f"held symbol(s): {sorted(list(remaining_held))[:10]}"
                    f"{'...' if len(remaining_held) > 10 else ''} — "
                    "V28 rotation `days_held` will default to 0 for these",
                    "yellow",
                )
            except Exception:
                pass
        else:
            try:
                _alog(
                    "BROKER",
                    f"_seed_trades: paginated {page + 1} page(s); "
                    f"found BUY history for all {len(held_symbols)} held symbol(s) "
                    f"across {len(all_fills)} fill(s)",
                    "cyan",
                )
            except Exception:
                pass

        # Sort oldest-first so `reversed(_trades)` yields most recent fills first,
        # matching PortfolioEmulator's append-order convention.
        def _sort_key(t):
            ts = t.get("timestamp")
            return ts if ts is not None else datetime.min.replace(tzinfo=timezone.utc)
        all_fills.sort(key=_sort_key)
        # bug-sweep: MERGE rather than REBIND. Between the top of
        # _seed_trades_from_broker (which runs synchronously at broker boot,
        # potentially AFTER start_trade_updates has been called on retry paths)
        # and this final write, a WebSocket fill can have already appended
        # to self._trades. Rebinding would silently drop those live fills.
        # Dedupe by (timestamp, ticker, action, shares) since order.id isn't
        # in the stored dict shape. Stable sort re-applies afterwards.
        with self._lock:
            if self._trades:
                _key = lambda t: (
                    t.get("timestamp"),
                    t.get("ticker"),
                    t.get("action"),
                    t.get("shares"),
                )
                _seen_keys = {_key(t) for t in all_fills}
                for _extant in self._trades:
                    if _key(_extant) not in _seen_keys:
                        all_fills.append(_extant)
                all_fills.sort(key=_sort_key)
            self._trades = all_fills

    def refresh_orders_today(self) -> dict[str, set[str]]:
        """Load every order submitted since today's UTC midnight and return
        a `{symbol: set(sides)}` mapping, EXCLUDING rejected/canceled/expired
        orders. Caches the result on `self._orders_today` so the broker can
        gate buy decisions against it without re-hitting the Alpaca REST API
        every tick.

        Intended callers:
        - Broker boot, right after `reconcile_wal_with_broker()` so the live
          loop never re-submits a buy for a symbol already ordered today
          even if Nexus's in-memory state was wiped by the restart.
        - Ad-hoc via the live-command "halt/close" flow if we ever want to
          force a cache rebuild.

        Fix-A (date-keyed cid) already gives Alpaca-side idempotency for
        duplicate buys — Alpaca returns the existing order for the same cid.
        This Fix-B cache complements that by short-circuiting the broker
        loop BEFORE the Alpaca round-trip, saving latency and giving
        operators a clear "already bought today — skip" log line.
        """
        out: dict[str, set[str]] = {}
        counts: dict[str, dict[str, int]] = {}
        try:
            from alpaca.trading.requests import GetOrdersRequest
            from alpaca.trading.enums import QueryOrderStatus
            # Today UTC midnight — matches Alpaca's `submitted_at` filter.
            today_utc_midnight = datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            req = GetOrdersRequest(
                status=QueryOrderStatus.ALL,
                after=today_utc_midnight,
                limit=500,
            )
            orders = self._client.get_orders(filter=req) or []
        except Exception as e:
            _alog(
                "BROKER",
                f"refresh_orders_today failed: {type(e).__name__}: {e} — "
                f"cache stays empty; Fix-A cid idempotency still protects "
                f"against duplicate submits",
                "yellow",
            )
            with self._lock:
                self._orders_today = dict(out)
                self._orders_today_counts = {}
                self._orders_today_counts_day = _ny_session_day()
            return out
        for o in orders:
            try:
                status = str(
                    getattr(o.status, "value", o.status) if getattr(o, "status", None) else ""
                ).lower()
                # Exclude terminal-negative states so a rejected / canceled
                # order doesn't block a legitimate new attempt today.
                if status in ("rejected", "canceled", "expired", "denied"):
                    continue
                # swing-port: a bracket's take-profit and stop-loss legs are
                # exits the parent created; counting them as "sell ordered
                # today" would skip the swing lane's own exit. The parent BUY
                # still counts, so a duplicate entry is still refused.
                if is_bracket_child_order(o):
                    continue
                sym = str(getattr(o, "symbol", "") or "").upper()
                side = str(getattr(o.side, "value", o.side) if getattr(o, "side", None) else "").lower()
                if sym and side in ("buy", "sell"):
                    out.setdefault(sym, set()).add(side)
                    bucket = counts.setdefault(sym, {})
                    bucket[side] = bucket.get(side, 0) + 1
            except Exception:
                continue
        with self._lock:
            self._orders_today = dict(out)
            self._orders_today_counts = counts
            self._orders_today_counts_day = _ny_session_day()
            # 2026-04-23 F3: stamp the NY session date so maybe_rollover()
            # can detect a midnight rollover without a second REST call.
            try:
                if _ny is not None:
                    self._last_orders_refresh_ny_date = _now.astimezone(_ny).strftime("%Y-%m-%d")
                else:
                    self._last_orders_refresh_ny_date = _now.strftime("%Y-%m-%d")
            except Exception:
                self._last_orders_refresh_ny_date = None
        _alog(
            "BROKER",
            f"refresh_orders_today: {len(out)} symbol(s) with non-rejected orders "
            f"since {today_utc_midnight.isoformat()} — "
            f"buys={sum(1 for s in out.values() if 'buy' in s)} "
            f"sells={sum(1 for s in out.values() if 'sell' in s)}",
            "cyan",
        )
        return out

    def maybe_rollover_orders_today(self) -> bool:
        """2026-04-23 F3: if the NYSE session date has advanced past
        ``_last_orders_refresh_ny_date``, re-call refresh_orders_today()
        so the buy-loop doesn't serve yesterday's cache into today's
        decisions. Returns True if a rollover fired.

        Cheap to call every tick — only invokes a REST round-trip on
        the single tick where the date actually changes.
        """
        try:
            from zoneinfo import ZoneInfo
            _ny = ZoneInfo("America/New_York")
        except Exception:
            return False
        try:
            _today_str = datetime.now(timezone.utc).astimezone(_ny).strftime("%Y-%m-%d")
        except Exception:
            return False
        if self._last_orders_refresh_ny_date == _today_str:
            return False
        prior = self._last_orders_refresh_ny_date
        try:
            _alog(
                "BROKER",
                f"refresh_orders_today: NY date rollover {prior} -> {_today_str}, "
                "re-fetching today's order cache",
                "cyan",
            )
        except Exception:
            pass
        try:
            self.refresh_orders_today()
            return True
        except Exception as _e:
            try:
                _alog(
                    "BROKER",
                    f"maybe_rollover_orders_today: refresh failed "
                    f"{type(_e).__name__}: {_e} — cache serving stale",
                    "yellow",
                )
            except Exception:
                pass
            return False

    def ordered_today(self, symbol: str, side: str) -> bool:
        """Return True if `symbol` has a non-rejected `side` order submitted
        today (per the last refresh_orders_today call). Used by the broker's
        buy-loop to skip duplicate submissions after a restart. Safe to call
        before refresh_orders_today (returns False if cache is empty)."""
        try:
            with self._lock:
                cache = getattr(self, "_orders_today", {}) or {}
            return side.lower() in (cache.get(str(symbol).upper()) or set())
        except Exception:
            return False

    def orders_today_count(self, symbol: str, side: Optional[str] = None) -> int:
        """How many non-rejected orders of symbol (of side, or of both) were
        submitted today, per the last refresh_orders_today call. 0 before
        any refresh. Read by the Strategy Lab paper same-day gate."""
        try:
            with self._lock:
                if getattr(self, "_orders_today_counts_day", None) != _ny_session_day():
                    return 0
                bucket = dict((getattr(self, "_orders_today_counts", {}) or {})
                              .get(str(symbol).upper()) or {})
            if side is None:
                return int(sum(bucket.values()))
            return int(bucket.get(str(side).lower(), 0))
        except Exception:
            return 0

    def _note_order_accepted(self, symbol: str, side: str) -> None:
        """Count one order Alpaca accepted, for orders_today_count. Only the
        counts move: _orders_today (the restart guard's cache) is untouched."""
        try:
            sym, side = str(symbol or "").upper(), str(side or "").lower()
            if not sym or side not in ("buy", "sell"):
                return
            day = _ny_session_day()
            with self._lock:
                if getattr(self, "_orders_today_counts_day", None) != day:
                    self._orders_today_counts = {}
                    self._orders_today_counts_day = day
                bucket = self._orders_today_counts.setdefault(sym, {})
                bucket[side] = bucket.get(side, 0) + 1
        except Exception:
            pass

    # --- Order submission ---

    def _account_risk_facts(self) -> Optional[tuple[float, float, int]]:
        """(equity, cash, day_trade_count) for pre-submit checks, or None.

        Served from the cache ``refresh_account`` fills, refreshed when the
        day-trade count has never been read or has gone stale. None means we
        could not establish the facts, and the caller must not pretend it can
        judge the order.
        """

        with self._lock:
            equity = self._account_equity
            cash = self._cash
            day_trades = self._daytrade_count
            observed_at = self._account_facts_at
        if (
            equity is not None
            and day_trades is not None
            and (time.time() - observed_at) < 120.0
        ):
            return float(equity), float(cash), int(day_trades)
        try:
            account = self.refresh_account()
            return (
                float(account.equity),
                float(account.cash),
                int(account.daytrade_count),
            )
        except Exception as exc:
            _alog(
                "BROKER",
                f"PDT preflight skipped for this order: account read failed "
                f"({type(exc).__name__}: {exc}). Alpaca still enforces PDT "
                f"server-side; we simply cannot pre-empt it this cycle.",
                "yellow",
            )
            return None

    def _preflight_buy(
        self,
        *,
        symbol: str,
        qty: Optional[float],
        notional: Optional[float],
        limit_price: Optional[float],
        client_order_id: str,
    ) -> None:
        """Run the PDT / buying-power gate before opening new exposure.

        2026-08-02: ``broker_adapters/_preflight.preflight_order`` has held the
        correct rule since it was written — under $25k equity, a 4th day trade
        in the rolling window triggers a 90-day closing-only restriction — and
        had ZERO callers repo-wide. The strategy recycles cash intraday, so on
        a sub-$25k margin account that restriction is a matter of when, not if,
        and it locks the real account out of opening anything for three months.

        Only BUYS are checked. Blocking a sell to avoid completing a day trade
        would leave the position on the books overnight and is precisely the
        "cannot exit" failure this whole path exists to prevent; the correct
        lever is to stop OPENING the round trip. When account facts are
        unavailable the order proceeds — refusing to trade on a failed REST
        read would hand a transient outage the power to halt the strategy.
        """

        facts = self._account_risk_facts()
        if facts is None:
            return
        equity, cash, day_trades = facts
        if getattr(self, "_pdt_preflight_exempt", False) is True and self._paper is True:
            # Strategy Lab paper forward test only (set per tick by the
            # broker). FINRA retired the pattern-day-trader rule on 2026-06-04
            # and Alpaca removed daytrade_count from the account on
            # 2026-07-06; the cash check in preflight_order still applies.
            day_trades = 0
        est_price = float(limit_price or 0.0)
        if est_price <= 0:
            est_price = float(self._last_prices.get(str(symbol).upper(), 0) or 0.0)
        est_qty = float(qty or 0.0)
        if est_qty <= 0 and notional and est_price > 0:
            est_qty = float(notional) / est_price

        from broker_adapters._preflight import preflight_order

        try:
            preflight_order(
                symbol=symbol,
                side="buy",
                qty=est_qty,
                est_price=est_price,
                account_equity=equity,
                cash_available=cash,
                day_trade_count=day_trades,
                # Tradability is not cached and costs a REST call to learn;
                # Alpaca rejects an untradable symbol authoritatively.
                asset_tradable=True,
                # Fractionability is deliberately NOT adjudicated here.
                # submit_order already floors a fractional quantity for a
                # known-non-fractionable symbol and retries whole shares after
                # a rejection; letting preflight block it instead would turn a
                # recoverable floor into a dropped order.
                asset_fractionable=True,
                is_fractional=False,
            )
        except BrokerError as blocked:
            _alog(
                "BROKER",
                f"PREFLIGHT BLOCKED buy {symbol}: {type(blocked).__name__}: "
                f"{blocked} (equity=${equity:,.2f} day_trades={day_trades} "
                f"cash=${cash:,.2f}) cid={client_order_id[:24]}",
                "red",
            )
            if self._alert_reject is not None:
                try:
                    self._alert_reject(
                        instance_id=self._instance_id,
                        symbol=symbol,
                        side="buy",
                        reason_class=type(blocked).__name__,
                        reason_text=str(blocked),
                        client_order_id=client_order_id,
                    )
                except Exception:
                    pass
            raise

    def submit_order(
        self,
        symbol: str,
        side: str,
        qty: Optional[float],
        notional: Optional[float],
        order_type: str,
        limit_price: Optional[float],
        tif: str,
        extended_hours: bool,
        client_order_id: str,
        *,
        order_class: Optional[str] = None,
        take_profit: Optional[float] = None,
        stop_loss: Optional[float] = None,
        position_intent: Optional[str] = None,
        asset_class: Optional[str] = None,
    ) -> OrderRef:
        from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest
        from alpaca.trading.enums import OrderSide, TimeInForce

        # Idempotency: query by deterministic client id before every POST.
        # An unavailable lookup is ambiguity, never permission to submit.
        try:
            existing_ref = self.get_order_by_client_id(client_order_id)
            if existing_ref is not None:
                return existing_ref
        except BrokerError as lookup_error:
            raise BrokerError(
                f"pre-submit reconciliation unavailable for {client_order_id}"
            ) from lookup_error

        # swing-port: a bracket is admitted only in its one legal shape, and
        # the check runs before the WAL row exists, so a refusal is a definite
        # non-submission. No EB call passes order_class; this is skipped.
        _is_bracket = str(order_class or "").strip().lower() == "bracket"
        if _is_bracket:
            qty = _checked_bracket_order(
                symbol=symbol, side=side, qty=qty, notional=notional,
                order_type=order_type, tif=tif,
                extended_hours=extended_hours, take_profit=take_profit,
                stop_loss=stop_loss)
        # swing-port: an option order is admitted only as whole contracts,
        # regular hours, a legal position_intent and a market or limit type.
        _is_option = str(asset_class or "").strip().lower() == "us_option"
        if _is_option:
            qty = _checked_option_order(
                symbol=symbol, side=side, qty=qty, notional=notional,
                order_type=order_type, limit_price=limit_price, tif=tif,
                extended_hours=extended_hours, position_intent=position_intent)

        # 2026-08-02 extended-hours order class. Alpaca supports fractional
        # quantities during regular hours only, so a fractional order that also
        # carries extended_hours=True is refused outright. Every strategy
        # quantity is fractional (cash / price at 8 decimal places), which left
        # a real window - 04:00-09:30 and 16:00-20:00 ET, where the gate
        # considers the market open - in which an EXIT was submitted in an
        # order class that could never fill. Whole shares are the only legal
        # extended-hours size. This is the last checkpoint before the POST, so
        # it holds no matter which caller built the style.
        if extended_hours:
            if qty is None and notional is not None:
                raise BrokerPreflightBlocked(
                    f"{symbol} notional orders are regular-hours only; "
                    "extended hours needs a whole-share quantity"
                )
            if qty is not None and float(qty) != int(float(qty)):
                _whole = float(int(float(qty)))
                if _whole < 1.0:
                    raise BrokerPreflightBlocked(
                        f"{symbol} extended-hours order needs whole shares; "
                        f"qty={float(qty):.6f} floors to 0 — retry in the "
                        f"regular session"
                    )
                _alog(
                    "BROKER",
                    f"Extended-hours whole-share floor for {symbol}: "
                    f"{float(qty):.4f} -> {_whole:.0f} (Alpaca rejects "
                    f"fractional orders outside regular hours)",
                    "cyan",
                )
                qty = _whole

        # swing-port: a buy-to-close REDUCES risk; the PDT rule must never keep
        # the account short a put it is trying to close.
        if side.lower() == "buy" and not (
            _is_option
            and str(position_intent or "").strip().lower() == "buy_to_close"
        ):
            self._preflight_buy(
                symbol=symbol,
                qty=qty,
                notional=notional,
                limit_price=limit_price,
                client_order_id=client_order_id,
            )

        self._wal.record_intent(client_order_id, symbol, side, qty, notional)

        side_enum = OrderSide.BUY if side.lower() == "buy" else OrderSide.SELL
        tif_map = {
            "day": TimeInForce.DAY,
            "gfd": TimeInForce.DAY,
            "gtc": TimeInForce.GTC,
            "ioc": TimeInForce.IOC,
            "fok": TimeInForce.FOK,
        }
        tif_enum = tif_map.get(tif.lower(), TimeInForce.DAY)

        # 2026-04-30 Task D-revision: pre-submit ONLY checks cached
        # fractionable flag. If cached False (populated by a previous
        # rejection), floor before submit to skip a known-doomed POST.
        # Otherwise submit optimistically — the rejection handler below
        # catches FractionalNotAllowed and retries with floored qty.
        _frac_cached = self._is_fractionable(symbol)
        if qty is not None and qty > 0 and qty != int(qty) and _frac_cached is False:
            _floored_pre = float(int(qty))
            if _floored_pre < 1.0:
                self._wal.mark_rejected(
                    client_order_id,
                    f"qty<1 after fractional-floor (qty={qty:.4f}, cached non-fractionable {symbol})",
                )
                _alog("BROKER",
                      f"SKIP {side.lower()} {symbol} — qty={qty:.4f} floored to 0 "
                      f"(cached non-fractionable, cash too small for 1 share)",
                      "yellow")
                if self._alert_reject is not None:
                    try:
                        self._alert_reject(
                            instance_id=self._instance_id,
                            symbol=symbol, side=side.lower(),
                            reason_class="FractionalNotAllowed",
                            reason_text=f"floored qty={qty:.4f} -> 0 (cached non-fractionable)",
                            client_order_id=client_order_id,
                        )
                    except Exception:
                        pass
                raise FractionalNotAllowed(
                    f"{symbol} non-fractionable (cached); floored qty={qty:.4f} -> 0"
                )
            _alog("BROKER",
                  f"Pre-submit floor for cached non-fractionable {symbol}: "
                  f"{qty:.4f} -> {_floored_pre:.0f}",
                  "cyan")
            qty = _floored_pre

        kw = {
            "symbol": symbol,
            "side": side_enum,
            "time_in_force": tif_enum,
            "extended_hours": extended_hours,
            "client_order_id": client_order_id,
        }
        if qty is not None:
            kw["qty"] = qty
        if notional is not None and qty is None:
            kw["notional"] = notional
        if _is_bracket:
            from alpaca.trading.enums import OrderClass
            from alpaca.trading.requests import StopLossRequest, TakeProfitRequest

            kw["order_class"] = OrderClass.BRACKET
            kw["take_profit"] = TakeProfitRequest(
                limit_price=round(float(take_profit), 2))
            kw["stop_loss"] = StopLossRequest(
                stop_price=round(float(stop_loss), 2))
            _alog(
                "BROKER",
                f"Alpaca SUBMIT bracket legs: {symbol} "
                f"take_profit=${float(take_profit):.2f} "
                f"stop_loss=${float(stop_loss):.2f} cid={client_order_id[:24]}",
                "cyan",
            )
        if _is_option:
            from alpaca.trading.enums import PositionIntent

            kw["position_intent"] = PositionIntent(
                str(position_intent).strip().lower()
            )

        if order_type.lower() == "market":
            req = MarketOrderRequest(**kw)
        elif order_type.lower() == "limit":
            if limit_price is None:
                raise BrokerError("limit_price required for limit orders")
            req = LimitOrderRequest(limit_price=limit_price, **kw)
        else:
            raise BrokerError(f"unsupported order_type: {order_type}")

        # 2026-04-22 Fix 4.1: log every order submission attempt so operators
        # can see at which stage a buy dropped out (Nexus signal → broker
        # decision → Alpaca submit → Alpaca accept → WebSocket fill).
        #
        # NOTE: alpaca-py only honours `notional` when `qty` is None (see the
        # `if qty is not None: kw["qty"] = qty; elif notional: kw["notional"]`
        # split above). The log must reflect what was ACTUALLY sent rather
        # than the raw args — otherwise operators see `notional=$5000` for a
        # request Alpaca processed as a 3-share market order.
        _qty_part = f"qty={qty}" if qty is not None else "qty=-"
        _notional_part = (
            f"notional=${notional:.2f}"
            if (notional is not None and qty is None)
            else "notional=-"
        )
        _alog(
            "BROKER",
            (
                f"Alpaca SUBMIT: side={side.lower()} symbol={symbol} "
                f"{_qty_part} {_notional_part} "
                f"type={order_type.lower()} tif={tif.lower()} "
                f"ext_hours={extended_hours} "
                f"limit={('$%.2f' % limit_price) if limit_price is not None else '-'} "
                f"cid={client_order_id[:24]}"
            ),
            "cyan",
        )

        try:
            order = self._client.submit_order(order_data=req)
        except Exception as e:
            # Ambiguous: the submit raised, but Alpaca may have still accepted.
            # Check by client_order_id BEFORE surfacing the error.
            try:
                existing = self.get_order_by_client_id(client_order_id)
                if existing is not None:
                    # 2026-04-22 Fix 4.2: ACCEPTED via idempotent recovery.
                    _alog(
                        "BROKER",
                        f"Alpaca ACCEPTED (recovered): symbol={symbol} "
                        f"order_id={getattr(existing, 'broker_order_id', '-')} "
                        f"(original submit raised {type(e).__name__} but Alpaca "
                        f"actually recorded it)",
                        "green",
                    )
                    self._note_order_accepted(symbol, side)
                    return existing
            except BrokerError:
                # Query itself is transient - leave WAL in `intent` for next
                # reconcile cycle rather than marking rejected (avoids duplicate
                # order if Alpaca actually accepted).
                _alog(
                    "BROKER",
                    f"Alpaca AMBIGUOUS: symbol={symbol} cid={client_order_id[:24]} "
                    f"submit raised {type(e).__name__}: {e} — WAL left in intent "
                    f"for next reconcile cycle.",
                    "yellow",
                )
                raise BrokerError(
                    f"submit_order ambiguous result for {client_order_id}: "
                    f"original {type(e).__name__}: {e} - WAL left in 'intent' "
                    "for next reconcile cycle."
                ) from e

            parsed = _parse_error(e)
            # A lookup that found nothing is positive evidence Alpaca holds no
            # such order -- BUT ONLY IF ALPACA ANSWERED THE ORIGINAL POST.
            #
            # 2026-08-03 adversarial sweep, CRITICAL: this used to be set on
            # EVERY exception reaching here, including requests.ReadTimeout /
            # ConnectionError / 502 -- cases where the POST is still executing
            # at Alpaca and a lookup microseconds later legitimately 404s.
            # Downstream that becomes a terminal REJECTED, the reservation is
            # released, and the next emission escalates retry_ordinal into a
            # BRAND NEW client order id. A new cid is precisely what defeats
            # Alpaca's duplicate-cid protection -- the protection this whole
            # identity design exists for -- so a network blip became a DOUBLE
            # BUY with real money.
            #
            # A transport-layer failure must stay AMBIGUOUS: UNKNOWN, retried
            # under the SAME cid, where the broker can reject the duplicate.
            # Only an HTTP response proves Alpaca considered and refused it.
            _answered = (
                getattr(e, "status_code", None) is not None
                or getattr(e, "response", None) is not None
                or getattr(parsed, "http_status", None) is not None
            )
            if _is_option:
                # swing-port: Alpaca answers an option order the account may
                # not place with 40310000, the code the equity path reads as
                # "not fractionable". Mapped here, before the definitive flag
                # is set, so it never reaches the whole-share retry -- and
                # only when Alpaca answered: a transport failure stays
                # ambiguous whatever its text says.
                parsed = _option_order_error(e, parsed, answered=_answered)
            parsed.broker_definitive_rejection = bool(_answered)
            if not _answered:
                _alog(
                    "ALPACA",
                    f"submit_order for {client_order_id} failed at the transport "
                    f"layer ({type(e).__name__}); lookup found nothing but Alpaca "
                    "never answered — recording AMBIGUOUS, not rejected, so the "
                    "retry reuses this cid instead of minting a new one.",
                    "yellow",
                )

            # 2026-04-30 Task D-revision: try-then-floor for fractional
            # rejection. If qty was fractional AND Alpaca rejected with
            # "not fractionable", populate cache, floor to int, retry once.
            if (
                isinstance(parsed, FractionalNotAllowed)
                and qty is not None
                and qty > 0
                and qty != int(qty)
            ):
                # Populate cache so future submits for this symbol skip
                # the failed POST and floor immediately.
                self._fractionable_cache[str(symbol).strip().upper()] = (False, 0.0)
                _floored_retry = float(int(qty))
                if _floored_retry < 1.0:
                    self._wal.mark_rejected(
                        client_order_id,
                        f"qty<1 after fractional-floor (qty={qty:.4f}, non-fractionable {symbol})",
                    )
                    _alog(
                        "BROKER",
                        f"REJECTED {side.lower()} {symbol} — qty={qty:.4f} floored to 0 "
                        f"(non-fractionable, cash too small for 1 share)",
                        "red",
                    )
                    if self._alert_reject is not None:
                        try:
                            self._alert_reject(
                                instance_id=self._instance_id,
                                symbol=symbol, side=side.lower(),
                                reason_class="FractionalNotAllowed",
                                reason_text=f"floored qty={qty:.4f} -> 0 (non-fractionable)",
                                client_order_id=client_order_id,
                            )
                        except Exception:
                            pass
                    raise FractionalNotAllowed(
                        f"{symbol} non-fractionable; floored qty={qty:.4f} -> 0"
                    )
                _alog(
                    "BROKER",
                    f"Alpaca rejected fractional {symbol} qty={qty:.4f}; "
                    f"retrying with whole shares qty={_floored_retry:.0f}",
                    "yellow",
                )
                # 2026-04-30 D''-retry-alerts: Discord visibility for the
                # retry transition. Operator sees original reject + retry +
                # final outcome instead of just the final outcome.
                if getattr(self, "_alert_retry", None) is not None:
                    try:
                        self._alert_retry(
                            instance_id=self._instance_id,
                            symbol=symbol,
                            side=side.lower(),
                            original_qty=qty,
                            retry_qty=_floored_retry,
                            reason_class=type(e).__name__,
                            reason_text=str(parsed),
                            client_order_id=client_order_id,
                        )
                    except Exception:
                        pass
                qty = _floored_retry
                kw["qty"] = qty
                if order_type.lower() == "market":
                    req = MarketOrderRequest(**kw)
                elif order_type.lower() == "limit":
                    req = LimitOrderRequest(limit_price=limit_price, **kw)
                try:
                    order = self._client.submit_order(order_data=req)
                except Exception as e2:
                    parsed2 = _parse_error(e2)
                    self._wal.mark_rejected(client_order_id, str(parsed2))
                    _alog(
                        "BROKER",
                        f"Alpaca REJECTED retry: symbol={symbol} side={side.lower()} "
                        f"cid={client_order_id[:24]} reason=\"{parsed2}\"",
                        "red",
                    )
                    if self._alert_reject is not None:
                        try:
                            self._alert_reject(
                                instance_id=self._instance_id,
                                symbol=symbol, side=side.lower(),
                                reason_class=type(e2).__name__,
                                reason_text=str(parsed2),
                                client_order_id=client_order_id,
                            )
                        except Exception:
                            pass
                    raise parsed2
                # Retry succeeded — fall through to mark_submitted +
                # alert_submit flow below.
            else:
                # Non-fractional rejection — original behavior.
                self._wal.mark_rejected(client_order_id, str(parsed))
                # 2026-04-22 Fix 4.3: REJECTED log with Alpaca's rejection reason.
                _alog(
                    "BROKER",
                    f"Alpaca REJECTED: symbol={symbol} side={side.lower()} "
                    f"cid={client_order_id[:24]} reason=\"{parsed}\"",
                    "red",
                )
                # 2026-04-30 v2 Task E: parity with WS reject path. Without
                # this, every Alpaca-side validation rejection (40310000
                # fractionable, insufficient buying power, PDT, etc.) was
                # logged red but the operator got no Discord notification.
                # Wrapped so a Discord enqueue failure doesn't mask the
                # original BrokerError raised below.
                if self._alert_reject is not None:
                    try:
                        self._alert_reject(
                            instance_id=self._instance_id,
                            symbol=symbol,
                            side=side.lower(),
                            reason_class=type(e).__name__,
                            reason_text=str(parsed),
                            client_order_id=client_order_id,
                        )
                    except Exception:
                        pass
                raise parsed

        self._wal.mark_submitted(client_order_id, str(order.id))
        self._note_order_accepted(symbol, side)
        # 2026-04-22 Fix 4.2: ACCEPTED log (order accepted, awaiting fill).
        _alog(
            "BROKER",
            f"Alpaca ACCEPTED: symbol={symbol} side={side.lower()} "
            f"order_id={order.id} status={getattr(order, 'status', '-')} "
            f"qty={getattr(order, 'qty', '-')} "
            f"limit={('$%.2f' % limit_price) if limit_price is not None else '-'}",
            "green",
        )
        # 2026-04-22 Discord alert on successful submit (synchronous path,
        # safe to call directly — not in an asyncio callback). Uses cached
        # function ref from __init__ so we don't re-import per call; skips
        # cleanly if the module failed to import at boot (logged once there).
        if self._alert_submit is not None:
            try:
                self._alert_submit(
                    instance_id=self._instance_id,
                    symbol=symbol,
                    side=side.lower(),
                    qty=qty,
                    notional=notional,
                    client_order_id=client_order_id,
                    broker_order_id=str(order.id) if getattr(order, "id", None) else "pending",
                    extra={"type": order_type, "ext_hours": extended_hours},
                )
            except Exception:
                pass
        return self._to_orderref(order)

    def cancel_order(self, broker_order_id: str) -> bool:
        try:
            self._client.cancel_order_by_id(broker_order_id)
            return True
        except Exception:
            return False

    def cancel_all_open_orders(self) -> int:
        count = 0
        for ref in self.list_open_orders():
            if self.cancel_order(ref.broker_order_id):
                count += 1
        return count

    def get_order(self, broker_order_id: str) -> OrderRef:
        o = self._client.get_order_by_id(broker_order_id)
        return self._to_orderref(o)

    def get_order_by_client_id(self, client_order_id: str) -> Optional[OrderRef]:
        """Return OrderRef if Alpaca has this cid, None if truly absent.

        Raises BrokerError on transient errors (network, 5xx) so callers can
        distinguish "not at broker" from "unknown; try again later".
        This is critical for restart reconciliation: treating a transient
        failure as "not found" would let a filled order be resubmitted.
        """
        try:
            o = self._client.get_order_by_client_id(client_order_id)
            return self._to_orderref(o)
        except Exception as e:
            msg = str(e).lower()
            # Alpaca returns 404 for truly absent orders
            if "404" in msg or "not found" in msg:
                return None
            # Everything else is transient — surface as typed error
            raise BrokerError(f"transient broker query failure for {client_order_id}: {e}") from e

    def list_open_orders_strict(self, limit: int = 200) -> list[OrderRef]:
        """The working-order book, or an exception. NEVER [] on failure.

        `list_open_orders` answers a dead orders endpoint and a genuinely flat
        account with the same `[]` — the fail-open defect
        `tests/test_zz_adversarial_sweep.py::
        test_j_the_open_order_count_is_fail_open_not_minus_one` documents. A
        caller that refuses to add exposure while an order is unresolved
        cannot use that answer: it would read an unreachable broker as a clear
        book and send the duplicate it exists to prevent. This is the same
        request with the swallow removed; `list_open_orders` keeps the lenient
        contract its existing callers were written against.
        """
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        req = GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=limit)
        orders = self._client.get_orders(filter=req)
        if orders is None:
            raise BrokerError("orders endpoint returned no result")
        return [self._to_orderref(o) for o in orders]

    def list_open_orders(self, limit: int = 200) -> list[OrderRef]:
        try:
            return self.list_open_orders_strict(limit)
        except Exception:
            return []

    def _to_orderref(self, o: Any) -> OrderRef:
        side = str(getattr(o.side, "value", o.side) if getattr(o, "side", None) else "")
        status = str(getattr(o.status, "value", o.status) if getattr(o, "status", None) else "")
        qty = 0.0
        if getattr(o, "qty", None) is not None:
            try:
                qty = float(o.qty)
            except (TypeError, ValueError):
                qty = 0.0
        elif getattr(o, "notional", None) is not None:
            try:
                qty = float(o.notional)
            except (TypeError, ValueError):
                qty = 0.0
        return OrderRef(
            broker_order_id=str(o.id),
            client_order_id=str(o.client_order_id or ""),
            symbol=str(o.symbol),
            side=side,
            qty=qty,
            status=status,
            filled_qty=float(o.filled_qty or 0.0),
            filled_avg_price=float(o.filled_avg_price) if o.filled_avg_price else None,
            submitted_at_utc=getattr(o, "submitted_at", None),
            # swing-port: multi-leg and option fields, read with getattr so
            # older doubles and every EB order simply read as simple orders.
            order_class=_enum_value(getattr(o, "order_class", None)),
            legs=tuple(
                self._to_orderref(leg) for leg in (getattr(o, "legs", None) or ())
            ),
            position_intent=_enum_value(getattr(o, "position_intent", None)),
            asset_class=_enum_value(getattr(o, "asset_class", None)),
            order_type=_enum_value(
                getattr(o, "type", None) or getattr(o, "order_type", None)
            ),
            limit_price=_as_positive_float(getattr(o, "limit_price", None)),
            stop_price=_as_positive_float(getattr(o, "stop_price", None)),
        )

    def get_order_with_legs(self, order_id) -> OrderRef:
        """The order with its child legs, read with ``nested=True`` so a
        bracket's take-profit and stop-loss come back under ``legs``."""
        from alpaca.trading.requests import GetOrderByIdRequest

        raw = self._client.get_order_by_id(
            str(order_id), filter=GetOrderByIdRequest(nested=True)
        )
        return self._to_orderref(raw)

    def _order_status(self, order_id: str) -> tuple[str, float]:
        raw = self._client.get_order_by_id(str(order_id))
        return (
            _enum_value(getattr(raw, "status", None)) or "",
            float(getattr(raw, "filled_qty", 0) or 0),
        )

    def cancel_orders_confirmed(
        self,
        order_ids,
        timeout_s: float = 10.0,
        *,
        poll_interval_s: float = 0.5,
        sleep=time.sleep,
        clock=time.monotonic,
        booked_fills=None,
    ) -> bool:
        """Cancel ``order_ids`` and wait until Alpaca confirms every one.

        True only when each order ended cancelled (or was already dead) with
        nothing filled. False when any is still working at the timeout, and
        False when any FILLED, even partly, while we waited: the position
        changed under the caller, and a sell sized off the old position would
        oversell -- on a margin paper account, into a short. The caller defers
        its sell a tick and re-reads broker truth.

        ``booked_fills`` (fix wave FW1 item 8, review M-1) maps an order id to
        the quantity the caller has ALREADY booked for it. An order that is
        dead (cancelled, expired...) with no more filled than that is
        confirmed: its partial fill is in the position the sell was sized
        from, so nothing changed while we waited.
        """
        booked = {}
        for key, value in dict(booked_fills or {}).items():
            try:
                booked[str(key).strip()] = Decimal(str(value))
            except Exception:
                continue
        ids = [
            str(value).strip()
            for value in (order_ids or ())
            if str(value or "").strip()
        ]
        if not ids:
            return True
        for order_id in ids:
            try:
                self._client.cancel_order_by_id(order_id)
            except Exception as exc:
                # "not cancelable" is routine for an order that already
                # finished; its status below says which way it finished.
                _alog(
                    "BROKER",
                    f"cancel {order_id} raised {type(exc).__name__}: {exc}; "
                    "confirming by status",
                    "yellow",
                )
        deadline = clock() + max(0.0, float(timeout_s))
        pending = list(ids)
        while True:
            still_working = []
            for order_id in pending:
                try:
                    status, filled = self._order_status(order_id)
                except Exception:
                    still_working.append(order_id)
                    continue
                if (
                    filled > 0
                    and status in _CANCEL_CONFIRMED_STATES
                    and order_id in booked
                    and Decimal(str(filled)) <= booked[order_id]
                ):
                    continue    # dead, and its partial fill already booked
                if filled > 0 or status in ("filled", "partially_filled"):
                    _alog(
                        "BROKER",
                        f"order {order_id} filled ({filled}) while being "
                        "cancelled; the caller must re-read positions",
                        "yellow",
                    )
                    return False
                if status not in _CANCEL_CONFIRMED_STATES:
                    still_working.append(order_id)
            if not still_working:
                return True
            if clock() >= deadline:
                _alog(
                    "BROKER",
                    f"cancel of {still_working} not confirmed within "
                    f"{float(timeout_s):.0f}s",
                    "yellow",
                )
                return False
            pending = still_working
            sleep(poll_interval_s)

    def list_closed_orders(self, symbols, after) -> list[OrderRef]:
        """Every CLOSED order for ``symbols`` submitted after ``after`` (an ISO
        date or a datetime). Raises rather than return a truncated history."""
        from alpaca.trading.enums import QueryOrderStatus

        if isinstance(after, datetime):
            after_dt = after
        else:
            after_dt = datetime.fromisoformat(str(after).replace("Z", "+00:00"))
        if after_dt.tzinfo is None:
            after_dt = after_dt.replace(tzinfo=timezone.utc)
        wanted = sorted(
            {str(s).strip().upper() for s in (symbols or ()) if str(s).strip()}
        )
        rows, complete = self._walk_orders(
            status=QueryOrderStatus.CLOSED, since=after_dt, symbols=wanted or None
        )
        if not complete:
            raise BrokerError(f"closed-order history for {wanted} is truncated")
        return [self._to_orderref(row) for row in rows]

    def _walk_orders(
        self,
        *,
        status,
        since: Optional[datetime] = None,
        page_size: int = 500,
        max_pages: int = 40,
        symbols: Optional[list] = None,
    ) -> tuple[list, bool]:
        """Page through get_orders until exhausted. Returns (orders, complete).

        Alpaca caps a single get_orders response; asking for `limit` rows and
        receiving exactly `limit` means "there is more", not "that is all".
        Walk backwards through submitted_at instead of trusting one page.
        `complete` is False only when the page cap is hit, so callers can still
        fail closed on a genuinely unbounded history.
        """

        from alpaca.trading.requests import GetOrdersRequest

        page_size = max(1, int(page_size))
        seen: dict[str, Any] = {}
        until: Optional[datetime] = None
        for _ in range(max(1, int(max_pages))):
            kwargs: dict[str, Any] = {
                "status": status,
                "limit": page_size,
                "direction": "desc",
            }
            if since is not None:
                kwargs["after"] = since
            if until is not None:
                kwargs["until"] = until
            if symbols:
                kwargs["symbols"] = list(symbols)
            page = list(
                self._client.get_orders(filter=GetOrdersRequest(**kwargs)) or []
            )
            for raw in page:
                key = str(getattr(raw, "id", "") or "") or str(
                    getattr(raw, "client_order_id", "") or ""
                )
                if key:
                    seen.setdefault(key, raw)
            if len(page) < page_size:
                return list(seen.values()), True
            stamps = [
                stamp
                for stamp in (
                    getattr(raw, "submitted_at", None) for raw in page
                )
                if isinstance(stamp, datetime)
            ]
            if not stamps:
                # No cursor to advance on; another identical request would
                # return the same page forever. Report incomplete rather than
                # spin.
                return list(seen.values()), False
            oldest = min(stamps)
            if oldest.tzinfo is None:
                oldest = oldest.replace(tzinfo=timezone.utc)
            # Step strictly past the boundary so a page whose rows all share
            # one submitted_at cannot stall the walk.
            until = oldest - timedelta(microseconds=1)
        return list(seen.values()), False

    def _say_unreadable_order_once(self, raw, why) -> None:
        """Fix wave FW-eb-m2: one red line per order the reconcile snapshot
        cannot read (it runs every 60 s while the order is in the 30-day
        history window)."""
        order_id = str(getattr(raw, "id", "") or getattr(raw, "client_order_id", "") or "?")
        seen = getattr(self, "_unreadable_orders_logged", None)
        if seen is None:
            seen = set()
            self._unreadable_orders_logged = seen
        if order_id in seen:
            return
        seen.add(order_id)
        _alog(
            "BROKER",
            f"reconcile snapshot: order {order_id} "
            f"({getattr(raw, 'client_order_id', '?')}) {why}; the snapshot is "
            "broker-unavailable (fail closed) while it is in the order "
            "history",
            "red",
        )

    _RECONCILE_LOOKUP_CAP = 50

    def _lookup_orders_outside_window(self, raw_orders, client_order_ids) -> list:
        """Fetch, one by one, the orders the two walks could not return.

        The history walk is bounded by `submitted_at`. A GTC order (a bracket
        leg) that is cancelled or filled more than `history_days` after it was
        submitted, while this instance is not watching, is in neither walk:
        not open, and too old for the history. Its lifecycle row then stays
        non-terminal forever, every reconcile raises
        `local_order_missing_broker`, and the gate blocks every order, risk
        exits included (swing-paper, 2026-11-12: six legs from 09-28..10-09).

        The caller names the client order ids it still holds open. Any the
        walks missed is read directly, so the reconciler sees its real status.
        A lookup that fails or finds nothing adds nothing: the issue stands and
        the reconcile still fails closed.
        """
        # Each item is a client order id, or (client order id, broker order id).
        wanted: list[tuple[str, str]] = []
        for item in client_order_ids or ():
            if isinstance(item, (tuple, list)):
                cid, oid = (str(item[0] or ""), str(item[1] or "")) if len(item) > 1 else (str(item[0] or ""), "")
            else:
                cid, oid = str(item or ""), ""
            if cid:
                wanted.append((cid, oid))
        if not wanted:
            return []
        seen = {str(getattr(raw, "client_order_id", "") or "") for raw in raw_orders}
        found = []
        missing = [pair for pair in wanted if pair[0] not in seen]
        for cid, oid in missing[: self._RECONCILE_LOOKUP_CAP]:
            reads = [lambda: self._client.get_order_by_client_id(cid)]
            if oid:
                reads.append(lambda: self._client.get_order_by_id(oid))
            for read in reads:
                try:
                    raw = read()
                except Exception:
                    continue
                # Only an order that answers to this exact client id counts.
                if raw is not None and str(getattr(raw, "client_order_id", "") or "") == cid:
                    found.append(raw)
                    seen.add(cid)
                    break
        if found:
            _alog(
                "BROKER",
                f"reconcile snapshot: read {len(found)} order(s) outside the "
                "history window by client id",
                "yellow",
            )
        return found

    def capture_reconciliation_snapshot(
        self,
        *,
        account_id: str,
        order_limit: int = 500,
        history_days: int = 30,
        lookup_client_order_ids=(),
    ):
        """Read one fail-closed account/position/order snapshot.

        Positions are fetched twice around the order query. Any difference,
        endpoint failure, or truncated order history makes the result
        unhealthy.

        Orders arrive as two walks rather than one 500-row page. The old
        single-page ``status=ALL, limit=500`` query described the account's
        whole lifetime, so the first time a live account accumulated 500 orders
        the page came back full, ``orders_complete`` went False, and it never
        went True again - permanently unhealthy, and an unhealthy reconcile
        skips the trading cycle including risk exits. Splitting it fixes the
        unboundedness at the source: OPEN orders are the ones reconciliation
        must match against local records and there are never many, while the
        terminal history only has to reach back far enough to cover records
        this instance could still be holding open.
        """

        from live_orders import (
            AuthoritativeBrokerSnapshot,
            BrokerOrderSnapshot,
            BrokerPositionSnapshot,
            OrderSide as LifecycleOrderSide,
        )

        observed_at = datetime.now(timezone.utc)
        option_symbols: set[str] = set()

        def _positions(raw_positions):
            out = []
            for raw in raw_positions or ():
                if _is_us_option_position(raw):
                    option_symbols.add(
                        str(getattr(raw, "symbol", "") or "").strip().upper()
                    )
                try:
                    out.append(
                        BrokerPositionSnapshot(
                            symbol=str(raw.symbol),
                            quantity=Decimal(str(raw.qty or 0)),
                            market_value=Decimal(
                                str(getattr(raw, "market_value", 0) or 0)
                            ),
                        )
                    )
                except (TypeError, ValueError):
                    continue
            return tuple(sorted(out, key=lambda item: item.symbol))

        try:
            self._client.get_account()
            first_positions = _positions(self._client.get_all_positions())
            orders_complete = True
            try:
                from alpaca.trading.enums import QueryOrderStatus

                open_orders, open_complete = self._walk_orders(
                    status=QueryOrderStatus.OPEN, page_size=int(order_limit)
                )
                history, history_complete = self._walk_orders(
                    status=QueryOrderStatus.ALL,
                    since=observed_at - timedelta(days=max(1, int(history_days))),
                    page_size=int(order_limit),
                )
                by_id: dict[str, Any] = {}
                for raw in list(open_orders) + list(history):
                    key = str(getattr(raw, "id", "") or "") or str(
                        getattr(raw, "client_order_id", "") or ""
                    )
                    by_id.setdefault(key, raw)
                raw_orders = list(by_id.values())
                orders_complete = bool(open_complete and history_complete)
                raw_orders.extend(
                    self._lookup_orders_outside_window(
                        raw_orders, lookup_client_order_ids
                    )
                )
            except ImportError:
                raw_orders = list(self._client.get_orders() or [])
            second_positions = _positions(self._client.get_all_positions())
            self._reconciliation_option_symbols = frozenset(option_symbols)
            normalized_orders = []
            for raw in raw_orders:
                # Fix wave FW-eb-m2: an order this snapshot cannot read FAILS
                # CLOSED, as on main: a multi-leg (mleg) order, or one with no
                # side that no position_intent explains, makes the whole
                # snapshot broker-unavailable (reconcile cannot rule it out).
                # IntelliStock never submits an mleg order; one placed by hand
                # in the Alpaca UI is named here in red. A single-leg option
                # order with no side stays readable through its intent.
                if _enum_value(getattr(raw, "order_class", None)) == "mleg":
                    self._say_unreadable_order_once(
                        raw, "is multi-leg (mleg) and cannot be reconciled")
                    raise BrokerError(
                        f"unreadable multi-leg order {getattr(raw, 'id', '?')}")
                side_value = getattr(getattr(raw, "side", None), "value", None)
                if side_value is None:
                    side_value = getattr(raw, "side", "")
                if not side_value:
                    side_value = _side_from_position_intent(
                        getattr(raw, "position_intent", None))
                    if side_value is None:
                        self._say_unreadable_order_once(
                            raw, "has no side and no position_intent")
                        raise BrokerError(
                            f"order {getattr(raw, 'id', '?')} has no side")
                status_value = getattr(
                    getattr(raw, "status", None), "value", None
                )
                if status_value is None:
                    status_value = getattr(raw, "status", "")
                updated_at = (
                    getattr(raw, "updated_at", None)
                    or getattr(raw, "filled_at", None)
                    or getattr(raw, "submitted_at", None)
                    or observed_at
                )
                if isinstance(updated_at, datetime) and updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=timezone.utc)
                raw_average = getattr(raw, "filled_avg_price", None)
                normalized_orders.append(
                    BrokerOrderSnapshot(
                        client_order_id=str(
                            getattr(raw, "client_order_id", "") or ""
                        ),
                        broker_order_id=str(getattr(raw, "id", "") or ""),
                        symbol=str(getattr(raw, "symbol", "") or ""),
                        side=LifecycleOrderSide(str(side_value).lower()),
                        requested_quantity=Decimal(
                            str(getattr(raw, "qty", 0) or 0)
                        ),
                        status=str(status_value).lower(),
                        cumulative_quantity=Decimal(
                            str(getattr(raw, "filled_qty", 0) or 0)
                        ),
                        cumulative_average_price=(
                            Decimal(str(raw_average))
                            if raw_average not in (None, "", 0, "0")
                            else None
                        ),
                        cumulative_fees=Decimal(
                            str(
                                getattr(raw, "filled_fees", None)
                                or getattr(raw, "commission", None)
                                or 0
                            )
                        ),
                        updated_at=updated_at,
                    )
                )
            # Stability is OWNERSHIP stability: the same symbols in the same
            # quantities on both reads. market_value is a price and moves
            # between the two reads on any session where the market is open,
            # so comparing the full snapshot made every position "unresolved"
            # on every tick that held anything — strategy-eb's paper book
            # could not trade from its first fill (2026-08-31) until this
            # line changed (2026-09-03): boot reconciles passed pre-market,
            # every in-session reconcile failed with
            # positions_changed_during_snapshot.
            def _ownership(positions):
                return tuple((p.symbol, p.quantity) for p in positions)

            return AuthoritativeBrokerSnapshot(
                account_id=str(account_id),
                instance_id=self._instance_id,
                observed_at=observed_at,
                positions=second_positions,
                orders=tuple(normalized_orders),
                broker_available=True,
                positions_stable=(
                    _ownership(first_positions) == _ownership(second_positions)
                ),
                orders_complete=orders_complete,
            )
        except Exception:
            fallback = []
            for row in self._pending_broker_positions:
                fallback.append(
                    BrokerPositionSnapshot(
                        symbol=row["symbol"],
                        quantity=Decimal(str(row["qty"])),
                        market_value=Decimal(str(row.get("market_value", 0))),
                    )
                )
            return AuthoritativeBrokerSnapshot(
                account_id=str(account_id),
                instance_id=self._instance_id,
                observed_at=observed_at,
                positions=tuple(fallback),
                orders=(),
                broker_available=False,
                positions_stable=False,
                orders_complete=False,
            )

    def complete_startup_reconciliation(self, result) -> None:
        """Publish only ownership proven by a completed lifecycle reconcile."""

        from live_orders import ReconciliationResult

        if not isinstance(result, ReconciliationResult):
            raise TypeError("result must be a ReconciliationResult")
        if any(event.instance_id != self._instance_id for event in result.events):
            raise BrokerError("reconciliation instance identity mismatch")
        now = datetime.now(timezone.utc)
        # swing-port: option contracts live in _option_positions only. They
        # stay out of every long-only equity mirror a reconcile publishes:
        # owned, external (broker.py's boot audit would print "-1.0000sh"),
        # unresolved and the equity trade history. Empty on EB's account.
        contracts = (
            set(getattr(result, "option_symbols", ()) or ())
            | set(self._reconciliation_option_symbols)
            | set(self._option_positions)
            | set(self._last_option_misses)
        )
        with self._lock:
            self._positions = {
                symbol: float(quantity)
                for symbol, quantity in result.owned.items()
                if quantity > 0 and symbol not in contracts
            }
            self._external_positions = {
                symbol: {
                    "qty": float(quantity),
                    "market_value": float(quantity)
                    * float(self._last_prices.get(symbol, 0) or 0),
                    "note": "broker quantity without strategy lifecycle lineage",
                    "first_seen_utc": now.isoformat(),
                }
                for symbol, quantity in result.external.items()
                if symbol not in contracts
            }
            self._unresolved_positions = {
                symbol: {
                    "qty": float(quantity),
                    "note": "ownership reconciliation unresolved",
                    "first_seen_utc": now.isoformat(),
                }
                for symbol, quantity in result.unresolved.items()
                if symbol not in contracts
            }
            self._trades = [
                {
                    "timestamp": event.occurred_at,
                    "action": event.side.value,
                    "ticker": event.symbol,
                    "shares": float(event.incremental_quantity),
                    "price": float(event.incremental_price or 0),
                    "fees": float(event.incremental_fees),
                    "client_order_id": event.client_order_id,
                    "broker_order_id": event.broker_order_id,
                    "source": "lifecycle",
                }
                for event in result.events
                if event.incremental_quantity > 0
                and event.symbol not in contracts
            ]
            self._pending_broker_positions = ()
            self._reconciliation_healthy = result.healthy
            self._reconciliation_evidence_hash = result.evidence_hash

    # --- REST refresh ---

    def refresh_positions(self) -> list[PositionDTO]:
        """REST refresh of positions.

        Thread-safety contract: we BUILD a new dict outside the lock, then
        REBIND `self._positions` under the lock. CPython's attribute-rebind is
        atomic under the GIL, so readers that captured the prior reference
        continue iterating the old (now unreferenced) dict without raising
        "dictionary changed size during iteration". A future maintainer must
        keep this rebind pattern; do NOT switch to dict.clear() + update().

        2026-04-22 Round 4 Fix 5: on REST failure (connection flake, 5xx,
        timeout, Alpaca outage), PRESERVE the prior ``self._positions``
        snapshot instead of clobbering it to ``{}``. Wiping live-portfolio
        state on a transient outage is worse than serving a slightly-stale
        view: downstream SELL branches would silently skip ("no position
        held"), and PortfolioEmulator-style readers would mis-compute
        portfolio value. A max-staleness escape hatch (``_positions_stale_max_sec``,
        default 10 min) eventually clobbers to ``{}`` so we never lie forever
        when the credentials are genuinely revoked.

        A successful REST response — even if the account is empty — clears
        the stale flag and clobbers ``_positions`` as before (that's the
        normal "user liquidated" path, distinct from an outage).
        """
        # Fix wave round 2: the option fills applied from here on landed while
        # the GET was in flight; the rebind reconciles them (an int read is
        # atomic; no lock is taken, so EB's path is unchanged).
        _option_fill_mark = self._option_fill_seq
        try:
            positions = self._client.get_all_positions()
            rest_ok = True
        except Exception as _pos_exc:
            positions = []
            rest_ok = False
            _now = time.time()
            _stale_since = self._positions_stale_since
            if _stale_since is None:
                self._positions_stale_since = _now
                _stale_for = 0.0
            else:
                _stale_for = _now - _stale_since
            _alog(
                "BROKER",
                f"refresh_positions REST failure: {type(_pos_exc).__name__}: {_pos_exc} "
                f"(stale for {_stale_for:.0f}s, preserving {len(self._positions)} cached position(s))",
                "yellow",
            )
            if _stale_for < self._positions_stale_max_sec:
                # Preserve prior snapshot. Rebuild the DTO list from the
                # cached dict so callers still get a non-empty response
                # (UI keeps rendering, SELL branch keeps seeing real qtys).
                #
                # Bug-sweep 2026-04-22: seed market_value from the cached
                # _last_prices map. Returning market_value=0 here silently
                # zeroed out equity in _compute_live_state_snapshot when
                # refresh_account() was also failing (same outage), making
                # the UI show cash-only equity — worse than an empty-positions
                # display. With this seed the UI shows a plausible MTM even
                # through a multi-minute REST outage.
                preserved: list[PositionDTO] = []
                with self._lock:
                    _snap = dict(self._positions)
                    _px_snap = dict(self._last_prices)
                for _sym, _qty in _snap.items():
                    try:
                        _qf = float(_qty)
                        _px = float(_px_snap.get(_sym, 0.0) or 0.0)
                        preserved.append(PositionDTO(
                            symbol=_sym,
                            qty=_qf,
                            avg_entry_price=0.0,
                            market_value=_qf * _px if _qf > 0 and _px > 0 else 0.0,
                        ))
                    except (TypeError, ValueError):
                        continue
                return preserved
            # Stale too long — clobber to {} as last resort. Operator will
            # have already received the snapshot-worker alert; this is the
            # fall-through that prevents us from lying forever.
            _alog(
                "BROKER",
                f"refresh_positions stale > {self._positions_stale_max_sec}s — clobbering cache (account may be unauthenticated)",
                "red",
            )
        new_positions: dict[str, float] = {}
        # 2026-04-22 CRITICAL: derive per-share price = market_value / qty so
        # downstream MTM math sees real prices instead of $0 marks. Consumed
        # below under the lock to seed _last_prices for any symbol that
        # doesn't have a fill-priced entry yet.
        new_last_prices: dict[str, float] = {}
        out: list[PositionDTO] = []
        new_option_positions: dict[str, OptionPositionDTO] = {}
        option_misses: list[str] = []
        for p in positions:
            try:
                sym = str(p.symbol)
                if _is_us_option_position(p):
                    # swing-port: an option row keeps its broker quantity in
                    # new_positions (the clean-room filter below still decides
                    # what the equity mirror adopts, and it never adopts a
                    # short) and is described from Alpaca's contract fields,
                    # not an OCC-symbol parse (spec section 9 fix 10). It is
                    # recognised BEFORE the equity float parsing below, which
                    # would otherwise drop it silently on an unreadable field.
                    try:
                        new_positions[sym] = float(p.qty)
                        out.append(
                            self._collect_option_position(
                                p, new_option_positions, option_misses
                            )
                        )
                    except (TypeError, ValueError):
                        # An unreadable option row must not vanish from a map
                        # that still reads complete: that would hide an open
                        # short put from the collateral check.
                        option_misses.append(sym.strip().upper())
                    continue
                qty = float(p.qty)
                mv = float(p.market_value or 0.0)
                new_positions[sym] = qty
                if qty > 0 and mv > 0:
                    new_last_prices[sym] = mv / qty
                out.append(PositionDTO(
                    symbol=sym,
                    qty=qty,
                    avg_entry_price=float(p.avg_entry_price or 0.0),
                    market_value=mv,
                ))
            except (TypeError, ValueError, ZeroDivisionError):
                continue
        # Atomic rebind (GIL-protected in CPython). See docstring.
        with self._lock:
            # 2-A (bug-sweep 2026-05-28): enforce the clean-room quarantine on
            # every rebind so a forced refresh can't re-adopt external positions.
            # owned_qty = broker_qty - external_qty. Enforce clean-room
            # quarantine on every rebind so a forced refresh cannot re-adopt
            # external positions.
            if self._clean_room_mode:
                owned_new: dict[str, float] = {}
                if (
                    self._defer_ownership_reconciliation
                    and not self._reconciliation_healthy
                ):
                    # Never infer ownership while reconciliation is unknown.
                    # Preserve only previously proven quantities, capped by
                    # current broker truth.
                    for _sym, _bqty in new_positions.items():
                        _prior = max(
                            0.0, float(self._positions.get(_sym, 0) or 0)
                        )
                        _owned_qty = min(float(_bqty), _prior)
                        if _owned_qty > 1e-6:
                            owned_new[_sym] = _owned_qty
                else:
                    for _sym, _bqty in new_positions.items():
                        _ext = max(
                            0.0,
                            float(
                                (
                                    self._external_positions.get(_sym) or {}
                                ).get("qty", 0.0)
                                or 0.0
                            ),
                        )
                        _owned_qty = float(_bqty) - _ext
                        if _owned_qty > 1e-6:
                            owned_new[_sym] = _owned_qty
                for _sym in list(self._external_positions.keys()):
                    if _sym not in new_positions:
                        self._external_positions.pop(_sym, None)
                    else:
                        _row = self._external_positions[_sym]
                        _row["qty"] = min(float(_row.get("qty", 0.0) or 0.0), float(new_positions[_sym]))
                self._positions = owned_new
            else:
                self._positions = new_positions
            _option_symbols = set(new_option_positions) | set(option_misses)
            if _option_symbols:
                # swing-port: the equity mirror never holds a contract, long or
                # short, in either mode. The clean-room filter already drops a
                # short; a long option would otherwise be adopted. EB's account
                # holds no options, so this never runs there.
                self._positions = {
                    _sym: _qty
                    for _sym, _qty in self._positions.items()
                    if str(_sym).strip().upper() not in _option_symbols
                }
            _mid_refresh_unsettled = False
            if self._option_fill_seq != _option_fill_mark:
                # Fix wave round 2 (FW1 re-review, out-of-scope, ruled in): a
                # stream fill between the GET and this rebind must not vanish
                # from a map that reads complete.
                new_option_positions, _mid_refresh_unsettled = (
                    self._settle_mid_refresh_option_fills_locked(
                        _option_fill_mark, new_option_positions, option_misses))
            self._option_positions = new_option_positions
            # An outage that outlived the staleness cap reaches here with an
            # empty broker view: that is not proof of no open shorts.
            self._option_positions_complete = (
                rest_ok and not option_misses and not _mid_refresh_unsettled)
            # Successful REST refresh — clear the staleness flag set by
            # any prior outage so SELL branches stop suppressing.
            if self._positions_stale_since is not None:
                _alog(
                    "BROKER",
                    f"refresh_positions recovered (cache was stale, now {len(new_positions)} position(s))",
                    "green",
                )
                self._positions_stale_since = None
            # July 10 incident fix: a successful REST refresh writes EVERY
            # positive market_value/qty broker mark unconditionally when it is
            # newer. Broker marks replace fill-cache values by timestamped
            # precedence — a fill price must never survive a refresh merely
            # because a cache key exists. ``_last_prices`` mirrors the book's
            # newest accepted price so legacy readers stop seeing stale fills.
            if new_last_prices:
                _observed = datetime.now(timezone.utc)
                _session = classify_session(_observed)
                for _sym, _price in new_last_prices.items():
                    try:
                        self._market_marks.update(MarketMark(
                            symbol=_sym, price=_price, bid=None, ask=None,
                            bid_size=None, ask_size=None,
                            observed_at=_observed, received_at=_observed,
                            source=MarkSource.BROKER_POSITION, feed="broker",
                            quality=MarkQuality.BROKER_DERIVED,
                            session=_session,
                        ))
                    except ValueError:
                        continue
                    _newest = self._market_marks.get(_sym)
                    if _newest is not None:
                        self._last_prices[_sym] = _newest.price
        if frozenset(option_misses) != self._last_option_misses:
            self._last_option_misses = frozenset(option_misses)
            if option_misses:
                _alog(
                    "BROKER",
                    f"option contract fields unavailable for "
                    f"{sorted(option_misses)}; sell-to-open collateral is "
                    "unknown (new puts refused) until they resolve",
                    "red",
                )
        return out

    def refresh_cash(self) -> CashDTO:
        acct = self._client.get_account()
        cash = float(acct.cash or 0.0)
        bp = float(acct.buying_power or 0.0)
        with self._lock:
            self._cash = cash
            # 2026-04-22 Fix 5: cache buying_power alongside cash so the
            # broker gate can opt-in to margin sizing via config flag
            # `live_use_buying_power_for_sizing`. Read via the
            # `_buying_power` attribute (hasattr-gated so backtest
            # PortfolioEmulator paths don't accidentally pick it up).
            self._buying_power = bp
        return CashDTO(
            cash=cash,
            buying_power=bp,
            daytrading_buying_power=float(getattr(acct, "daytrading_buying_power", 0) or 0.0),
        )

    def margin_funding_facts(self) -> dict:
        """A fresh read of the two facts same-session funding needs.

        ``multiplier`` is Alpaca's: "1" for a cash account (and for a margin
        account under $2,000, which Alpaca restricts to 1x), "2"/"4" for a
        margin account. ``cash`` is Alpaca's cash balance, which carries a
        filled sale's proceeds from the fill on, settled or not. Neither is
        cached: Strategy EB spends against this read, so it must reflect every
        fill Alpaca has confirmed, not the last tick's refresh.

        Read-only — the adapter's cached state is untouched. Raises when the
        account cannot be read or either fact is missing or not finite; there
        is no default that would be safe to spend against.
        """
        acct = self._client.get_account()
        multiplier = float(acct.multiplier)
        cash = float(acct.cash)
        if not (math.isfinite(multiplier) and math.isfinite(cash)):
            raise ValueError("account multiplier/cash is not finite")
        return {"multiplier": multiplier, "cash": cash}

    def refresh_account(self) -> AccountDTO:
        """One-shot fetch of everything the LiveState UI needs from Alpaca
        in a single REST call — cash, equity, buying_power, last_equity
        (for day-change), and the PDT flags. Also refreshes the cached
        ``_cash`` so downstream code that still reads it stays consistent.
        """
        acct = self._client.get_account()
        cash = float(acct.cash or 0.0)
        equity = float(acct.equity or 0.0)
        # Keep the cached _cash in sync so sizing code that reads it
        # (PortfolioEmulator-style) doesn't drift from Alpaca.
        with self._lock:
            self._cash = cash
            self._account_equity = equity
            # Cached for the pre-submit PDT guard, which must not make its own
            # REST call on every buy.
            try:
                self._daytrade_count = int(
                    getattr(acct, "daytrade_count", 0) or 0
                )
                self._pattern_day_trader = bool(
                    getattr(acct, "pattern_day_trader", False)
                )
                self._account_facts_at = time.time()
            except (TypeError, ValueError):
                self._daytrade_count = None
        return AccountDTO(
            equity=equity,
            pattern_day_trader=bool(getattr(acct, "pattern_day_trader", False)),
            daytrade_count=int(getattr(acct, "daytrade_count", 0) or 0),
            account_blocked=bool(getattr(acct, "account_blocked", False)),
            trading_blocked=bool(getattr(acct, "trading_blocked", False)),
            buying_power=float(getattr(acct, "buying_power", 0) or 0.0),
            last_equity=float(getattr(acct, "last_equity", 0) or 0.0),
            cash=cash,
        )

    def get_account_number(self) -> str:
        """The account number Alpaca reports for THESE credentials.

        2026-07-27 live-safety: nothing in the boot path ever compared the
        account we actually connect to against the `alpaca_account_number`
        captured when the brokerage was linked, so a wrong-but-valid live key
        pair boots cleanly and trades the wrong real account. Callers use this
        to assert identity before the first order. Returns "" when Alpaca does
        not supply it, so callers can distinguish "mismatch" from "unknown".
        """
        try:
            return str(getattr(self._client.get_account(), "account_number", "") or "").strip()
        except Exception:
            return ""

    def is_market_open(self, now_utc: datetime) -> bool:
        """True during NYSE regular OR extended trading hours.

        Alpaca's ``get_clock().is_open`` reports only regular hours (9:30 AM –
        4:00 PM ET), but operators expect the broker to also trade pre-market
        (4:00-9:30 AM ET) and after-hours (4:00-8:00 PM ET) when orders are
        submitted with ``extended_hours=True``. Use the calendar helper so the
        gate covers the full 4:00 AM – 8:00 PM ET window and stays consistent
        with ``_is_within_trading_session_pt``.
        """
        try:
            from live_calendar import is_nyse_open_extended
            return is_nyse_open_extended(now_utc)
        except Exception:
            try:
                clk = self._client.get_clock()
                return bool(clk.is_open)
            except Exception:
                return False

    # --- Trade updates stream ---

    def start_trade_updates(self) -> None:
        """Start the trade_updates WebSocket listener in a background thread.

        Thread-safe against double-start. Connected flag is set only after
        first real event (in _on_trade_update) so a crashed startup doesn't
        falsely report connected=True.

        Live-readiness P0 #1 (2026-04-29): the inner _run thread now wraps
        self._stream.run() in a watchdog loop with exponential backoff. Old
        code exited the thread on any exception, leaving fills un-mirrored
        until container restart. Now: reconnect attempts forever (capped at
        60s backoff); only stops when self._stop_stream is set.
        """
        with self._lock:
            if self._stream_thread is not None and self._stream_thread.is_alive():
                return

            def _run():
                import time as _ws_time
                _max_backoff = 60.0
                while not getattr(self, "_stop_stream", False):
                    # Q7 fix: reset backoff to 1s at the START of each attempt;
                    # `_on_trade_update` resets `self._stream_backoff_reset=True`
                    # on first successful event so a stable connection brings
                    # backoff back to 1s. Without this, repeated short-lived
                    # connections kept backoff stuck at the previous max.
                    _backoff = float(getattr(self, "_stream_backoff", 1.0) or 1.0)
                    try:
                        with self._lock:
                            self._stream = self._TradingStreamCls(
                                self._api_key, self._api_secret, paper=self._paper
                            )
                            self._stream.subscribe_trade_updates(self._on_trade_update)
                        # run() blocks until disconnect/exception
                        self._stream.run()
                        # Clean exit (rare) — treat as disconnect, retry.
                        with self._lock:
                            self._trade_updates_connected = False
                    except Exception as _stream_exc:
                        with self._lock:
                            self._trade_updates_connected = False
                        try:
                            from intellistock_logger import log as _log
                            _log(
                                f"Alpaca trade_updates stream error: {type(_stream_exc).__name__}: "
                                f"{_stream_exc} — reconnecting in {_backoff:.0f}s",
                                "yellow",
                            )
                        except Exception:
                            pass
                    if getattr(self, "_stop_stream", False):
                        break
                    _ws_time.sleep(_backoff)
                    # Bump backoff for next attempt unless first successful event
                    # reset us via _stream_backoff_reset flag.
                    if getattr(self, "_stream_backoff_reset", False):
                        self._stream_backoff = 1.0
                        self._stream_backoff_reset = False
                    else:
                        self._stream_backoff = min(_max_backoff, _backoff * 2)

            self._stop_stream = False
            self._stream_thread = threading.Thread(
                target=_run, daemon=True, name="alpaca-trade-updates"
            )
            self._stream_thread.start()

    def _rest_quote_data_client(self):
        """Lazily built REST market-data client (cached on the adapter)."""
        client = getattr(self, "_rest_quote_client", None)
        if client is not None:
            return client
        try:
            from alpaca.data.historical import StockHistoricalDataClient
        except Exception as _imp_exc:
            _alog("BROKER", f"REST quote client unavailable: "
                            f"{type(_imp_exc).__name__}: {_imp_exc}", "yellow")
            return None
        client = StockHistoricalDataClient(self._api_key, self._api_secret)
        self._rest_quote_client = client
        return client

    def fetch_rest_quote_marks(self, symbols) -> tuple:
        """Mark ``symbols`` from Alpaca's REST latest-quote endpoint.

        The market-data WEBSOCKET is one connection per Alpaca login, and the
        paper and live keys of one account share it, so another client can
        hold the slot indefinitely and no amount of waiting produces a stream
        mark. On 2026-09-16 that left alpaca-main — real money — holding its
        whole $6,041 in cash for five days: every buy died at the order gate
        on dependency.quote.unknown. REST is rate-limited rather than
        connection-limited, so it still answers when the socket is taken, and
        ``MarkSource.REST_QUOTE`` is ALREADY a DECISION/SUBMISSION primary
        source (``market_marks.PURPOSE_POLICIES``): this hands the gate a
        source it already trusts rather than widening one.

        Returns the symbols that received a usable mark. A missing symbol, an
        empty book or a transport error never raises out of here — the
        contract is "rescue what you can", and whatever stays unmarked stays
        gate-blocked, which is the safe direction.
        """
        wanted = sorted({str(s).strip().upper()
                         for s in (symbols or ()) if str(s).strip()})
        if not wanted:
            return ()
        client = self._rest_quote_data_client()
        if client is None:
            return ()
        feed = str(os.environ.get("ALPACA_DATA_FEED", "iex") or "iex").lower()
        try:
            from alpaca.data.enums import DataFeed
            feed_arg = DataFeed(feed)
        except (ImportError, ValueError):
            # Same coercion the stream needs: alpaca-py >= 0.43 wants the enum.
            feed_arg = feed
        from alpaca.data.requests import StockLatestQuoteRequest
        quotes = client.get_stock_latest_quote(
            StockLatestQuoteRequest(symbol_or_symbols=wanted, feed=feed_arg))
        quality = (MarkQuality.CONSOLIDATED if feed == "sip"
                   else MarkQuality.SINGLE_EXCHANGE)
        now = datetime.now(timezone.utc)
        marked = []
        for symbol in wanted:
            quote = (quotes or {}).get(symbol)
            if quote is None:
                continue
            bid = _as_positive_float(getattr(quote, "bid_price", None))
            ask = _as_positive_float(getattr(quote, "ask_price", None))
            if bid is not None and ask is not None:
                price = (bid + ask) / 2.0
            else:
                price = bid if bid is not None else ask
            if not price or price <= 0:
                continue
            observed = getattr(quote, "timestamp", None)
            if not isinstance(observed, datetime) or observed.tzinfo is None:
                observed = now
            try:
                accepted = self._market_marks.update(MarketMark(
                    symbol=symbol, price=price, bid=bid, ask=ask,
                    bid_size=_as_positive_float(getattr(quote, "bid_size", None)),
                    ask_size=_as_positive_float(getattr(quote, "ask_size", None)),
                    observed_at=observed, received_at=now,
                    source=MarkSource.REST_QUOTE, feed=feed,
                    quality=quality, session=classify_session(observed),
                    conditions=tuple(getattr(quote, "conditions", None) or ()),
                ))
            except ValueError:
                continue
            if accepted:
                marked.append(symbol)
                newest = self._market_marks.get(symbol)
                if newest is not None:
                    self._last_prices[symbol] = newest.price
        return tuple(marked)

    # --- swing-port: options and reference data -------------------------------

    def _option_data_client(self):
        """Lazily built options market-data client (cached on the adapter)."""
        client = getattr(self, "_option_rest_client", None)
        if client is not None:
            return client
        from alpaca.data.historical import OptionHistoricalDataClient

        client = OptionHistoricalDataClient(self._api_key, self._api_secret)
        self._option_rest_client = client
        return client

    def get_option_contracts(
        self,
        underlying,
        *,
        option_type=None,
        expiration_gte=None,
        expiration_lte=None,
        strike_gte=None,
        strike_lte=None,
        page_limit: int = 1000,
        max_pages: int = 50,
    ) -> list[OptionContractDTO]:
        """Every contract matching the filters, all pages (spec section 9
        fix 9). alpaca-py does NOT follow ``next_page_token`` itself; this
        loops until it is empty and refuses a partial chain rather than
        returning one."""
        from alpaca.trading.enums import ContractType
        from alpaca.trading.requests import GetOptionContractsRequest

        base = {
            "underlying_symbols": [str(underlying).strip().upper()],
            "limit": int(page_limit),
        }
        if option_type:
            base["type"] = ContractType(str(option_type).strip().lower())
        if expiration_gte:
            base["expiration_date_gte"] = str(expiration_gte)
        if expiration_lte:
            base["expiration_date_lte"] = str(expiration_lte)
        # alpaca-py types the strike bounds as strings.
        if strike_gte is not None:
            base["strike_price_gte"] = f"{float(strike_gte):.2f}"
        if strike_lte is not None:
            base["strike_price_lte"] = f"{float(strike_lte):.2f}"
        out: list[OptionContractDTO] = []
        seen_tokens: set[str] = set()
        token = None
        for _page in range(max(1, int(max_pages))):
            request = GetOptionContractsRequest(
                **base, **({"page_token": token} if token else {})
            )
            response = self._client.get_option_contracts(request)
            for raw in getattr(response, "option_contracts", None) or ():
                out.append(_option_contract_dto(raw))
            token = getattr(response, "next_page_token", None)
            if not token:
                return out
            if token in seen_tokens:
                raise BrokerError(
                    f"option contract pagination repeated page token {token!r} "
                    f"for {underlying}"
                )
            seen_tokens.add(token)
        raise BrokerError(
            f"option chain for {underlying} exceeded {max_pages} pages; "
            "refusing a partial chain"
        )

    def get_option_snapshots(self, contracts) -> dict[str, OptionSnapshotDTO]:
        """Latest quote, trade, IV and greeks per contract (indicative feed;
        the OPRA agreement is unsigned), requested 100 symbols at a time."""
        from alpaca.data.enums import OptionsFeed
        from alpaca.data.requests import OptionSnapshotRequest

        wanted = sorted(
            {str(c).strip().upper() for c in (contracts or ()) if str(c).strip()}
        )
        out: dict[str, OptionSnapshotDTO] = {}
        if not wanted:
            return out
        client = self._option_data_client()
        for start in range(0, len(wanted), 100):
            batch = wanted[start:start + 100]
            raw = client.get_option_snapshot(
                OptionSnapshotRequest(
                    symbol_or_symbols=batch, feed=OptionsFeed.INDICATIVE
                )
            ) or {}
            for symbol in batch:
                snap = raw.get(symbol)
                if snap is not None:
                    out[symbol] = _option_snapshot_dto(symbol, snap)
        return out

    def get_option_chain(
        self,
        underlying,
        *,
        option_type=None,
        expiration_gte=None,
        expiration_lte=None,
        strike_gte=None,
        strike_lte=None,
    ) -> dict[str, OptionSnapshotDTO]:
        """Every matching contract (all pages) joined to its snapshot."""
        contracts = self.get_option_contracts(
            underlying,
            option_type=option_type,
            expiration_gte=expiration_gte,
            expiration_lte=expiration_lte,
            strike_gte=strike_gte,
            strike_lte=strike_lte,
        )
        return self.get_option_snapshots([c.symbol for c in contracts])

    def get_account_options(self) -> dict:
        """Options approval and buying power from the trade account."""
        acct = self._client.get_account()

        def number(name, cast):
            value = getattr(acct, name, None)
            if value in (None, ""):
                return None
            try:
                return cast(value)
            except (TypeError, ValueError):
                return None

        return {
            "options_trading_level": number("options_trading_level", int),
            "options_approved_level": number("options_approved_level", int),
            "options_buying_power": number("options_buying_power", float),
            "non_marginable_buying_power": number(
                "non_marginable_buying_power", float
            ),
            "cash": number("cash", float),
            "equity": number("equity", float),
        }

    def option_positions_health(self) -> dict:
        """The option book's health for the wheel lane, so it never reads
        this adapter's private attributes (plan B G7 review I-1).

        ``complete`` is False until one positions refresh has read every
        option row: a positions outage at startup, an unreadable row or a
        contract lookup miss keeps it False. ``stale_since`` is the epoch
        second the last positions refresh started failing (None while
        refreshes succeed); the option map a stale refresh leaves behind is
        the last good read, not broker truth. A fresh dict on every call."""
        return {
            "complete": bool(getattr(self, "_option_positions_complete", False)),
            "stale_since": getattr(self, "_positions_stale_since", None),
        }

    def option_contract_meta(self, symbol) -> Optional[OptionContractDTO]:
        """Alpaca's contract fields for one OCC symbol, cached for the process;
        a failed lookup is not retried for 60 s."""
        sym = str(symbol or "").strip().upper()
        with self._lock:
            cached = self._option_contract_cache.get(sym)
            retry_at = self._option_contract_misses.get(sym, 0.0)
        if cached is not None:
            return cached
        if time.time() < retry_at:
            return None
        try:
            dto = _option_contract_dto(self._client.get_option_contract(sym))
        except Exception as exc:
            with self._lock:
                self._option_contract_misses[sym] = time.time() + 60.0
            _alog(
                "BROKER",
                f"option contract lookup failed for {sym}: "
                f"{type(exc).__name__}: {exc}",
                "yellow",
            )
            return None
        with self._lock:
            self._option_contract_cache[sym] = dto
            self._option_contract_misses.pop(sym, None)
        return dto

    def list_option_positions(self) -> list[OptionPositionDTO]:
        with self._lock:
            return list(self._option_positions.values())

    def _collect_option_position(self, raw, sink, misses) -> PositionDTO:
        """Record one broker option row in ``sink`` and return its display row.
        Unknown contract fields keep the signed quantity (a buy-to-close needs
        only that) but mark the map incomplete, which refuses new puts."""
        symbol = str(raw.symbol).strip().upper()
        qty = int(float(raw.qty))
        meta = self.option_contract_meta(symbol)
        if meta is None:
            misses.append(symbol)
        current = _as_float(getattr(raw, "current_price", None))
        market_value = _as_float(getattr(raw, "market_value", None))
        unrealized = _as_float(getattr(raw, "unrealized_pl", None))
        avg_entry = float(getattr(raw, "avg_entry_price", 0) or 0)
        sink[symbol] = OptionPositionDTO(
            symbol=symbol,
            underlying=meta.underlying if meta else "",
            option_type=meta.option_type if meta else "",
            strike=meta.strike if meta else 0.0,
            expiry=meta.expiration if meta else "",
            qty=qty,
            avg_entry_price=avg_entry,
            current_price=current,
            market_value=market_value,
            unrealized_pl=unrealized,
            multiplier=100,
        )
        return PositionDTO(
            symbol=symbol,
            qty=float(qty),
            avg_entry_price=avg_entry,
            market_value=market_value or 0.0,
            asset_class="us_option",
            side=_enum_value(getattr(raw, "side", None))
            or ("short" if qty < 0 else "long"),
            unrealized_pl=unrealized,
            unrealized_plpc=_as_float(getattr(raw, "unrealized_plpc", None)),
            current_price=current,
            multiplier=100,
            underlying=meta.underlying if meta else None,
            # Ruling F4 (A-live pre-flight): put/call from the contract fields.
            option_type=meta.option_type if meta else None,
            strike=meta.strike if meta else None,
            expiry=meta.expiration if meta else None,
        )

    def _settle_mid_refresh_option_fills_locked(self, mark, fresh, misses):
        """Fix wave round 2: reconcile the option fills journalled after
        ``mark`` (the fill count when a refresh's GET started) with that GET's
        answer ``fresh``. Caller holds self._lock.

        Per contract: the GET already shows the fills' result -> keep the GET;
        the GET shows the quantity from before them -> it predates them, so
        keep what the fills made (the current row, or nothing if they closed
        it); anything else, an unreadable GET row, a kept row with no known
        contract, or a journal that no longer reaches back to ``mark`` ->
        unsettled, and the caller marks the map incomplete (fail closed).
        Returns (the map to bind, unsettled)."""
        fresh = dict(fresh)
        journal = [e for e in self._option_fill_journal if e[0] > mark]
        unsettled = not journal or journal[0][0] != mark + 1
        span: dict[str, list[int]] = {}
        for _seq, symbol, before, after in journal:
            if symbol in span:
                span[symbol][1] = after
            else:
                span[symbol] = [before, after]
        missed = {str(m).strip().upper() for m in (misses or ())}
        for symbol, (before, after) in span.items():
            if str(symbol).strip().upper() in missed:
                unsettled = True
                continue
            row = fresh.get(symbol)
            got = int(row.qty) if row is not None else 0
            if got == after:
                continue
            if got != before:
                unsettled = True
                continue
            current = self._option_positions.get(symbol)
            if after == 0:
                fresh.pop(symbol, None)
            elif current is not None and int(current.qty) == after:
                fresh[symbol] = current
                typed = (
                    str(current.option_type or "").lower() in ("put", "call")
                    and str(current.underlying or "").strip()
                    and float(current.strike or 0) > 0
                )
                if not typed:
                    unsettled = True
            else:
                unsettled = True
        return fresh, unsettled

    def _apply_option_fill_locked(self, event, fill) -> None:
        """One confirmed option fill: the signed contract count moves by
        position_delta, cash by the service's x100 cash_delta. Caller holds
        self._lock. The next refresh_positions rebinds from broker truth.

        The map is rebuilt and rebound, never mutated in place: the same
        rebind contract refresh_positions documents, so a reader iterating the
        previous dict without the lock never sees it change size."""
        symbol = event.symbol
        updated = dict(self._option_positions)
        current = updated.get(symbol)
        new_qty = (current.qty if current is not None else 0) + int(
            fill.position_delta
        )
        # Fix wave round 2: journal the fill for a refresh in flight.
        self._option_fill_seq += 1
        self._option_fill_journal.append((
            self._option_fill_seq, symbol,
            int(current.qty) if current is not None else 0, int(new_qty)))
        if len(self._option_fill_journal) > _OPTION_FILL_JOURNAL_MAX:
            del self._option_fill_journal[:-_OPTION_FILL_JOURNAL_MAX]
        self._cash += float(fill.cash_delta)
        if new_qty == 0:
            updated.pop(symbol, None)
            self._option_positions = updated
            return
        if current is not None:
            updated[symbol] = replace(current, qty=new_qty)
            self._option_positions = updated
            return
        meta = self._option_contract_cache.get(symbol)
        if meta is None:
            # Fix wave FW1 follow-up: a fill on an option order WE placed
            # carries its intent's contract, so the row is born typed and the
            # map stays complete; the next refresh re-reads Alpaca's own meta.
            meta = _fill_contract_meta(symbol, fill)
        updated[symbol] = OptionPositionDTO(
            symbol=symbol,
            underlying=meta.underlying if meta else "",
            option_type=meta.option_type if meta else "",
            strike=meta.strike if meta else 0.0,
            expiry=meta.expiration if meta else "",
            qty=new_qty,
            avg_entry_price=float(fill.incremental_price),
            current_price=None,
            market_value=None,
            unrealized_pl=None,
            multiplier=100,
        )
        self._option_positions = updated
        if meta is None and new_qty < 0:
            # Fix wave FW-lo-I3: a short of unknown origin (no cached meta
            # and no intent meta on its fill) carries collateral nobody can
            # count. The map is incomplete until a refresh reads the meta,
            # which fails closed for new sell-to-opens, the duplicate-put
            # check and the 25% cap; a buy-to-close needs only the signed
            # quantity.
            self._option_positions_complete = False

    def get_option_activities(
        self,
        types=("OPASN", "OPEXP", "OPEXC"),
        after=None,
        *,
        page_size: int = 100,
        max_pages: int = 20,
    ) -> list[OptionActivityDTO]:
        """Assignment, expiry and exercise activities since ``after``.

        TradingClient has no activities method in alpaca-py 0.43.5; its
        RESTClient.get builds ``base + /v2 + path`` with the account's own
        credentials, which is exactly GET /v2/account/activities/{type}.
        Pages by ``page_token`` (the last row's id) and refuses to return a
        truncated history.
        """
        out: list[OptionActivityDTO] = []
        for kind in types:
            kind = str(kind).strip().upper()
            if kind not in ("OPASN", "OPEXP", "OPEXC"):
                raise ValueError(f"unsupported option activity type {kind!r}")
            token = None
            for _page in range(max(1, int(max_pages))):
                params = {"direction": "asc", "page_size": int(page_size)}
                if after:
                    params["after"] = str(after)
                if token:
                    params["page_token"] = token
                raw = self._client.get(f"/account/activities/{kind}", params)
                if not isinstance(raw, list):
                    # A 200 whose body is not a list is not "no activities";
                    # reading it as empty would lose an assignment.
                    raise BrokerError(
                        f"{kind} activities answered {type(raw).__name__}, "
                        "not a list"
                    )
                rows = raw
                for row in rows:
                    out.append(_option_activity_dto(kind, row))
                if len(rows) < int(page_size):
                    break
                token = str((rows[-1] or {}).get("id") or "")
                if not token:
                    break
            else:
                raise BrokerError(f"{kind} activities exceeded {max_pages} pages")
        out.sort(key=_activity_sort_key)
        return out

    def get_daily_bars(self, symbols, days) -> dict[str, list[dict]]:
        """Split- and dividend-adjusted SIP daily bars, oldest first, for a
        ``days`` CALENDAR-day lookback, 100 symbols per request. The window
        ends 16 minutes ago: SIP data newer than 15 minutes needs a paid
        subscription and the free tier answers everything older."""
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        wanted = sorted(
            {str(s).strip().upper() for s in (symbols or ()) if str(s).strip()}
        )
        out: dict[str, list[dict]] = {symbol: [] for symbol in wanted}
        if not wanted:
            return out
        client = self._rest_quote_data_client()
        if client is None:
            raise BrokerError("stock market-data client unavailable")
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=max(1, int(days)))
        end = now - timedelta(minutes=16)
        for index in range(0, len(wanted), 100):
            batch = wanted[index:index + 100]
            barset = client.get_stock_bars(
                StockBarsRequest(
                    symbol_or_symbols=batch,
                    timeframe=TimeFrame.Day,
                    start=start,
                    end=end,
                    adjustment=Adjustment.ALL,
                    feed=DataFeed.SIP,
                )
            )
            data = getattr(barset, "data", None) or {}
            for symbol in batch:
                rows = sorted(data.get(symbol) or (), key=_bar_time)
                out[symbol] = [
                    {
                        "t": bar.timestamp.isoformat(),
                        "o": float(bar.open),
                        "h": float(bar.high),
                        "l": float(bar.low),
                        "c": float(bar.close),
                        "v": float(bar.volume),
                    }
                    for bar in rows
                ]
        return out

    def get_latest_trades(self, symbols) -> dict[str, tuple[float, str]]:
        """IEX latest trade per symbol as (price, ISO timestamp)."""
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockLatestTradeRequest

        wanted = sorted(
            {str(s).strip().upper() for s in (symbols or ()) if str(s).strip()}
        )
        out: dict[str, tuple[float, str]] = {}
        if not wanted:
            return out
        client = self._rest_quote_data_client()
        if client is None:
            raise BrokerError("stock market-data client unavailable")
        for index in range(0, len(wanted), 100):
            batch = wanted[index:index + 100]
            raw = client.get_stock_latest_trade(
                StockLatestTradeRequest(symbol_or_symbols=batch, feed=DataFeed.IEX)
            ) or {}
            for symbol in batch:
                trade = raw.get(symbol)
                price = _as_positive_float(getattr(trade, "price", None))
                stamp = getattr(trade, "timestamp", None)
                if price is not None and hasattr(stamp, "isoformat"):
                    out[symbol] = (price, stamp.isoformat())
        return out

    @property
    def market_data_stream_enabled(self) -> bool:
        return self._market_data_stream_enabled

    def disable_market_data_stream(self) -> None:
        """Keep this instance off the login's market-data websocket for good.

        Alpaca allows ONE market-data websocket per login. f14-paper and
        slow2x-etf-paper share a login, and after every restart f14-paper
        connected first, so slow2x-etf-paper was refused with "connection
        limit exceeded" until an operator handed the stream over (2026-12-18).
        Live boot calls this when the instance's row sets
        market_data_stream=false. Marks then come from REST only: broker
        position marks on each refresh, and REST quotes for buy candidates
        (broker._ensure_live_candidate_marks).
        """
        self._market_data_stream_enabled = False
        mark_stream, self._mark_stream = self._mark_stream, None
        if mark_stream is not None:
            mark_stream.stop()

    def start_market_marks(self, symbols) -> dict:
        """Start the read-only quote/trade stream feeding typed marks."""

        if not self._market_data_stream_enabled:
            return {"subscribed": (), "overflow": ()}

        from alpaca_mark_stream import AlpacaMarkStream

        if self._mark_stream is None:
            self._mark_stream = AlpacaMarkStream(
                self._market_marks,
                api_key=self._api_key,
                api_secret=self._api_secret,
                feed=os.environ.get("ALPACA_DATA_FEED", "iex"),
            )
        self._mark_stream.set_symbols(symbols)
        self._mark_stream.start()
        return {
            "subscribed": tuple(sorted(self._mark_stream.subscribed_symbols())),
            "overflow": tuple(sorted(self._mark_stream.overflow_symbols())),
        }

    def stop_live_streams(self) -> None:
        """Stop market/order streams and drain the ordered event worker."""

        self._stop_stream = True
        mark_stream = self._mark_stream
        if mark_stream is not None:
            mark_stream.stop()
        stream = self._stream
        if stream is not None:
            for name in ("stop", "stop_ws"):
                stopper = getattr(stream, name, None)
                if callable(stopper):
                    try:
                        stopper()
                    except Exception:
                        pass
                    break
        thread = self._stream_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        executor = self._order_event_executor
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=False)
            self._order_event_executor = None

    def bind_order_event_sink(self, sink, *, account_id: str) -> None:
        """Bind the durable lifecycle sink used by the promoted Alpaca path.

        A single worker preserves stream order and keeps synchronous
        persistence/network I/O off alpaca-py's asyncio callback.
        """

        if not callable(sink):
            raise TypeError("order event sink must be callable")
        account_id = str(account_id or "").strip()
        if not account_id:
            raise ValueError("account_id is required for order event identity")
        self._order_event_sink = sink
        self._order_event_account_id = account_id
        if self._order_event_executor is None:
            self._order_event_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=1,
                thread_name_prefix=f"alpaca-events-{self._instance_id[:12]}",
            )

    def _normalized_trade_update(self, data: Any):
        """Convert one Alpaca payload to the shared immutable event shape."""

        from live_orders import BrokerOrderEvent, LifecycleState, OrderSide

        order = getattr(data, "order", None)
        if order is None:
            return None
        raw_event = str(getattr(data, "event", "") or "").lower()
        state = {
            "new": LifecycleState.ACKNOWLEDGED,
            "accepted": LifecycleState.ACKNOWLEDGED,
            "pending_new": LifecycleState.ACKNOWLEDGED,
            "partial_fill": LifecycleState.PARTIAL,
            "fill": LifecycleState.FILLED,
            "rejected": LifecycleState.REJECTED,
            "canceled": LifecycleState.CANCELED,
            "cancelled": LifecycleState.CANCELED,
            "expired": LifecycleState.EXPIRED,
            "done_for_day": LifecycleState.EXPIRED,
            # swing-port: a bracket's stop leg waits in "held"; a leg being
            # cancelled before a strategy sell passes through "pending_cancel".
            # Both are still working orders.
            "held": LifecycleState.ACKNOWLEDGED,
            "pending_cancel": LifecycleState.ACKNOWLEDGED,
        }.get(raw_event)
        if state is None:
            return None
        cid = str(getattr(order, "client_order_id", "") or "").strip()
        broker_order_id = str(getattr(order, "id", "") or "").strip() or None
        symbol = str(getattr(order, "symbol", "") or "").strip().upper()
        # alpaca-py hands back an OrderSide ENUM. `str(OrderSide.BUY)` is
        # "OrderSide.BUY", so lowering it yields "orderside.buy" and this
        # raised on every real fill (2026-09-16, alpaca-main: all three
        # legs logged "lifecycle dispatch failed closed" and the durable
        # record missed them). Read `.value` first, as the neighbouring
        # call sites already do.
        _raw_side = getattr(order, "side", "") or ""
        if not _raw_side:
            # swing-port: an mleg top level carries no side. It is not an
            # order this instance placed; dropping it beats raising inside
            # the stream callback.
            _raw_side = _side_from_position_intent(
                getattr(order, "position_intent", None)) or ""
            if not _raw_side:
                _alog(
                    "ALPACA",
                    f"stream {raw_event or '?'} event for order "
                    f"{getattr(order, 'client_order_id', '') or '?'} "
                    f"({getattr(order, 'id', '') or '?'}) carries no side "
                    "and no position intent; dropped",
                    "yellow",
                )
                return None
        side = OrderSide(
            str(getattr(_raw_side, "value", _raw_side)).lower())
        cumulative = Decimal(str(getattr(order, "filled_qty", 0) or 0))
        raw_average = getattr(order, "filled_avg_price", None)
        average = (
            Decimal(str(raw_average))
            if raw_average not in (None, "", 0, "0")
            else None
        )
        raw_fees = (
            getattr(order, "filled_fees", None)
            or getattr(order, "commission", None)
            or 0
        )
        fees = Decimal(str(raw_fees))
        occurred_at = (
            getattr(data, "timestamp", None)
            or getattr(order, "updated_at", None)
            or datetime.now(timezone.utc)
        )
        if not isinstance(occurred_at, datetime):
            occurred_at = datetime.now(timezone.utc)
        elif occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
        identity = "|".join(
            (
                cid,
                str(broker_order_id or ""),
                state.value,
                str(cumulative.normalize()),
                str(fees.normalize()),
            )
        )
        return BrokerOrderEvent(
            event_id=hashlib.sha256(identity.encode("utf-8")).hexdigest(),
            account_id=self._order_event_account_id,
            instance_id=self._instance_id,
            client_order_id=cid,
            broker_order_id=broker_order_id,
            symbol=symbol,
            side=side,
            state=state,
            cumulative_quantity=cumulative,
            cumulative_average_price=average,
            cumulative_fees=fees,
            occurred_at=occurred_at,
            reason=str(getattr(data, "message", "") or ""),
        )

    def apply_lifecycle_event(self, event, fill=None) -> None:
        """Update compatibility mirrors only after durable event application."""

        from live_orders import LifecycleState

        with self._lock:
            if event.state is LifecycleState.ACKNOWLEDGED:
                if event.broker_order_id:
                    self._wal.mark_submitted(
                        event.client_order_id, event.broker_order_id
                    )
            elif event.state is LifecycleState.PARTIAL:
                self._wal.mark_partial(
                    event.client_order_id,
                    float(event.cumulative_quantity),
                    (
                        float(event.cumulative_average_price)
                        if event.cumulative_average_price is not None
                        else None
                    ),
                )
            elif event.state is LifecycleState.FILLED:
                self._wal.mark_filled(
                    event.client_order_id,
                    float(event.cumulative_quantity),
                    (
                        float(event.cumulative_average_price)
                        if event.cumulative_average_price is not None
                        else None
                    ),
                )
            elif event.state is LifecycleState.REJECTED:
                self._wal.mark_rejected(
                    event.client_order_id, event.reason or "broker rejected"
                )
            elif event.state is LifecycleState.CANCELED:
                self._wal.mark_canceled(event.client_order_id)
            elif event.state is LifecycleState.EXPIRED:
                self._wal.mark_expired(event.client_order_id)

            # swing-port: an option fill moves the option map and cash only;
            # the long-only equity mirror and _trades never see a contract.
            _option_fill = (
                fill is not None
                and getattr(fill, "asset_class", "us_equity") == "us_option"
            )
            if _option_fill:
                self._apply_option_fill_locked(event, fill)
            if fill is not None and not _option_fill:
                symbol = event.symbol
                new_position = (
                    Decimal(str(self._positions.get(symbol, 0) or 0))
                    + fill.position_delta
                )
                if abs(new_position) < Decimal("0.000000001"):
                    self._positions.pop(symbol, None)
                else:
                    self._positions[symbol] = float(new_position)
                self._cash += float(fill.cash_delta)
                price = float(fill.incremental_price)
                if price > 0:
                    try:
                        self._market_marks.update(
                            MarketMark(
                                symbol=symbol,
                                price=price,
                                bid=None,
                                ask=None,
                                bid_size=None,
                                ask_size=None,
                                observed_at=event.occurred_at,
                                received_at=datetime.now(timezone.utc),
                                source=MarkSource.FILL,
                                feed="execution",
                                quality=MarkQuality.EXECUTION_ONLY,
                                session=classify_session(event.occurred_at),
                            )
                        )
                    except ValueError:
                        pass
                    newest = self._market_marks.get(symbol)
                    self._last_prices[symbol] = (
                        newest.price if newest is not None else price
                    )
                self._trades.append(
                    {
                        "timestamp": event.occurred_at,
                        "action": event.side.value,
                        "ticker": symbol,
                        "shares": float(fill.incremental_quantity),
                        "price": price,
                        "total": float(
                            fill.incremental_quantity * fill.incremental_price
                        ),
                        "fees": float(fill.incremental_fees),
                        "cash_after": self._cash,
                        "order_id": event.broker_order_id or "",
                        "client_order_id": event.client_order_id,
                    }
                )
            if event.state in (
                LifecycleState.CANCELED,
                LifecycleState.REJECTED,
                LifecycleState.EXPIRED,
            ):
                self._discard_orders_today(event.symbol, event.side.value)

    def _apply_legacy_trade_update(
        self,
        *,
        ev: str,
        cid: str,
        sym: str,
        filled_qty: float,
        filled_avg: Optional[float],
        side: str,
        order: Any,
        data: Any,
        now_utc: datetime,
    ) -> None:
        """Compatibility facade for tests/non-promotable legacy callers."""

        with self._lock:
            if ev == "fill":
                self._wal.mark_filled(cid, filled_qty, filled_avg)
                delta = filled_qty
                current = self._positions.get(sym, 0.0)
                new_pos = current + delta if "buy" in side else current - delta
                if abs(new_pos) < 1e-9:
                    self._positions.pop(sym, None)
                else:
                    self._positions[sym] = new_pos
                price = filled_avg or 0.0
                cash_delta = price * filled_qty
                if "buy" in side:
                    self._cash -= cash_delta
                else:
                    self._cash += cash_delta
                if price > 0:
                    try:
                        self._market_marks.update(
                            MarketMark(
                                symbol=sym,
                                price=price,
                                bid=None,
                                ask=None,
                                bid_size=None,
                                ask_size=None,
                                observed_at=now_utc,
                                received_at=now_utc,
                                source=MarkSource.FILL,
                                feed="execution",
                                quality=MarkQuality.EXECUTION_ONLY,
                                session=classify_session(now_utc),
                            )
                        )
                    except ValueError:
                        pass
                    newest = self._market_marks.get(sym)
                    self._last_prices[sym] = (
                        newest.price if newest is not None else price
                    )
                self._trades.append(
                    {
                        "timestamp": now_utc,
                        "action": "buy" if "buy" in side else "sell",
                        "ticker": sym,
                        "shares": filled_qty,
                        "price": price,
                        "total": cash_delta,
                        "cash_after": self._cash,
                        "order_id": str(getattr(order, "id", "") or ""),
                    }
                )
            elif ev == "partial_fill":
                self._wal.mark_partial(cid, filled_qty, filled_avg)
            elif ev == "rejected":
                self._wal.mark_rejected(
                    cid, str(getattr(data, "message", "rejected"))
                )
            elif ev == "canceled":
                self._wal.mark_canceled(cid)
            elif ev == "expired":
                self._wal.mark_expired(cid)

    async def _on_trade_update(self, data: Any) -> None:
        """Trade-updates callback.

        Runs inside alpaca-py's asyncio event loop. We MUST NOT call sync
        blocking REST methods here or the stream heartbeat dies. Instead:
        1. Update mirror state from the event payload directly (fast, pure).
        2. Offload any REST refresh to a thread executor if needed.
        """
        import asyncio

        now_utc = datetime.now(timezone.utc)
        with self._lock:
            self._last_heartbeat_utc = now_utc
            # Set connected=True on first real event (not pre-emptively in _run)
            self._trade_updates_connected = True
            # Q7 fix: signal _run watchdog to reset backoff on next reconnect
            self._stream_backoff_reset = True
        ev = str(getattr(data, "event", "")).lower()
        order = getattr(data, "order", None)
        if order is None:
            return

        cid = str(getattr(order, "client_order_id", "") or "")
        sym = str(getattr(order, "symbol", ""))
        filled_qty = float(getattr(order, "filled_qty", 0) or 0)
        filled_avg = float(getattr(order, "filled_avg_price", 0) or 0) or None
        _side_raw = getattr(order, "side", "")
        side = str(getattr(_side_raw, "value", _side_raw)).lower()

        # 2026-04-22 Fix 4.4: log EVERY trade_update terminal-state event so
        # operators see the full lifecycle: SUBMIT → ACCEPTED → FILLED (or
        # REJECTED / CANCELED). Fires BEFORE mirror-state updates so the log
        # accurately reflects what Alpaca said even if the mirror write fails.
        try:
            if ev in ("fill", "partial_fill", "rejected", "canceled", "expired"):
                _prefix = {
                    "fill": "Alpaca FILLED",
                    "partial_fill": "Alpaca PARTIAL-FILL",
                    "rejected": "Alpaca REJECTED (stream)",
                    "canceled": "Alpaca CANCELED",
                    "expired": "Alpaca EXPIRED",
                }[ev]
                _color = {
                    "fill": "green",
                    "partial_fill": "cyan",
                    "rejected": "red",
                    "canceled": "yellow",
                    "expired": "yellow",
                }[ev]
                _msg = (
                    f"{_prefix}: symbol={sym} side={side} "
                    f"qty={filled_qty} "
                    f"price={('$%.2f' % filled_avg) if filled_avg else '-'} "
                    f"order_id={str(getattr(order, 'id', '-'))[:24]} "
                    f"cid={cid[:24]}"
                )
                if ev == "rejected":
                    _msg += f" reason=\"{getattr(data, 'message', '')}\""
                _alog("BROKER", _msg, _color)
        except Exception:
            pass

        delegated = False
        if self._order_event_sink is not None:
            try:
                normalized = self._normalized_trade_update(data)
                if normalized is not None and self._order_event_executor is not None:
                    self._order_event_executor.submit(
                        self._order_event_sink, normalized
                    )
                    delegated = True
            except Exception as dispatch_error:
                _alog(
                    "BROKER",
                    f"Alpaca lifecycle dispatch failed closed: "
                    f"{type(dispatch_error).__name__}: {dispatch_error}",
                    "red",
                )
        else:
            self._apply_legacy_trade_update(
                ev=ev,
                cid=cid,
                sym=sym,
                filled_qty=filled_qty,
                filled_avg=filled_avg,
                side=side,
                order=order,
                data=data,
                now_utc=now_utc,
            )

        # Offload authoritative REST refresh to a thread so we don't block the
        # stream event loop. Best-effort; failures swallowed.
        if not delegated and ev in ("fill", "partial_fill"):
            try:
                loop = asyncio.get_running_loop()
                loop.run_in_executor(None, self._refresh_account_state)
            except Exception:
                pass

        # 2026-04-22 Discord live-alerts: wire the dead wrapper functions
        # from backend/live_alerts.py into the fill/reject paths. Offloaded
        # via run_in_executor because live_alerts._safe_enqueue opens a
        # RethinkDB connection synchronously — calling it directly from
        # this asyncio callback would block the alpaca-py WebSocket event
        # loop and kill the stream heartbeat (docstring at top of this
        # function warns about this).
        #
        # Uses cached function refs from __init__ so we avoid per-event
        # imports and an import failure is visible ONCE at startup rather
        # than silently swallowed every tick.
        try:
            if ev == "fill" and sym and side and self._alert_fill is not None:
                _fn_fill = self._alert_fill
                _inst = self._instance_id
                # 2026-04-22 Round 4 Fix 6: forward Alpaca broker order_id
                # so the Discord fill embed carries it next to client_order_id.
                _broker_oid = str(getattr(order, "id", "") or "")
                def _run_fill_alert(_sym=sym, _side=side, _qty=filled_qty, _avg=(filled_avg or 0.0), _cid=cid, _inst=_inst, _fn=_fn_fill, _boid=_broker_oid):
                    _fn(
                        instance_id=_inst,
                        symbol=_sym,
                        side=_side,
                        filled_qty=_qty,
                        filled_avg_price=_avg,
                        client_order_id=_cid,
                        broker_order_id=_boid,
                    )
                try:
                    loop = asyncio.get_running_loop()
                    loop.run_in_executor(None, _run_fill_alert)
                except Exception:
                    pass
            elif ev == "rejected" and sym and side and self._alert_reject is not None:
                _fn_reject = self._alert_reject
                _inst = self._instance_id
                _reason = str(getattr(data, "message", "rejected"))
                def _run_reject_alert(_sym=sym, _side=side, _reason=_reason, _cid=cid, _inst=_inst, _fn=_fn_reject):
                    _fn(
                        instance_id=_inst,
                        symbol=_sym,
                        side=_side,
                        reason_class="broker_reject",
                        reason_text=_reason,
                        client_order_id=_cid,
                    )
                try:
                    loop = asyncio.get_running_loop()
                    loop.run_in_executor(None, _run_reject_alert)
                except Exception:
                    pass
        except Exception:
            # Defensive — cached-ref failure shouldn't crash the stream.
            pass

    def _refresh_account_state(self) -> None:
        """REST refresh of positions + cash. Meant to be run off the event loop."""
        try:
            self.refresh_positions()
            self.refresh_cash()
        except Exception:
            pass

    def health_check(self) -> HealthStatus:
        errs: list[str] = []
        auth_fresh = True
        try:
            self._client.get_account()
        except Exception as e:
            auth_fresh = False
            errs.append(f"auth: {e}")
        return HealthStatus(
            auth_fresh=auth_fresh,
            trade_updates_connected=self._trade_updates_connected,
            last_heartbeat_utc=self._last_heartbeat_utc,
            errors=errs,
        )

    def _is_fractionable(self, symbol: str) -> Optional[bool]:
        """Return cached fractionable flag for symbol. Cache is populated
        by the submit_order's rejection handler (NOT by an upfront API
        call). Returns None on cache miss — caller treats as 'unknown'
        and submits optimistically.

        Negative cache TTL still applies: if a transient lookup once set
        None, future calls within 60s also return None without retrying.
        """
        sym = str(symbol or "").strip().upper()
        if not sym:
            return None
        cache = self._fractionable_cache
        now = time.time()
        if sym in cache:
            val, exp = cache[sym]
            if val is True or val is False:
                return val
            if now < exp:
                return None
        # Cache miss: do NOT pre-fetch via get_asset. Return None so caller
        # submits optimistically; the rejection handler will populate cache
        # on a real "not fractionable" response.
        return None

    # --- PortfolioEmulator compatibility shims ---

    def _order_style_for_now(
        self,
        price: float,
        side: str,
        now_utc: datetime,
        quantity: Optional[float] = None,
    ) -> dict:
        """Return order_type/limit_price/extended_hours appropriate for the
        current session. Alpaca rejects non-LIMIT-DAY orders in pre/post-market
        with 422, so outside RTH we auto-flip to marketable LIMIT + DAY +
        extended_hours=True. Buys get a small upward slippage buffer; sells get
        a downward buffer — both marketable against the last known price.

        2026-08-02: the returned style also carries ``quantity`` and ``defer``,
        because the extended-hours flip was only half the rule. Alpaca supports
        fractional quantities during regular hours only — a fractional
        ``extended_hours=True`` limit order is rejected outright. Every
        strategy quantity is fractional (cash / price, 8 decimal places), so
        outside RTH the adapter was building an order class the broker is
        guaranteed to refuse, and an exit attempted in that window could not
        execute at all. Whole shares are the only extended-hours-legal size, so
        floor to them; when flooring leaves nothing to trade there is no legal
        order to place and the caller must wait for the open, which ``defer``
        says explicitly instead of leaving a doomed POST to discover it.
        """

        try:
            from live_calendar import is_nyse_open
            _in_rth = bool(is_nyse_open(now_utc))
        except Exception:
            _in_rth = True  # fail-open to RTH semantics if the calendar fails
        if _in_rth:
            return {
                "order_type": "market",
                "limit_price": None,
                "extended_hours": False,
                "quantity": quantity,
                "defer": False,
            }
        # Extended hours: build a marketable limit.
        try:
            buffer_pct = float(os.environ.get("ALPACA_EXTENDED_HOURS_SLIPPAGE_PCT", "0.005"))
        except Exception:
            buffer_pct = 0.005
        if side == "buy":
            limit = round(float(price) * (1.0 + buffer_pct), 2)
        else:
            limit = round(float(price) * (1.0 - buffer_pct), 2)
        if limit <= 0:
            limit = round(float(price), 2)
        whole = quantity
        defer = False
        if quantity is not None:
            whole = float(int(float(quantity)))
            defer = whole < 1.0
        return {
            "order_type": "limit",
            "limit_price": limit,
            "extended_hours": True,
            "quantity": whole,
            "defer": defer,
        }

    def buy(
        self,
        ticker: str,
        shares: float,
        price: float,
        timestamp: Optional[datetime] = None,
    ) -> bool:
        if shares <= 0 or price <= 0:
            return False
        ts = timestamp or datetime.now(timezone.utc)
        cid = make_client_order_id(
            self._instance_id, ticker, ts.isoformat(), "buy", 0
        )
        # Crypto pairs (symbol contains "/") trade 24/7 and REJECT tif="day" and
        # extended_hours; use a plain market order with tif="gtc". Equities keep
        # the RTH/extended-hours auto-styling unchanged.
        if "/" in (ticker or ""):
            style = {"order_type": "market", "limit_price": None, "extended_hours": False}
            _tif = "gtc"
        else:
            style = self._order_style_for_now(price, "buy", ts, quantity=shares)
            _tif = "day"
            if style.get("defer"):
                _alog("BROKER",
                      f"SKIP buy {ticker} — {shares:.4f} share(s) is below one whole "
                      f"share and extended hours accepts whole shares only; "
                      f"deferring to the regular session",
                      "yellow")
                return False
            shares = float(style.get("quantity") or shares)
        try:
            self.submit_order(
                ticker, "buy", qty=shares, notional=None,
                order_type=style["order_type"],
                limit_price=style["limit_price"], tif=_tif,
                extended_hours=style["extended_hours"],
                client_order_id=cid,
            )
            return True
        except BrokerError:
            return False

    def sell(
        self,
        ticker: str,
        shares: float,
        price: float,
        timestamp: Optional[datetime] = None,
    ) -> bool:
        if shares <= 0 or price <= 0:
            return False
        # Crypto positions may be keyed WITHOUT the slash (Alpaca can return
        # 'BTCUSD' for a 'BTC/USD' order); look up both forms so exits match and
        # a held crypto position can always be sold/de-risked.
        current = self._positions.get(ticker)
        if current is None and "/" in (ticker or ""):
            current = self._positions.get(ticker.replace("/", ""))
        current = current if current is not None else 0.0
        if current < shares:
            shares = current
        if shares <= 0:
            return False
        ts = timestamp or datetime.now(timezone.utc)
        cid = make_client_order_id(
            self._instance_id, ticker, ts.isoformat(), "sell", 0
        )
        # Crypto pairs (symbol contains "/") trade 24/7 and REJECT tif="day" and
        # extended_hours; use a plain market order with tif="gtc". Equities keep
        # the RTH/extended-hours auto-styling unchanged.
        if "/" in (ticker or ""):
            style = {"order_type": "market", "limit_price": None, "extended_hours": False}
            _tif = "gtc"
        else:
            style = self._order_style_for_now(price, "sell", ts, quantity=shares)
            _tif = "day"
            if style.get("defer"):
                # Deliberately not a silent skip: this is an exit that did not
                # go out, and the operator has to be able to see it queued for
                # the open rather than assume the position was closed.
                _alog("BROKER",
                      f"DEFER sell {ticker} — {shares:.4f} share(s) is below one "
                      f"whole share and extended hours accepts whole shares only; "
                      f"the exit retries in the regular session",
                      "yellow")
                return False
            shares = float(style.get("quantity") or shares)
        try:
            self.submit_order(
                ticker, "sell", qty=shares, notional=None,
                order_type=style["order_type"],
                limit_price=style["limit_price"], tif=_tif,
                extended_hours=style["extended_hours"],
                client_order_id=cid,
            )
            return True
        except BrokerError:
            return False

    def execute_signal(
        self,
        ticker: str,
        signal: int,
        price: float,
        timestamp: Optional[datetime] = None,
        cash_per_trade: float = 1000.0,
        sell_fraction: float = 1.0,
    ) -> bool:
        # 2026-04-22 Fix M2: normalize ticker to match _positions dict keys
        # (Alpaca returns uppercase, but callers may pass lowercase).
        # Prevents a spurious "SKIP SELL aapl — no position held" when AAPL
        # IS held.
        ticker = str(ticker or "").strip().upper()
        if price is None or price <= 0:
            return False
        if signal == 1:
            amount = min(cash_per_trade, self._cash)
            if amount <= 0:
                return False
            shares = amount / price
            return self.buy(ticker, shares, price, timestamp=timestamp)
        if signal == -1:
            total = self._positions.get(ticker, 0.0)
            if total <= 0:
                # 2026-04-22 Round 4 Fix 5: differentiate "cache stale"
                # from "position truly 0". When a REST flake preserved
                # a prior snapshot and this ticker wasn't in it, we STILL
                # show 0 here — but the operator needs to see that we're
                # serving stale data, not silently dropping a valid SELL.
                _stale_since = self._positions_stale_since
                if _stale_since is not None:
                    _alog(
                        "BROKER",
                        f"SKIP SELL {ticker} — cache stale for {time.time() - _stale_since:.0f}s, "
                        f"cannot determine quantity (signal dropped)",
                        "red",
                    )
                else:
                    # 2026-04-22 Fix 3: log the silent drop. Strategy can emit
                    # sell signals for tickers the account doesn't own; operators
                    # need to see this in logs rather than silent no-op.
                    _alog(
                        "BROKER",
                        f"SKIP SELL {ticker} — no position held (signal dropped)",
                        "yellow",
                    )
                return False
            frac = max(0.0, min(1.0, float(sell_fraction)))
            shares = total * frac if frac < 1.0 else total
            return self.sell(ticker, shares, price, timestamp=timestamp) if shares > 0 else False
        return False

    def get_positions(self) -> dict[str, float]:
        return copy.copy(self._positions)

    def get_positions_value(self, prices: dict[str, float]) -> float:
        """Marked value of the book, falling back to the last known price.

        2026-08-03 adversarial sweep: this used to DROP any holding absent from
        `prices`, so an unpriced name vanished from live NAV entirely. The
        emulator does not do that -- d6faf1a made it carry a held position at
        its last known price -- so live and backtest disagreed about NAV for the
        same book, and every NAV-derived rule inherited the disagreement.

        It matters most for the index core, whose satellite is computed as a NAV
        RESIDUAL (nav - cash - core - hedge). Losing a name from NAV inflates
        the core's target by that name's full weight, so the core BUYS into a
        book that is already fully invested -- the one arithmetic error in that
        design that spends real money. Reachable whenever the bounded EPPI
        refresh times out (30s) and falls back to cached prices.

        `_last_prices` is the same cache the order path already trusts for
        marking, so this introduces no new source of truth. A name with neither
        a fresh price nor a cached one still contributes 0 -- there is nothing
        honest to value it at -- but that is now the rare case rather than every
        symbol the tick happened to miss.
        """
        v = 0.0
        for t, q in self._positions.items():
            p = (prices or {}).get(t)
            if p is None:
                p = (self._last_prices or {}).get(str(t).upper())
            if p is None:
                continue
            try:
                pf = float(p)
            except (TypeError, ValueError):
                continue
            if pf > 0:
                v += q * pf
        return v

    def get_portfolio_value(self, prices: dict[str, float]) -> float:
        return self._cash + self.get_positions_value(prices)

    def get_trade_history(self) -> list[dict]:
        return list(self._trades)

    def get_portfolio_history(self) -> list[dict]:
        return list(self._portfolio_snapshots)

    def get_cash(self) -> float:
        return self._cash

    def get_available_cash(self, reserved: float = 0.0) -> float:
        return max(0.0, self._cash - float(reserved))

    def get_initial_value(self) -> float:
        return self._initial_value

    def save_portfolio_snapshot(
        self,
        prices: dict[str, float],
        timestamp: Optional[datetime] = None,
    ) -> None:
        value = self.get_portfolio_value(prices)
        if prices:
            # Task 4: snapshot prices come from the live price-resolution
            # pipeline (REST). Record them as timestamped REST_QUOTE marks so
            # the book stays current; the mirror follows the newest mark.
            _ts = timestamp if isinstance(timestamp, datetime) and timestamp.tzinfo else datetime.now(timezone.utc)
            _session = classify_session(_ts)
            for _sym, _px in prices.items():
                try:
                    _pxf = float(_px or 0.0)
                except (TypeError, ValueError):
                    continue
                if _pxf <= 0:
                    continue
                try:
                    self._market_marks.update(MarketMark(
                        symbol=str(_sym), price=_pxf, bid=None, ask=None,
                        bid_size=None, ask_size=None,
                        observed_at=_ts, received_at=_ts,
                        source=MarkSource.REST_QUOTE, feed="rest",
                        quality=MarkQuality.SINGLE_EXCHANGE,
                        session=_session,
                    ))
                except ValueError:
                    continue
                _newest = self._market_marks.get(str(_sym))
                if _newest is not None:
                    self._last_prices[str(_sym).upper()] = _newest.price
        self._portfolio_snapshots.append({
            "timestamp": timestamp,
            "value": value,
            "cash": self._cash,
            "positions_snapshot": copy.copy(self._positions),
            "prices": copy.copy(prices) if prices else {},
        })

    def print_portfolio(self, prices: dict[str, float], logger: Any = None) -> None:
        from portfolio_emulator import PortfolioEmulator
        pe = PortfolioEmulator(initial_cash=self._initial_value)
        pe._cash = self._cash
        pe._positions = copy.copy(self._positions)
        pe._trades = list(self._trades)
        pe._portfolio_snapshots = list(self._portfolio_snapshots)
        pe.print_portfolio(prices, logger=logger)

    # --- Restart reconciliation helper ---

    #: An `intent` row this old that the broker has never heard of will never
    #: become an order: the process died between the WAL write and the API
    #: call. `get_order_by_client_id` RAISES on a transient failure and returns
    #: None only for a genuine 404, so "not found" here is authoritative. Left
    #: open, such a row is reported missing on every later reconcile and the
    #: cycle reads unhealthy forever. A day is well past any Alpaca day order.
    STALE_INTENT_RETIREMENT_HOURS = 24.0

    def _intent_age_hours(self, rec) -> Optional[float]:
        """Hours since the WAL row was written, or None when unreadable."""
        raw = getattr(rec, "created_at_utc", None)
        if not raw:
            return None
        try:
            stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - stamp).total_seconds() / 3600.0

    def reconcile_wal_with_broker(self) -> dict[str, str]:
        """For each non-terminal WAL row, query broker for current state.

        Returns a map of client_order_id -> resolution string, for logging.
        Does NOT resubmit - that decision belongs to the caller (broker.py).

        2026-04-22 Fix 1: for terminal-negative resolutions (rejected /
        canceled / expired), also discard the (symbol, side) entry from
        `_orders_today` so Fix-B doesn't permanently skip a symbol whose
        only same-day order was rejected. Mirrors the stream-handler
        cleanup at `_on_trade_update`. Takes `self._lock` to match that
        path's concurrency discipline.

        2026-09-11 E6: the loop is PER ROW. `get_order_by_client_id` raises on
        a transient broker failure — deliberately, so a 5xx is never mistaken
        for "not at broker" — and one raising row used to abort the whole pass,
        throwing away the resolutions already computed for the rows before it.
        This runs at boot and decides whether the account can sell. A row that
        cannot be resolved is now reported, left open, and the pass continues.
        """
        resolutions: dict[str, str] = {}
        for rec in self._wal.list_open():
            cid = rec.client_order_id
            try:
                ref = self.get_order_by_client_id(cid)
            except Exception as exc:
                resolutions[cid] = f"unresolved_{type(exc).__name__}"
                _alog("BROKER",
                      f"WAL reconcile: {cid} ({rec.symbol} {rec.side}) could "
                      f"NOT be resolved — {type(exc).__name__}: {exc}. Left "
                      "open for the next pass; the rest of the WAL is still "
                      "reconciled.", "red")
                continue
            try:
                if ref is None:
                    age = self._intent_age_hours(rec)
                    if (rec.state == "intent" and age is not None
                            and age >= self.STALE_INTENT_RETIREMENT_HOURS):
                        # E4: never submitted, and now unsubmittable.
                        self._wal.mark_expired(cid)
                        resolutions[cid] = "retired_stale_intent"
                        _alog("BROKER",
                              f"WAL reconcile: retiring {cid} ({rec.symbol} "
                              f"{rec.side}) — an intent written {age:.0f}h ago "
                              "that the broker has never seen. The order was "
                              "never placed; it is not pending.", "red")
                        self._discard_orders_today(
                            str(rec.symbol or "").upper(),
                            str(rec.side or "").lower())
                    else:
                        resolutions[cid] = "not_found_at_broker"
                    continue
                status = ref.status.lower()
                _sym = str(getattr(ref, "symbol", "") or "").upper()
                _side = str(getattr(ref, "side", "") or "").lower()
                if status in {"filled"}:
                    self._wal.mark_filled(cid, ref.filled_qty, ref.filled_avg_price)
                    resolutions[cid] = "already_filled"
                elif status in {"canceled", "cancelled"}:
                    self._wal.mark_canceled(cid)
                    resolutions[cid] = "already_canceled"
                    self._discard_orders_today(_sym, _side)
                elif status in {"rejected"}:
                    self._wal.mark_rejected(cid, "rejected_per_broker")
                    resolutions[cid] = "already_rejected"
                    self._discard_orders_today(_sym, _side)
                elif status in {"expired", "done_for_day"}:
                    self._wal.mark_expired(cid)
                    resolutions[cid] = f"already_{status}"
                    self._discard_orders_today(_sym, _side)
                elif status in {"partially_filled"}:
                    self._wal.mark_partial(cid, ref.filled_qty, ref.filled_avg_price)
                    resolutions[cid] = "partially_filled_continuing"
                else:
                    self._wal.mark_submitted(cid, ref.broker_order_id)
                    resolutions[cid] = f"still_open_{status}"
            except Exception as exc:
                resolutions[cid] = f"unresolved_{type(exc).__name__}"
                _alog("BROKER",
                      f"WAL reconcile: {cid} resolved to a broker state this "
                      f"adapter could not record — {type(exc).__name__}: "
                      f"{exc}. Left open for the next pass.", "red")
        return resolutions

    def _discard_orders_today(self, symbol: str, side: str) -> None:
        """Helper: remove (symbol, side) from the Fix-B cache under the
        adapter lock. No-op when inputs are empty."""
        if not symbol or side not in ("buy", "sell"):
            return
        try:
            with self._lock:
                bucket = self._orders_today.get(symbol)
                if bucket is not None:
                    bucket.discard(side)
                    if not bucket:
                        self._orders_today.pop(symbol, None)
        except Exception:
            pass


#: Fix wave round 2: how many option fills the adapter remembers for a
#: refresh in flight (far more than can land during one GET).
_OPTION_FILL_JOURNAL_MAX = 256

#: Order states in which a cancel is confirmed and nothing more can fill.
_CANCEL_CONFIRMED_STATES = frozenset(
    {"canceled", "cancelled", "expired", "rejected", "done_for_day"}
)


def _enum_value(value) -> Optional[str]:
    """An alpaca-py enum or a plain string as lower-case text; None if empty."""
    text = str(getattr(value, "value", value) or "").strip().lower()
    return text or None


def _side_from_position_intent(value) -> Optional[str]:
    """buy_*/sell_* position intents imply the side of an order that has none."""
    text = _enum_value(value) or ""
    if text.startswith("buy_"):
        return "buy"
    if text.startswith("sell_"):
        return "sell"
    return None


def _checked_bracket_order(
    *, symbol, side, qty, notional, order_type, tif, extended_hours,
    take_profit, stop_loss,
) -> int:
    """The one bracket shape IntelliStock sends (spec section 6.1): a BUY
    market parent, whole shares, day or GTC, regular hours, both leg prices
    with the stop below the target. Anything else is refused before the WAL
    row exists."""
    def refuse(why: str):
        raise BrokerPreflightBlocked(
            f"{symbol} bracket refused before submission: {why}"
        )

    if str(side).strip().lower() != "buy":
        refuse("only BUY-entry brackets are supported")
    if notional is not None or qty is None:
        refuse("a bracket needs a whole-share qty, not a notional")
    if float(qty) != int(float(qty)) or int(float(qty)) < 1:
        refuse(f"qty={qty} is not a whole number of shares >= 1")
    if str(order_type).strip().lower() != "market":
        refuse("the parent must be a market order")
    if str(tif).strip().lower() not in ("day", "gtc"):
        refuse(f"tif={tif} (bracket legs need day or gtc)")
    if extended_hours:
        refuse("brackets are regular-hours orders")
    if take_profit is None or stop_loss is None:
        refuse("take_profit and stop_loss are both required")
    if not 0 < float(stop_loss) < float(take_profit):
        refuse(f"stop_loss={stop_loss} must be below take_profit={take_profit}")
    return int(float(qty))


def _as_float(value) -> Optional[float]:
    """Float, or None for anything unusable. Negatives stay (short values)."""
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _is_us_option_position(raw) -> bool:
    return _enum_value(getattr(raw, "asset_class", None)) == "us_option"


def _checked_option_order(
    *, symbol, side, qty, notional, order_type, limit_price, tif,
    extended_hours, position_intent,
) -> int:
    """Whole contracts, regular hours, a position_intent that agrees with the
    side, a market or priced limit order (spec section 6.1)."""
    def refuse(why: str):
        raise BrokerPreflightBlocked(
            f"{symbol} option order refused before submission: {why}"
        )

    intent = str(position_intent or "").strip().lower()
    expected = {
        "buy_to_open": "buy",
        "buy_to_close": "buy",
        "sell_to_open": "sell",
        "sell_to_close": "sell",
    }.get(intent)
    if expected is None:
        refuse(f"position_intent={position_intent!r}")
    if str(side).strip().lower() != expected:
        refuse(f"side={side} contradicts position_intent={intent}")
    if notional is not None or qty is None:
        refuse("options trade whole contracts, not a notional")
    if float(qty) != int(float(qty)) or int(float(qty)) < 1:
        refuse(f"qty={qty} is not a whole number of contracts >= 1")
    if extended_hours:
        refuse("options trade in regular hours only")
    if str(tif).strip().lower() not in ("day", "gtc"):
        refuse(f"tif={tif}")
    kind = str(order_type).strip().lower()
    if kind not in ("market", "limit"):
        refuse(f"order_type={order_type}")
    if kind == "limit" and (limit_price is None or float(limit_price) <= 0):
        refuse("a limit order needs limit_price > 0")
    return int(float(qty))


#: Fix wave FW1 item 8 (live-orders review M-2): Alpaca's own refusal of an
#: option order the account may not place -- its 403 code 40310000 (which the
#: equity path reads as "not fractionable"), or a message that says the
#: account is not eligible / approved / enabled / permitted, or names its
#: options (trading) level. The word "option" alone is not one: a 5xx or a
#: validation error that names the contract kept its own type.
_OPTIONS_REFUSAL = re.compile(
    r"40310000"
    r"|\bnot (?:eligible|approved|enabled|permitted|authorized|allowed)\b"
    r"|\boptions? trading (?:is )?not\b"
    r"|\boptions? (?:trading )?level\b"
)


def _option_order_error(exc, parsed, *, answered: bool):
    """Alpaca's answer to an option order the account may not place.

    Only an HTTP answer is a refusal. A transport failure (no response) is
    returned unchanged so it stays ambiguous, even when its text mentions
    an option. A server error (5xx) is never read as a permissions answer,
    and neither is an answer that merely names the contract."""
    if not answered:
        return parsed
    if isinstance(parsed, (InsufficientBuyingPower, BrokerRateLimited)):
        return parsed
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(parsed, "http_status", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if status is not None and status >= 500:
        return parsed
    message = str(exc).lower()
    if isinstance(parsed, FractionalNotAllowed) or _OPTIONS_REFUSAL.search(message):
        return OptionsNotPermitted(str(exc))
    return parsed


def _fill_contract_meta(symbol, fill) -> Optional[OptionContractDTO]:
    """The contract a ConfirmedFill carries from our own option intent (FW1
    follow-up), as the contract DTO the option map reads; None unless it
    names an underlying, a put or call, a strike above zero and an expiry."""
    underlying = str(getattr(fill, "underlying", None) or "").strip().upper()
    option_type = str(getattr(fill, "option_type", None) or "").strip().lower()
    expiry = str(getattr(fill, "expiry", None) or "").strip()
    try:
        strike = float(getattr(fill, "strike", None) or 0)
    except (TypeError, ValueError):
        strike = 0.0
    if not underlying or option_type not in ("put", "call") or not strike > 0 or not expiry:
        return None
    return OptionContractDTO(
        symbol=str(symbol).strip().upper(), underlying=underlying,
        option_type=option_type, strike=strike, expiration=expiry,
        open_interest=None, close_price=None)


def _option_contract_dto(raw) -> OptionContractDTO:
    """One alpaca-py OptionContract as the adapter DTO (spec section 9 fix
    10: contract fields come from Alpaca, never from parsing the OCC symbol)."""
    expiration = getattr(raw, "expiration_date", None)
    open_interest = getattr(raw, "open_interest", None)
    close_price = getattr(raw, "close_price", None)
    return OptionContractDTO(
        symbol=str(raw.symbol).strip().upper(),
        underlying=str(getattr(raw, "underlying_symbol", "") or "").strip().upper(),
        option_type=_enum_value(getattr(raw, "type", None)) or "",
        strike=float(raw.strike_price),
        expiration=(
            expiration.isoformat()
            if hasattr(expiration, "isoformat")
            else str(expiration or "")
        ),
        open_interest=(
            int(float(open_interest)) if open_interest not in (None, "") else None
        ),
        close_price=float(close_price) if close_price not in (None, "") else None,
    )


def _option_snapshot_dto(symbol: str, raw) -> OptionSnapshotDTO:
    quote = getattr(raw, "latest_quote", None)
    trade = getattr(raw, "latest_trade", None)
    greeks = getattr(raw, "greeks", None)
    stamp = getattr(quote, "timestamp", None) or getattr(trade, "timestamp", None)

    def greek(name):
        value = getattr(greeks, name, None) if greeks is not None else None
        return float(value) if value is not None else None

    iv = getattr(raw, "implied_volatility", None)
    return OptionSnapshotDTO(
        symbol=symbol,
        bid=_as_positive_float(getattr(quote, "bid_price", None)),
        ask=_as_positive_float(getattr(quote, "ask_price", None)),
        last=_as_positive_float(getattr(trade, "price", None)),
        iv=float(iv) if iv is not None else None,
        delta=greek("delta"),
        gamma=greek("gamma"),
        theta=greek("theta"),
        vega=greek("vega"),
        quote_ts=stamp.isoformat() if hasattr(stamp, "isoformat") else None,
    )


def _option_activity_dto(kind: str, row) -> OptionActivityDTO:
    row = dict(row or {})
    price = row.get("price", row.get("per_share_amount"))
    return OptionActivityDTO(
        id=str(row.get("id") or ""),
        activity_type=str(row.get("activity_type") or kind).strip().upper(),
        symbol=str(row.get("symbol") or "").strip().upper(),
        qty=float(row.get("qty") or 0),
        date=str(row.get("date") or row.get("transaction_time") or ""),
        price=float(price) if price not in (None, "") else None,
    )


def _activity_sort_key(activity: OptionActivityDTO):
    return (activity.date, activity.id)


def _bar_time(bar):
    return bar.timestamp


def _as_positive_float(value):
    """Float, or None for anything unusable or non-positive.

    Zero and negative sides are routine on IEX (an empty book), so they are
    normalised to None rather than allowed to poison a mid-price.
    """
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None
