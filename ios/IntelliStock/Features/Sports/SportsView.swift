import SwiftUI

/// The Sports tab: Kalshi and Tennis behind one segmented control in the
/// navigation bar. Each half keeps its own title, toolbar and loading; the
/// last one shown is remembered.
struct SportsView: View {
    @AppStorage("sports.section") private var stored = SportsSection.kalshi.rawValue

    var body: some View {
        let section = SportsSection(stored: stored)
        Group {
            switch section {
            case .kalshi: KalshiView()
            case .tennis: TennisView()
            }
        }
        .toolbar {
            ToolbarItem(placement: .principal) {
                Picker("Section", selection: Binding(
                    get: { section },
                    set: { stored = $0.rawValue }
                )) {
                    ForEach(SportsSection.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 220)
            }
        }
    }
}
