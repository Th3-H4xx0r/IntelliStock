"""The stored-forecast report: counts, scores, intervals, calibration, venue comparison."""
import pytest

from tennis import report
from tennis.repository import Repository


def put(repo, i, p, *, y=None, final=True, excluded=None, status="issued", reason=None, tour="atp",
        tier="main", surface="Hard", tournament="Doha", cohort="h6", start="2026-12-10T15:00:00Z",
        p_rank=0.6, p_elo=0.4, kalshi=None):
    key = f"k{i}"
    fid = f"forward:{key}:primary" if status == "issued" else f"forward:{key}:skip:{reason}"
    doc = {"id": fid, "fixture_key": key, "run_type": "forward", "status": status, "tour": tour, "tier": tier,
           "surface": surface, "tournament": tournament, "cohort": cohort, "scheduled_start": start,
           "issued_at": "2026-12-10T09:00:00Z", "a_name": "A", "b_name": "B"}
    if status == "issued":
        doc.update(p_a=p, pick="a" if p > 0.5 else "b", p_rank=p_rank, p_elo=p_elo)
    else:
        doc["reason"] = reason
    repo.insert_forecast(doc)
    if y is not None:
        repo.add_grade(fid, {"graded": True, "y": y, "correct": (p > 0.5) == (y == 1), "final": final})
    if excluded:
        repo.add_grade(fid, {"graded": False, "excluded": excluded, "final": True})
    if kalshi is not None:
        repo.add_quote({"fixture_key": key, "venue": "kalshi", "observed_at": "2026-12-10T09:00:00Z",
                        "mid_a": kalshi, "valid": True, "flags": []})


@pytest.fixture
def repo(store):
    r = Repository(store)
    put(r, 1, 0.80, y=1, kalshi=0.70)
    put(r, 2, 0.70, y=0, kalshi=0.60)
    put(r, 3, 0.35, y=0, final=False, tour="wta", surface="Clay", tournament="Rome")
    put(r, 4, 0.90, excluded="incomplete")
    put(r, 5, 0.55)                                                    # not resolved yet
    put(r, 6, None, status="skipped", reason="missing_rank")
    put(r, 7, None, status="skipped", reason="missing_rank")
    put(r, 1, None, status="skipped", reason="ranking_stale")          # k1 was forecast later: not a skip
    put(r, 8, 0.65, y=1, cohort="late_listing")
    put(r, 9, 0.75, y=1, start="2026-10-01T15:00:00Z")                 # outside the window
    return r


def rows(repo):
    return report.collect(repo, "2026-12-01T00:00:00Z", "2026-12-31T00:00:00Z")


def test_counts_separate_every_state(repo):
    out = report.build(rows(repo))
    assert out["counts"] == {"fixtures": 8, "issued": 6, "skipped": 2, "skip_reasons": {"missing_rank": 2},
                             "graded": 4, "final": 3, "provisional": 1, "excluded": 1, "pending": 1}


def test_scores_and_interval_come_from_graded_rows_only(repo):
    out = report.build(rows(repo))
    assert (out["model"]["n"], out["model"]["correct"]) == (4, 3)
    assert out["model"]["accuracy"] == pytest.approx(0.75)
    lo, hi = out["model"]["accuracy_ci"]
    assert 0.30 < lo < 0.75 < hi < 0.96
    assert out["ranking"]["correct"] == 2 and out["elo"]["correct"] == 2           # same four matches
    assert sum(b["n"] for b in out["bands"]) == 4 and out["thresholds"][0]["n"] == 4
    assert out["venues"]["forecast"]["kalshi"]["n"] == 2


def test_filters_narrow_the_rows(repo):
    r = rows(repo)
    assert report.build(report.select(r, tour="wta"))["model"]["n"] == 1
    assert report.build(report.select(r, cohort="h6"))["model"]["n"] == 3
    assert report.build(report.select(r, surface="Clay", tournament="rome"))["counts"]["issued"] == 1
    assert report.build(report.select(r, min_confidence=0.75))["counts"]["issued"] == 2
    assert report.build(report.select(r, tier="aux"))["counts"]["fixtures"] == 0
    assert report.build(report.select(r, final_only=True))["model"]["n"] == 3


def test_an_empty_report_has_nulls_and_zero_counts(store):
    out = report.build(report.collect(Repository(store), "2026-12-01T00:00:00Z", "2026-12-31T00:00:00Z"))
    assert out["counts"]["fixtures"] == 0 and out["model"]["accuracy"] is None
    assert out["model"]["accuracy_ci"] is None and out["calibration"] is None


def test_runs_and_models_can_be_listed(store):
    repo = Repository(store)
    repo.save_model({"id": "ref18-2026", "status": "candidate"})
    repo.set_champion("ref18-2026", "t")
    repo.save_run({"id": "replay:28:2026-12-18T00:00:00Z", "kind": "replay", "summary": {"graded": 5}})
    assert [m["id"] for m in repo.models()] == ["ref18-2026"]
    assert [r["id"] for r in repo.runs()] == ["replay:28:2026-12-18T00:00:00Z"]       # no lease, health or pointer rows
    assert repo.run("replay:28:2026-12-18T00:00:00Z")["summary"] == {"graded": 5}
    assert repo.run("worker:lease") is None and repo.run("nope") is None
    repo.add_grade("f", {"final": False}); repo.add_grade("f", {"final": True})
    assert [g["revision"] for g in repo.grades("f")] == [1, 2]
