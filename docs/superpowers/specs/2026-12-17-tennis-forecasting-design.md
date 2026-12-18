# Tennis forecasting: design

**2026-12-17 · branch `feat/tennis-forecasting` off `main` (ba358e20) · research only**

## Intent

Measure how reliably ATP and WTA singles winners can be predicted before play, and how those
forecasts compare with Kalshi and Polymarket prices on the same matches. The product is an
honest, immutable forecast log with automatic grading. It never trades.

## Goals

1. The verified 18-feature model, reproduced inside the app with parity against the benchmark ledger.
2. A historical replay and a forward worker that share one core, so they cannot drift.
3. Immutable, timestamped forward forecasts; every eligible match and every skip recorded with a reason.
4. Read-only price capture from Kalshi and Polymarket, matched to forecasts.
5. A web page and iOS views showing upcoming matches, results, calibration, accuracy, Brier, log loss,
   sample sizes, intervals, and the ranking and Elo baselines on the same matches.
6. Versioned models, controlled retraining, manual promotion.
7. A separate research note on point-by-point feeds and in-play models.

## Non-goals

Orders, stakes, balances, simulated returns, brokerage links, a live-trading switch, doubles,
spreads/totals/futures, an in-play model in this build, automatic model promotion, deploying.

## Anti-goals (failures even if it works)

- A forecast that could have seen its own result, or a backfilled forecast shown as forward.
- An accuracy figure shown without its sample size, coverage and same-match baselines.
- Any import path from `backend/tennis` into order, broker, signing or account code.
- Historical, forward and experimental cohorts mixed in one number.

## What the evidence says (validated 2026-12-17)

- Clean re-run of the handoff package: all six result tables and the ledger are byte-identical
  (SHA-256 8626473c…ed72); 593,718 graded, 399,531 correct (67.29%); guard checks pass.
- Independent recomputation from the ledger reproduces every headline row and threshold.
  Rank gap is 10–35 days and result gap ≥ 28 days on all 617,636 rows.
- Calibration is not uniform. Slope of outcome on model log-odds: WTA main 0.87
  (mean confidence 70.3%, accuracy 68.1%); main tour 2015–25 0.93–0.94; auxiliary 1.02–1.06.
  The main-tour product population is mildly overconfident.
- 95% of event dates are Mondays: they are tournament starts, not match days.
- The "main" tier includes 10,277 round-robin rows (largely Davis Cup) at 72.9%; tour-event
  accuracy is slightly below the 68.21% main-file figure.
- Lower source ID wins 54.6% (WTA 56.6%). The model has no intercept and cannot use this;
  player ID must never become a feature.
- Main tour 2024–25: model 7,153, Elo 7,012, rank 6,821 of 10,765. The Elo baseline carries the
  same 28-day delay as the model, so it is a handicapped Elo.
- Earlier matched test (different fit): model 369/578, Polymarket 388, Kalshi 390. Expect to trail the venues.
- Overfitting risk is low (18 weights, >100k training rows per fold, frozen-2000 weights lose only 586 picks).
- Residual, unfixable in replay: no real pair-announcement or first-serve timestamps; later-round
  pairs are conditioned on existing. Only forward capture closes this.

## Constraints

- `main` is 282 commits ahead of the handoff's baseline; all work is in `.worktrees/tennis`.
- Backend is Python 3.11 with unpinned numpy/pandas/scikit-learn; the benchmark ran on 3.14 with
  pinned versions. Parity is by tolerance (1e-9 on probabilities), not bytes.
- Datastore rules in CLAUDE.md: `from db import store`, tables registered in `backend/db/schema.py`,
  `store.iter()` above 100k rows, no connections outside `backend/db`.
- CI rules: every route needs `mcp_policy` and a unique `operation_id`; non-GET routes need auth;
  compose services using the store must be in `STORE_SERVICES`.
- Sackmann's ATP/WTA repos are gone; the pinned mirror still serves the 1991–2025 files.
  Data is CC BY-NC-SA: noncommercial, attribution kept, ledger not committed.
- Merging to `main` auto-deploys the backend, so pull requests are pushed and left unmerged.
- Off-season: no open tennis markets until early January 2027.
- GitNexus impact analysis before editing any existing symbol; change detection before each commit.

## Approaches

1. **Self-contained `backend/tennis/` package — chosen.** One core for clock, features and model;
   own off-by-default service; own read-only HTTP readers. Costs some duplicated HTTP plumbing.
2. **A Kalshi instance kind.** Reuses launcher and screens, but the launcher is brokerage-bound and
   `kalshi/client.py` signs every request and carries `submit_order`. Rejected: wrong blast radius.
3. **External scripts, app as viewer.** Least code, but replay and forward would be two codebases.
   Rejected: "same model" becomes unverifiable.

The user handed over the how; the choice of 1 is the builder's call, stated to them.

## Decided by the user

- Forward fixtures, start times and results come from **Polymarket and Kalshi listings** (no ESPN scoreboard).
- **Kalshi quotes are stored** alongside Polymarket's.
- **Rankings** come from a weekly snapshot of ESPN's current ATP and WTA ranking lists.
- Serve statistics and the official result record come from TennisMyLife files (part of the chosen feed option).

## Design (builder's calls unless marked)

### Package layout

```
backend/tennis/
  domain.py      frozen dataclasses: Player, Fixture, Forecast, Quote, Outcome, Grade
  history.py     State (Elo, serve pools, form, workload, h2h) — port of the reference
  features.py    FEATURES order, as-of selection, feature vector, contributions
  model.py       artifact validation, predict (sigmoid of dot), fit (scaler + logistic)
  replay.py      archive loader, walk-forward, ledger writer; CLI
  identity.py    name normalisation, alias resolution, quarantine
  providers/     polymarket.py, kalshi.py, espn_rankings.py, tml.py, archive.py (GET only)
  repository.py  all store reads and writes
  compare.py     attach the last eligible quote at issue time
  metrics.py     accuracy, Brier, log loss, calibration, thresholds, intervals, paired differences
  worker.py      ingest → forecast → grade → metrics loop; CLI
  train.py       candidate fit, held-out report, promote; CLI
backend/api/tennis_routes.py   build_router(get_current_user), GET only
```

### Core and replay (PR 1)

- `history.py`/`features.py` reproduce `tennis/history.py` exactly: same priors, Elo step
  `250/(5+n)^0.4`, 365-day serve window, 42-day workload window, release rule, tie order.
- Player A/B order is by stable internal ID. The model is antisymmetric, so any stable order is valid.
- Replay reads the pinned archive from `TENNIS_DATA_DIR`, verifying `inputs.sha256`.
- Acceptance: feature rows and probabilities match the handoff ledger within 1e-9 on every row
  for both tours at lag 28; totals 593,718 / 399,531 / 19,975 exact.
- Leakage tests ported and extended: prefix truncation, 2025 outcome inversion with stats blanked,
  guarded label reads, swapped-player complement, and a new one — shuffling all outcomes dated
  after a cutoff must leave every forecast issued before cutoff + lag unchanged.
- The research package moves to `research/tennis-2026-12-17-benchmark/` without the ledger and ZIP.

### Storage (PR 2)

Additive tables in `ALL_TABLES`, default `id/doc/updated_at` shape, deterministic IDs,
UTC timestamps, `schema_version` in each doc, `notify=False` on quotes.

| Table | ID | Notes |
|---|---|---|
| TennisPlayers | `tour:internal_id` | seeded from archive players; DOB provenance |
| TennisAliases | `provider:key` | player ID, status approved/quarantined, revision |
| TennisFixtures | `fixture_key:revision` | players, tournament, round, surface, best_of, tier, scheduled start, first seen |
| TennisObservations | `provider:entity:payload_hash` | ranking snapshots, source-file revisions, first seen |
| TennisModels | `model_id` | weights per tour in schema order, cutoff, data hashes, status, approvals |
| TennisForecasts | `run_type:fixture_key:horizon:model_id` | unique insert; probabilities, pick, issue time, input watermark, feature snapshot, baselines, skip reason |
| TennisQuotes | `venue:contract:observed_at` | A/B mapping, bid, ask, price, measure, validity flags; indexed by fixture and time |
| TennisOutcomes | `fixture_key:revision` | append-only; winner, status, basis (venue or record), evidence |
| TennisGrades | `forecast_id:outcome_revision` | append-only |
| TennisRuns | `run_id` | replay/forward/experimental namespace, manifest, progress, aggregates, lease |

Historical replay stores per-match rows for the main tier only (about 140k) and aggregate cubes
(tour × tier × surface × year × confidence band) for everything, plus the ledger file hash.
All reads over forecasts paginate or use `store.iter()`.

### Identity

Internal player IDs are seeded from the archive. A provider name links automatically only when its
normalised full name is unique within the tour and, where both sides have a birth date, the dates
agree. Anything else is quarantined: the fixture is skipped with `identity_unresolved` and listed
in health. Approval is a CLI command that writes a new alias revision. Never merge on surname.

### Forward worker (PR 2)

- Compose service `tennis-worker` on the backend image, `python -m tennis.worker`,
  `TENNIS_WORKER_ENABLED` default 0; when off it idles (the `f14-mirror` pattern). Single lease in
  `TennisRuns` via `store.replace_if`.
- Each cycle: poll venue listings → resolve players, tournament, surface, tier → upsert fixture
  revisions → poll quotes for fixtures inside 24 h → issue due forecasts → grade → refresh aggregates.
  Weekly: ESPN ranking snapshot. Daily: TennisMyLife file revisions.
- State is rebuilt from stored results on each cycle rather than mutated in place
  (about 10 s per tour), which makes restarts and corrections trivially safe.
- **Clock.** Primary horizon is 6 h before the scheduled start known at that moment. A forecast is
  issued only if both players are resolved, the fixture was first seen before the cutoff, and no
  venue shows play. First seen later than the cutoff but before start → horizon `late_listing`,
  reported separately. Past start → `missed_cutoff` skip. Never backdated; one primary forecast per pair.
- **Inputs at issue time T.** Results enter only when event date + 28 days ≤ anchor date and first
  seen ≤ T. Rankings: latest snapshot first seen ≤ T and 10–35 days before the anchor date, both
  players present. Anchor date is the tournament start, clipped to T's date. Missing rank, surface
  or format → skip with reason. Feature snapshot and input hashes are stored with the forecast.
- **Surface, format, tier.** `best_of`, round and tour come from Kalshi milestones where present;
  surface and tier come from a tournament table built from archive and TennisMyLife history.
  Unknown tournament → `surface_unknown` skip. Kalshi `KXATPMATCH`/`KXWTAMATCH` are main tour;
  Polymarket Challenger and ITF events are tier aux and reported separately.
- **Bridge.** Forward state is archive 1991–2025 plus TennisMyLife 2026 onward. This is a new data
  source, so forward forecasts are their own cohort and are never pooled with the benchmark.
- **Grading.** A venue resolution gives a provisional grade (basis `venue`). When the official
  record arrives, a superseding outcome confirms it or moves it out of the primary count
  (retirement, walkover, default, unparsed score). Late first serve → `late`, excluded. Kalshi and
  Polymarket resolutions are stored separately because their void rules differ.

### Market comparison (PR 3)

- `providers/kalshi.py` and `providers/polymarket.py` are plain unauthenticated GET clients with
  timeouts, bounded retries with jitter and pagination checks. They expose fixture, quote and
  resolution reads only.
- Kalshi: bid/ask midpoint, spread ≤ 10¢. Polymarket: best bid/ask midpoint when the listing gives
  both, else last price, with the measure recorded. Maximum quote age 15 minutes at T. Stale,
  crossed, settled or unmapped quotes are stored with flags and excluded.
- A missing quote never suppresses a forecast. Venue favourite accuracy is graded only when one
  side exceeds 50%; ties are counted. Comparisons are paired on exactly the same fixtures.

### API (PR 3)

`backend/api/tennis_routes.py`, mounted only when `TENNIS_ENABLED=1`. GET only, authenticated,
`mcp_policy("read")`, cursor pagination in the `_alpha_page` style.

- `/tennis/health` — last syncs, active model, next cutoff, counts of skips by reason, quarantined names.
- `/tennis/forecasts` — filters: tour, tier, tournament, surface, status, min confidence, model, horizon, run type, dates.
- `/tennis/forecasts/{id}` — forecast, signed contributions, missing inputs, baselines, quotes, grade history.
- `/tennis/metrics` — same filters; eligible, skipped by reason, pending, ungraded, wins, losses,
  accuracy with interval, Brier, log loss, calibration bands, cumulative thresholds with coverage and
  same-match baselines, matched venue comparison. Empty samples return null.
- `/tennis/runs` and `/tennis/runs/{id}` — replay and forward runs, progress, checksums.
- `/tennis/models` — versions, status, held-out reports.

No mutating endpoints: the app has no admin tier, so replay, alias approval, training and promotion
are CLI commands. Pending forecasts never carry outcome fields.

### Web (PR 4)

Route `/tennis`, nav entry shown only when `/api/tennis/health` answers. Tabs: Upcoming, Results,
Model quality. Cohort switch (forward / historical replay / experimental) is always visible and
never pooled. Confidence filter (all, ≥60, ≥70, ≥80, ≥90) always shows count and share retained.
Calibration bands and cumulative thresholds are separate tables. Ranking, Elo and each venue's
matched sample sit beside the model. Logic lives in `src/utils/tennis.js` with node tests.
No balances, stakes or buy buttons.

### iOS (PR 5)

`Features/Tennis/{Data,Model,Views}`, a GET-only `TennisRepository`, a More-tab row, a new `Route`.
Same three tabs. A 404 from health shows the existing "not enabled on this server" empty state.

### Models and retraining (PR 6)

- `ref18` is the reference: annual refit on 1 January, 28-day delay. The benchmark replay run is
  stored immutably.
- `python -m tennis.train` fits a candidate and writes a held-out report; `promote` flips the
  champion and records who and when. Old forecasts keep their model ID.
- Evaluation split for any variant: fit ≤ 2023, select on 2024–25, and treat 2026
  (TennisMyLife, never scored by this design) plus forward data as untouched.
- First candidate: `ref18` plus one temperature per tour for main-tour matches, motivated by the
  calibration finding. Compared with the champion on paired fixtures; no promotion on hit rate alone.

### Research note (PR 7)

`docs/superpowers/research/`: point-by-point feeds, prices, licensing, latency, history; Bayesian
versus Markov in-play models against the first-set leader and live prices. No code.

## Settled after the builder review (builder's calls)

1. **First forward model.** `ref18-2026`: the reference procedure's own 2026 fold — fitted on the
   archive with labels released by 2026-01-01, then frozen. 2026 TennisMyLife results update player
   state but are never trained on by this model, so 2026 stays untouched for judging variants.
   Any scoring of 2026 itself must use the ranks printed on match rows and be labelled as such.
2. **One forecast per match.** The logical fixture key is tour + the two internal player IDs (sorted)
   + tournament anchor date. Venue listings attach to it as revisions. The cutoff uses the earliest
   scheduled start any venue shows at that moment. `TennisFixtures` ID becomes `fixture_key:revision`.
3. **Parity.** Features match the reference `features.npy` and probabilities match the ledger
   within 1e-9 when scored with the stored fold weights from `results/fits.csv`. The in-app refit is
   checked more loosely: probabilities within 1e-6 and identical picks apart from |p−0.5| < 1e-6.
4. **Capture goes early.** Listings, quotes and ranking snapshots cannot be backfilled, and a
   ranking only counts once it is 10 days old. PR 2 therefore lands capture first inside the worker
   (it can run with forecasting off via `TENNIS_FORECASTS_ENABLED`, default 0). Turning any of it on
   is the user's step.
5. **Unknown players.** A TennisMyLife player with no unique archive match is created automatically
   as a new internal player (the file carries a stable ID, name and age). Ambiguous matches are
   quarantined; their results are held out of state and counted in health, and forecasts involving
   a player with held-out results are skipped with `history_incomplete`.
6. **Ranking depth.** ESPN's lists stop at rank 150 (checked 2026-12-18). Forward forecasts therefore
   cover only matches where both players are in the top 150; everything else is a `missing_rank`
   skip. The replay reports the benchmark on that same sub-population as the reference figure.
   Challenger and ITF coverage will be near zero until a deeper ranking source is chosen.
7. **Late starts.** No source gives a first-serve time. `late` is inferred from venue market status
   (Kalshi milestone status, Polymarket live flag); unknown start is reported separately.
8. **TennisMyLife IDs.** WTA files use the archive's numeric IDs; ATP files use ATP alphanumeric IDs
   and need the name bridge (checked 2026-12-18).

## Safety and rollback

- A test parses every module under `backend/tennis` and fails on imports of `kalshi.client`,
  `kalshi.signing`, `broker`, `broker_adapters`, `live_orders`, `instance`, `server`.
- Provider tests assert no non-GET request is ever built.
- Two switches, both default off: `TENNIS_ENABLED` (routes) and `TENNIS_WORKER_ENABLED` (worker).
- Rollback: unset both. Tables are additive and retained; reverting the pull requests removes the code.
- Nothing is deployed, merged, started or changed in production by this work.

## Risks

| Risk | Handling |
|---|---|
| Name matching across four providers | conservative auto-link, quarantine, health count, CLI approval |
| ESPN and TennisMyLife are tolerated, not licensed | each behind a provider interface; noncommercial use only; documented |
| Kalshi agreement limits data use to own trading | user's decision to store; isolated in one provider and one table |
| Venue start times move | fixture revisions; forecast bound to the revision it saw; late and missed cohorts |
| TennisMyLife differs from the archive | forward cohort kept separate; bridge-year check comparing overlapping 2025 rows |
| Small forward sample for months | intervals everywhere; first descriptive report at 1,000 graded main-tour forecasts |
| Python 3.11 vs 3.14 numerics | tolerance parity; weights stored, not refitted, at inference |

## Left to the builder

Exact doc field names, index choices, polling cadences, retry constants, chart styling, and the
internal structure of each module, within the contracts above.

## Order

PR 1 core and replay → PR 2 storage and worker → PR 3 comparison and API → PR 4 web → PR 5 iOS →
PR 6 models → PR 7 research note. Each is pushed and left unmerged.
