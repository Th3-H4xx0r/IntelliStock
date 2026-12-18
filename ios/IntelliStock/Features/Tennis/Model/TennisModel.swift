import Foundation
import Observation

/// The screen's four views, in the web page's order.
nonisolated enum TennisTab: String, CaseIterable, Hashable, Sendable {
    case upcoming, results, trading, quality

    var label: String {
        switch self {
        case .upcoming: "Upcoming"
        case .results: "Results"
        case .trading: "Paper trading"
        case .quality: "Model quality"
        }
    }
}

/// What one refresh loaded, and the selection it was loaded for.
nonisolated struct TennisSnapshot: Sendable {
    let health: TennisHealth
    let tab: TennisTab
    let tour: TennisTour
    /// Upcoming and Results.
    var page: TennisForecastPage?
    /// Model quality.
    var metrics: TennisMetrics?
    /// Paper trading.
    var trading: TennisTradingList?
}

nonisolated enum TennisContent: Sendable {
    /// GET /tennis/health answered 404: the server's tennis switch is off.
    case switchedOff
    case on(TennisSnapshot)

    /// Whether this content answers `tab` and `tour`. It lags the
    /// selection while a switch loads; the switched-off state answers any.
    func matches(tab: TennisTab, tour: TennisTour) -> Bool {
        switch self {
        case .switchedOff: true
        case .on(let s): s.tab == tab && s.tour == tour
        }
    }
}

/// The Tennis screen: /tennis/health, then the selected view's data,
/// refreshed every 60 s (paused in the background) like Token usage.
/// The forecast views only read; Paper trading also starts, stops and
/// deletes tennis instances, which bet with paper money.
@Observable
final class TennisModel {
    static let interval: Duration = .seconds(60)

    private(set) var tab: TennisTab = .upcoming
    private(set) var tour: TennisTour = .both
    private(set) var state: Loadable<TennisContent> = .loading
    /// A start, stop or delete is in flight.
    private(set) var busy = false

    @ObservationIgnored private let repository: () -> TennisRepository

    init(repository: @escaping () -> TennisRepository) {
        self.repository = repository
    }

    /// The first fetch, then the 60 s poller.
    func poll(lifecycle: AppLifecycle?, sleep: @escaping PollingSleep = realPollingSleep) async {
        await refreshNow()
        await PollingLoop(interval: { Self.interval }, sleep: sleep) { [weak self] in
            await self?.refreshNow()
        }
        .run(lifecycle: lifecycle)
    }

    /// Pull to refresh, Retry, each tick, and every selection change.
    func refreshNow() async {
        let tab = tab
        let tour = tour
        let repo = repository()
        do {
            let content = try await Self.fetch(repo, tab: tab, tour: tour)
            // The selection moved on while this was in flight: the newer
            // selection's own refresh writes the state instead.
            guard tab == self.tab, tour == self.tour else { return }
            state = .loaded(content)
        } catch where error.isCancellationOrTaskCancelled {
            return
        } catch {
            guard tab == self.tab, tour == self.tour else { return }
            state = .failed(error)
        }
    }

    func setTab(_ newTab: TennisTab) async {
        guard newTab != tab else { return }
        tab = newTab
        await refreshNow()
    }

    func setTour(_ newTour: TennisTour) async {
        guard newTour != tour else { return }
        tour = newTour
        await refreshNow()
    }

    /// The loaded content answers the current selection (false while a
    /// switch of view or tour loads).
    var showsCurrentSelection: Bool {
        state.value?.matches(tab: tab, tour: tour) ?? false
    }

    /// Health first: a server with the switch off answers 404 there, and
    /// nothing else is asked of it.
    static func fetch(_ repo: TennisRepository, tab: TennisTab, tour: TennisTour) async throws -> TennisContent {
        guard let health = try await repo.health() else { return .switchedOff }
        var snapshot = TennisSnapshot(health: health, tab: tab, tour: tour)
        switch tab {
        case .upcoming: snapshot.page = try await repo.forecasts(.upcoming, tour: tour)
        case .results: snapshot.page = try await repo.forecasts(.results, tour: tour)
        case .quality: snapshot.metrics = try await repo.metrics(tour: tour)
        // Instances bet on both tours by their own settings: no tour filter.
        case .trading: snapshot.trading = try await repo.trading.list()
        }
        return .on(snapshot)
    }

    // MARK: Paper trading

    /// Start a stopped instance or stop a running one, then reload. Returns
    /// the message to show when the server refuses.
    func startStop(_ instance: TennisTradingInstance) async -> String? {
        guard !busy else { return nil }
        busy = true
        defer { busy = false }
        let trading = repository().trading
        do {
            if instance.running {
                try await trading.stop(instance.id)
            } else {
                try await trading.start(instance.id)
            }
        } catch where error.isCancellationOrTaskCancelled {
            return nil
        } catch {
            return TennisTradingFormat.errorText(error)
        }
        await refreshNow()
        return nil
    }

    /// `DELETE /instances/{id}?force=true`, then reload. Throws so the
    /// caller can report.
    func delete(_ id: String) async throws {
        busy = true
        defer { busy = false }
        try await repository().trading.delete(id)
        await refreshNow()
    }
}
