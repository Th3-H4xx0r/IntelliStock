import Foundation

// Public access to the MCP server: the exposure in force and the operator's
// confirmation, the readiness checklist, each app's access tier, the recent
// sign-in feed, and the reverse-proxy guides of
// `GET /mcp/settings/proxy-guides`. Every key is read tolerantly: a server
// that sends none of them still decodes, and the screens hide what it lacks.

/// What an app may do through the MCP server, lowest first.
nonisolated enum McpTier: String, CaseIterable, Hashable, Sendable, Identifiable {
    case read, paper, full

    var id: String { rawValue }

    var label: String {
        switch self {
        case .read: "Read only"
        case .paper: "Paper trading"
        case .full: "Full access"
        }
    }

    var summary: String {
        switch self {
        case .read: "Reads accounts, positions and research. Changes nothing"
        case .paper: "Also changes settings and trades paper accounts"
        case .full: "Everything, including real money"
        }
    }

    var rank: Int {
        switch self {
        case .read: 0
        case .paper: 1
        case .full: 2
        }
    }

    /// Moving from `old` to this tier gives the app more: the server wants
    /// the password. An unknown old tier counts as a raise.
    func raises(from old: McpTier?) -> Bool {
        rank > (old?.rank ?? -1)
    }
}

/// Why public sign-in stopped: `settings_changed` (a field it depends on
/// changed) or `stopped` (the operator stopped it). Null while confirmed.
nonisolated struct McpWithdrawn: Hashable, Sendable {
    let at: Date?
    let reason: String
    /// The settings that changed: public_base, exposure, trusted_proxies, …
    let fields: [String]

    init(json j: JSON) {
        at = DartDateTime.tryParse(j["at"].string)
        reason = mcpText(j["reason"]) ?? ""
        fields = j["fields"].arrayValue.compactMap(mcpText)
    }

    var settingsChanged: Bool { reason == "settings_changed" }
}

/// What the MCP container itself applies, as it last reported.
nonisolated struct McpExposureContainer: Hashable, Sendable {
    let exposure: String?
    let trustedProxies: [String]
    let clientIpHeader: String?
    let publicConfirmed: Bool?
    let policyReceived: Bool?
    let totpFallback: Bool?

    init(json j: JSON) {
        exposure = mcpText(j["exposure"])
        trustedProxies = j["trusted_proxies"].arrayValue.compactMap(mcpText)
        clientIpHeader = mcpText(j["client_ip_header"])
        publicConfirmed = j["public_confirmed"].boolValue
        policyReceived = j["policy_received"].boolValue
        totpFallback = j["totp_fallback"].boolValue
    }
}

/// `settings.exposure`: whether the address in force is public, how the
/// proxy in front of it passes the client's address, and whether the
/// operator has confirmed public sign-in.
nonisolated struct McpExposure: Hashable, Sendable {
    static let defaultIdleDays = 14
    static let defaultMaxDays = 30

    /// public | private.
    let inForce: String
    /// auto | public | private.
    let declared: String
    let trustedProxies: [String]
    /// x-forwarded-for | cf-connecting-ip | x-real-ip | none; nil when unset.
    let clientIpHeader: String?
    let totpFallback: Bool
    /// Nil: the server's default (14 and 30 days).
    let sessionIdleDays: Int?
    let sessionMaxDays: Int?
    let jarvisTier: McpTier
    let publicConfirmed: Bool
    let publicConfirmedAt: Date?
    let publicConfirmedBy: String?
    let container: McpExposureContainer?
    let withdrawn: McpWithdrawn?

    init(json j: JSON) {
        inForce = mcpText(j["in_force"]) == "public" ? "public" : "private"
        declared = mcpText(j["declared"]) ?? "auto"
        trustedProxies = j["trusted_proxies"].arrayValue.compactMap(mcpText)
        clientIpHeader = mcpText(j["client_ip_header"])
        totpFallback = j["totp_fallback"].bool
        sessionIdleDays = j["session_idle_days"].int.flatMap { $0 > 0 ? $0 : nil }
        sessionMaxDays = j["session_max_days"].int.flatMap { $0 > 0 ? $0 : nil }
        jarvisTier = j["jarvis_tier"].string.flatMap(McpTier.init(rawValue:)) ?? .full
        publicConfirmed = j["public_confirmed"].bool
        publicConfirmedAt = DartDateTime.tryParse(j["public_confirmed_at"].string)
        publicConfirmedBy = mcpText(j["public_confirmed_by"])
        container = j["container"].isObject ? McpExposureContainer(json: j["container"]) : nil
        withdrawn = j["withdrawn"].isObject ? McpWithdrawn(json: j["withdrawn"]) : nil
    }

    var isPublic: Bool { inForce == "public" }
    var idleDays: Int { sessionIdleDays ?? Self.defaultIdleDays }
    var maxDays: Int { sessionMaxDays ?? Self.defaultMaxDays }
}

/// One line of `public_readiness.checks`.
nonisolated struct McpReadinessCheck: Hashable, Sendable, Identifiable {
    /// blocker | warning | manual.
    let id: String
    let level: String
    /// Nil for a manual check: the operator checks it.
    let ok: Bool?
    let text: String

    init(json j: JSON) {
        id = mcpText(j["id"]) ?? ""
        level = mcpText(j["level"]) ?? "warning"
        ok = j["ok"].boolValue
        text = mcpText(j["text"]) ?? ""
    }

    var isBlocker: Bool { level == "blocker" }
    var isWarning: Bool { level == "warning" }
    var isManual: Bool { level == "manual" }
    /// A blocker or warning that doesn't pass.
    var isFailing: Bool { !isManual && ok != true }
}

/// `settings.public_readiness`: what stands between this server and
/// public sign-in. A private address has no checks and is ready.
nonisolated struct McpReadiness: Hashable, Sendable {
    let exposure: String
    let confirmed: Bool
    let ready: Bool
    let checks: [McpReadinessCheck]

    init(json j: JSON) {
        exposure = mcpText(j["exposure"]) == "public" ? "public" : "private"
        confirmed = j["confirmed"].bool
        ready = j["ready"].bool
        checks = j["checks"].objectElements.map(McpReadinessCheck.init(json:)).filter { !$0.id.isEmpty }
    }

    var isPublic: Bool { exposure == "public" }
    var blockers: [McpReadinessCheck] { checks.filter(\.isBlocker) }
    var warnings: [McpReadinessCheck] { checks.filter(\.isWarning) }
    var manual: [McpReadinessCheck] { checks.filter(\.isManual) }
    var failingBlockers: Int { blockers.filter(\.isFailing).count }
    var failingWarnings: Int { warnings.filter(\.isFailing).count }
    func check(_ id: String) -> McpReadinessCheck? { checks.first { $0.id == id } }
}

/// One event of `status.recent_auth`: a sign-in, a failure, a lockout, a
/// session started or ended.
nonisolated struct McpAuthEvent: Hashable, Sendable {
    let at: Date?
    let event: String
    let username: String?
    let ip: String?
    let clientId: String?
    let method: String?
    let reason: String?
    let scope: String?
    let userAgent: String?
    /// The first 12 hex characters of the session's id.
    let sessionId: String?
    let via: String?
    let knownDevice: Bool
    let isPublic: Bool?
    let seconds: Int?

    init(json j: JSON) {
        at = DartDateTime.tryParse(j["at"].string)
        event = mcpText(j["event"]) ?? ""
        username = mcpText(j["username"])
        ip = mcpText(j["ip"])
        clientId = mcpText(j["client_id"])
        method = mcpText(j["method"])
        reason = mcpText(j["reason"])
        scope = mcpText(j["scope"])
        userAgent = mcpText(j["user_agent"])
        sessionId = mcpText(j["session_id"])
        via = mcpText(j["via"])
        knownDevice = j["known_device"].bool
        isPublic = j["public"].boolValue
        seconds = j["seconds"].int
    }
}

/// One reverse proxy the server can sit behind: how to set it up for this
/// address, and the trusted proxies and header to save for it.
nonisolated struct McpProxyGuide: Hashable, Sendable, Identifiable {
    let key: String
    let name: String
    let summary: String
    let recommended: Bool
    /// The exposure to save with it: auto, or public (Tailscale Funnel).
    let exposure: String
    let clientIpHeader: String
    let trustedProxies: [String]
    let trustedProxiesHint: String?
    let steps: [McpSetupStep]
    let notes: [String]

    init(json j: JSON) {
        key = mcpText(j["key"]) ?? ""
        name = mcpText(j["name"]) ?? key
        summary = mcpText(j["summary"]) ?? ""
        recommended = j["recommended"].bool
        exposure = mcpText(j["exposure"]) ?? "auto"
        clientIpHeader = mcpText(j["client_ip_header"]) ?? "x-forwarded-for"
        trustedProxies = j["trusted_proxies"].arrayValue.compactMap(mcpText)
        trustedProxiesHint = mcpText(j["trusted_proxies_hint"])
        steps = McpSetupStep.list(j["steps"])
        notes = j["notes"].arrayValue.compactMap(mcpText)
    }

    var id: String { key }
}

/// The 200 body of `GET /mcp/settings/proxy-guides`, in the server's order.
nonisolated struct McpProxyGuides: Hashable, Sendable {
    let publicBase: String?
    let host: String
    let guides: [McpProxyGuide]

    init(json j: JSON) {
        publicBase = mcpText(j["public_base"])
        host = mcpText(j["host"]) ?? ""
        guides = j["guides"].objectElements.map(McpProxyGuide.init(json:)).filter { !$0.key.isEmpty }
    }

    func guide(_ key: String) -> McpProxyGuide? { guides.first { $0.key == key } }
}

/// The public address rules the server applies (https://host[:port],
/// lowercase, no path, query, trailing slash or default port), so a mistake
/// shows before the request. The server still decides.
nonisolated enum McpPublicAddress {
    /// What is wrong with `text`; nil when it reads as a valid address or is empty.
    static func problem(_ text: String) -> String? {
        let s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return nil }
        guard s.hasPrefix("https://") else { return "Start with https://" }
        let rest = String(s.dropFirst("https://".count))
        if rest.isEmpty { return "Add the host name" }
        if rest.contains(where: \.isWhitespace) { return "No spaces" }
        if rest.contains(where: { "/?#".contains($0) }) { return "Host and port only, with no path, query or trailing slash" }
        if rest != rest.lowercased() { return "Use lowercase" }
        if rest.hasSuffix(":443") { return "Leave out the default port :443" }
        if rest.contains("@") || hostPort(rest) == nil { return "Enter a host name, like intellistock-mcp.example.com" }
        return nil
    }

    static func isValid(_ text: String) -> Bool {
        let s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return !s.isEmpty && problem(s) == nil
    }

    /// "host[:port]" of an address; nil when it has none.
    static func host(_ address: String?) -> String? {
        guard let address else { return nil }
        let s = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let range = s.range(of: "://") else { return nil }
        let rest = s[range.upperBound...]
        let end = rest.firstIndex(where: { "/?#".contains($0) }) ?? rest.endIndex
        let host = String(rest[..<end])
        return host.isEmpty ? nil : host
    }

    /// The host name without its port: the passkey host.
    static func hostname(_ address: String?) -> String? {
        guard let host = host(address) else { return nil }
        if host.hasPrefix("["), let close = host.firstIndex(of: "]") {
            return String(host[host.index(after: host.startIndex)..<close])
        }
        return host.split(separator: ":", maxSplits: 1).first.map(String.init)
    }

    private static func hostPort(_ rest: String) -> (String, Int?)? {
        var host = rest
        var port: Int?
        if let colon = rest.lastIndex(of: ":"), !rest.hasPrefix("[") || rest[..<colon].hasSuffix("]") {
            let digits = rest[rest.index(after: colon)...]
            guard let value = Int(digits), (1...65535).contains(value), !digits.hasPrefix("0") else { return nil }
            host = String(rest[..<colon])
            port = value
        }
        if host.hasPrefix("[") && host.hasSuffix("]") {
            let inner = host.dropFirst().dropLast()
            return !inner.isEmpty && inner.allSatisfy({ $0.isHexDigit || $0 == ":" || $0 == "." }) ? (host, port) : nil
        }
        let label = #/[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?/#
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        guard !labels.isEmpty, host.count <= 253,
              labels.allSatisfy({ $0.count <= 63 && $0.wholeMatch(of: label) != nil }) else { return nil }
        return (host, port)
    }

    /// The suggested public address for a server reached at `apiHost`:
    /// "https://intellistock-mcp." plus its last two labels, when that host is
    /// a public DNS name (a dot, not an IP address, not localhost, not a
    /// tailnet or LAN name). Nil otherwise.
    static func suggestion(apiHost: String?) -> String? {
        guard let raw = apiHost?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !raw.isEmpty else { return nil }
        let host = raw.hasSuffix(".") ? String(raw.dropLast()) : raw
        guard host.contains("."), !host.contains(":"), host != "localhost" else { return nil }
        if host.split(separator: ".").allSatisfy({ $0.allSatisfy(\.isNumber) }) { return nil }
        // Tailnet and LAN names, and the reserved test names (RFC 2606).
        let privateSuffixes = [".ts.net", ".local", ".lan", ".internal", ".home.arpa", ".localhost", ".test", ".invalid", ".example"]
        if privateSuffixes.contains(where: { host.hasSuffix($0) }) { return nil }
        let labels = host.split(separator: ".")
        guard labels.count >= 2 else { return nil }
        return "https://intellistock-mcp." + labels.suffix(2).joined(separator: ".")
    }
}

/// The trusted proxies field: addresses or CIDR ranges, comma, space or
/// new-line separated, at most 20. A light check; the server decides.
nonisolated enum McpTrustedProxies {
    static let max = 20

    static func list(_ text: String) -> [String] {
        text.split(whereSeparator: { $0 == "," || $0.isWhitespace }).map(String.init)
    }

    /// Each problem, in order; empty when every entry looks right.
    static func problems(_ text: String) -> [String] {
        let items = list(text)
        var out: [String] = []
        if items.count > max { out.append("Use at most \(max) trusted proxies") }
        for item in items where !looksLikeNetwork(item) {
            out.append("\(item) is not an IP address or CIDR range")
        }
        return out
    }

    /// An IPv4 or IPv6 address, with an optional /prefix.
    static func looksLikeNetwork(_ text: String) -> Bool {
        let parts = text.split(separator: "/", maxSplits: 1, omittingEmptySubsequences: false)
        let address = parts[0]
        let prefix = parts.count == 2 ? Int(parts[1]) : nil
        if parts.count == 2, prefix == nil { return false }
        if address.contains(":") {
            let ok = address.count >= 2 && address.allSatisfy { $0.isHexDigit || $0 == ":" || $0 == "." }
                && address.filter({ $0 == ":" }).count >= 2
            return ok && (prefix.map { (0...128).contains($0) } ?? true)
        }
        let octets = address.split(separator: ".", omittingEmptySubsequences: false)
        guard octets.count == 4, octets.allSatisfy({ !$0.isEmpty && $0.count <= 3 && $0.allSatisfy(\.isNumber) && Int($0)! <= 255 })
        else { return false }
        return prefix.map { (0...32).contains($0) } ?? true
    }
}

/// The client address headers the proxy step offers, in this order.
nonisolated let kMcpClientIpHeaders = ["x-forwarded-for", "x-real-ip", "cf-connecting-ip"]
