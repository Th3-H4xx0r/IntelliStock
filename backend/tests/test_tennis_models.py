"""Model versions: a calibrated candidate, held-out evaluation and manual promotion."""
from datetime import date

import numpy as np
import pytest

from tennis import model, train
from tennis.history import FEATURES
from tennis.repository import Repository


def season_data(seed=5, per_year=700, first=2008, last=2026, main_scale=1.0):
    """Synthetic matches; on the main tier the true log-odds are main_scale times the rest."""
    rng = np.random.default_rng(seed)
    days, xs, ys, tiers = [], [], [], []
    for year in range(first, last + 1):
        d = np.sort(rng.integers(date(year, 1, 1).toordinal(), date(year, 12, 31).toordinal(), per_year))
        x = rng.normal(size=(per_year, 18))
        tier = np.where(rng.random(per_year) < 0.5, "main", "aux")
        z = (1.5 * x[:, 0] - 1.0 * x[:, 1]) * np.where(tier == "main", main_scale, 1.0)
        y = (rng.random(per_year) < 1 / (1 + np.exp(-z))).astype(int)
        days.append(d); xs.append(x); ys.append(y); tiers.append(tier)
    return np.concatenate(days), np.vstack(xs), np.concatenate(ys), np.concatenate(tiers)


def test_temperature_recovers_a_known_scaling():
    rng = np.random.default_rng(1)
    z = rng.normal(scale=2.0, size=40000)
    y = (rng.random(40000) < 1 / (1 + np.exp(-0.7 * z))).astype(int)
    assert train.temperature(1 / (1 + np.exp(-z)), y) == pytest.approx(0.7, abs=0.03)
    assert train.temperature(np.array([0.6, 0.7]), np.array([1, 1])) == 1.0       # one outcome only: leave alone


def test_probability_applies_the_tier_temperature():
    entry = {"weights": [1.0] + [0.0] * 17, "temperature": {"main": 0.5}}
    x = [2.0] + [0.0] * 17
    assert model.probability(entry, x, "main") == pytest.approx(1 / (1 + np.exp(-1.0)))
    assert model.probability(entry, x, "aux") == pytest.approx(1 / (1 + np.exp(-2.0)))
    assert model.probability({"weights": entry["weights"]}, x, "main") == pytest.approx(1 / (1 + np.exp(-2.0)))


def test_held_out_evaluation_never_lets_later_labels_into_the_fit():
    days, x, y, tiers = season_data()
    base = train.held_out(days, x, y, tiers, 28)
    select = (days > date(2024, 1, 1).toordinal() - 28)
    changed = y.copy()
    changed[select] = 1 - changed[select]
    again = train.held_out(days, x, changed, tiers, 28)
    assert again["temperature"] == base["temperature"]                   # fitted before the selection years
    assert again["fit"]["trained_on"] == base["fit"]["trained_on"]
    assert again["select"]["main"]["reference"]["log_loss"] != base["select"]["main"]["reference"]["log_loss"]
    after = y.copy()
    after[days >= date(2026, 1, 1).toordinal()] = 1 - after[days >= date(2026, 1, 1).toordinal()]
    assert train.held_out(days, x, after, tiers, 28) == base             # 2026 is never read


def test_held_out_report_shape_and_verdict():
    days, x, y, tiers = season_data()
    out = train.held_out(days, x, y, tiers, 28)
    assert out["windows"] == {"fit_until": "2024-01-01", "calibrate": [2015, 2023], "select": [2024, 2025]}
    for tier in ("main", "aux"):
        block = out["select"][tier]
        assert block["n"] > 300 and set(block) >= {"reference", "candidate", "log_loss_change", "log_loss_change_ci"}
        assert block["candidate"]["accuracy"] == block["reference"]["accuracy"]      # scaling never flips a pick
        lo, hi = block["log_loss_change_ci"]
        assert lo <= block["log_loss_change"] <= hi
    assert out["verdict"] in ("pass", "fail") and isinstance(out["reasons"], list)
    assert out["verdict"] == "fail"                 # the synthetic model is already calibrated: nothing to gain


def test_a_tier_the_pooled_fit_overstates_is_corrected_and_passes():
    days, x, y, tiers = season_data(per_year=12000, main_scale=0.35)        # one fit for both tiers is too sure on main
    out = train.held_out(days, x, y, tiers, 28)
    assert out["temperature"]["main"] < 0.85 and out["temperature"]["aux"] > 1.1
    assert out["select"]["main"]["log_loss_change_ci"][1] < 0 and out["verdict"] == "pass"


def artifact(**over):
    tours = {t: {"weights": [0.1] * 18, "rank_weight": 0.4, "trained_on": 5, "latest_training_day": "2025-12-01",
                 "temperature": {"main": 0.9, "aux": 1.05}} for t in ("atp", "wta")}
    doc = {"id": "temp-v1", "kind": "temperature", "parent": "ref18-2026", "features": list(FEATURES), "lag": 28,
           "cutoff": "2026-01-01", "tours": tours, "manifest_sha256": "m", "status": "candidate",
           "evaluation": {"verdict": "pass"}}
    doc.update(over)
    return train.seal(doc)


def test_artifacts_with_a_temperature_validate_and_bad_ones_do_not():
    model.validate_artifact(artifact())
    for bad in (0.0, -1.0, 9.0, float("nan")):
        doc = artifact()
        doc["tours"]["atp"]["temperature"]["main"] = bad
        with pytest.raises(ValueError):
            model.validate_artifact(train.seal(doc))


def test_promotion_is_manual_and_checked(store, capsys):
    repo = Repository(store)
    repo.save_model(artifact())
    assert train.promote(repo, "temp-v1", confirm=False, now="2026-12-18T00:00:00Z") is False
    assert repo.champion() is None and "--confirm" in capsys.readouterr().out
    assert train.promote(repo, "temp-v1", confirm=True, now="2026-12-18T00:00:00Z") is True
    assert repo.champion()["id"] == "temp-v1"
    with pytest.raises(ValueError):
        train.promote(repo, "missing", confirm=True, now="2026-12-18T00:00:00Z")
    failed = artifact(id="temp-v2", evaluation={"verdict": "fail"})
    repo.save_model(failed)
    with pytest.raises(ValueError, match="held-out"):
        train.promote(repo, "temp-v2", confirm=True, now="2026-12-18T00:00:00Z")
    assert train.promote(repo, "temp-v2", confirm=True, now="2026-12-18T00:00:00Z", override="operator accepts") is True
    assert repo.s.get("TennisRuns", "pointer:champion")["note"] == "operator accepts"
