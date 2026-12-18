# In-play tennis forecasting: feasibility (research only)

Date: 2026-12-17. Nothing here is built into the product. Sources were read on
that date; items marked *unconfirmed* could not be checked.

## Answer

A live cohort is cheap to engineer and blocked mainly by licences, not code.
Published work finds liquid in-play markets about as good as a point-based
model, and a model fed by a delayed public feed cannot fairly race a market
priced from courtside-speed data. The sensible order is: offline comparison
first, a small live shadow cohort later, and no claim of a speed edge ever.

**One finding needs the owner's attention before any Kalshi data is collected,
including the pre-match comparison already built:** Kalshi's Developer
Agreement v1.1 §3 limits API use to "facilitating a member's own trading",
§3.1 restricts storing data for other purposes and §3.5 bans benchmarking
[24]. The tennis worker is off by default; read the agreement before turning
Kalshi capture on. Polymarket's terms (effective 2026-08-11) ban "data mining
tools, robots, crawlers"; how that applies to private research is unclear [28].

## What we could measure today: the first set

Point data is not in the pinned archive, but final set scores are.
`first_set.py` (beside this note) compares, on main-tour matches of
2024-2025, the pre-match model, "whoever won the first set wins", and the
pre-match log-odds updated with a first-set term fitted on 2015-2023.

| | Matches | Pre-match model | First-set leader | Model updated after set 1 |
|---|---|---|---|---|
| ATP accuracy | 5,631 | 66.3% | 79.7% | 80.1% |
| ATP log loss | | 0.604 | 0.505 | 0.460 |
| WTA accuracy | 5,134 | 66.6% | 81.5% | 81.5% |
| WTA log loss | | 0.603 | 0.479 | 0.442 |

- The first set carries far more information than anything known before play.
- On picking the winner, "back the leader" is almost unbeatable: the update
  adds 0.4 points for ATP and nothing for WTA.
- The pre-match model still matters for the probability: log loss falls about
  9% (ATP) and 8% (WTA) against the leader rule.
- When the favourite lost the first set (2,111 ATP and 1,915 WTA matches) the
  favourite still won 32% and 30% of the time.

So the bar for any in-play model is the first-set-leader rule on accuracy and
the live market on probability. A set-level update is a floor, not a point
model, and none of this was compared with live prices.

## Live point-by-point feeds

| Provider | Official | Delivery | Price | Licence note |
|---|---|---|---|---|
| Sportradar (ATP via TDI; Slams via IMG Arena, bought 2025-11) [1][3][5] | Yes | REST poll 1-3 s; push is paid | Quote only | Terms §2.1 forbid use "for any prediction market, trading platform" without consent [7] |
| Stats Perform (WTA to 2030) [2] | Yes | — | Quote only | Businesses only |
| Infront (ITF 2025-29) [9] | Yes | — | Quote only | Businesses only |
| Goalserve [10] | Not claimed | Updates every 5 s | $150/month | Not reviewed |
| API-Tennis [11] | Source not named | WebSocket from $80 | $40-120/month | Silent on betting use; no point timestamps documented |
| Live Tennis API [12] | Source not disclosed | WebSocket on top plan | Free to $99.99/month | Per-point timestamps from 2023; no bulk resale |
| Flashscore / SofaScore endpoints [13] | Scraped | — | — | Flashscore bans automated requests |

No vendor publishes its delay behind the umpire's tablet. Operators' video
runs about 5-8 s behind play (a vendor-sponsored figure) [T2].

## Historical point data

- Jeff Sackmann's `tennis_pointbypoint`, `tennis_slam_pointbypoint`,
  `tennis_atp` and `tennis_wta` now return 404 on GitHub (working on
  2026-03-14, gone by 2026-06-22) [16]. This project reads a pinned mirror
  verified by checksum, so the replay is unaffected, but there is no upstream
  to refresh from.
- Match Charting Project: shot-by-shot, 5,000+ matches, CC BY-NC-SA 4.0 [19].
- Betfair sells tick history (free tier: one price a minute) [20].
- Kalshi tennis history starts mid-2025; the free Slam point data mostly ends
  earlier, so the two barely overlap. *Unconfirmed* how far the mirrors go.

## Live prices

- Kalshi: match markets trade during play; trades carry microsecond stamps;
  REST market data answered without login; the websocket needs an account
  [21][22]. See the licence warning above.
- Polymarket: market websocket needs no login; one-minute price history is
  kept about 7 days, older history in 3- or 12-hour buckets; trade stamps are
  whole seconds [14][26]. Its sports websocket gives a single score string;
  whether it updates per point is *unconfirmed*.

## What the literature says

- Points are not quite independent, but the departures are small (Klaassen &
  Magnus 2001) [L1]; the standard model derives game, set and match odds from
  each player's serve-point probability (Newton & Keller 2005; Barnett &
  Clarke 2005; O'Malley 2008) [L3][L4].
- Updating serve probabilities during the match cuts serve-prediction error
  28% and adds about 4 points of accuracy over fixed abilities (Kovalchik &
  Reid 2019) [L8].
- Betfair in-play odds track the Markov model with "extremely high
  correlation" (Easton & Uylangco 2010) [L5]; mispricing clusters at finely
  poised moments (Brown 2014) [L6].
- No 2020s study was found in which a point model beats a liquid in-play
  market.

## A fair comparison, if it is ever run

1. Score by event time: the model after point k against the last quote before
   point k+1 begins.
2. Measure the feed's lag against price jumps and drop states the market has
   already reacted to.
3. Report log loss and Brier by match state, and test whether the model adds
   anything beyond the price.
4. Keep it a separate cohort from the pre-match forecasts, with its own
   model id, and compare three rules: Markov with fixed pre-match serve
   probabilities, Markov with Bayesian updating, and the first-set leader.

## Recommended order and blockers

| Step | Cost | Blocker |
|---|---|---|
| Fit and calibrate a point model on Slam point data already mirrored | $0 | Non-commercial licence; no market comparison |
| Point records 2023+ lined up with historical prices | ~$10-30/month | Kalshi agreement; feed provenance undisclosed |
| Live shadow cohort: Polymarket websocket + a paid point feed | ~$100/month | Polymarket terms unclear; feed lag |
| Official data | Quote only | Prediction-market clause |

Nothing was purchased and no account was created for this note.

## Sources

[1] atptour.com/en/news/sportradar-atp-partnership-december-2023 ·
[2] wtatennis.com/news/3812740 ·
[3] sportradar.com news, close of IMG Arena acquisition ·
[5] developer.sportradar.com/tennis/docs/tennis-ig-live-match-retrieval ·
[7] developer.sportradar.com/terms-and-conditions ·
[9] itftennis.com, Infront official data partner ·
[10] goalserve.com/en/sport-data-feeds/tennis-api/prices ·
[11] api-tennis.com ·
[12] livetennisapi.com ·
[13] flashscore.co.uk/terms (search snippet only) ·
[14] docs.polymarket.com/market-data/websocket/overview.md ·
[16] api.github.com/repos/JeffSackmann/tennis_pointbypoint; web.archive.org captures of tennis_atp ·
[19] github.com/JeffSackmann/tennis_MatchChartingProject ·
[20] betfair-datascientists.github.io/data/usingHistoricDataSite ·
[21] docs.kalshi.com/api-reference/market/get-trades ·
[22] docs.kalshi.com/websockets/websocket-connection ·
[24] kalshi-public-docs.s3.amazonaws.com/Kalshi-Developer-Agreement.pdf ·
[26] docs.polymarket.com/api-reference/markets/get-prices-history.md ·
[28] polymarket.com/tos ·
[L1] doi.org/10.1198/016214501753168217 ·
[L3] sites.usc.edu/newtonlab/files/2020/06/SAM2005.pdf ·
[L4] vuir.vu.edu.au/8502 ·
[L5] econpapers.repec.org/RePEc:eee:intfor:v:26:y::i:3:p:564-575 ·
[L6] academic.oup.com/ej/article/124/575/245/5076975 ·
[L8] econpapers.repec.org/RePEc:eee:intfor:v:35:y:2019:i:2:p:756-766 ·
[T2] sbcnews.co.uk/latestnews/2026/05/20/cost-stream-delay-live-betting
