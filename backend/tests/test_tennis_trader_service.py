"""One trader cycle against the in-memory store and a fake demo exchange."""
import pytest

from tennis.repository import Repository
from tennis_trader import service, strategy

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
