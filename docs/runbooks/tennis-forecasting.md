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
