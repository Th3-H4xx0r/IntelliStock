"""One trader cycle against the in-memory store and a fake demo exchange."""
import pytest

from tennis.repository import Repository
from tennis_trader import book, service, strategy

IID = "inst-1"
KEY = "atp|1|2|739000"
FID = f"forward:{KEY}:primary"
START = "2026-12-20T10:00:00Z"
TID = f"trade:{IID}:{FID}"


def inst(iid=IID, **rules):
    return {"id": iid, "config": strategy.normalize(rules)}


T_BET, T_LATER, T_AFTER = "2026-12-20T04:10:00Z", "2026-12-20T04:11:00Z", "2026-12-20T10:05:00Z"


class Demo:
    def __init__(self, fail=False):
        self.orders, self.cancelled, self.fail, self.filled = [], [], fail, {}
        self.shard, self.shards, self.transfers = 0, {}, []
        self.lookups, self.down, self.page = [], False, None

    def submit_order(self, **kw):
        if self.fail:
            raise RuntimeError("410 gone")
        self.orders.append(kw)

        class Ref:
            broker_order_id, status = f"o{len(self.orders)}", "resting"
        return Ref()

    def cancel_order(self, order_id):
        self.cancelled.append(order_id)
        return True

    def _request(self, method, path, params=None, body=None):
        if path.startswith("/markets/"):                              # which exchange shard a market trades on
            return {"market": {"ticker": path.split("/")[-1], "exchange_index": self.shard}}
        if (method, path) == ("GET", "/portfolio/balance"):
            return {"balance_breakdown": [{"balance": f"{cents / 100:.4f}", "exchange_index": i}
                                          for i, cents in sorted(self.shards.items())]} if self.shards else {}
        if (method, path) == ("POST", "/portfolio/intra_exchange_instance_transfer"):
            self.transfers.append(body)
            cents = body["amount"] // 100
            self.shards[body["source_exchange_shard"]] -= cents
            self.shards[body["destination_exchange_shard"]] = self.shards.get(body["destination_exchange_shard"], 0) + cents
            return {"transfer_id": "t1"}
        if (method, path) == ("GET", "/portfolio/orders"):            # the account's orders, any state, any market
            self.lookups.append(dict(params or {}))
            if self.down:
                raise RuntimeError("503 unavailable")
            rows = [{"order_id": f"o{n}", "client_order_id": o["client_order_id"], "ticker": o["market_ticker"],
                     "status": "resting"} for n, o in enumerate(self.orders, 1)]
            first = int((params or {}).get("cursor") or 0)
            size = self.page or len(rows) or 1
            more = first + size < len(rows)
            return {"orders": rows[first:first + size], "cursor": str(first + size) if more else ""}
        assert (method, path) == ("GET", "/portfolio/fills")
        return {"fills": [{"count_fp": f"{n}.00"} for n in [self.filled.get(params["order_id"])] if n]}


@pytest.fixture
def repo(store):
    r = Repository(store)
    r.upsert_fixture({"id": KEY, "tour": "atp", "a": 1, "b": 2, "a_name": "Alan Able", "b_name": "Bob Baker",
                      "scheduled_start": START, "status": "open", "tournament": "Doha",
                      "listings": {"kalshi": {"event_key": "E1", "a_index": 0, "contracts": ["E1-ABL", "E1-BAK"]}}},
                     "2026-12-19T00:00:00Z")
    r.insert_forecast({"id": FID, "fixture_key": KEY, "run_type": "forward", "status": "issued", "tour": "atp",
                       "a_name": "Alan Able", "b_name": "Bob Baker", "scheduled_start": START, "p_a": 0.70})
    r.add_quote({"fixture_key": KEY, "venue": "kalshi", "observed_at": "2026-12-20T04:05:00Z",
                 "bid_a": 0.58, "ask_a": 0.60, "valid": True, "flags": []})
    return r


def test_a_bet_is_booked_once_and_sent_to_the_demo_exchange(repo):
    demo = Demo()
    assert service.cycle(repo, demo, T_BET, inst())["bets"] == 1
    assert service.cycle(repo, demo, T_LATER, inst())["bets"] == 0          # never twice for one forecast
    trade = repo.trade(TID)
    assert (trade["status"], trade["side"], trade["contracts"], trade["price_cents"]) == ("open", "a", 83, 60)
    assert trade["demo"] == {"status": "resting", "order_id": "o1"}
    assert demo.orders == [dict(market_ticker="E1-ABL", side="yes", action="buy", contracts=83,
                                limit_cents=60, client_order_id=service.order_id(TID))]
    assert len(service.order_id(TID)) == 36 and service.order_id(TID) == service.order_id(TID)


def test_the_paper_bet_stands_when_the_demo_exchange_refuses_or_is_absent(repo):
    service.cycle(repo, Demo(fail=True), T_BET, inst())
    trade = repo.trade(TID)
    assert trade["status"] == "open" and trade["demo"]["status"] == "rejected"
    assert "410 gone" in trade["demo"]["error"]


def test_without_an_account_the_bet_is_still_booked_on_paper(repo):
    service.cycle(repo, None, T_BET, inst())
    assert repo.trade(TID)["demo"] == {"status": "no_account"}


def test_no_edge_is_recorded_as_a_skip_and_nothing_is_sent(repo, store):
    store.replace("TennisForecasts", FID, {**repo.forecast(FID), "p_a": 0.62})
    demo = Demo()
    done = service.cycle(repo, demo, T_BET, inst())
    assert done["skips"] == 1 and demo.orders == []
    assert repo.trade(TID)["reason"] == "no_edge"


def test_it_waits_for_a_price_then_records_that_none_came(repo, store):
    for q in repo.quotes(KEY):
        store.delete("TennisQuotes", q["id"])
    assert service.cycle(repo, Demo(), T_BET, inst()) == {"bets": 0, "skips": 0, "settled": 0}
    assert repo.trade(TID) is None                               # a quote may still arrive
    service.cycle(repo, Demo(), T_AFTER, inst())
    assert repo.trade(TID)["reason"] == "no_price"


def test_at_the_start_the_resting_order_is_cancelled_and_fills_are_counted(repo):
    demo = Demo()
    service.cycle(repo, demo, T_BET, inst())
    demo.filled = {"o1": 30, "someone-elses-order": 50}
    service.cycle(repo, demo, T_AFTER, inst())
    trade = repo.trade(TID)
    assert demo.cancelled == ["o1"]
    assert trade["demo"]["filled"] == 30 and trade["demo"]["closed"] is True
    service.cycle(repo, demo, "2026-12-20T10:10:00Z", inst())
    assert demo.cancelled == ["o1"]                                         # only once


def test_a_graded_match_settles_the_bet(repo):
    demo = Demo()
    service.cycle(repo, demo, T_BET, inst())
    demo.filled = {"o1": 30, "someone-elses-order": 50}
    service.cycle(repo, demo, T_AFTER, inst())
    repo.add_grade(FID, {"graded": True, "y": 1, "correct": True, "final": True, "outcome_revision": 1})
    assert service.cycle(repo, demo, "2026-12-20T13:00:00Z", inst())["settled"] == 1
    trade = repo.trade(TID)
    assert (trade["status"], trade["won"], trade["pnl_cents"]) == ("settled", True, 83 * 40 - 140)
    assert trade["demo"]["pnl_cents"] == 30 * 40 - 51                       # ceil(0.07*30*0.24*100)


def test_an_ungradeable_match_is_void(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, {"graded": False, "excluded": "incomplete", "final": True, "outcome_revision": 1})
    service.cycle(repo, None, "2026-12-20T13:00:00Z", inst())
    trade = repo.trade(TID)
    assert (trade["status"], trade["pnl_cents"]) == ("void", 0)


def test_the_next_stake_uses_the_bankroll_after_results(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, {"graded": True, "y": 0, "correct": False, "final": True, "outcome_revision": 1})
    service.cycle(repo, None, "2026-12-20T13:00:00Z", inst())
    assert service.equity(repo, inst()) == 100_000 - 83 * 60 - 140


def test_two_instances_keep_separate_books(repo):
    service.cycle(repo, None, T_BET, inst())
    service.cycle(repo, None, T_BET, inst("inst-2", min_edge=0.20, bankroll_dollars=500))
    assert repo.trade(TID)["action"] == "buy"
    other = repo.trade(f"trade:inst-2:{FID}")
    assert (other["action"], other["reason"], other["instance_id"]) == ("skip", "no_edge", "inst-2")
    assert [t["id"] for t in repo.trades("inst-2")] == [other["id"]]
    assert service.equity(repo, inst("inst-2", bankroll_dollars=500)) == 50_000


def test_no_account_means_paper_only():
    assert service.demo_client(None) is None
    assert service.demo_client({}) is None


@pytest.mark.parametrize("row", [
    {"id": "b1", "brokerage_type": "kalshi", "kalshi_environment": "live", "kalshi_key_id": "k", "kalshi_private_key": "x"},
    {"id": "b2", "brokerage_type": "alpaca", "key": "k"},
    {"id": "b3", "brokerage_type": "kalshi", "kalshi_key_id": "k", "kalshi_private_key": "x"},   # environment missing
])
def test_a_client_is_only_ever_built_for_the_demo_exchange(row):
    with pytest.raises(ValueError):
        service.demo_client(row)


def test_open_bets_tie_up_money_until_they_settle(repo, store):
    for n in range(2, 30):                                   # 28 more matches, all with the same edge
        key = f"atp|{n}|99|739000"
        repo.upsert_fixture({**repo.fixture(KEY), "id": key}, "2026-12-19T00:00:00Z")
        repo.insert_forecast({**repo.forecast(FID), "id": f"forward:{key}:primary", "fixture_key": key})
        repo.add_quote({"fixture_key": key, "venue": "kalshi", "observed_at": "2026-12-20T04:05:00Z",
                        "bid_a": 0.58, "ask_a": 0.60, "valid": True, "flags": []})
    service.cycle(repo, None, T_BET, inst())
    staked = sum(t["stake_cents"] + t["fee_cents"] for t in repo.trades(IID) if t["action"] == "buy")
    assert 95_000 < staked <= 100_000                        # 29 bets at 5% would be $1,450


def test_an_order_that_was_never_sent_is_sent_on_the_next_pass(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.update_trade(TID, {"demo": {"status": "unsent"}})   # the process died between booking and sending
    demo = Demo()
    service.cycle(repo, demo, T_LATER, inst())
    assert len(demo.orders) == 1 and repo.trade(TID)["demo"]["status"] == "resting"
    service.cycle(repo, demo, "2026-12-20T04:12:00Z", inst())
    assert len(demo.orders) == 1


def test_an_order_the_exchange_calls_pending_is_not_sent_again(repo):
    class Slow(Demo):
        def submit_order(self, **kw):
            ref = super().submit_order(**kw)
            ref.status = "pending"
            return ref
    demo = Slow()
    service.cycle(repo, demo, T_BET, inst())
    service.cycle(repo, demo, T_LATER, inst())
    assert len(demo.orders) == 1 and repo.trade(TID)["demo"]["order_id"] == "o1"


def test_a_no_bet_is_sent_as_a_sale_of_yes_at_the_complement(repo, store):
    store.replace("TennisForecasts", FID, {**repo.forecast(FID), "p_a": 0.30})   # the edge is on Baker at 42c
    demo = Demo()
    service.cycle(repo, demo, T_BET, inst())
    assert [(o["market_ticker"], o["action"], o["limit_cents"]) for o in demo.orders] == [("E1-ABL", "sell", 58)]
    assert repo.trade(TID)["price_cents"] == 42


def test_a_match_that_is_voided_or_never_resolved_returns_the_stake(repo, store):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, {"graded": False, "excluded": "void", "final": False, "outcome_revision": 1})
    service.cycle(repo, None, "2026-12-20T13:00:00Z", inst())
    assert repo.trade(TID)["status"] == "void"


def test_an_expired_match_returns_the_stake(repo, store):
    service.cycle(repo, None, T_BET, inst())
    store.replace("TennisFixtures", KEY, {**repo.fixture(KEY), "status": "expired", "settled": True})
    service.cycle(repo, None, "2026-12-27T13:00:00Z", inst())
    trade = repo.trade(TID)
    assert (trade["status"], trade["pnl_cents"], trade["reason"]) == ("void", 0, "expired")


# A corrected result -------------------------------------------------------------------------------
T_GRADED, T_RECORD = "2026-12-20T13:00:00Z", "2026-12-21T09:00:00Z"


def grade(y=None, final=False, revision=1, excluded=None):
    if excluded:
        return {"graded": False, "excluded": excluded, "final": final, "outcome_revision": revision}
    return {"graded": True, "y": y, "correct": y == 1, "final": final, "outcome_revision": revision}


def test_a_corrected_result_re_settles_the_bet_and_the_book_follows(repo):
    demo = Demo()
    service.cycle(repo, demo, T_BET, inst())
    demo.filled = {"o1": 30}
    service.cycle(repo, demo, T_AFTER, inst())
    repo.add_grade(FID, grade(y=1))                                   # a venue says Able won
    service.cycle(repo, demo, T_GRADED, inst())
    assert repo.trade(TID)["pnl_cents"] == 83 * 40 - 140 and repo.trade(TID)["demo"]["pnl_cents"] == 30 * 40 - 51
    repo.add_grade(FID, grade(y=0, final=True, revision=2))           # the match record says Baker did
    done = service.cycle(repo, demo, T_RECORD, inst())
    trade = repo.trade(TID)
    assert (trade["status"], trade["won"], trade["pnl_cents"]) == ("settled", False, -(83 * 60) - 140)
    assert (trade["outcome_revision"], trade["grade_final"], trade["settled_at"]) == (2, True, T_RECORD)
    assert trade["demo"]["pnl_cents"] == -(30 * 60) - 51
    assert trade["corrections"] == [{"at": T_RECORD, "was": {
        "status": "settled", "won": True, "pnl_cents": 83 * 40 - 140, "reason": None,
        "outcome_revision": 1, "settled_at": T_GRADED}}]
    assert done["corrected"] == 1
    summary = book.summary(repo.trades(IID), service.start_cents(inst()))
    assert (summary["settled"], summary["won"], summary["pnl_cents"]) == (1, 0, -(83 * 60) - 140)
    assert service.equity(repo, inst()) == 100_000 - 83 * 60 - 140
    assert "corrected" not in service.cycle(repo, demo, "2026-12-21T09:01:00Z", inst())   # once


def test_a_venue_void_that_the_record_decides_is_settled(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, grade(excluded="void"))
    service.cycle(repo, None, T_GRADED, inst())
    assert repo.trade(TID)["status"] == "void"
    repo.add_grade(FID, grade(y=1, final=True, revision=2))
    service.cycle(repo, None, T_RECORD, inst())
    trade = repo.trade(TID)
    assert (trade["status"], trade["won"], trade["pnl_cents"]) == ("settled", True, 83 * 40 - 140)
    assert [(c["was"]["status"], c["was"]["reason"]) for c in trade["corrections"]] == [("void", "void")]


def test_a_venue_result_the_record_finds_incomplete_is_void(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, grade(y=1))
    service.cycle(repo, None, T_GRADED, inst())
    repo.add_grade(FID, grade(excluded="incomplete", final=True, revision=2))     # a retirement: no result
    service.cycle(repo, None, T_RECORD, inst())
    trade = repo.trade(TID)
    assert (trade["status"], trade["pnl_cents"], trade["reason"], trade["won"]) == ("void", 0, "incomplete", None)
    assert service.equity(repo, inst()) == 100_000


def test_the_record_wins_over_a_provisional_reading_that_comes_after_it(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, grade(y=1, final=True))
    repo.add_grade(FID, grade(y=0, revision=2))                       # a stray venue reading after the record
    service.cycle(repo, None, T_GRADED, inst())
    service.cycle(repo, None, T_RECORD, inst())
    trade = repo.trade(TID)
    assert (trade["won"], trade["outcome_revision"], trade["grade_final"]) == (True, 1, True)
    assert "corrections" not in trade


def test_a_result_the_record_confirms_is_not_a_correction(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, grade(y=1))
    service.cycle(repo, None, T_GRADED, inst())
    repo.add_grade(FID, grade(y=1, final=True, revision=2))
    done = service.cycle(repo, None, T_RECORD, inst())
    trade = repo.trade(TID)
    assert (trade["won"], trade["pnl_cents"], trade["settled_at"]) == (True, 83 * 40 - 140, T_GRADED)
    assert (trade["grade_final"], trade["outcome_revision"]) == (True, 2)
    assert "corrections" not in trade and "corrected" not in done


def test_a_result_is_not_reopened_after_the_forecaster_stops_grading_it(repo):
    service.cycle(repo, None, T_BET, inst())
    repo.add_grade(FID, grade(y=1))
    service.cycle(repo, None, T_GRADED, inst())
    repo.add_grade(FID, grade(y=0, final=True, revision=2))
    service.cycle(repo, None, "2027-02-10T09:00:00Z", inst())       # 52 days on
    assert repo.trade(TID)["won"] is True


# An order the process died while sending ----------------------------------------------------------
class Died(BaseException):
    """The process stops here: nothing after this line runs."""


class DiesWhileSending(Demo):
    def __init__(self, taken):
        super().__init__()
        self.taken, self.dying = taken, True

    def submit_order(self, **kw):
        if not self.dying:
            return super().submit_order(**kw)
        if self.taken:                                                # the exchange has it, the book never hears
            super().submit_order(**kw)
        raise Died()


def test_the_intent_is_recorded_before_the_order_goes_out(repo):
    seen = []

    class Watched(Demo):
        def submit_order(self, **kw):
            seen.append(repo.trade(TID)["demo"])
            return super().submit_order(**kw)
    service.cycle(repo, Watched(), T_BET, inst())
    assert seen == [{"status": "sending", "client_order_id": service.order_id(TID)}]
    assert repo.trade(TID)["demo"] == {"status": "resting", "order_id": "o1"}


def test_an_order_the_exchange_took_before_the_process_died_is_adopted_not_sent_again(repo):
    demo = DiesWhileSending(taken=True)
    with pytest.raises(Died):
        service.cycle(repo, demo, T_BET, inst())
    assert repo.trade(TID)["demo"] == {"status": "sending", "client_order_id": service.order_id(TID)}
    demo.dying = False
    service.cycle(repo, demo, T_LATER, inst())
    assert len(demo.orders) == 1 and repo.trade(TID)["demo"] == {"status": "resting", "order_id": "o1"}
    service.cycle(repo, demo, "2026-12-20T04:12:00Z", inst())
    assert len(demo.orders) == 1 and len(demo.lookups) == 1               # looked up once, then known


def test_an_order_the_exchange_never_got_is_sent_on_the_next_pass(repo):
    demo = DiesWhileSending(taken=False)
    with pytest.raises(Died):
        service.cycle(repo, demo, T_BET, inst())
    demo.dying = False
    service.cycle(repo, demo, T_LATER, inst())
    assert len(demo.orders) == 1 and repo.trade(TID)["demo"] == {"status": "resting", "order_id": "o1"}
    assert demo.orders[0]["client_order_id"] == service.order_id(TID)


def test_while_the_exchange_cannot_say_nothing_is_sent_again(repo):
    demo = DiesWhileSending(taken=True)
    with pytest.raises(Died):
        service.cycle(repo, demo, T_BET, inst())
    demo.dying, demo.down = False, True
    service.cycle(repo, demo, T_LATER, inst())
    assert len(demo.orders) == 1 and repo.trade(TID)["demo"]["status"] == "sending"
    service.cycle(repo, None, "2026-12-20T04:12:00Z", inst())             # no account this pass: still unknown
    assert repo.trade(TID)["demo"]["status"] == "sending"
    demo.down = False
    service.cycle(repo, demo, "2026-12-20T04:13:00Z", inst())
    assert len(demo.orders) == 1 and repo.trade(TID)["demo"] == {"status": "resting", "order_id": "o1"}


def test_an_order_found_on_a_later_page_is_still_adopted(repo):
    demo = DiesWhileSending(taken=True)
    demo.orders = [{"market_ticker": "E9-ELSE", "client_order_id": f"someone-else-{n}"} for n in range(5)]
    with pytest.raises(Died):
        service.cycle(repo, demo, T_BET, inst())
    demo.dying, demo.page = False, 2
    service.cycle(repo, demo, T_LATER, inst())
    assert len(demo.orders) == 6 and repo.trade(TID)["demo"] == {"status": "resting", "order_id": "o6"}


def test_after_the_start_an_adopted_order_is_cancelled_and_a_missing_one_is_not_sent(repo):
    demo = DiesWhileSending(taken=True)
    with pytest.raises(Died):
        service.cycle(repo, demo, T_BET, inst())
    demo.dying, demo.filled = False, {"o1": 12}
    service.cycle(repo, demo, T_AFTER, inst())
    trade = repo.trade(TID)
    assert demo.cancelled == ["o1"] and (trade["demo"]["filled"], trade["demo"]["closed"]) == (12, True)

    repo.update_trade(TID, {"demo": {"status": "sending", "client_order_id": service.order_id(TID)}})
    empty = Demo()                                                    # an exchange that never got it
    service.cycle(repo, empty, "2026-12-20T10:06:00Z", inst())
    assert empty.orders == [] and repo.trade(TID)["demo"] == {"status": "unsent"}


# Kalshi's exchange shards -------------------------------------------------------------------------
def test_an_order_is_funded_on_the_shard_its_market_trades_on(repo):
    demo = Demo()
    demo.shard, demo.shards = 3, {0: 100_000, 1: 0, 3: 1_000}         # $1,000 on shard 0, $10 on the market's
    service.cycle(repo, demo, T_BET, inst())
    need = 83 * 60 + repo.trade(TID)["fee_cents"] + service.SHARD_BUFFER_CENTS
    assert demo.transfers == [{"source": "event_contract", "destination": "event_contract",
                               "amount": (need - 1_000) * 100, "source_exchange_shard": 0,
                               "destination_exchange_shard": 3}]
    assert repo.trade(TID)["demo"]["status"] == "resting" and len(demo.orders) == 1


def test_no_transfer_when_the_shard_already_holds_the_cost_or_the_exchange_reports_no_shards(repo):
    demo = Demo()
    demo.shard, demo.shards = 3, {0: 100_000, 3: 50_000}
    service.cycle(repo, demo, T_BET, inst())
    assert demo.transfers == [] and len(demo.orders) == 1
    plain = Demo()                                                    # an exchange with no breakdown at all
    assert service._fund(plain, repo.trade(TID)) is None and plain.transfers == []


def test_a_no_bet_is_funded_at_the_price_of_the_other_side(repo):
    demo = Demo()
    demo.shard, demo.shards = 2, {0: 100_000}
    trade = {"ticker": "E1-ABL", "contracts": 10, "order_action": "sell", "order_limit_cents": 30, "fee_cents": 20}
    service._fund(demo, trade)
    assert demo.transfers[0]["amount"] == (10 * 70 + 20 + service.SHARD_BUFFER_CENTS) * 100


def test_a_funding_failure_still_lets_the_order_be_tried(repo):
    demo = Demo()
    demo.shard, demo.shards = 3, {0: 100_000}
    demo._request = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503"))
    service.cycle(repo, demo, T_BET, inst())
    assert len(demo.orders) == 1


# the news check ------------------------------------------------------------------------------------
from tennis_trader import news as news_check   # noqa: E402

CALM = {"concern": "none", "kind": "", "evidence": ""}
HEADLINES = {
    "Alan Able": [{"title": f"Able story {n}", "source": "Desk", "published": "2026-12-19", "url": f"https://n/{n}"}
                  for n in range(5)],
    "Bob Baker": [{"title": "Baker pulls out of Doha with a back injury", "source": "Tennis World",
                   "published": "2026-12-18", "url": "https://n/b"}],
}


def reading(a="none", b="none", summary=""):
    side = lambda c: {"concern": c, "kind": "" if c == "none" else "injury", "evidence": ""}   # noqa: E731
    return {"a": side(a), "b": side(b), "summary": summary}


class News:
    """A fake fetch and ask: who was looked up, which model was asked, and one reply."""

    def __init__(self, reply=None, fail=None, found=None):
        self.reply, self.fail = reading() if reply is None else reply, fail
        self.found = HEADLINES if found is None else found
        self.fetched, self.asked = [], []

    def fetch(self, name, **kw):
        self.fetched.append(name)
        if self.fail:
            raise self.fail
        return self.found.get(name, [])

    def ask(self, prompt, *, system, model):
        self.asked.append(model)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def run(repo, n, rules=None, demo=None, at=T_BET):
    return service.cycle(repo, demo or Demo(), at, inst(**{"news_mode": "adjust", **(rules or {})}),
                         fetch=n.fetch, ask=n.ask)


def test_with_the_news_check_off_nothing_is_fetched_or_asked(repo):
    n = News(reply=reading(a="major"))
    service.cycle(repo, Demo(), T_BET, inst(), fetch=n.fetch, ask=n.ask)
    assert (n.fetched, n.asked) == ([], []) and "news" not in repo.trade(TID)
    assert repo.trade(TID)["action"] == "buy"


def test_news_against_the_backed_player_turns_a_bet_into_a_pass(repo):
    n, demo = News(reply=reading(a="major", summary="Able is carrying a wrist injury.")), Demo()
    assert run(repo, n, demo=demo)["skips"] == 1
    trade = repo.trade(TID)
    assert (trade["action"], trade["reason"], demo.orders) == ("skip", "no_edge", [])     # 0.70 - 0.08 = 0.62
    assert n.fetched == ["Alan Able", "Bob Baker"] and n.asked == [news_check.DEFAULT_MODEL]
    assert trade["news"] == {
        "assessment": {**reading(a="major", summary="Able is carrying a wrist injury."), "model": news_check.DEFAULT_MODEL},
        "shift": pytest.approx(-0.08),
        "headlines": {"a": [{"title": f"Able story {k}", "source": "Desk", "published": "2026-12-19"} for k in range(3)],
                      "b": [{"title": "Baker pulls out of Doha with a back injury", "source": "Tennis World",
                             "published": "2026-12-18"}]}}


def test_news_against_the_opponent_turns_a_near_miss_into_a_bet(repo, store):
    store.replace("TennisForecasts", FID, {**repo.forecast(FID), "p_a": 0.62})       # 3.3 points short alone
    n, demo = News(reply=reading(b="major", summary="Baker withdrew from Doha.")), Demo()
    assert run(repo, n, demo=demo)["bets"] == 1
    trade = repo.trade(TID)
    assert (trade["action"], trade["side"], trade["contracts"]) == ("buy", "a", 83)
    assert trade["p"] == pytest.approx(0.62) and trade["p_news"] == pytest.approx(0.70)
    assert trade["news"]["shift"] == pytest.approx(0.08) and len(demo.orders) == 1


def test_the_largest_move_is_the_instances_own(repo, store):
    store.replace("TennisForecasts", FID, {**repo.forecast(FID), "p_a": 0.62})
    n = News(reply=reading(b="minor"))
    run(repo, n, rules={"news_max_shift": 0.2, "news_model": "Haiku 4.5 Low"})
    trade = repo.trade(TID)
    assert trade["news"]["shift"] == pytest.approx(0.1) and trade["p_news"] == pytest.approx(0.72)
    assert n.asked == ["Haiku 4.5 Low"] and trade["news"]["assessment"]["model"] == "Haiku 4.5 Low"


def test_a_failed_fetch_never_stops_the_cycle(repo):
    n, demo = News(fail=RuntimeError("Google said no")), Demo()
    assert run(repo, n, demo=demo)["bets"] == 1                       # as if there were no news check
    trade = repo.trade(TID)
    assert trade["news"] == {"error": "RuntimeError: Google said no"} and "p_news" not in trade
    assert n.asked == [] and len(demo.orders) == 1


def test_a_failed_llm_call_bets_without_news(repo):
    n = News(reply=RuntimeError("401 unauthorized"))
    assert run(repo, n)["bets"] == 1
    trade = repo.trade(TID)
    assert trade["news"]["error"] == "RuntimeError: 401 unauthorized" and trade["news"]["shift"] == 0.0
    assert trade["news"]["assessment"]["a"] == CALM and "p_news" not in trade


def test_no_headlines_for_either_player_asks_nothing(repo):
    n = News(reply=reading(a="major"), found={})
    run(repo, n)
    trade = repo.trade(TID)
    assert n.asked == [] and trade["action"] == "buy" and trade["news"]["shift"] == 0.0
    assert trade["news"]["headlines"] == {"a": [], "b": []} and "error" not in trade["news"]


def test_a_match_is_read_once_per_instance(repo):
    n = News(reply=reading(a="minor"))
    run(repo, n)
    run(repo, n, at=T_LATER)
    service.cycle(repo, Demo(), T_LATER, inst("inst-2", news_mode="adjust"), fetch=n.fetch, ask=n.ask)
    assert len(n.asked) == 2 and len(n.fetched) == 4                  # one reading each for two instances


def test_only_a_bet_or_a_near_miss_is_checked(repo, store):
    n = News(reply=reading(b="major"))
    run(repo, n, rules={"tours": ["wta"]})                            # outside the strategy: no news needed
    assert repo.trade(TID)["reason"] == "outside_strategy" and n.fetched == []
    for q in repo.quotes(KEY):
        store.delete("TennisQuotes", q["id"])
    service.cycle(repo, Demo(), T_BET, inst("inst-2", news_mode="adjust"), fetch=n.fetch, ask=n.ask)
    assert n.fetched == []                                            # waiting for a price
