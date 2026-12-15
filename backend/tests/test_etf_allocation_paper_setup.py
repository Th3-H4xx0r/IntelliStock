"""The ETF allocation paper setup script: what it writes and what it refuses."""
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(_ROOT, "scripts"))

import etf_allocation_paper_setup as setup  # noqa: E402
import strategy_etf_allocation_live as live  # noqa: E402


class Api:
    def __init__(self, instances=(), docs=()):
        self.instances, self.docs, self.calls = list(instances), list(docs), []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if (method, path) == ("GET", "/instances"):
            return 200, {"instances": self.instances}
        if (method, path) == ("GET", "/strategies"):
            return 200, {"strategies": self.docs}
        if (method, path) == ("POST", "/strategies"):
            return 200, {"id": 213}
        if method == "GET" and path == f"/instances/{setup.INSTANCE_ID}":
            if not any(c[:2] == ("POST", "/instances") for c in self.calls):
                raise SystemExit("404 not found")
            return 200, {"id": setup.INSTANCE_ID, "strategy_id": 213,
                         "brokerage_id": setup.BROKERAGE_ID, "runCommand": False}
        return 200, {}


def test_it_creates_a_stopped_paper_instance_for_slow_2x_only():
    api = Api()
    assert setup.main(api) == 0
    doc = next(b for m, p, b in api.calls if (m, p) == ("POST", "/strategies"))
    cfg = doc["strategies"][0]["config"]
    assert doc["strategies"][0]["strategy"] == "strategy_etf_allocation"
    assert cfg["profile"] == "slow_2x" and cfg["live_seed_usd"] == 6000.0
    assert cfg[live.ENABLE_FLAG] is True and cfg[live.LIVE_FLAG] is True
    assert live.paper_live_config(doc["strategies"]) is not None
    created = next(b for m, p, b in api.calls if (m, p) == ("POST", "/instances"))
    assert created["brokerage_id"] == setup.BROKERAGE_ID != setup.REAL_MONEY_BROKERAGE_ID
    assert created["stocks"][:2] == setup.ARGV_PADS  # broker.py reads two as key and secret
    assert sorted(created["stocks"][2:]) == ["BIL", "GLD", "IEF", "QLD", "QQQ", "SPY", "SSO"]
    assert not set(setup.ARGV_PADS) & set(created["stocks"][2:])
    patched = next(b for m, p, b in api.calls if m == "PATCH")
    assert patched["stocks"] == created["stocks"]
    assert not any("start" in p for _, p, _ in api.calls)


@pytest.mark.parametrize("doc_id", ["200", "201", "212"])
def test_it_never_writes_a_protected_document(doc_id):
    api = Api(docs=[{"id": doc_id, "name": setup.DOC_NAME}])
    with pytest.raises(SystemExit, match="REFUSING"):
        setup.main(api)
    assert not any(m == "PUT" for m, _, _ in api.calls)


def test_it_refuses_an_order_lineage_collision_on_the_account():
    api = Api(instances=[{"id": "slow2x-et-other", "brokerage_id": setup.BROKERAGE_ID}])
    with pytest.raises(SystemExit, match="lineage"):
        setup.main(api)
    assert setup.lineage_key("strategy-ht-paper") == setup.lineage_key("strategy-lab-paper")
