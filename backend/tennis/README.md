# Tennis forecasting

A prediction-only module: one pre-match probability per ATP or WTA singles
match, graded automatically, compared with public market prices. It places no
orders and has no path to broker, signing or account code
(`backend/tests/test_tennis_boundary.py` enforces this).

Design: `docs/superpowers/specs/2026-12-17-tennis-forecasting-design.md`.
Evidence and the reference implementation: `research/tennis-2026-12-17-benchmark/`.

## What is here

| Module | Role |
|---|---|
| `history.py` | Player state: Elo, serve and return pools, form, workload, head-to-head |
| `timeline.py` | The data clock: which rankings and results a forecast may use |
| `model.py` | Fit, predict, per-feature contributions, yearly walk-forward |
| `metrics.py` | Accuracy, Brier, log loss, bands, thresholds, calibration |
| `archive.py` | Loader and verifier for the pinned 1991–2025 archive |
| `replay.py` | Historical replay CLI |

## Replay the benchmark

```sh
cd backend
python -c "from tennis import archive; archive.download('/data/tennis/raw')"
python -m tennis.replay --raw /data/tennis/raw --out /data/tennis/replay-1
```

The replay refuses to run unless every archive file matches
`archive_inputs.sha256`.

Expected at the default 28-day delay: 617,636 forecasts, 593,718 graded,
399,531 correct (67.29%). About 25 seconds.

## Check parity

```sh
TENNIS_RAW_DIR=/data/tennis/raw python -m pytest backend/tests/test_tennis_parity.py
```

## Reading the numbers

- 67.29% covers every level of the sport. Main-tour matches in 2024–25 scored 66.45%.
- High-confidence picks are mostly obvious favourites: at 90% confidence the model
  was right 93.94% of the time, and ranking alone 93.44% on the same matches.
- The model is mildly overconfident on main-tour matches, most of all WTA.
- Event dates are tournament starts. The replay measures the model given a known
  pair; only forward forecasts show what could be predicted at the time.

## Data

Match, ranking and player files are by Jeff Sackmann / Tennis Abstract, licensed
CC BY-NC-SA 4.0, read from a pinned mirror. Noncommercial use only. Raw files
and the full ledger are not committed.
