# Tennis PR 1: offline core and replay — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reproduce the verified 18-feature tennis model inside `backend/tennis` with parity against the benchmark, plus leakage tests and a replay CLI.

**Architecture:** A pure core (`history`, `timeline`, `model`, `metrics`) with no I/O, an archive loader, and a replay CLI that composes them. The forward worker in PR 2 reuses the same `Timeline`.

**Tech Stack:** Python 3.11+, numpy, pandas, scikit-learn (already in `backend/requirements.txt`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-tennis-forecasting-design.md`

## Global Constraints

- New files only. No existing symbol is edited in this PR.
- `backend/tennis` imports nothing from `kalshi.client`, `kalshi.signing`, `broker`, `broker_adapters`, `live_orders`, `instance`, `server`.
- Feature order is exactly: rank elo court serve return_pts first_in first_won second_won ace df bp_save form minutes absence age experience h2h bo5.
- Reference behaviour is `research/tennis-2026-12-17-benchmark/history.py` and `forecast.py`; do not change formulas, priors or delays.
- Parity: features and probabilities within 1e-9 using stored fold weights; refit within 1e-6.
- Totals at lag 28: 593,718 graded, 399,531 correct, 19,975 at ≥90%.
- Data is CC BY-NC-SA; the 29 MiB ledger and raw files are never committed.
- Run `gitnexus detect_changes` before each commit. Push, do not merge.

## Review Focus

1. A result dated after the forecast's release window reaches a feature → forecast must be unchanged when that result is altered (Task 3 tests).
2. Players passed in the opposite order → probability must complement to 1 within 1e-10 (Task 2 test).
3. A player with no history, no birth date, or invalid box-score numbers → priors apply, no NaN (Task 1 tests).
4. Ranking release missing, too fresh (<10 days) or too old (>35 days) → no forecast row, but the result still updates state later (Task 3 test).
5. Two matches on the same day → neither can inform the other, whatever their order (Task 3 test).

---

### Task 1: Player state (`backend/tennis/history.py`)

**Files:** Create `backend/tennis/__init__.py`, `backend/tennis/history.py`; Test `backend/tests/test_tennis_history.py`. Also copy the research package to `research/tennis-2026-12-17-benchmark/` (scripts, PROTOCOL.md, CLAUDE_HANDOFF.md, START_HERE.md, requirements.txt, inputs.sha256, ledger.sha256, results/, and the earlier study folder), excluding `ledger.csv.gz`, the ZIP, `.venv`, `replay`.

**Produces:**
- `FEATURES: tuple[str, ...]` (18 names), `ORDER` (round order), `ordinal(yyyymmdd:int)->int`
- `valid_result(score, best_of:int)->bool`
- `class State(tour:str, dob:dict[int,int])` with `update(day, winner, loser, surface, totals)`, `profile(player, day, surface, rank)->np.ndarray(16)`, `features(day, a, b, surface, best_of, ranks)->tuple(18)`, and `box_count(player)->int`

- [ ] Tests: `valid_result` accepts "7-6(4) 3-6 6-1" (bo3) and rejects "W/O", "6-3 6-7", "6-0 6-0 RET", "6-4 3-6 0-1", "6-1 6-2 6-0"; first Elo update from 1500/1500 moves winner by +0.5·250/5^0.4 and loser by the negative; fresh player profile equals the priors (serve .64 ATP / .58 WTA, first_in 126/200, first_won 70/100, second_won 50/100, ace 12/200, df 8/200, bp_save 18/30, form 0, minutes 0, absence 365, age 26, experience 0); invalid box score (first serves in ≥ serve points) adds workload but no stats; minutes ≤0 or ≥800 count as 100; h2h = (w−l)/(w+l+3); bo5 feature = Elo difference only when best_of is 5.
- [ ] Run, see them fail; implement as a faithful port with `dob` injected instead of read from disk; run, pass; commit.

### Task 2: Model (`backend/tennis/model.py`)

**Files:** Create `backend/tennis/model.py`; Test `backend/tests/test_tennis_model.py`.

**Produces:** `fit(x, y)->np.ndarray(18)` (effective weights = coef/scale from `StandardScaler(with_mean=False)` + `LogisticRegression(C=1, fit_intercept=False, max_iter=1000)`, convergence warning raised as error); `predict(weights, x)->np.ndarray`; `contributions(weights, x_row)->list[tuple[str,float]]` sorted by absolute log-odds; `walk(days, x, y, lag, start_year=2000, stop_year=2025)->(scores[n,4], folds)` with columns model, ranking, elo, frozen, identical to the reference `walk`.

- [ ] Tests: `predict(w, x) + predict(w, -x) == 1` within 1e-12; `fit` on a seeded synthetic set recovers the sign of each generating weight; `walk` never passes a label with `day + lag > Jan 1` to `fit` (guard object on `y`); contributions sum to the log-odds.
- [ ] Fail, implement, pass, commit.

### Task 3: Timeline and replay core (`backend/tennis/timeline.py`)

**Files:** Create `backend/tennis/timeline.py`; Test `backend/tests/test_tennis_timeline.py`.

**Produces:**
- `class Timeline(tour, dob, lag, releases)` where `releases` iterates `(day, {player: rank})` in date order.
  - `advance(day)`: adopt ranking releases dated ≤ day−10; release pending results with `event_day + lag ≤ day` into `State`.
  - `push(day, a, b, surface, index)`: queue a fixture as pending (its label and totals are read only at release).
  - `row(day, a, b, surface, best_of)->tuple|None`: features, or None when day < 1994-01-01, rank age outside 10–35 days, or either player unranked.
  - `audit()->(rank_day, last_released_day)`
- `replay(tour, meta, labels, totals, lag, releases, dob)->(x, audit)`, same outputs as the reference.

- [ ] Tests on a synthetic seeded season generator (≈40 players, 3 years, weekly events, weekly rankings) defined in the test file:
  - prefix replay equals the first rows of the full replay exactly;
  - flipping every outcome and blanking stats from a cutoff day leaves rows before cutoff + lag bitwise identical and changes later ones;
  - a guard on `labels`/`totals` asserts every read has `event_day + lag ≤ current day`;
  - rank release 9 days old or 36 days old → no row; result still updates state after its lag;
  - two same-day fixtures give identical features regardless of processing order;
  - swapping A and B negates all 18 features.
- [ ] Fail, implement, pass, commit.

### Task 4: Metrics (`backend/tennis/metrics.py`)

**Files:** Create `backend/tennis/metrics.py`; Test `backend/tests/test_tennis_metrics.py`.

**Produces:** `score(p, y)->dict` (n, correct, accuracy, brier, log_loss; accuracy None when n=0); `wilson(correct, n, z=1.96)->(lo, hi)|None`; `bands(p, y, edges=(.5,.6,.7,.8,.9))` (non-overlapping: n, mean confidence, hit rate); `thresholds(p, y, baselines:dict[str,array])` (cumulative: n, correct, accuracy, coverage, each baseline's accuracy on the same rows); `calibration_slope(p, y)->(slope, intercept)`.

- [ ] Tests with hand-computed values on 6-row inputs, empty input returns None fields, p exactly 0.5 counts as a pick for B (matches the benchmark's `p > 0.5` rule).
- [ ] Fail, implement, pass, commit.

### Task 5: Archive loader and replay CLI

**Files:** Create `backend/tennis/archive.py`, `backend/tennis/replay.py`; Test `backend/tests/test_tennis_archive.py`, `backend/tests/test_tennis_parity.py`, fixture `backend/tests/fixtures/tennis/parity_sample.csv.gz`.

**Produces:**
- `archive.fixtures(raw_dir, tour, end=2025)->(meta, labels, totals, flow)`, `archive.rankings(raw_dir, tour, until)`, `archive.birthdates(raw_dir, tour)`, `archive.verify(raw_dir, manifest_path)->None` (raises on any SHA-256 mismatch or missing file), `archive.download(raw_dir)` (pinned revision, blob check).
- `python -m tennis.replay --raw DIR --out DIR [--lag 28] [--tour atp|wta|both]` writes `ledger.csv.gz`, `summary.json` (totals, thresholds, bands, calibration by tour × tier) and refuses to overwrite.

- [ ] Tests: `archive.fixtures` on a tiny hand-written CSV pair drops same-day pair collisions, invalid surfaces, and labels a retirement −1; `verify` raises on a changed byte.
- [ ] Parity test, skipped unless `TENNIS_RAW_DIR` is set: full replay at lag 28; every row in `parity_sample.csv.gz` (every 250th ledger row per tour, with its 18 reference features and model probability) matches features within 1e-9, and probability within 1e-9 when scored with the fold weights in `research/.../results/fits.csv`; refit probabilities within 1e-6; totals equal 593,718 / 399,531 / 19,975; ungraded 23,918.
- [ ] Build the sample from the reference run (`tennis/replay`), run parity with `TENNIS_RAW_DIR` set, record the output in the PR body; commit.

### Task 6: Boundary test, docs, PR

**Files:** Create `backend/tests/test_tennis_boundary.py`, `backend/tennis/README.md`.

- [ ] Test parses every `backend/tennis/**/*.py` with `ast` and fails on any import whose root or dotted prefix is in the forbidden list from Global Constraints, or on `requests.post|put|patch|delete` / `httpx` equivalents.
- [ ] README: what the package is, how to run replay and parity, data credit and licence.
- [ ] Full `pytest backend/tests -k tennis`; `gitnexus detect_changes`; push branch; open draft PR; independent review; fix findings.

## Rollback

Delete the branch. Nothing outside `backend/tennis`, `backend/tests/test_tennis_*`, `research/` and `docs/` changes.
