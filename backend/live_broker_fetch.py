"""Direct broker fetch for the Live Trading API endpoint.

Bypasses the LiveState row by querying Alpaca directly so the UI
keeps showing fresh equity / positions / portfolio_history when the instance
container is stalled. Public API: ``fetch_broker_live_state(conn, instance_id)``.
TradingClient is cached per-instance and recycled on credential-hash changes;
portfolio_history is cached for ``_PORTFOLIO_HISTORY_TTL_SEC`` seconds.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

import requests

from db import store
from secret_store import decrypt
from stock_credential_boundary import (
    StockCredentialError,
    is_equity_stock_instance,
    linked_alpaca_brokerage_id,
    resolve_linked_alpaca_credentials,
)


_DB_NAME = "IntelliStock"
_PORTFOLIO_HISTORY_TTL_SEC = float(os.environ.get("LIVE_BROKER_PH_TTL_SEC", "60"))
_MAX_RECENT_TRADES = int(os.environ.get("LIVE_STATE_MAX_RECENT_TRADES", "100"))
_MAX_PORTFOLIO_HISTORY = int(os.environ.get("LIVE_STATE_MAX_PORTFOLIO_HISTORY", "500"))
_HTTP_TIMEOUT_SEC = float(os.environ.get("LIVE_BROKER_HTTP_TIMEOUT_SEC", "10"))

_instance_locks: dict[str, threading.RLock] = {}
_instance_locks_guard = threading.Lock()
_client_cache: dict[tuple[str, str], dict] = {}
_ph_cache: dict[str, dict] = {}

_ALPACA_LIVE_BASE = "https://api.alpaca.markets"
_ALPACA_PAPER_BASE = "https://paper-api.alpaca.markets"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _instance_lock(instance_id: str) -> threading.RLock:
    with _instance_locks_guard:
        lk = _instance_locks.get(instance_id)
        if lk is None:
            lk = threading.RLock()
            _instance_locks[instance_id] = lk
        return lk


def _hash_creds(*parts: Optional[str]) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update((p or "").encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


class _StoreHandle:
    """Truthy stand-in for the old driver connection (R26)."""

    def close(self, *_a, **_k):
        return None


def _open_db_conn():
    """Return ``(store_handle, conn)``, keeping the original 2-tuple shape.

    The handle is the real ``db.store`` module in production; the reads below
    go through it rather than through the module global so this stays the
    single injection seam the tests monkeypatch. ``conn`` is inert -- the store
    takes its own pooled connection -- but the caller's ``finally: conn.close()``
    still runs against it.
    """
    return store, _StoreHandle()


def _load_credentials(instance_id: str) -> dict:
    """Load broker credentials for this instance from the store.

    Returns a dict with ``error`` (None on success) plus broker-specific fields.
    Mirrors broker._load_live_credentials_from_db without importing broker.py.
    """
    out: dict[str, Any] = {"error": None, "broker_type": "alpaca", "paper": True, "brokerage_id": None}
    try:
        rdb, conn = _open_db_conn()
    except Exception as e:
        out["error"] = f"db_connect_failed: {type(e).__name__}: {e}"
        return out
    try:
        try:
            inst = rdb.get("Instances", str(instance_id))
        except Exception as e:
            out["error"] = f"instance_lookup_failed: {type(e).__name__}: {e}"
            return out
        if not inst:
            out["error"] = "instance_not_found"
            return out
        if is_equity_stock_instance(inst):
            out["broker_type"] = "alpaca"
            try:
                brokerage_id = linked_alpaca_brokerage_id(inst, data=False)
            except StockCredentialError:
                out["error"] = "stock_exact_alpaca_link_required"
                return out
            out["brokerage_id"] = brokerage_id
            try:
                brokerage = rdb.get("BrokerageAccounts", brokerage_id)
            except Exception as exc:
                out["error"] = (
                    "brokerage_lookup_failed: "
                    f"{type(exc).__name__}"
                )
                return out
            try:
                creds = resolve_linked_alpaca_credentials(
                    inst,
                    brokerage,
                    data=False,
                )
            except StockCredentialError:
                out["error"] = "stock_alpaca_credentials_invalid"
                return out
            out["paper"] = creds.paper
            out["key"] = creds.key
            out["secret"] = creds.secret
            return out

        # Compatibility path below is intentionally limited to non-equity
        # instances.  Stock instances never use instance-level credentials.
        brokerage_id = inst.get("brokerage_id") or None
        broker_type = (inst.get("broker_type") or "alpaca").strip().lower()
        paper_field = inst.get("alpaca_paper")
        out["brokerage_id"] = brokerage_id
        out["broker_type"] = broker_type
        out["paper"] = True if paper_field is None else bool(paper_field)
        if not brokerage_id:
            # Legacy instance-level credentials fallback (mirrors broker.py:348-356).
            try:
                k = decrypt(inst.get("key")) or None
                s = decrypt(inst.get("secret")) or None
            except Exception as e:
                out["error"] = f"legacy_creds_decrypt_failed: {type(e).__name__}: {e}"
                return out
            if k and s:
                out["key"] = k
                out["secret"] = s
                return out
            out["error"] = "no_brokerage_linked_and_no_legacy_creds"
            return out
        try:
            b = rdb.get("BrokerageAccounts", brokerage_id)
        except Exception as e:
            out["error"] = f"brokerage_lookup_failed: {type(e).__name__}: {e}"
            return out
        if not b:
            out["error"] = "brokerage_account_missing"
            return out
        broker_type = (b.get("brokerage_type") or broker_type or "alpaca").strip().lower()
        out["broker_type"] = broker_type
        b_paper = b.get("alpaca_paper")
        if b_paper is not None:
            out["paper"] = bool(b_paper)
        if broker_type == "alpaca":
            try:
                k = decrypt(b.get("alpaca_key")) or None
                s = decrypt(b.get("alpaca_secret")) or None
            except Exception as e:
                out["error"] = f"creds_decrypt_failed: {type(e).__name__}: {e}"
                return out
            if not k or not s:
                out["error"] = "alpaca_creds_missing"
                return out
            out["key"] = k
            out["secret"] = s
            return out
        out["error"] = f"unsupported_broker_type: {broker_type}"
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ── Alpaca ──────────────────────────────────────────────────────────────────

def _get_alpaca_client(instance_id: str, creds: dict):
    """Return cached TradingClient, rebuilding on credential rotation."""
    from alpaca.trading.client import TradingClient
    cache_key = (instance_id, "alpaca")
    cred_hash = _hash_creds(creds.get("key"), creds.get("secret"), str(creds.get("paper")))
    entry = _client_cache.get(cache_key)
    if entry and entry.get("cred_hash") == cred_hash:
        return entry["client"]
    client = TradingClient(api_key=creds["key"], secret_key=creds["secret"], paper=bool(creds.get("paper", True)))
    _client_cache[cache_key] = {"client": client, "cred_hash": cred_hash}
    return client


def resolve_inception(ph):
    """Resolve inception value from portfolio history.

    Returns ``(initial_value, history_unavailable)``. An empty/unusable
    history returns ``(None, True)`` — NEVER current equity, which would
    display total P&L as a false zero (benchmark-alpha root cause #10)."""
    try:
        if ph and ph[0].get("value") is not None:
            return float(ph[0]["value"]), False
    except (TypeError, ValueError, KeyError, IndexError):
        pass
    return None, True


def _alpaca_portfolio_history(creds: dict) -> list[dict]:
    """Fetch /v2/account/portfolio/history (1M / 15Min) and map to the
    {ts, value} shape the UI consumes."""
    base = _ALPACA_PAPER_BASE if creds.get("paper", True) else _ALPACA_LIVE_BASE
    headers = {"APCA-API-KEY-ID": creds["key"], "APCA-API-SECRET-KEY": creds["secret"]}
    params = {"period": "1M", "timeframe": "15Min", "extended_hours": "true"}
    resp = requests.get(f"{base}/v2/account/portfolio/history", headers=headers, params=params, timeout=_HTTP_TIMEOUT_SEC)
    resp.raise_for_status()
    body = resp.json() or {}
    out: list[dict] = []
    for ts, eq in zip(body.get("timestamp") or [], body.get("equity") or []):
        if eq is None:
            continue
        try:
            iso = datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
            out.append({"ts": iso, "value": float(eq)})
        except Exception:
            continue
    return out[-_MAX_PORTFOLIO_HISTORY:]


def _alpaca_recent_trades(client, limit: int = 50) -> list[dict]:
    """Fetch most recent closed orders, map filled ones to LiveState shape."""
    try:
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        req = GetOrdersRequest(status=QueryOrderStatus.CLOSED, limit=int(limit))
        orders = client.get_orders(filter=req) or []
    except Exception:
        return []
    out: list[dict] = []
    for o in orders:
        try:
            status = str(getattr(o.status, "value", o.status) or "").lower()
            if status != "filled":
                continue
            side = str(getattr(o.side, "value", o.side) or "").lower()
            ts = getattr(o, "filled_at", None) or getattr(o, "submitted_at", None)
            if hasattr(ts, "isoformat"):
                ts = ts.isoformat()
            out.append({
                "ts": ts,
                "symbol": str(getattr(o, "symbol", "") or "").upper() or None,
                "side": "buy" if side == "buy" else "sell",
                "qty": float(getattr(o, "filled_qty", 0.0) or 0.0),
                "price": float(getattr(o, "filled_avg_price", 0.0) or 0.0),
                "order_id": str(getattr(o, "id", "") or "") or None,
                "asset_class": _enum_text(getattr(o, "asset_class", None), "us_equity"),
            })
        except Exception:
            continue
    return out[:_MAX_RECENT_TRADES]


#: swing-port: contract fields per OCC symbol, cached for the process.
_OPTION_META_CACHE: dict[str, dict] = {}


class _PositionsUnavailable(Exception):
    """Alpaca's positions could not be read. Never served as an empty book:
    the wheel page would read an outage as "no open puts" (plan B G8a
    re-review)."""


def _num_or_none(value) -> Optional[float]:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _enum_text(value, default: str = "") -> str:
    text = str(getattr(value, "value", value) or "").strip().lower()
    return text or default


def _option_meta(client, symbol: str) -> dict:
    """Contract fields for one OCC symbol from Alpaca (spec section 9 fix 10),
    cached for the process; {} when the lookup fails."""
    if symbol in _OPTION_META_CACHE:
        return _OPTION_META_CACHE[symbol]
    try:
        contract = client.get_option_contract(symbol)
    except Exception:
        return {}
    expiration = getattr(contract, "expiration_date", None)
    meta = {
        "underlying": str(getattr(contract, "underlying_symbol", "") or "").upper() or None,
        # Ruling F4 (A-live pre-flight): put/call from the contract fields.
        "option_type": _enum_text(getattr(contract, "type", None)) or None,
        "strike": _num_or_none(getattr(contract, "strike_price", None)),
        "expiry": (expiration.isoformat() if hasattr(expiration, "isoformat")
                   else (str(expiration) if expiration else None)),
    }
    if meta["underlying"]:
        _OPTION_META_CACHE[symbol] = meta
    return meta


def _alpaca_position_payload(client, p) -> dict:
    """One live-state position row (interfaces doc section 9 item 4).

    P&L is Alpaca's own unrealized_pl / unrealized_plpc / current_price. When
    Alpaca omits one, an equity row falls back to the pre-port derivation
    and an option row reports null, never an invented 0.
    """
    symbol = str(getattr(p, "symbol", "") or "").upper()
    qty = float(getattr(p, "qty", 0.0) or 0.0)
    asset_class = _enum_text(getattr(p, "asset_class", None), "us_equity")
    is_option = asset_class == "us_option"
    avg_entry = _num_or_none(getattr(p, "avg_entry_price", None))
    market_value = _num_or_none(getattr(p, "market_value", None))
    price = _num_or_none(getattr(p, "current_price", None))
    unrealized = _num_or_none(getattr(p, "unrealized_pl", None))
    plpc = _num_or_none(getattr(p, "unrealized_plpc", None))
    unrealized_pct = plpc * 100.0 if plpc is not None else None
    # Today's P&L as the broker counts it: from the previous close, or from
    # cost for shares bought today. These sum to the account's day change.
    day_pnl = _num_or_none(getattr(p, "unrealized_intraday_pl", None))
    day_plpc = _num_or_none(getattr(p, "unrealized_intraday_plpc", None))
    if not is_option:
        if price is None and market_value is not None and qty:
            price = market_value / qty
        if unrealized is None and price and avg_entry:
            unrealized = (price - avg_entry) * qty
        if unrealized_pct is None and price and avg_entry:
            unrealized_pct = ((price / avg_entry) - 1.0) * 100.0
    row = {
        "symbol": symbol,
        "qty": qty,
        "avg_entry_price": avg_entry if avg_entry else None,
        "last_price": price,
        "market_value": market_value,
        "unrealized_pnl": unrealized,
        "unrealized_pnl_pct": unrealized_pct,
        "day_pnl": day_pnl,
        "day_pnl_pct": day_plpc * 100.0 if day_plpc is not None else None,
        "asset_class": asset_class,
        "side": _enum_text(getattr(p, "side", None), "short" if qty < 0 else "long"),
        "multiplier": 100 if is_option else 1,
        "underlying": None,
        "option_type": None,
        "strike": None,
        "expiry": None,
    }
    if is_option:
        row.update(_option_meta(client, symbol))
    return row


_history_pool = None
_history_pool_lock = threading.Lock()


def _history_reads():
    """The pool the 1M portfolio-history reads run on, created on first use."""
    global _history_pool
    with _history_pool_lock:
        if _history_pool is None:
            from concurrent.futures import ThreadPoolExecutor
            _history_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="broker-history")
        return _history_pool


def _fetch_alpaca(instance_id: str, creds: dict) -> dict:
    """Build the broker-state dict from Alpaca.

    The 1M portfolio history needs nothing from the other reads and goes over
    its own connection, so it starts first on another thread: an uncached
    read costs the slower of the two paths, not their sum (it took a cold
    live state to 1.4 s). The TradingClient's calls stay on this thread, one
    after another, so the client is never used from two threads at once.
    """
    history = _history_reads().submit(
        _portfolio_history_cached, instance_id, lambda: _alpaca_portfolio_history(creds))
    client = _get_alpaca_client(instance_id, creds)
    acct = client.get_account()
    cash = float(getattr(acct, "cash", 0.0) or 0.0)
    equity = float(getattr(acct, "equity", 0.0) or 0.0)
    buying_power = float(getattr(acct, "buying_power", 0.0) or 0.0)
    last_equity = float(getattr(acct, "last_equity", 0.0) or 0.0)
    account_id = str(getattr(acct, "account_number", "") or getattr(acct, "id", "") or "") or None

    positions_payload: list[dict] = []
    # swing-port (plan B G8a re-review): an unreadable book fails the fetch
    # (broker_fetch_error) instead of serving an empty one.
    try:
        positions = client.get_all_positions()
    except Exception as exc:
        raise _PositionsUnavailable(f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(positions, (list, tuple)):
        raise _PositionsUnavailable(
            f"answered {type(positions).__name__}, not a list")
    for p in positions:
        try:
            positions_payload.append(_alpaca_position_payload(client, p))
        except Exception as exc:
            # An unreadable option row must not vanish from the book either;
            # an equity row is skipped as it always was.
            if _enum_text(getattr(p, "asset_class", None)) == "us_option":
                raise _PositionsUnavailable(
                    f"option row {getattr(p, 'symbol', '?')} unreadable "
                    f"({type(exc).__name__})") from exc
            continue

    recent_trades = _alpaca_recent_trades(client)
    ph = history.result()
    # Task 9 fix (root cause #10): an empty history surfaces as
    # history_unavailable — falling back to current equity displayed total
    # P&L as a false zero.
    initial_value, history_unavailable = resolve_inception(ph)
    total_pnl = equity - initial_value if initial_value else None
    total_pnl_pct = (((equity / initial_value) - 1.0) * 100.0
                     if initial_value and initial_value > 0 else None)
    if last_equity > 0 and equity > 0:
        day_pnl = equity - last_equity
        day_pnl_pct = ((equity / last_equity) - 1.0) * 100.0
    else:
        day_pnl = 0.0
        day_pnl_pct = 0.0

    return {
        "cash": cash, "equity": equity, "buying_power": buying_power, "last_equity": last_equity,
        "initial_value": initial_value, "day_pnl": day_pnl, "day_pnl_pct": day_pnl_pct,
        "total_pnl": total_pnl, "total_pnl_pct": total_pnl_pct,
        "history_unavailable": history_unavailable,
        "positions": positions_payload, "recent_trades": recent_trades, "portfolio_history": ph,
        "broker": {"name": "AlpacaAdapter", "account_id": account_id,
                   "paper": bool(creds.get("paper", True)),
                   "health": {"auth_fresh": True, "errors": []}},
    }


def _portfolio_history_cached(instance_id: str, fetch_fn) -> list[dict]:
    """Return cached portfolio_history if within TTL, else refetch.

    On fetch failure, falls back to the previous cached value (if any) so a
    transient outage doesn't wipe the UI graph.
    """
    now = time.time()
    entry = _ph_cache.get(instance_id)
    if entry and (now - float(entry.get("ts") or 0)) < _PORTFOLIO_HISTORY_TTL_SEC:
        return list(entry.get("data") or [])
    try:
        data = fetch_fn() or []
    except Exception:
        return list((entry or {}).get("data") or [])
    _ph_cache[instance_id] = {"ts": now, "data": data}
    return data


def fetch_broker_live_state(conn, instance_id: str) -> dict:
    """Fetch live state directly from the broker (no container dependency).

    Returns broker fields matching ``broker._compute_live_state_snapshot``
    (cash, equity, buying_power, last_equity, day_pnl[_pct], total_pnl[_pct],
    initial_value, positions[], recent_trades[], portfolio_history[], broker)
    plus metadata: ``broker_fetched_at_iso``, ``broker_fetch_error`` (None on
    success), ``broker_fetch_age_seconds`` (0 on success). Never raises.
    """
    instance_id = str(instance_id)
    base_meta = {
        "broker_fetched_at_iso": _now_iso(),
        "broker_fetch_error": None,
        "broker_fetch_age_seconds": 0,
    }
    lock = _instance_lock(instance_id)
    with lock:
        creds = _load_credentials(instance_id)
        if creds.get("error"):
            base_meta["broker_fetch_error"] = creds["error"]
            return base_meta
        broker_type = creds.get("broker_type") or "alpaca"
        try:
            if broker_type != "alpaca":
                base_meta["broker_fetch_error"] = f"unsupported_broker_type: {broker_type}"
                return base_meta
            state = _fetch_alpaca(instance_id, creds)
        except _PositionsUnavailable as e:
            base_meta["broker_fetch_error"] = f"positions_unavailable: {e}"
            return base_meta
        except Exception as e:
            base_meta["broker_fetch_error"] = f"broker_api_error: {type(e).__name__}: {e}"
            return base_meta
        state.update(base_meta)
        return state
