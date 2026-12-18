import Foundation

/// The two halves of the Sports tab: the Kalshi prediction-market desk and the
/// tennis forecasts. The raw value is what `@AppStorage` keeps.
enum SportsSection: String, CaseIterable, Identifiable {
    case kalshi, tennis

    var id: String { rawValue }

    var title: String {
        switch self {
        case .kalshi: "Kalshi"
        case .tennis: "Tennis"
        }
    }

    /// The section a stored value names; Kalshi for anything unknown.
    init(stored: String) {
        self = SportsSection(rawValue: stored) ?? .kalshi
    }
}
