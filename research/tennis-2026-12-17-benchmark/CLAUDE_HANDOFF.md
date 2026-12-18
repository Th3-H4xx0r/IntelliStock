# IntelliStock tennis forecasting | Implementation handoff for Claude

**17 December 2026 · Repository baseline `d0f4bbd4` · Research only**

## Assignment

Build a prediction-only tennis module in IntelliStock. Start with one pre-match probability per ATP or WTA singles match and grade it automatically. Use public Kalshi and Polymarket prices as independent comparisons. Preserve the existing soccer, stock, options and crypto paths. Do not place orders, require a brokerage, add a live-trading toggle, deploy, or change running instances. The user wants to know how reliably outcomes can be predicted.

The accompanying code is a verified offline benchmark. No application integration has been made. **First reproduce the benchmark, then build a time-stamped forward test.** The benchmark measures the winner given a known pair. It cannot establish live market outperformance.

### Decision summary

| Question | Evidence | Consequence for the product |
|---|---|---|
| How often did the model pick the winner? | **399,531 / 593,718 = 67.29%**, 2000–2025. Quarter-block 95% interval 67.06–67.52%. | Report both wins and eligible matches, always alongside simple baselines. |
| How much did it add? | Ranking alone got 64.16%, overall Elo 66.52%. The model added 18,601 and 4,562 correct picks respectively. | Retain both baselines even if more models are added. |
| Is the earlier 96% headline reliable? | The 90%+ group won **93.94%** in the expanded run. Ranking alone got **93.44%** on that selection. | Show coverage and the same-match baseline next to every threshold. |
| Will 67.29% transfer to today’s top tournaments? | 77.38% of the scored sample came from auxiliary files. Main-tour files in 2024–25 yielded **66.45%**, 7,153/10,765. | Default to recent main-tour results and distinguish them from all historical data. |
| Does it beat the exchanges? | This sweep contains no price inputs. In an earlier, different 2026 model comparison, the model got 369/578 right, Polymarket 388 and Kalshi 390. | Preserve timestamped quotes for prospective evaluation. No trading inference. |

## 1. What was actually tested

The model uses the original pre-match study’s 18 inputs and logistic regression. The expanded experiment uses a different source, wider player population, separately dated ranks, longer result lag, and annual refits. It is a **new walk-forward evaluation of the same model design**. It is not the original fitted coefficients or an untouched prospective sample. The earlier 15,863-match results and the separate in-play model are excluded from these denominators.

### Sample construction

The [Jeff Sackmann / Tennis Abstract archive](https://github.com/micahp/tennis-point-by-point-archive/tree/83733587353df8a41f2fd4f516147d5aa83f5a8d) supplies ATP and WTA player tables, ranking releases and 1991–2025 singles files. The downloader pins the revision and verifies every Git blob. The manifest covers 152 files, including two current-ranking snapshots that the model does **not** read. Match data for partial 2026 are excluded. Sources and licensing appear at the end.

| Filter | Rows left | Interpretation |
|---|---:|---|
| All input matches | 989,803 | 35 seasons of source files including warm-up and training |
| Valid players, surface and format | 948,492 | Hard, clay or grass and best of three or five |
| Unique tour, date and unordered pair | 932,396 | All colliding rows removed, including possible legitimate rematches |
| Test period by event date | 792,160 | Years 2000–2025 |
| Forecasts with independent rankings for both players | 617,636 | Includes 23,918 with no usable final grade |
| Scored once each | **593,718** | Eligible completed singles matches |

There were 761,958 gradeable test fixtures before requiring both rankings. The model covered **77.92%** of those. Missing rankings excluded 168,240 gradeable matches, disproportionately lower-tier players. Training and scoring require a parsed standard final score that clinches the match. Walkovers, retirements, defaults, malformed scores and some unusual valid formats remain ungraded. The validator is a conservative parser, not an official adjudicator. No test selection depends on whether the model was correct.

### Win rates and probability quality

| Rule or population | Correct | Scored | Accuracy | Brier | Log loss |
|---|---:|---:|---:|---:|---:|
| Higher ranked, logistic probability | 380,930 | 593,718 | 64.16% | .2222 | .6354 |
| Overall Elo | 394,969 | 593,718 | 66.52% | .2109 | .6095 |
| Full model with coefficients frozen at the 2000 fit | 398,945 | 593,718 | 67.19% | .2077 | .6016 |
| **Full model, annual refit, 28-day delay** | **399,531** | **593,718** | **67.29%** | **.2068** | **.5993** |
| Alternative 16-day delay | 400,431 | 593,718 | 67.44% | .2061 | .5975 |
| Main-tour files only | 91,624 | 134,320 | 68.21% | .2018 | .5871 |
| Auxiliary files only | 307,907 | 459,398 | 67.02% | .2083 | .6028 |
| Both players with ≥5 prior usable box scores | 161,419 | 246,123 | 65.58% | .2144 | .6165 |
| Main-tour files in 2024–25 | 7,153 | 10,765 | 66.45% | .2093 | .6038 |

Brier is mean squared error on the outcome, with 0.25 for a constant 50% forecast. Log loss uses natural logarithms and penalizes confident misses. Lower is better for both. The frozen model still updates player histories. The alternate delay reuses the same matches and is a sensitivity check only.

The model made **194,187 mistakes**. It corrected 62,417 misses by the ranking rule while losing 43,816 that ranking got right. The gain was 3.13 percentage points, with an approximate paired 95% interval of 3.00–3.25 points. There were 231 tied rankings, resolved in favor of B as in the benchmark. The ranking comparison uses the same delayed publication, not an up-to-the-minute official ranking. Accuracy exceeded that baseline in each of the 26 years, ranging from 64.88% in 2001 to 68.87% in 2011. The approximate intervals resample 104 calendar quarters 5,000 times, keeping both tours together. They cannot eliminate persistent player dependence, archive revisions or research selection effects.

**Coverage matters.** ATP rows scored 66.01% on 237,124 matches and WTA rows 68.15% on 356,594. Their auxiliary populations differ. The main-file results were closer at 68.30% and 68.11%. Across all levels, clay scored 67.21%, grass 66.96% and hard 67.39%. The earlier 2000–14 period outside the prior pre-match research window scored 67.55% on 299,578 cases. Across all levels in 2024–25 it was 66.90% on 64,974.

For 268,425 matches at least one player lacked any usable serve box score in the rolling window. The original fixed priors supplied those inputs. Both players had at least one box score in 325,293 cases (66.00%). In the ≥5 group the model still beat the same-match rank accuracy of 62.57% by 3.02 points. Different player populations make it unsafe to infer that missing statistics help. Use the ≥5 group as a higher-information cross-check. The benchmark uses one model per tour throughout.

### Confidence is a filter on the same predictions

| Minimum confidence | Correct | Incorrect | Accuracy | 95% interval | Coverage of graded matches | Rank on same matches |
|---|---:|---:|---:|---:|---:|---:|
| 50% | 399,531 | 194,187 | 67.29% | 67.06–67.52% | 100% | 64.16% |
| 60% | 288,097 | 103,906 | 73.49% | 73.25–73.74% | 66.03% | 70.43% |
| 70% | 175,141 | 43,747 | 80.01% | 79.76–80.27% | 36.87% | 78.07% |
| 80% | 79,954 | 12,294 | 86.67% | 86.34–87.00% | 15.54% | 85.64% |
| 90% | 18,764 | 1,211 | 93.94% | 93.54–94.33% | 3.36% | 93.44% |

The thresholds overlap. Do not add their counts. For the 90% group, the model added 100 correct calls over ranking on 19,975 forecasts. On just the 506 recent 2024–25 main-file cases at that threshold, **the model, rank and Elo each got 476 correct**. A high hit rate can mean the model selected obvious favorites.

| Non-overlapping band | Matches | Mean predicted confidence | Observed hit rate |
|---|---:|---:|---:|
| 50 to <60% | 201,715 | 54.94% | 55.24% |
| 60 to <70% | 173,115 | 64.80% | 65.25% |
| 70 to <80% | 126,640 | 74.65% | 75.16% |
| 80 to <90% | 72,273 | 84.35% | 84.67% |
| 90% and above | 19,975 | 93.16% | 93.94% |

Pooled calibration hides differences. On recent main-tour matches, the model averaged 67.72% confidence and achieved 66.45%. Always show tour, population and period.

## 2. What the model could know

1. **Fresh state.** Separate Python processes for each tour and delay. No running IntelliStock state, previously fitted weights, previous experiment forecasts, order data, or exchange prices are inputs. Every rating starts at 1,500. Prior tennis results are necessary to estimate skill. They enter only after their release date under the test rules.
2. **Separate schedules and labels.** The source is winner-first. The loader sorts stable player IDs into A and B, with lower ID first, and stores outcomes and box scores separately. The feature function receives player IDs, event date, surface, format, historical state and dated ranks. It receives no current score, winner flag, current minutes, seed or final tournament position. The winner and completion fields are parsed offline but accessed by state updates only when released.
3. **Information delays.** At source event date D, the latest allowed ranking publication is D−10, no older than D−35. Both players must appear unambiguously in the same edition. Age is recomputed from DOB. Prior results dated at most D−28 enter history in the main run, D−16 in the separate sensitivity. Event-day features cannot update from another match that day. Rankings may reflect more recent play than the result ledger because they are a separately dated input.
4. **Training cutoff.** History begins in the 1991 files. Training examples start in 1994. On January 1 of each test year, refit separately for ATP and WTA using only completed training events released by that date. Freeze both scaler and weights for the year. A test result can enter later state and later training only after its delay. Each probability is recorded once per model. No random split, full-sample standardization or tuning on test outcomes.
5. **Direct adversarial checks.** Removing the suffix from July 2002 onward reproduced 119,407 eligible feature rows exactly. Inverting all graded outcomes from Jan 2025 onward, making ungraded outcomes winners, and erasing the corresponding statistics left **587,855 forecast rows bitwise identical** through Jan 28, 2025, including 1,955 inside that year's initial delay. Later forecasts changed as expected. Guards checked actual result, statistics and training-label reads. Reversing feature signs complemented probabilities. Uniqueness, rank dates and alignment were checked. See [test output](results/checks.txt).
6. **Residual uncertainty.** The archives provide event-date labels, often the Monday near a tournament start. They lack verified pair-announcement, first-serve, publication and revision timestamps. Historical DOBs, surfaces and formats may have been corrected. Later-round opponents are conditioned on the pair eventually existing. A forecast for a final cannot be represented as one actually issued on tournament Monday. Same-day pair collisions are removed retrospectively. A later correction or an unusually delayed event might evade the day-based protections. This is a guarded retrospective replay, not proof that every field was available in real time. Only immutable forward capture can close that gap.

Exploratory opening-round checks give 11,192/16,176 on main-file R128 matches versus 10,677 for ranking, and 39,566/57,183 on auxiliary Q1 matches versus 38,411. These checks reduce dependence on later-round pairings. They do not recover actual timestamps.


## 3. Reproduce before implementing

This folder is self-contained apart from downloading public source files. The small handoff ZIP omits the 29 MiB ledger, which can be regenerated or placed next to `ledger.sha256`. Read [protocol](PROTOCOL.md), [manifest](inputs.sha256), [sample counts](results/coverage.csv), [summary](results/summary.csv), [years](results/years.csv), [bands and thresholds](results/confidence.csv), [fold weights](results/fits.csv), [opening rounds](results/rounds.csv) and [replay output](results/replay.log).

Run from this folder with Python 3.14.5 and the supplied research dependencies. Use a dedicated environment separate from IntelliStock's backend. Allow about 1 GB of working disk plus the environment. The runner refuses to reuse existing model outputs. The shell example uses macOS `shasum`.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
mkdir replay && cd replay
sh ../run.sh
shasum -a 256 -c ../ledger.sha256
```

Two separate runs here, including fresh network downloads, produced identical result tables and compressed ledger SHA-256 `8626473ccde8acf05a6a6a9266232ca4abf99158e31d2f8664b888c18928ed72`. Minor floating point, compression or platform differences can affect file hashes. If hashes differ, verify all input hashes first and reconcile row IDs, dates, release windows, eligibility and probabilities before accepting a reproduction. Run without Python optimization so assertions execute. For an existing bundle with the supplied ledger, `python3 inspect_ledger.py` checks the metrics without training and regenerates the rounds table.

**Ledger dictionary.** A row represents a ranked forecast, including ungraded cases. `tour`, `tourney_id`, `round`, `day`, `a` and `b` describe the match. `day` is an event label. `a` and `b` are source IDs. `tier` separates main and auxiliary files. `surface` and `best_of` are fixture metadata. `rank_date` is the selected edition. `last_result` is the latest released event date in the tour’s global history, not necessarily a match for either player. `min_box` is the smaller of the players' usable rolling box-score counts. `model`, `ranking`, `elo`, `frozen` and `lag16` predict A. `y` is 1 for A, 0 for B and −1 for ungraded. Use `y >= 0` for accuracy. A wins the prediction if `p > 0.5`. Output probabilities are saved to 12 significant digits. All metrics use the unrounded arrays.

## 4. Reference model contract

The executable reference is [history.py](history.py) for the data clock and features and [forecast.py](forecast.py) for fitting. [build.py](build.py) writes features, labels and metadata separately. [verify.py](verify.py) tests timing. [grade.py](grade.py) grades saved forecasts. Treat [download.py](download.py) as a historical acquisition tool only.

For each tour, fit `StandardScaler(with_mean=False)` and `LogisticRegression(C=1, fit_intercept=False, max_iter=1000)` using only that fold's training examples. The artifact can store the 18 effective weights `coefficient / scale` in exact feature order, without a scaler at inference. Score `p(A) = sigmoid(dot(weights, differences))` and `p(B) = 1 − p(A)`. Never load arbitrary serialized Python objects from a feed. Version and checksum the input schema, algorithm, preprocessing, data manifest, release delays and model. The fold CSV contains **historical** weights, not a current released production model.

| Feature group | Required implementation |
|---|---|
| Rank, overall Elo, court Elo | Difference A−B of negative log ranks and 1,500-initialized ratings. Use a 400-point base-10 logistic Elo curve, player-specific step `250/(5+n)^0.4` and each pool's own prior count. Update winner and loser using the same pre-update expectation. |
| Serve and return | Pool valid points dated D−365 through D−28. Service wins are first plus second serve points won. Returns are opponent service points lost. Add 200 prior points with serve means .64 ATP and .58 WTA. Use complementary return means. |
| Serve detail | First-in, first-won, second-won, ace, double-fault and break-point-save rates. Preserve denominators, priors and validity checks in `State.profile` and `State.update`. Missing history uses those priors with a visible coverage flag. |
| Form and workload | Sum the last 10 overall Elo residuals divided by count plus three. Sum minutes in D−42 through D−28, default 100 for invalid values. Cap days since the last eligible match at 365. This does not estimate yesterday's fatigue. |
| Other factors | Age from DOB with fallback 26, log of one plus overall match count, signed head-to-head wins difference divided by meetings plus three, overall Elo difference × best-of-five indicator. |

Historical event ties are ordered by round then stable IDs, only after release. This affects future ratings but cannot reveal that tournament to its own predictions. The original research prototype is in the sibling `research/tennis-2026-12-17/` folder when available. It is **not** needed to rerun this benchmark. Do not silently switch to its same-row ranks or season split.

## 5. Integration map for IntelliStock

These paths refer to the inspected checkout. Reconfirm branch state, active schema, auth and lifecycle before editing. Follow repository `AGENTS.md`, including GitNexus upstream impact analysis and user-visible risk reporting before edits, high-risk warnings and change detection before commits. All paths in the right column are proposals.

| Existing code to inspect | Proposed change or boundary |
|---|---|
| `backend/kalshi/models.py`, `learned_model.py`, `training.py`, `data/feature_store.py` | Soccer uses home/draw/away and expected goals. Create separate `backend/tennis/` dataclasses and binary probabilities. No synthetic draws, team normalization or goal model. |
| `backend/kalshi/client.py`, `data/discovery.py`, `data/ticker_names.py` | Reuse public read transport where safe. Build a player/contract adapter independent of soccer ticker logic. Restrict interfaces to fixture, quote and resolution reads. |
| `backend/kalshi/runner.py`, `engine.py`, `backend/server.py`, `backend/instance.py` | Existing brokerage-bound launcher can reach execution. Prefer a dedicated disabled-by-default `python -m tennis.worker` process. Do not create generic Instances rows that could fall through into the equities launcher. |
| `backend/kalshi/backtest_worker.py`, `training_worker.py` and `runtime/scheduler.py` | Reuse ideas for restart recovery, progress, backoff and held-out evaluation. Keep separate jobs, calibration and data. No automatic model promotion in v1. |
| `backend/db/schema.py`, `db/store.py`, `db/watch.py`, `db/fake.py` | Register additive PostgreSQL JSONB tables and generated indexes. Use typed store methods, bounded inserts and streaming iterations. The default store has a 100,000-row materialization guard. |
| `backend/api/main.py`, `frontend/src/router/index.js`, `frontend/src/views/KalshiView.vue` | Add authenticated tennis endpoints and a distinct Vue route. Reuse page conventions and charts, avoid a brokerage prerequisite. |
| `ios/IntelliStock/Features/Kalshi/{Data,Model,Views}` | Later, add a separate Tennis repository and views consuming the same API. Ensure the web workflow works first. |

### Proposed service boundaries

```text
read-only schedule + releases ──> normalized fixtures / revision history
                                              │
                                     as-of feature builder
                                              │
                                     versioned predictor
                                              │
                                      immutable forecast
                                              │
market snapshots ──────────> pair and compare ─┼──> graded views / API
official result revisions ────────> grader ────┘
```

* `tennis/domain.py` owns immutable player, event, fixture revision, publication, forecast, quote, outcome and grade objects. Namespace IDs by tour and provider. Keep the stable A/B order independent of the winner, venue token order, spelling, or favorite.
* `tennis/providers/` supplies separate historical, schedule, weekly ranking, result, Kalshi and Polymarket readers. Enforce timeouts, bounded retries with jitter, rate limiting, pagination checks, idempotent storage and stale-data alerts. No trade methods, signing keys or broker imports. Training and scoring can run offline without a venue connection.
* `tennis/history.py` and `tennis/features.py` implement the reference state transition and point-in-time selection. `tennis/model.py` validates artifacts and predicts. `tennis/replay.py` and `tennis/train.py` use the same core as the forward worker. Log the top signed feature contributions in log-odds units, with a caveat about correlated inputs.
* `tennis/repository.py` handles inserts and read projections. `tennis/worker.py` leases jobs and runs ingestion → due forecast → grade → metrics. `tennis/compare.py` attaches eligible market snapshots independently. `tennis/metrics.py` calculates the audit measures. Inject a clock and repositories everywhere. A missing quote must never suppress a valid tennis forecast.

### Storage contract

Use deterministic primary keys or unique indexes. Include project or owner scope where existing policy calls for it. Store timestamps as UTC, retain upstream timezone and source IDs, and record content hashes. Use schema versioning for JSON documents.

| Proposed collection | Identity and important fields |
|---|---|
| `TennisPlayers` and `TennisAliases` | Internal player ID, tour, provider key, display name, DOB provenance, approved alias and mapping revision. Never auto-merge on surname. |
| `TennisFixtures` | Provider fixture ID + revision. Tournament edition, round, draw, players, surface, format, announced time, scheduled start, actual start, status, retrieval time, prior revision. Index start and tour. |
| `TennisObservations` | Provider + entity + revision + payload hash. Ranking releases, result details, minutes and point totals, effective time, published time, first-seen time, superseded ID. Index player and availability. |
| `TennisModels` | Immutable artifact ID, tour, effective weights in schema order, training cutoff, source hashes, missing-value policy, metrics, approval and activation history. |
| `TennisForecasts` | Logical fixture + participant revision + horizon + model version + run type. Unique primary forecast per fixture/horizon in the evaluation cohort. Both probabilities, pick, issue time, eligible input watermark, feature snapshot/hash, latest ranking, missingness, baseline predictions. |
| `TennisQuotes` | Venue + contract/token + observation time. Mapping to A/B, bid, ask, observed price, source timestamp, first-seen time, grain, rule text hash and validity flags. |
| `TennisOutcomes` and `TennisGrades` | Append-only outcome revisions, winner, status, actual start, evidence reference. Grade keyed by forecast and outcome version. Keep match outcome and venue-specific resolution separate. |
| `TennisJobs` and `TennisRuns` | Unique scheduled operation, lease owner/expiry, cursor, attempts, next due, manifest, progress, errors, code revision and aggregate version. Separate historical, forward and experimental namespaces. |

### Forward data clock and lifecycle

1. **Start with historical replay.** For new forecasts, provision a permitted, time-stamped source for singles order of play, authoritative player identities, ranks, final results and stats. The archive is insufficient for a live schedule. Validate timestamp coverage before enabling the worker. Configure one UTC clock and log drift. Start with ATP and WTA main draws. Keep qualifying, ITF and Challenger reporting separate.
2. **Resolve participants.** Prefer verified provider IDs. Cross-check tournament, tour, draw, round, participant pair and time window. Quarantine ambiguous rematches, withdrawals, replacements and same-name players. Reject doubles, unresolved placeholders, nonstandard scoring and unrecognized surfaces. Retain reason codes for every skip.
3. **Freeze before play.** Proposed primary horizon is six hours before the scheduled start known at the time. Only issue when participants are confirmed and there is no evidence of play. Store actual issue time and the schedule revision. If the horizon has passed, record a missed cutoff. An optional later cohort needs a separate label. Never backdate. A restart cannot recreate a missed live pick. A new opponent invalidates the old pairing. Do not issue multiple primary picks to the same unchanged pair after a delay.
4. **Restrict inputs.** For a forward issue at T, require both publication and first-seen time ≤ T. Unknown publication times use conservative first-seen evidence. Keep result and ranking delays from the benchmark in the first version, with an explicit event-date anchor. Record the event date used, clipped to no later than the issue date. Any shorter delays require a separate model and forward cohort. Never turn a fresh bulk download into purported past live observations. Record snapshots and hashes in one transaction with each forecast.
5. **Capture market comparisons.** For Kalshi start with `KXATPMATCH` and `KXWTAMATCH`, verifying series and settlement rules against actual listings. For Polymarket restrict the ATP/WTA event lists to singles winner markets, map the correct token by outcome name and provider ID, and invert only verified complementary outcomes. Avoid totals, spreads and futures. Read the last complete observation known at T. Exclude settlement ticks, incomplete time buckets, stale or crossed books and unresolved mappings. Proposed forward defaults are a 15-minute maximum quote age and a 10¢ maximum spread for two-sided midpoints. Store whether the price is a midpoint or another measure and compare like with like. Keep unmatched predictions in model-only results. Grade favorite accuracy only when one side exceeds 50%, logging ties. Compare the model on exactly the same contracts. See [Kalshi markets](https://docs.kalshi.com/api-reference/market/get-markets), [historical candles](https://docs.kalshi.com/api-reference/historical/get-historical-market-candlesticks) and [Polymarket price history](https://docs.polymarket.com/api-reference/markets/get-a-tokens-price-history).
6. **Grade once.** A completed, verified singles match gets one winner label. Retirements, abandoned matches, walkovers and missing verification get explicit statuses outside the primary accuracy denominator. If actual first serve predates the issue, mark it late and exclude it from pre-match metrics. If actual start remains unknown, report it separately. Corrections append superseding grades. Rebuild aggregates using the current verified revision, preserving the original prediction. Keep venue resolutions separate when rules differ.
7. **Operate predictably.** Poll schedules on a configurable cadence and wake for deadlines. Use a database lease, heartbeat and unique insert for concurrent workers. Back off on provider errors. On missing mandatory ranks, stale schedule, invalid artifact or uncertain identity, skip and alert. Log provider latency, last successful sync, overdue fixtures, stale quotes, missing inputs and grading backlog. Do not silently replace failed forecasts with a market guess.


## 6. API and product behavior

These are proposed endpoints. Use the repository’s existing authentication, authorization and error conventions. Bind access to the signed-in user's scope. Keep mutating actions admin-only, with idempotency keys, range validation and an audit log.

| Method and path | Contract |
|---|---|
| `GET /api/tennis/forecasts` | Filters for tour, tier, surface, status, confidence, model, horizon and run type. Cursor pagination. Default to upcoming main-tour forward predictions. |
| `GET /api/tennis/forecasts/{id}` | Immutable forecast, feature contributions, missing inputs, issue/release times, both baselines, eligible venue snapshots and current grade history. |
| `GET /api/tennis/metrics` | Dates and same cohort filters. Return eligible, skipped by reason, pending, ungraded, wins, losses, accuracy, Brier, log loss, calibration bins and matched comparisons including sample counts. Empty samples return null accuracy. |
| `POST /api/tennis/replays` and `GET /api/tennis/replays/{id}` | Validate source manifest, dates, tier and algorithm version. Enqueue asynchronous replay. Return progress, status, failure reason, immutable output reference and checksums. |
| `GET /api/tennis/health` | Last successful sync, effective artifacts, next cutoff and counts of timing, identity, data and result problems. No credentials or raw privileged payloads. |

**Vue page.** Add `/tennis` with Upcoming, Results and Model quality tabs. Show both players, scheduled start in local time, court, format, pick, rounded probabilities, model version and quote age. Let the user switch between all matches, ≥60%, ≥70%, ≥80% and ≥90% without rerunning the algorithm. Always show the number and percentage retained. Keep mutually exclusive calibration bands distinct from cumulative thresholds. Label pending, void, late, revised and unavailable. Keep historical, forward and live-after-set cohorts visibly separate. Put the ranking and Elo baselines and each venue's matched sample on the same screen. Confidence filtering must never delete stored picks. No balances, stakes, buy buttons or simulated returns.

## 7. Delivery order and acceptance tests

| Stage | Deliverable | Evidence required before moving on |
|---|---|---|
| 0. Reproduction | Run this package off the app path. Record input and output hashes. | 593,718 graded rows, 399,531 correct, 19,975 at ≥90%, all guard checks passing. Explain any numerical drift at row level. |
| 1. Offline tennis core | Pure feature and model modules, reference fixtures and a CLI replay. | Parity on a deterministic sample from every year and tour, including missing stats. Reversed player order complements probability within 1e−10. Re-run from empty state. |
| 2. Storage and forward collection | Additive schema, identity map, scheduler, model artifact and append-only outcomes. | Fake-clock tests for delays, duplicate workers, outages, late first serve, replacements, DST, postponed fixtures and regrades. Identical repeated inputs never create extra primary forecasts. |
| 3. Benchmarks and UI | Read-only market adapters, authenticated API, web view, export. | Test reversed token order, stale/settlement points, incomplete candles, duplicates, ambiguous aliases and mixed market rules. UI counts equal an independent ledger calculation. |
| 4. Prospective validation | Lock model, cohort and horizons before collecting. Record every eligible decision and skip. | Publish an initial descriptive report after a proposed 1,000 completed main-tour forecasts spanning both tours. Use paired intervals, calibration, data quality and coverage. Continue if uncertainty is too wide. This target is not proof of superiority. |
| 5. Optional follow-up | Separate point-by-point model and native iOS views. | Require licensed point timestamps, a fixed checkpoint after set one, no later-point features, and comparison with both the set leader and contemporaneous prices. The previous 1,406-match live exercise is separate. |

### Regression and release checklist

- Unit-test all 18 feature positions against hand calculations. Test unknown DOB, sparse serve records, zero break points, match order, identical rankings, invalid format, missing ranking edition, incomplete final set and malformed scores. Persist no future labels in model inputs or responses for pending games.
- Add tests under `backend/tests/test_tennis_*.py`. Run those alongside existing Kalshi tests, using fakes and disposable databases. Exercise streamed queries above 100,000 records, additive migration on populated schemas, and rollback with all tennis jobs disabled. Verify no cross-instance data exposure.
- Run `npm test` and `npm run build` in `frontend/`. Check mobile and desktop table layouts, keyboard filters, accessibility labels, timezones, empty states and rescoring after corrections. Existing routes and betting modes must behave unchanged.
- In tests deny every order, account, broker and transfer call. A dependency check must reject imports of execution modules by tennis workers. Start with the feature flag off. Rollback disables scheduling and hides the route while retaining immutable evidence. No changes to running services as part of this handoff.
- Keep the annual reference refit. If experimenting with weekly fits or calibration, record candidates separately, freeze a genuinely later evaluation interval and compare to the champion on paired data. Do not auto-promote on hit rate or the same records used to fit. Annual refitting added only 586 correct picks over the fixed-weights model in the entire sweep.
- Maintain an append-only research log. Report intervals on differences with rank, Elo and each venue, alongside counts of disagreements and abstentions. Stop any claim of improvement if quote timing or outcome matching cannot be verified.

## 8. Remaining limitations and sources

This benchmark does not test exchange execution, profit, an undisclosed trader strategy, injury news, or point-by-point forecasts. The previous same-market comparison comes from the sibling research report `research/tennis-2026-12-17/README.md` and used different fits. The largest open dependency for production is a reliable, permitted, time-stamped schedule and results feed. Keep that provider replaceable. A verified pre-match forecast log is the right deliverable even if no exchange price is available.

Data credit goes to Jeff Sackmann / Tennis Abstract, [ATP archive](https://github.com/JeffSackmann/tennis_atp), [WTA archive](https://github.com/JeffSackmann/tennis_wta) and the [pinned mirror with provenance](https://github.com/micahp/tennis-point-by-point-archive/tree/83733587353df8a41f2fd4f516147d5aa83f5a8d). The mirror specifies [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). The accompanying derived match ledger and data tables retain that attribution and license. The analysis transforms the data into ordered fixtures, rolling statistics, forecasts and aggregates. Keep this use noncommercial and secure separate permissions or a suitable alternative feed before commercial use. See also the [ATP data dictionary](https://github.com/micahp/tennis-point-by-point-archive/blob/83733587353df8a41f2fd4f516147d5aa83f5a8d/atp/matches_data_dictionary.txt), [Kovalchik’s model comparison](https://vuir.vu.edu.au/34652/1/jqas-2015-0059.pdf) and [Tennis Abstract’s explanation of surface Elo](https://www.tennisabstract.com/blog/2019/12/03/an-introduction-to-tennis-elo/).

