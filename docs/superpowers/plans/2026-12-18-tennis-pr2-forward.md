# Tennis PR 2: storage, capture and the forward worker — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Capture venue listings, quotes, rankings and results; issue one immutable pre-match forecast per match; grade it; all off by default.

**Architecture:** Pure parsers turn venue payloads into `Listing` objects; `forward.py` merges listings into logical fixtures and decides what is due; `Timeline` from PR 1 builds features; `repository.py` is the only module that touches the store; `worker.py` loops with an injected clock.

**Tech Stack:** Python 3.11, requests (GET only), `db.store`, pytest with `FakeStore`.

**Spec:** `docs/superpowers/specs/2026-12-17-tennis-forecasting-design.md`

## Global Constraints

- All PR 1 constraints hold (no trading imports, GET only, reference formulas untouched).
- Tables are additive, registered in `backend/db/schema.py`; only `repository.py` reads or writes them.
- `TENNIS_WORKER_ENABLED` (default 0) gates the worker; `TENNIS_FORECASTS_ENABLED` (default 0) gates forecasting inside it. Off means idle, never exit.
- A forecast is written once (`conflict="error"`) and never updated. Outcomes and grades are append-only.
- Lag 28 days; ranking 10–35 days old; primary horizon 6 h before scheduled start; grace 30 min; quote max age 15 min; Kalshi spread ≤ 0.10.
- Every clock read goes through an injected `now`; every time stored is UTC ISO-8601 with `Z`.
- GitNexus impact before editing existing symbols; detect_changes before each commit.

## Review Focus

1. Two workers, or one restarted mid-cycle → still exactly one forecast per fixture.
2. A listing whose player name matches two people, or nobody → no forecast, a quarantine record, never a guess.
3. Start time moves after a forecast is issued, or the opponent changes → the old forecast is untouched; a changed pair is a new fixture.
4. A venue resolves a match that ended in retirement or walkover → provisional grade is replaced by an excluded one when the record arrives; the forecast is untouched.
5. A venue returns a doubles match, a juniors event, an empty book, a crossed book, or a void resolution → skipped or flagged, never scored.

---

### Task 1: Tables

**Files:** Modify `backend/db/schema.py` (`ALL_TABLES`, `_SPECS`), `backend/tests/dbcore/test_schema_ensure.py` (table count); Test `backend/tests/test_tennis_schema.py`.

Tables and indexed fields: TennisAliases(status), TennisFixtures(scheduled_start, status), TennisForecasts(run_type, status, scheduled_start, tour), TennisGrades(forecast_id), TennisModels, TennisObservations(provider), TennisOutcomes(fixture_key), TennisPlayers, TennisQuotes(fixture_key; notify off), TennisRuns.

- [ ] Test: each name is in `ALL_TABLES`; specs carry those indexed fields; `TennisQuotes` has `notify=False`. Fail, edit, pass, run `backend/tests/dbcore/test_schema_ensure.py`, commit.

### Task 2: Names, tournaments, identity

**Files:** Create `backend/tennis/names.py`, `tournaments.py`, `identity.py`; Tests `test_tennis_names.py`, `test_tennis_identity.py`.

**Produces:**
- `names.person(s)->str` (lowercase, accents stripped, punctuation to spaces); `names.competition(s)->(key, stage)` where stage is `main`, `qualifying` or `excluded` (juniors, doubles).
- `tournaments.Table(rows)` from `(tour, name, surface, level, tier, last_day)`; `Table.resolve(tour, raw_name)->Tournament|None` with `surface, level, tier, name`; `tournaments.from_history(frames)`.
- `identity.Directory(players)` from `(key, tour, name, dob_day, last_day)`; `Directory.resolve(tour, raw_name, today, dob_day=None)->Resolution(status, player, candidates)` with status `resolved`, `unknown` or `ambiguous`; a candidate must have played within 1,826 days.

- [ ] Tests: accents and hyphens fold; "French Open Men Singles", "ATP Montreal", "WTA Finals, Group A", "China Open, Qualification", "US Open Juniors, Girls" map as stated; an unknown tournament returns None; two active players with one name are ambiguous; a retired namesake does not block the active one; a birth date more than 40 days off rejects the match; surname-only input never resolves.
- [ ] Fail, implement, pass, commit.

### Task 3: Providers

**Files:** Create `backend/tennis/providers/{__init__,http,polymarket,kalshi,espn,tml}.py`; Tests `test_tennis_providers.py`; fixtures `backend/tests/fixtures/tennis/{polymarket_events,kalshi_events,kalshi_milestones,espn_rankings}.json` trimmed from real responses.

**Produces:**
- `http.get_json(url, params=None, timeout=20, attempts=3)` — GET only, jittered backoff, raises `ProviderError`.
- `Listing` dataclass: venue, event_key, tour, names(2), competition, start, state (`open|live|closed`), best_of, round, contracts(2), bid, ask, last (all for names[0]), winner (0, 1 or None), void, observed_at.
- `polymarket.parse_events(payload, tour, observed_at)->list[Listing]`; `polymarket.fetch(tour, now)`.
- `kalshi.parse_events(payload, milestones, tour, observed_at)->list[Listing]`; `kalshi.fetch(tour, now)`.
- `espn.parse_rankings(payload)->(as_of_date, [(espn_id, name, rank)])`; `espn.fetch(tour)`.
- `tml.files(listing_payload, min_year)`, `tml.frame(path, tier)` returning the archive column set plus `winner_name, loser_name, winner_age, loser_age, tourney_name, tourney_level`.

- [ ] Tests on the real-shaped fixtures: moneyline only; doubles and non-match markets dropped; closed market `["0","1"]` → winner 1; `["0.5","0.5"]` → void; Kalshi `result: scalar` → void; start taken from the milestone, not `occurrence_datetime`; empty Kalshi book (0/1) → bid and ask None; reversed token order still maps prices to names[0]; `get_json` retries then raises and never sends a non-GET.
- [ ] Fail, implement, pass, commit.

### Task 4: Repository

**Files:** Create `backend/tennis/repository.py`; Test `test_tennis_repository.py` (uses the `store` fixture).

**Produces** `Repository(store)` with: `upsert_fixture(doc)->doc` (appends to `history` when start, state or tournament changes); `fixtures_between(lo_iso, hi_iso)`; `open_fixtures()`; `insert_forecast(doc)->bool` (False when one already exists); `forecast(fixture_key)`; `pending_forecasts()`; `add_quote(doc)`; `quotes(fixture_key)`; `add_outcome(fixture_key, doc)->revision`; `latest_outcome(fixture_key)`; `add_grade(forecast_id, doc)`; `latest_grade(forecast_id)`; `save_observation(doc)->bool`; `observations(provider)`; `alias(provider, tour, key)`, `save_alias(doc)`; `model(model_id)`, `champion()`, `save_model(doc)`; `acquire_lease(owner, now, ttl)->bool`, `release_lease(owner)`; `set_health(patch)`, `health()`.

- [ ] Tests: second `insert_forecast` for a fixture returns False and leaves the first untouched; outcome revisions count up and never overwrite; a lease held by another owner is refused until it expires; a fixture start change is recorded in history; quotes come back in time order.
- [ ] Fail, implement, pass, commit.

### Task 5: Reference model artifact

**Files:** Create `backend/tennis/train.py`; extend `model.py` with `validate_artifact(doc)`; Test `test_tennis_train.py`.

**Produces:** `train.fit_as_of(days, x, y, lag, cutoff_day)->(weights, rank_weight, n)`; `train.reference_artifact(raw_dir, year=2026)->doc` with `id="ref18-2026"`, `features`, `lag`, `cutoff`, `tours.{atp,wta}.{weights, rank_weight, trained_on}`, `manifest_sha256`, `sha256`, `status="candidate"`; CLI `python -m tennis.train reference --raw DIR [--save]`.

- [ ] Tests: labels with `day + lag > cutoff` never reach the fit; changing them does not change the weights; an artifact with 17 weights, a NaN, a wrong feature order or a bad checksum fails validation.
- [ ] Fail, implement, pass, commit.

### Task 6: Forward logic

**Files:** Create `backend/tennis/forward.py`; Test `test_tennis_forward.py`.

**Produces:**
- `anchor_day(start)->int` — the Monday on or before the scheduled date.
- `fixture_key(tour, a, b, anchor)->str`.
- `merge(listings, directory, table, today)->(fixtures, quarantined)`.
- `decide(fixture, existing, now)->"wait"|"h6"|"late"|"missed"`.
- `build_inputs(history, releases)` and `forecast(fixture, horizon, timeline, artifact, now)->doc` (status `issued` or `skipped` with reason: `identity_unresolved`, `surface_unknown`, `start_unknown`, `missing_rank`, `history_incomplete`, `no_model`, `not_tour_level`, `missed_cutoff`).
- `quote_doc(listing, fixture, now, phase)` with validity flags `stale`, `crossed`, `wide`, `empty`, `closed`.
- `grade(forecast, outcome)->doc`; `outcome_from_listing(listing, fixture)`; `outcome_from_record(row, fixture)`.

- [ ] Tests with an injected clock: before cutoff → wait; inside cutoff+30 min and seen before cutoff → h6; later but before start → late; at or after start, or venue live → missed; start moved earlier past the cutoff → late, never backdated; missing rank, unknown surface and unresolved names each give their own skip; issued doc carries both baselines, the 18 features, contributions, rank release day and input hashes, and no outcome field; quote flags; retirement in the record supersedes a venue win; a void venue resolution is not scored.
- [ ] Fail, implement, pass, commit.

### Task 7: Worker, service, runbook

**Files:** Create `backend/tennis/worker.py`, `docs/runbooks/tennis-forecasting.md`; Modify `docker-compose.yml` (new `tennis-worker` service), `backend/tests/test_docker_compose_security.py` (`STORE_SERVICES`); Test `test_tennis_worker.py`.

**Produces:** `worker.cycle(repo, providers, data, now, forecasts_enabled)->summary`; `worker.main()` (idles when disabled, lease, backoff on provider errors, never raises out of the loop).

- [ ] Tests with fake providers over the real-shaped fixtures: a full cycle captures fixtures, quotes and a ranking snapshot; with forecasting off, no forecast is written; two cycles at the same instant write one forecast; a provider error is recorded in health and the other venue still runs; a second worker without the lease does nothing; resolution in a later cycle grades the forecast.
- [ ] Compose test passes with the new service; boundary test still passes; full tennis suite; detect_changes; push; draft PR; independent review; fix findings.

## Rollback

Unset both switches (the default). Tables stay; revert the PR to remove the code and the service.
