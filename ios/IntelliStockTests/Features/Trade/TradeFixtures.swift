import Foundation

// Trade-detail responses written from the contract in
// docs/superpowers/specs/2026-12-09-trade-detail-design.md. Ids are made up;
// no account number or real order id appears here.

nonisolated enum TradeFixtures {
    /// ARES $130 put sold for $0.50, bought back for $1.70: a $120 loss.
    /// The buy-back is the tapped order; one cancelled close attempt.
    static let closedPutLoss = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "trade", "trade": {
     "symbol": "ARES261218P00130000", "underlying": "ARES", "asset_class": "us_option",
     "option": {"type": "put", "strike": 130, "expiration": "2026-12-18"},
     "title": "ARES $130 Put", "direction": "short", "status": "closed", "close_reason": "closed",
     "incomplete": false, "qty": 1, "multiplier": 100, "tapped_order_id": "ord-close-0001-aaaa",
     "opened_at": "2026-12-03T15:14:05Z", "closed_at": "2026-12-07T14:31:40Z",
     "legs": [
      {"order_id": "ord-open-0001", "kind": "open", "side": "sell", "label": "Sell to open", "qty": 1, "price": 0.5,
       "amount": 50, "at": "2026-12-03T15:14:05Z", "type": "limit", "limit_price": 0.5, "time_in_force": "day",
       "submitted_at": "2026-12-03T15:14:01Z", "seconds_to_fill": 4, "tapped": false},
      {"order_id": "ord-close-0001-aaaa", "kind": "close", "side": "buy", "label": "Buy to close", "qty": 1, "price": 1.7,
       "amount": -170, "at": "2026-12-07T14:31:40Z", "type": "limit", "limit_price": 1.75, "time_in_force": "day",
       "submitted_at": "2026-12-07T14:30:00Z", "seconds_to_fill": 100, "tapped": true}
     ],
     "attempts": [
      {"order_id": "ord-try-0001", "side": "buy", "type": "limit", "status": "canceled", "qty": 1, "limit_price": 1.2,
       "stop_price": null, "time_in_force": "day", "submitted_at": "2026-12-05T15:02:00Z",
       "ended_at": "2026-12-05T20:59:00Z", "tapped": false}
     ],
     "pnl": {"realized": -120, "unrealized": null, "total": -120, "pct": -240, "pct_basis": "premium", "final": true},
     "math": {"premium_collected": 50, "breakeven": 129.5, "collateral": 13000, "return_on_collateral_pct": -0.92,
      "annualized_pct": -84.23, "days_held": 4, "dte_at_open": 15, "pct_of_max_profit": -240,
      "cushion_at_open_pct": 3.23, "cushion_at_close_pct": -1.08, "avg_entry_price": 0.5, "avg_exit_price": 1.7,
      "cost_basis": null, "proceeds": null, "mark_price": null},
     "context": {"underlying_at_open": 134.2, "underlying_at_close": 128.6, "underlying_change_pct": -4.17,
      "spy_change_pct": -0.4, "underlying_high": 135.1, "underlying_low": 126.8, "touched_strike": true},
     "reasoning": [{"at": "2026-12-03T15:13:30Z", "side": "sell", "strategy": "Wheel",
      "reason": "IV rank 62, 3% cushion to the strike", "score": 82, "source": "wheel_scan"}],
     "assigned": null,
     "series": {
      "underlying": {"symbol": "ARES", "timeframe": "30Min",
       "points": [
        {"ts": "2026-12-03T14:30:00Z", "value": 134.2},
        {"ts": "2026-12-03T15:00:00Z", "value": "134.0"},
        {"ts": "garbage", "value": 1},
        {"ts": "2026-12-04T15:00:00Z", "value": null},
        {"ts": "2026-12-04T15:30:00Z", "value": 132.0},
        {"ts": "2026-12-05T15:00:00Z", "value": 129.5},
        {"ts": "2026-12-07T14:30:00Z", "value": 128.6},
        {"ts": "2026-12-07T15:00:00Z", "value": 128.9}
       ],
       "markers": [
        {"ts": "2026-12-03T15:14:05Z", "value": 134.1, "kind": "open", "side": "sell", "label": "Sold put $0.50"},
        {"ts": "2026-12-07T14:31:40Z", "value": 128.6, "kind": "close", "side": "buy", "label": "Bought back $1.70"}
       ],
       "levels": [
        {"value": 130, "label": "Strike $130.00", "kind": "strike"},
        {"value": 129.5, "label": "Breakeven $129.50", "kind": "breakeven"}
       ],
       "bands": [{"low": null, "high": 130, "kind": "risk"}]},
      "contract": {"symbol": "ARES261218P00130000", "timeframe": "1Hour",
       "points": [
        {"ts": "2026-12-03T15:00:00Z", "value": 0.5},
        {"ts": "2026-12-04T16:00:00Z", "value": 0.9},
        {"ts": "2026-12-07T14:00:00Z", "value": 1.6},
        {"ts": "2026-12-07T15:00:00Z", "value": 1.75}
       ],
       "markers": [
        {"ts": "2026-12-03T15:14:05Z", "value": 0.5, "kind": "open", "side": "sell", "label": "Sold $0.50"},
        {"ts": "2026-12-07T14:31:40Z", "value": 1.7, "kind": "close", "side": "buy", "label": "Bought $1.70"}
       ],
       "levels": [{"value": 0.5, "label": "Entry $0.50", "kind": "entry"}],
       "bands": []}
     },
     "notes": ["Option prices are indicative, not OPRA."]
    }}
    """#

    /// A put that expired worthless; no option bars, so no contract series.
    static let expiredPut = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "trade", "trade": {
     "symbol": "ARES261204P00120000", "underlying": "ARES", "asset_class": "us_option",
     "option": {"type": "put", "strike": 120, "expiration": "2026-12-04"},
     "title": "ARES $120 Put", "direction": "short", "status": "closed", "close_reason": "expired",
     "incomplete": false, "qty": 1, "multiplier": 100, "tapped_order_id": "ord-open-0002",
     "opened_at": "2026-11-20T15:00:00Z", "closed_at": "2026-12-04T21:00:00Z",
     "legs": [
      {"order_id": "ord-open-0002", "kind": "open", "side": "sell", "label": "Sell to open", "qty": 1, "price": 0.4,
       "amount": 40, "at": "2026-11-20T15:00:00Z", "type": "limit", "limit_price": 0.4, "time_in_force": "day",
       "submitted_at": "2026-11-20T14:59:58Z", "seconds_to_fill": 2, "tapped": true},
      {"order_id": null, "kind": "expiry", "side": "buy", "label": "Expired worthless", "qty": 1, "price": 0,
       "amount": 0, "at": "2026-12-04T21:00:00Z", "type": null, "limit_price": null, "time_in_force": null,
       "submitted_at": null, "seconds_to_fill": null, "tapped": false}
     ],
     "attempts": [],
     "pnl": {"realized": 40, "unrealized": null, "total": 40, "pct": 100, "pct_basis": "premium", "final": true},
     "math": {"premium_collected": 40, "breakeven": 119.6, "collateral": 12000, "return_on_collateral_pct": 0.33,
      "annualized_pct": 8.69, "days_held": 14, "dte_at_open": 14, "pct_of_max_profit": 100,
      "cushion_at_open_pct": 7.5, "cushion_at_close_pct": 9.1, "avg_entry_price": 0.4, "avg_exit_price": 0,
      "cost_basis": null, "proceeds": null, "mark_price": null},
     "context": {"underlying_at_open": 129.7, "underlying_at_close": 130.9, "underlying_change_pct": 0.93,
      "spy_change_pct": 1.2, "underlying_high": 133, "underlying_low": 125.2, "touched_strike": false},
     "reasoning": [],
     "assigned": null,
     "series": {
      "underlying": {"symbol": "ARES", "timeframe": "1Hour",
       "points": [
        {"ts": "2026-11-20T15:00:00Z", "value": 129.7},
        {"ts": "2026-11-27T15:00:00Z", "value": 127.1},
        {"ts": "2026-12-04T20:00:00Z", "value": 130.9}
       ],
       "markers": [
        {"ts": "2026-11-20T15:00:00Z", "value": 129.7, "kind": "open", "side": "sell", "label": "Sold put $0.40"},
        {"ts": "2026-12-04T21:00:00Z", "value": 130.9, "kind": "expiry", "side": "buy", "label": "Expired"}
       ],
       "levels": [{"value": 120, "label": "Strike $120.00", "kind": "strike"}],
       "bands": [{"low": null, "high": 120, "kind": "risk"}]},
      "contract": null
     },
     "notes": []
    }}
    """#

    /// A put assigned at expiry: 100 shares at the strike.
    static let assignedPut = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "trade", "trade": {
     "symbol": "ARES261120P00130000", "underlying": "ARES", "asset_class": "us_option",
     "option": {"type": "put", "strike": 130, "expiration": "2026-11-20"},
     "title": "ARES $130 Put", "direction": "short", "status": "closed", "close_reason": "assigned",
     "incomplete": false, "qty": 1, "multiplier": 100, "tapped_order_id": "ord-open-0003",
     "opened_at": "2026-11-13T15:00:00Z", "closed_at": "2026-11-20T21:00:00Z",
     "legs": [
      {"order_id": "ord-open-0003", "kind": "open", "side": "sell", "label": "Sell to open", "qty": 1, "price": 0.5,
       "amount": 50, "at": "2026-11-13T15:00:00Z", "type": "market", "limit_price": null, "time_in_force": "day",
       "submitted_at": "2026-11-13T15:00:00Z", "seconds_to_fill": 0, "tapped": true},
      {"order_id": null, "kind": "assignment", "side": "buy", "label": "Assigned", "qty": 1, "price": 0,
       "amount": 0, "at": "2026-11-20T21:00:00Z", "tapped": false}
     ],
     "attempts": [],
     "pnl": {"realized": 50, "unrealized": null, "total": 50, "pct": 100, "pct_basis": "premium", "final": true},
     "math": {"premium_collected": 50, "breakeven": 129.5, "collateral": 13000, "days_held": 7, "dte_at_open": 7},
     "context": {"underlying_at_open": 133, "underlying_at_close": 127.4, "underlying_change_pct": -4.21,
      "spy_change_pct": -1.1, "underlying_high": 133.5, "underlying_low": 126.9, "touched_strike": true},
     "reasoning": [],
     "assigned": {"shares": 100, "price": 130},
     "series": {"underlying": null, "contract": null},
     "notes": ["Assigned 100 shares at $130.00. The $50.00 premium is not netted into their cost."]
    }}
    """#

    /// A put still open, marked at $0.20: $30 unrealized.
    static let openPut = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "trade", "trade": {
     "symbol": "ARES261231P00125000", "underlying": "ARES", "asset_class": "us_option",
     "option": {"type": "put", "strike": 125, "expiration": "2026-12-31"},
     "title": "ARES $125 Put", "direction": "short", "status": "open", "close_reason": null,
     "incomplete": false, "qty": 1, "multiplier": 100, "tapped_order_id": "ord-open-0004",
     "opened_at": "2026-12-03T15:20:00Z", "closed_at": null,
     "legs": [
      {"order_id": "ord-open-0004", "kind": "open", "side": "sell", "label": "Sell to open", "qty": 1, "price": 0.5,
       "amount": 50, "at": "2026-12-03T15:20:00Z", "type": "limit", "limit_price": 0.5, "time_in_force": "day",
       "submitted_at": "2026-12-03T15:19:00Z", "seconds_to_fill": 60, "tapped": true}
     ],
     "attempts": [],
     "pnl": {"realized": null, "unrealized": 30, "total": 30, "pct": 60, "pct_basis": "premium", "final": false},
     "math": {"premium_collected": 50, "breakeven": 124.5, "collateral": 12500, "days_held": 6, "dte_at_open": 28,
      "pct_of_max_profit": 60, "mark_price": 0.2},
     "context": {"underlying_at_open": 131, "underlying_at_close": 133.2, "underlying_change_pct": 1.68,
      "spy_change_pct": 0.5, "underlying_high": 134, "underlying_low": 129.9, "touched_strike": false},
     "reasoning": [],
     "assigned": null,
     "series": {
      "underlying": {"symbol": "ARES", "timeframe": "30Min",
       "points": [{"ts": "2026-12-03T15:00:00Z", "value": 131}, {"ts": "2026-12-09T15:00:00Z", "value": 133.2}],
       "markers": [], "levels": [], "bands": []},
      "contract": {"symbol": "ARES261231P00125000", "timeframe": "1Hour",
       "points": [{"ts": "2026-12-03T16:00:00Z", "value": 0.48}, {"ts": "2026-12-09T15:00:00Z", "value": 0.2}],
       "markers": [], "levels": [], "bands": []}
     },
     "notes": []
    }}
    """#

    /// A FIFO stock lot: 10 TQQQ bought at $50 (out of a bigger order) and
    /// sold at $55. Crosses a year end; no `days_held`, so the app counts.
    static let stockLot = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "trade", "trade": {
     "symbol": "TQQQ", "underlying": "TQQQ", "asset_class": "us_equity", "option": null,
     "title": "TQQQ", "direction": "long", "status": "closed", "close_reason": "closed",
     "incomplete": false, "qty": 10, "multiplier": 1, "tapped_order_id": "ord-sell-0005",
     "opened_at": "2025-12-15T14:35:00Z", "closed_at": "2026-01-06T15:00:00Z",
     "legs": [
      {"order_id": "ord-buy-0005", "kind": "open", "side": "buy", "label": "Buy", "qty": 10, "price": 50,
       "amount": -500, "at": "2025-12-15T14:35:00Z", "type": "market", "time_in_force": "day", "tapped": false},
      {"order_id": "ord-sell-0005", "kind": "close", "side": "sell", "label": "Sell", "qty": 10, "price": 55,
       "amount": 550, "at": "2026-01-06T15:00:00Z", "type": "market", "time_in_force": "day", "tapped": true}
     ],
     "attempts": [],
     "pnl": {"realized": 50, "unrealized": null, "total": 50, "pct": 10, "pct_basis": "cost", "final": true},
     "math": {"premium_collected": null, "breakeven": null, "collateral": null, "days_held": null,
      "avg_entry_price": 50, "avg_exit_price": 55, "cost_basis": 500, "proceeds": 550, "mark_price": null},
     "context": {"underlying_at_open": 50, "underlying_at_close": 55, "underlying_change_pct": 10,
      "spy_change_pct": 2.5, "underlying_high": 56, "underlying_low": 48.5, "touched_strike": null},
     "reasoning": [{"at": "2025-12-15T14:34:00Z", "side": "buy", "strategy": null, "reason": "Rebalance", "score": null, "source": null}],
     "assigned": null,
     "series": {
      "underlying": {"symbol": "TQQQ", "timeframe": "1Day",
       "points": [
        {"ts": "2025-12-12T05:00:00Z", "value": 49},
        {"ts": "2025-12-15T05:00:00Z", "value": 50},
        {"ts": "2025-12-22T05:00:00Z", "value": 52},
        {"ts": "2026-01-06T05:00:00Z", "value": 55},
        {"ts": "2026-01-07T05:00:00Z", "value": 54}
       ],
       "markers": [
        {"ts": "2025-12-15T14:35:00Z", "value": 50, "kind": "open", "side": "buy", "label": "Bought $50.00"},
        {"ts": "2026-01-06T15:00:00Z", "value": 55, "kind": "close", "side": "sell", "label": "Sold $55.00"}
       ],
       "levels": [{"value": 50, "label": "Entry $50.00", "kind": "entry"}],
       "bands": []},
      "contract": null
     },
     "notes": ["10 of the order's 25 shares belong to this lot."]
    }}
    """#

    /// A stock limit order that was cancelled before it filled.
    static let unfilledOrder = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "unfilled_order", "trade": {
     "symbol": "TQQQ", "underlying": "TQQQ", "asset_class": "us_equity", "option": null,
     "title": "TQQQ", "direction": "long", "status": "unfilled", "close_reason": null,
     "incomplete": false, "qty": 5, "multiplier": 1, "tapped_order_id": "ord-unfilled-0006",
     "opened_at": null, "closed_at": null,
     "legs": [],
     "attempts": [
      {"order_id": "ord-unfilled-0006", "side": "buy", "type": "limit", "status": "canceled", "qty": 5,
       "limit_price": 48, "stop_price": null, "time_in_force": "day", "submitted_at": "2026-12-05T15:02:00Z",
       "ended_at": "2026-12-05T20:59:00Z", "tapped": true}
     ],
     "pnl": {"realized": null, "unrealized": null, "total": null, "pct": null, "pct_basis": null, "final": false},
     "math": {}, "context": {}, "reasoning": [], "assigned": null,
     "series": {
      "underlying": {"symbol": "TQQQ", "timeframe": "5Min",
       "points": [{"ts": "2026-12-05T15:00:00Z", "value": 50.1}, {"ts": "2026-12-05T15:05:00Z", "value": 49.8}],
       "markers": [], "levels": [{"value": 48, "label": "Limit $48.00", "kind": "limit"}], "bands": []},
      "contract": null
     },
     "notes": []
    }}
    """#

    /// A close whose opening order lies past the lookback: legs and chart,
    /// no P&L.
    static let incompletePut = #"""
    {"brokerage_id": "b1", "supported": true, "kind": "trade", "trade": {
     "symbol": "ARES261218P00130000", "underlying": "ARES", "asset_class": "us_option",
     "option": {"type": "put", "strike": 130, "expiration": "2026-12-18"},
     "title": "ARES $130 Put", "direction": "short", "status": "closed", "close_reason": "closed",
     "incomplete": true, "qty": 1, "multiplier": 100, "tapped_order_id": "ord-close-0007",
     "opened_at": null, "closed_at": "2026-12-01T15:00:00Z",
     "legs": [
      {"order_id": "ord-close-0007", "kind": "close", "side": "buy", "label": "Buy to close", "qty": 1, "price": 1.1,
       "amount": -110, "at": "2026-12-01T15:00:00Z", "type": "limit", "limit_price": 1.1, "time_in_force": "day",
       "submitted_at": "2026-12-01T14:59:00Z", "seconds_to_fill": 60, "tapped": true}
     ],
     "attempts": [],
     "pnl": {"realized": null, "unrealized": null, "total": null, "pct": null, "pct_basis": null, "final": false},
     "math": {"premium_collected": null, "avg_exit_price": 1.1},
     "context": {},
     "reasoning": [],
     "assigned": null,
     "series": {
      "underlying": {"symbol": "ARES", "timeframe": "30Min",
       "points": [{"ts": "2026-12-01T14:30:00Z", "value": 131}, {"ts": "2026-12-01T15:30:00Z", "value": 130.4}],
       "markers": [{"ts": "2026-12-01T15:00:00Z", "value": 130.6, "kind": "close", "side": "buy", "label": "Bought back $1.10"}],
       "levels": [{"value": 130, "label": "Strike $130.00", "kind": "strike"}],
       "bands": []},
      "contract": {"symbol": "ARES261218P00130000", "timeframe": "1Hour",
       "points": [{"ts": "2026-12-01T15:00:00Z", "value": 1.1}], "markers": [], "levels": [], "bands": []}
     },
     "notes": ["The order that opened this position is older than the 365-day lookback."]
    }}
    """#

    static let unsupported = #"{"brokerage_id": "k1", "supported": false, "kind": null, "trade": null}"#
}
