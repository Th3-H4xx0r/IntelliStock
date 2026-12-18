import Foundation
@testable import IntelliStock

/// Bodies shaped like the tennis instances API
/// (`backend/api/tennis_trading_routes.py`): the strategy presets, the
/// instance list, one instance's bets and skips, a create answer and the
/// brokerage list the demo-account picker filters.
nonisolated enum TennisTradingFixtures {
    static let strategies = #"""
    {"presets": [
      {"id": "edge-quarter-kelly", "name": "Edge, quarter Kelly",
       "about": "Bet whenever the model beats the price by 4 points after fees. Stake a quarter of Kelly, 5% at most.",
       "config": {}},
      {"id": "underdog-value", "name": "Underdog value",
       "about": "Only back the model's underdog, needing a 6-point edge. Smaller stakes: an eighth of Kelly.",
       "config": {"side": "underdog", "min_edge": 0.06, "kelly_fraction": 0.125}},
      {"id": "favourites", "name": "Favourites only",
       "about": "Only back the player the model favours, and only when it is at least 65% sure.",
       "config": {"side": "favorite", "min_confidence": 0.65}}
     ],
     "defaults": {"bankroll_dollars": 1000.0, "min_edge": 0.04, "kelly_fraction": 0.25, "max_stake_frac": 0.05,
                  "min_price_cents": 1, "max_price_cents": 99, "side": "any", "min_confidence": 0.5,
                  "tours": ["atp", "wta"]}}
    """#

    static let underdogs = #"""
    {"id": "t1", "name": "Underdogs", "running": true, "crashed": false, "preset": "underdog-value",
     "config": {"bankroll_dollars": 1000.0, "min_edge": 0.06, "kelly_fraction": 0.125, "max_stake_frac": 0.05,
                "min_price_cents": 5, "max_price_cents": 95, "side": "underdog", "min_confidence": 0.5,
                "tours": ["atp", "wta"]},
     "account": {"id": "d1", "name": "Tennis demo"},
     "summary": {"start_cents": 100000, "equity_cents": 100404, "pnl_cents": 404, "bets": 3, "settled": 2,
                 "won": 1, "open": 1, "skipped": 4, "staked_cents": 7680, "roi": 0.0526},
     "health": {"last_cycle": "2026-12-20T04:10:00Z", "error": "demo login failed"}}
    """#

    /// A new paper-only instance on a custom strategy: stopped, no bets.
    static let fresh = #"""
    {"id": "t2", "name": "New", "running": false, "crashed": false, "preset": null,
     "config": {"bankroll_dollars": 500.0, "min_edge": 0.04, "kelly_fraction": 0.25, "max_stake_frac": 0.05,
                "min_price_cents": 1, "max_price_cents": 99, "side": "any", "min_confidence": 0.5, "tours": ["atp"]},
     "account": null,
     "summary": {"start_cents": 50000, "equity_cents": 50000, "pnl_cents": 0, "bets": 0, "settled": 0, "won": 0,
                 "open": 0, "skipped": 0, "staked_cents": 0, "roi": null},
     "health": {}}
    """#

    /// A running instance on a demo account with three bets, then a new
    /// paper-only one on a custom strategy.
    static let instances = """
    {"instances": [
      \(underdogs),
      \(fresh)
    ]}
    """

    static let noInstances = #"{"instances": []}"#

    /// Newest first: an open bet, a settled win and a skip.
    static let book = """
    {"instance": \(underdogs),
     "summary": {"start_cents": 100000, "equity_cents": 100404, "pnl_cents": 404, "bets": 3, "settled": 2,
                 "won": 1, "open": 1, "skipped": 4, "staked_cents": 7680, "roi": 0.0526},
     "trades": [
       {"id": "trade:t1:f3", "a_name": "Alan Able", "b_name": "Bob Baker", "tournament": "Doha",
        "decided_at": "2026-12-20T04:10:00Z", "action": "buy", "status": "open", "side": "b",
        "price_cents": 42, "contracts": 71, "stake_cents": 2982, "fee_cents": 122, "edge": 0.0629, "p": 0.5,
        "demo": {"status": "resting", "order_id": "o1"}},
       {"id": "trade:t1:f2", "a_name": "Cara Cole", "b_name": "Dana Diaz", "tournament": "Brisbane",
        "decided_at": "2026-12-19T22:00:00Z", "action": "buy", "status": "settled", "side": "a",
        "price_cents": 30, "contracts": 60, "stake_cents": 1800, "fee_cents": 90, "edge": 0.071,
        "won": true, "pnl_cents": 3996, "demo": {"status": "executed", "filled": 60, "closed": true}},
       {"id": "skip:t1:f1", "a_name": "Eve Ellis", "b_name": "Fay Fox", "tournament": "Brisbane",
        "decided_at": "2026-12-19T20:00:00Z", "action": "skip", "status": "skipped", "reason": "no_edge",
        "edge": 0.0332}
     ]}
    """

    /// The new instance's book: nothing decided yet.
    static let freshBook = """
    {"instance": \(fresh),
     "summary": {"start_cents": 50000, "equity_cents": 50000, "pnl_cents": 0, "bets": 0, "settled": 0, "won": 0,
                 "open": 0, "skipped": 0, "staked_cents": 0, "roi": null},
     "trades": []}
    """

    static let created = #"{"ok": true, "id": "t9", "name": "Wide net", "running": false}"#

    static let brokerages = #"""
    {"accounts": [
      {"id": "a", "brokerage_type": "kalshi", "kalshi_environment": "demo", "account_name": "Tennis demo"},
      {"id": "b", "brokerage_type": "kalshi", "kalshi_environment": "live", "account_name": "Real money"},
      {"id": "c", "brokerage_type": "alpaca", "account_name": "Paper Test"},
      {"id": "d", "brokerage_type": "kalshi", "kalshi_environment": "demo", "account_name": ""}
    ]}
    """#

    static func strategiesValue() throws -> TennisStrategies {
        TennisStrategies(json: try JSON(data: Data(strategies.utf8)))
    }

    static func instancesValue() throws -> [TennisTradingInstance] {
        try JSON(data: Data(instances.utf8))["instances"].objectElements.map(TennisTradingInstance.init(json:))
    }

    static func bookValue() throws -> TennisInstanceBook {
        TennisInstanceBook(json: try JSON(data: Data(book.utf8)))
    }
}
