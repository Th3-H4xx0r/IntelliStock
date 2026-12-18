import Foundation
import Observation

/// The screen's four views, in the web page's order. `trading` is Bets: the
/// picked instance's bets and skips.
nonisolated enum TennisTab: String, CaseIterable, Hashable, Sendable {
    case upcoming, results, trading, quality

    var label: String {
        switch self {
        case .upcoming: "Upcoming"
        case .results: "Results"
        case .trading: "Bets"
        case .quality: "Model quality"
        }
    }
}

/// What one refresh loaded, and the selection it was loaded for.
nonisolated struct TennisSnapshot: Sendable {
    let health: TennisHealth
    let tab: TennisTab
    let tour: TennisTour
    /// The instance Bets was asked for; nil asks for the first.
    let instance: String?
    /// Upcoming and Results.
    var page: TennisForecastPage?
    /// Model quality.
    var metrics: TennisMetrics?
    /// The instances, above every view. Nil when the list failed to load:
    /// `tradingError` says why.
    var trading: TennisTradingList?
    var tradingError: String?
    /// Bets: the picked instance's bets and skips (the first instance's
    /// when none is picked, or the picked one is gone).
    var book: TennisInstanceBook?
    /// Bets: that instance's value over time and its demo account.
    var extras: TennisInstanceExtras?
    /// Upcoming and Results: the matches that instance bet on. Nil when
    /// there is no instance or its bets could not be read.
    var betMarks: TennisBetMarks?
}

nonisolated enum TennisContent: Sendable {
    /// GET /tennis/health answered 404: the server's tennis switch is off.
    case switchedOff
    case on(TennisSnapshot)

    /// Whether this content answers `tab`, `tour` and, on Bets, the picked
    /// `instance`. It lags the selection while a switch loads; the
    /// switched-off state answers any.
    func matches(tab: TennisTab, tour: TennisTour, instance: String? = nil) -> Bool {
        switch self {
        case .switchedOff: true
        case .on(let s): s.tab == tab && s.tour == tour && (tab != .trading || s.instance == instance)
        }
    }
}

/// The Tennis screen: /tennis/health, then the selected view's data and the
/// tennis instances listed above every view, refreshed every 30 s (paused in
/// the background) so open bets track the live price. The forecast views only read; the
/// instances, which bet with paper money, can be started, stopped and
/// deleted, and Bets shows the picked one's bets.
@Observable
final class TennisModel {
    static let interval: Duration = .seconds(30)

    private(set) var tab: TennisTab = .upcoming
    private(set) var tour: TennisTour = .both
    /// The instance whose bets Bets shows; nil shows the first.
    private(set) var pickedInstance: String?
    private(set) var state: Loadable<TennisContent> = .loading
    /// A start, stop or delete is in flight.
    private(set) var busy = false

    @ObservationIgnored private let repository: () -> TennisRepository

    init(repository: @escaping () -> TennisRepository) {
        self.repository = repository
    }

    /// The first fetch, then the 30 s poller.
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
        let instance = pickedInstance
        let repo = repository()
        do {
            let content = try await Self.fetch(repo, tab: tab, tour: tour, instance: instance)
            // The selection moved on while this was in flight: the newer
            // selection's own refresh writes the state instead.
            guard tab == self.tab, tour == self.tour, instance == pickedInstance else { return }
            state = .loaded(content)
        } catch where error.isCancellationOrTaskCancelled {
            return
        } catch {
            guard tab == self.tab, tour == self.tour, instance == pickedInstance else { return }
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

    /// An instance tapped in the list: Bets, on its bets and skips (the web
    /// page's pick, which opens Bets from any view).
    func showBets(_ id: String) async {
        guard tab != .trading || id != selectedInstance else { return }
        pickedInstance = id
        tab = .trading
        await refreshNow()
    }

    /// The instance Bets shows: the one loaded once Bets answers the pick,
    /// else the one picked.
    var selectedInstance: String? {
        if showsCurrentSelection, case .on(let s)? = state.value, let book = s.book { return book.instance.id }
        return pickedInstance
    }

    /// The loaded content answers the current selection (false while a
    /// switch of view, tour or Bets' instance loads).
    var showsCurrentSelection: Bool {
        state.value?.matches(tab: tab, tour: tour, instance: pickedInstance) ?? false
    }

    /// Health first: a server with the switch off answers 404 there, and
    /// nothing else is asked of it. The instances load beside every view;
    /// Bets then reads the picked instance's book with its value history
    /// and demo account, and the forecast views read its bets to mark them.
    static func fetch(_ repo: TennisRepository, tab: TennisTab, tour: TennisTour, instance: String? = nil) async throws -> TennisContent {
        guard let health = try await repo.health() else { return .switchedOff }
        var snapshot = TennisSnapshot(health: health, tab: tab, tour: tour, instance: instance)
        // Instances bet on both tours by their own settings: no tour filter.
        async let listing = instanceList(repo.trading)
        switch tab {
        case .upcoming: snapshot.page = try await repo.forecasts(.upcoming, tour: tour)
        case .results: snapshot.page = try await repo.forecasts(.results, tour: tour)
        case .quality: snapshot.metrics = try await repo.metrics(tour: tour)
        case .trading: break
        }
        switch try await listing {
        case .success(let list): snapshot.trading = list
        case .failure(let error): snapshot.tradingError = TennisTradingFormat.errorText(error)
        }
        // A pick that is gone falls back to the first instance, as on the web.
        let instances = snapshot.trading?.instances ?? []
        guard let picked = instances.first(where: { $0.id == instance }) ?? instances.first else {
            return .on(snapshot)
        }
        switch tab {
        case .trading:
            async let book = repo.trading.book(picked.id)
            async let extras = repo.trading.extras(picked.id, account: picked.account?.id)
            snapshot.book = try await book
            snapshot.extras = try await extras
        case .upcoming, .results:
            snapshot.betMarks = try await betMarks(repo.trading, picked)
        case .quality:
            break
        }
        return .on(snapshot)
    }

    /// The matches `instance` bet on. One with no bets is not asked; a book
    /// that fails marks nothing (the forecasts do not need it).
    private static func betMarks(_ trading: TennisTradingRepository, _ instance: TennisTradingInstance) async throws -> TennisBetMarks? {
        guard instance.summary.bets > 0 else { return TennisBetMarks(instance: instance.name, fixtureKeys: []) }
        do {
            return TennisBetMarks(instance: instance.name, fixtureKeys: try await trading.book(instance.id).betFixtureKeys)
        } catch where error.isCancellationOrTaskCancelled {
            throw error
        } catch {
            return nil
        }
    }

    /// The instances, or why they failed: the forecasts do not need them,
    /// so a failed list is said in its own section. Cancellation still throws.
    private static func instanceList(_ trading: TennisTradingRepository) async throws -> Result<TennisTradingList, any Error> {
        do {
            return .success(try await trading.list())
        } catch where error.isCancellationOrTaskCancelled {
            throw error
        } catch {
            return .failure(error)
        }
    }

    // MARK: Instances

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
