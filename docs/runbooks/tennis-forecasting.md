# Tennis forecasting: forward worker

Prediction only. The worker reads public match listings (Polymarket, Kalshi),
rankings (ESPN) and results (TennisMyLife) with GET requests and writes only
the `Tennis*` tables. It is given no broker, venue or LLM credential and
cannot place an order. Design: `docs/superpowers/specs/2026-12-17-tennis-forecasting-design.md`.

## Switches (both default off)

| Variable | Effect |
|---|---|
| `TENNIS_WORKER_ENABLED=1` | The `tennis-worker` service captures fixtures, quotes, ranking snapshots and results. Off: it idles. |
| `TENNIS_FORECASTS_ENABLED=1` | The worker also issues forecasts. Needs the worker on and a promoted model. |
| `TENNIS_CYCLE_SECONDS` | Seconds between cycles (default 300, minimum 60). |
| `RETAIN_TENNIS_QUOTES_DAYS` | Days of venue quotes kept (default 400). |

Turn capture on first. A ranking snapshot is usable only when it is 10 to 35
days old, and only snapshots the worker itself stored exist, so forecasting
cannot start until capture has run for at least 10 days.

## First start

1. Set `TENNIS_WORKER_ENABLED=1` in `.env` and start the service:
   `docker compose up -d tennis-worker`. On first boot it downloads the pinned
   match archive (about 140 files, checked against the committed manifest) and
   the current season files into the `tennis_data` volume, and creates its tables.
2. Check health: the `worker:health` row of `TennisRuns` lists each provider's
   last result, the data fingerprint per tour and the last cycle's counts.
   `step_errors` lists the steps that failed in the last cycle (`capture`,
   `forecast`, `grade` or `expire`, with the tour and the message); the other
   steps and the other tour still ran. `error` (the last cycle failed outright)
   and `data_error` (the last history load failed) are set to null by the next
   clean cycle and the next good load.
3. Store the reference model as a candidate, then promote it by hand:

       docker compose exec tennis-worker python -m tennis.train reference --raw /data/tennis/raw --save
       docker compose exec tennis-worker python -c "from tennis.repository import Repository; Repository().set_champion('ref18-2026', '<UTC time>')"

   Nothing promotes a model automatically.
4. After 10 days of ranking snapshots, set `TENNIS_FORECASTS_ENABLED=1` and
   recreate the service.

## Names the worker could not link

A listed name that matches no player, or could be two people, is never guessed.
The listing is recorded as quarantined and the match is not forecast.

    docker compose exec tennis-worker python -m tennis.aliases list
    docker compose exec tennis-worker python -m tennis.aliases approve polymarket atp "Name As Listed" 207686

The same command with provider `espn` fixes a ranked player who shows as unranked.

An approved alias also overrides a name the worker did link. Use it when the
archive holds two records for one player and a venue's spelling landed on the
wrong one (the sign is one match listed twice, once per venue): approve the
venue's spelling for the record with the birth date and the recent matches. On
the next cycle that venue's listing joins the other venue's fixture.

## What a forecast is

One per match, written once, never edited. It is issued six hours before the
scheduled start (`cohort: h6`); a match first listed inside six hours is
`late_listing`; one the worker reached late is `missed_cutoff`; a match already
under way is a recorded skip. Features are anchored on the Monday of the
scheduled week and use results at least 28 days old, as the benchmark did.
A venue's resolution grades a forecast provisionally; the match record then
confirms it, and retirements and walkovers are excluded. Every correction is a
new revision; the forecast row never changes.

## Stop and roll back

Unset both variables (or set them to 0) and recreate the service: it idles.
The tables are additive and can stay. Removing the feature entirely is a revert
of the pull request plus `docker compose rm -sf tennis-worker`.

## Known limits

- ESPN lists the top 150 only, so only matches between two top-150 players are
  forecast; the rest are recorded with `missing_rank`.
- The feeds are public but unofficial and can change shape or disappear; a
  failing provider is reported in health and the others carry on.
- Kalshi data is stored for the account holder's own research, per their
  developer agreement; do not republish it.
- A match record confirms a grade only after the scheduled start, only from the
  same tournament, and only when it is the single such record dated from 14
  days before the scheduled day to 3 days after. Two meetings in one
  tournament (round robin then final) keep their provisional (venue) grade.
- A fixture closed by the record, or expired, is never reopened by a venue.
- A name shared by two archive records resolves only when both carry the same
  birth date; otherwise it is quarantined for an alias.
- A WTA season-file id is trusted only when the archive's name for it matches.
- A tracked market that can no longer be read is listed under
  `refresh_errors` in health; the rest of that venue's read is kept.
- The worker holds a lease for three cycles and renews it after the daily
  history load and before each tour; a worker that loses it stops the cycle.
- The daily history load drops the previous day's histories before building
  the new ones, and loads WTA (the larger) before ATP, so two days never share
  memory. If the load fails the worker has no history until a load succeeds:
  health shows `data: missing` and `data_error`, nothing is captured or
  forecast, and the load is retried every cycle.
- Quotes are kept 400 days (`RETAIN_TENNIS_QUOTES_DAYS`), long enough for the
  longest window `/tennis/metrics` accepts. The worker deletes older ones once a
  day; `scripts/pg_retention.py --tables TennisQuotes` applies the same window.

## Model versions and promotion

Every forecast stores the id of the model that made it. Promoting a new model
never rewrites an earlier forecast.

```
python -m tennis.train reference --raw DIR --save     # the verified 18-input recipe, fitted for the year
python -m tennis.train candidate --raw DIR --save     # same weights + a confidence scale per tier, with its evaluation
python -m tennis.train list
python -m tennis.train promote MODEL_ID               # dry run: prints what would change
python -m tennis.train promote MODEL_ID --confirm     # a person runs this; nothing else promotes
```

A candidate is judged on years it never saw: the scale is fitted on
walk-forward scores for 2015-2023, judged on 2024-2025, and 2026 is not read.
It passes only if main-tour log loss falls by more than resampling noise.
`promote` refuses a model that did not pass unless given `--override REASON`,
and the reason is stored with the pointer.

**First candidate, 2026-12-17 (`temp18-2026`): failed, not promoted.** On
2024-2025 the scale changed main-tour log loss by +0.000005 (ATP, 5,631
matches) and -0.0004 (WTA, 5,134 matches), both inside noise. It did help WTA
lower tiers (-0.0004, 33,153 matches, interval below zero), which is not the
population the venues list. The reference model is already well calibrated;
`ref18-2026` stays the model to promote.

Rollback: `promote` the earlier id with `--confirm`.

## Paper trading (tennis instances)

A tennis instance is an Instances row of kind `tennis`. It bets on the forecasts by its own strategy, with paper money. Several can run at once, each with its own book, so strategies can be compared side by side. Code: `backend/tennis_trader/` (the forecaster in `backend/tennis/` still cannot import order code).

Where: web **Sports › Tennis › Paper trading**, iOS **Sports › Tennis**. Create an instance, pick a strategy, press Start. Start, stop and delete use the ordinary instance routes; the server launches `python -m tennis_trader.runner <id>` in an instance container.

What a strategy sets (`tennis_config`, clamped in `tennis_trader/strategy.py`): starting paper money, smallest edge to bet, share of the Kelly stake, most on one match, price range, favourite or underdog only, how sure the model must be, tours. Ready-made strategies are in `PRESETS` in that file; add one there to offer it in both apps.

How a bet is made: once per forecast per instance, when the worker has captured a valid real Kalshi quote less than 15 minutes old. Edge = model probability − ask − Kalshi fee. Stake = money now × min(cap, Kelly share × edge / (1 − price)). The decision is written once to `TennisTrades` and never changed, except to record the demo order and the result. A match that starts with no usable price is recorded as a skip.

What "paper" means here:

- **The paper result** uses the real Kalshi ask at decision time and Kalshi's fee. It assumes the whole stake fills at that ask. This is the number the screens show.
- **The demo order** is the same bet sent as a limit order to Kalshi's demo exchange (play money) when the instance is linked to a Kalshi demo account. Only the first market of a match has its price captured, so both players are bought on that market: its own player with Yes, the other with No (sent as a sale of Yes at 100 minus the price). The demo book may have no one to trade with, so the order can rest unfilled; it is cancelled at the scheduled start and what filled on that order is recorded beside the paper result.
- No instance can reach the real exchange: the client is built for the demo host only, a live account is refused at create, at edit and again at run time (`tests/test_tennis_trader_boundary.py`).

Linking a demo account (the one manual step):

1. Create an account at https://demo.kalshi.co and make an API key there (key id + private key file).
2. In the web app: **Brokerages › Add › Kalshi**, environment **Demo**, paste the key id and private key.
3. Edit the tennis instance and choose that account. It applies on the instance's next pass (one minute).

Limits: a bet settles on the forecast's first grade, so a provisional venue result settles it and a later correction does not reopen it. A voided or never-resolved match returns the stake. If the process dies after the demo exchange accepted an order but before that was recorded, the retry is refused as a duplicate and the first order rests on the demo exchange until the market closes (play money only). Deleting an instance leaves its rows in `TennisTrades`.


## Where a player's rank comes from

The model needs a rank for both players that is 10 to 35 days old. Each day's
table holds every player's latest rank sighted in the 25 days before it, from:

- **ESPN** (`espn:<tour>:<date>`): the top 150 of each tour, stored each cycle.
- **WTA feed** (`wta:wta:<date>`): the women's list to 1,500, read hourly.
- **Season files**: the `winner_rank` / `loser_rank` columns of the TennisMyLife
  match files, which is the only source for men outside the top 150. A man who
  has not played a tour or Challenger match in that window has no rank and his
  matches are skipped (`missing_rank`).
- **One-off lists** (`tennisabstract:<tour>:<date>`): a full list loaded by hand
  into `TennisObservations` with the same row shape `[id, name, rank]`.

A tournament new this season gets its surface from TennisMyLife's "ongoing
tournaments" files, downloaded with the season files once a day.
