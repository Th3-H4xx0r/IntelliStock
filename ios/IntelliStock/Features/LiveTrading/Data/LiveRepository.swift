import Foundation

// Ported from features/live_trading/data/live_repository.dart.

/// Result of a command submission.
nonisolated struct CommandResult: Hashable, Sendable {
    let commandId: String
    let status: String
    let result: JSONObject?
    let error: String?

    init(json j: JSON) {
        commandId = j["command_id"].string ?? ""
        status = j["status"].string ?? "pending"
        result = j["result"].orderedObject
        error = j["error"].string
    }

    var isTerminal: Bool { status == "completed" || status == "failed" }
}

/// A raw historical price point from the symbol-historicals endpoint.
nonisolated struct HistPoint: Hashable, Sendable {
    /// ISO string or epoch.
    let ts: JSON
    let value: Double
}

/// Price history for a batch of symbols. `previousClose` is each symbol's
/// prior-session close, which the server sends for the 1D range only: a day's
/// change is measured from it, not from the first bar (the open).
nonisolated struct SymbolHistory: Hashable, Sendable, ExpressibleByDictionaryLiteral {
    var points: [String: [HistPoint]]
    var previousClose: [String: Double]

    init(points: [String: [HistPoint]] = [:], previousClose: [String: Double] = [:]) {
        self.points = points
        self.previousClose = previousClose
    }

    init(dictionaryLiteral elements: (String, [HistPoint])...) {
        self.init(points: Dictionary(elements, uniquingKeysWith: { _, last in last }))
    }

    /// `values` led by `symbol`'s previous close, so first-to-last is the
    /// day's change; unchanged when the previous close is unknown.
    func anchored(_ symbol: String, _ values: [Double]) -> [Double] {
        guard let previous = previousClose[symbol], previous > 0 else { return values }
        return [previous] + values
    }
}

/// Accesses the live-trading REST endpoints for a single instance.
nonisolated struct LiveRepository: Sendable {
    let client: ApiClient

    /// `GET /instances/{id}/live-state` → nil on 404 (not running).
    func liveState(_ id: String) async throws -> LiveState? {
        do {
            return LiveState(json: try await client.get("/instances/\(id)/live-state"))
        } catch let error as ApiError where error.statusCode == 404 {
            return nil
        }
    }

    /// `GET /instances/{id}/portfolio-history?range=` → `PortfolioHistory`.
    func equityHistory(_ id: String, _ range: String) async throws -> PortfolioHistory {
        PortfolioHistory(json: try await client.get("/instances/\(id)/portfolio-history", query: ["range": .string(range)]))
    }

    /// `GET /symbol-historicals?symbols=&range=` → each symbol's {ts, value}
    /// points, plus its previous close on the 1D range.
    func symbolHistory(_ symbols: [String], _ range: String) async throws -> SymbolHistory {
        if symbols.isEmpty { return SymbolHistory(points: [:]) }
        let data = try await client.get(
            "/symbol-historicals",
            query: ["symbols": .string(symbols.joined(separator: ",")), "range": .string(range)]
        )
        let points = (data["results"].object ?? [:]).mapValues { value in
            value.objectElements.map { HistPoint(ts: $0["ts"], value: $0["value"].doubleOr(0)) }
        }
        let previousClose = (data["previous_close"].object ?? [:]).compactMapValues { $0.double }
        return SymbolHistory(points: points, previousClose: previousClose)
    }

    /// The points of `symbolHistory`: symbol → list of {ts, value}.
    func symbolHistoricals(_ symbols: [String], _ range: String) async throws -> [String: [HistPoint]] {
        try await symbolHistory(symbols, range).points
    }

    /// `GET /brokerages/{id}/holding-opens` → symbol → acquisition date (when
    /// the current open position started). Empty for non-Alpaca accounts or
    /// when the open fill is outside the fetched order window; callers fall
    /// back to the full series in that case.
    func holdingOpens(_ brokerageId: String) async throws -> [String: Date] {
        let data = try await client.get("/brokerages/\(brokerageId)/holding-opens")
        guard let opens = data["opens"].object else { return [:] }
        var out: [String: Date] = [:]
        for (k, v) in opens {
            if let t = DartDateTime.tryParse(v.string ?? "") { out[k] = t }
        }
        return out
    }

    /// `POST /instances/{id}/live-command` → `CommandResult`.
    func sendCommand(_ id: String, _ type: String, _ payload: JSONObject) async throws -> CommandResult {
        let data = try await client.post(
            "/instances/\(id)/live-command",
            body: ["type": .string(type), "payload": .object(payload)]
        )
        return CommandResult(json: data)
    }

    /// `GET /live-commands/{commandId}` → `CommandResult`.
    func commandStatus(_ commandId: String) async throws -> CommandResult {
        CommandResult(json: try await client.get("/live-commands/\(commandId)"))
    }
}
