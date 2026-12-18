import Foundation
import Observation

/// One instance's screen: its book (bets and skips, newest first), the
/// strategies, for the preset's name and the edit form, and the hero's
/// value history and demo account.
nonisolated struct TennisInstanceDetail: Hashable, Sendable {
    let book: TennisInstanceBook
    let strategies: TennisStrategies
    var extras = TennisInstanceExtras()
}

/// A tennis instance: GET /tennis/instances/{id}/trades with the strategies,
/// then its value history and demo account, refreshed every 30 s (paused in
/// the background) like the Tennis screen.
/// Start, Stop and Delete use the generic instance routes.
@Observable
final class TennisInstanceModel {
    static let interval: Duration = .seconds(30)

    let instanceId: String
    private(set) var state: Loadable<TennisInstanceDetail> = .loading
    /// A start, stop or delete is in flight.
    private(set) var busy = false

    @ObservationIgnored private let repository: () -> TennisTradingRepository

    init(instanceId: String, repository: @escaping () -> TennisTradingRepository) {
        self.instanceId = instanceId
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

    /// Pull to refresh, Retry, each tick and after every action. A failed
    /// refresh keeps the last book on screen; only a first load shows the error.
    func refreshNow() async {
        let repo = repository()
        let id = instanceId
        do {
            async let book = repo.book(id)
            async let strategies = repo.strategies()
            let loaded = try await book
            let extras = try await repo.extras(id, account: loaded.instance.account?.id)
            state = .loaded(TennisInstanceDetail(book: loaded, strategies: try await strategies, extras: extras))
        } catch where error.isCancellationOrTaskCancelled {
            return
        } catch {
            if state.value == nil { state = .failed(error) }
        }
    }

    var running: Bool { state.value?.book.instance.running ?? false }

    /// Start a stopped instance or stop a running one, then reload. Returns
    /// the message to show when the server refuses.
    func startStop() async -> String? {
        guard !busy else { return nil }
        busy = true
        defer { busy = false }
        let repo = repository()
        do {
            if running {
                try await repo.stop(instanceId)
            } else {
                try await repo.start(instanceId)
            }
        } catch where error.isCancellationOrTaskCancelled {
            return nil
        } catch {
            return TennisTradingFormat.errorText(error)
        }
        await refreshNow()
        return nil
    }

    /// `DELETE /instances/{id}?force=true`. Throws so the caller can report.
    func delete() async throws {
        busy = true
        defer { busy = false }
        try await repository().delete(instanceId)
    }
}
