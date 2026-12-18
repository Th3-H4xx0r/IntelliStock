# Can tennis match winners be forecast?

**Research snapshot, 17 December 2026.** Picking the player with the higher modeled probability got 65.8% of 15,863 matches right before play. The exchange favorite was more accurate on the 2026 matches we could compare directly. An 80% success rate after set one was largely explained by the score. This analysis evaluates match outcomes only. It involves no account access, orders or profit simulation.

## The same matches, the same forecast horizon

I interpreted “Callshet” as Kalshi. I used May–November 2026 matches with a unique pairing and usable pre-match prices. Each line below uses identical matches for all forecasts on that line.

| Coverage | Matches | Ranking | Tennis model | Polymarket | Kalshi |
|---|---:|---:|---:|---:|---:|
| Polymarket | 2,522 | 65.0% | 64.8% | **66.7%** | — |
| Kalshi sample | 584 | 66.8% | 63.9% | — | **67.5%** |
| Both exchanges | 578 | — | 63.8% | 67.1% | 67.5% |

Only two correct calls separated the exchanges on their shared sample. That is too little to rank them confidently. The model and Polymarket disagreed on 342 winners. Polymarket was right 196 times, the model 146. Against Kalshi the split was 54 to 33.

**How reliable were the probabilities?** Brier score is the average squared difference between a forecast and a 0 or 1 outcome. Lower is better. On the 578 shared matches, scores were 0.2011 for Kalshi, 0.2014 for Polymarket and 0.2123 for the model. Always saying 50% scores 0.25.

**Could the model add something to prices?** In an exploratory check I fitted separate logistic combinations of the log odds from each market and the tennis model using dates before Aug 31. On Sept 1 onward, the blend got 656/959 right against Polymarket’s 660 and 146/215 against Kalshi’s 147. Probability errors also rose slightly. These small differences give no evidence of an improvement. This was a follow-up on data already examined, so fresh matches would make a stronger test. [Combined forecasts](results/combined.csv)

## What people actually predicted

* On Sept 6, [Eric Rosales](https://www.sportsbettingdime.com/news/tennis/alcaraz-vs-paul-expert-picks-predictions-us-open-sep-6/) predicted Alcaraz in straight sets on Kalshi and by at least seven games on Polymarket against Tommy Paul. He cited hold rate, return games won, break opportunities and hard-court Elo. [The US Open recorded 6–4, 6–3, 6–4](https://www.usopen.org/amp/en_US/news/articles/2026-09-06/carlos_alcaraz_vs_tommy_paul_at_the_2026_us_open.html), exactly a seven-game margin. My winner model gave Alcaraz 79.4%, compared with 80.5% on Polymarket and 82.5% on Kalshi at the historical cutoff.
* On Sept 12, [Chris Amberley](https://www.sportsbettingdime.com/news/tennis/sabalenka-ybakina-picks-predictions-us-open-final/) favored Sabalenka on Polymarket based on hard-court Elo and returning strength. He also predicted over 23.5 games on Kalshi given Rybakina’s serve. [Rybakina won in 30 games](https://www.usopen.org/amp/en_US/news/articles/2026-09-12/who_won_the_2026_us_open.html). The total was right and the winner wrong. The model gave Sabalenka only 51.9%, compared with Polymarket’s 57.5%.

These are published opinions. They do not establish that the writers bought contracts. My systematic tests score singles winners. I did not model spreads or totals.

## What a public wallet reveals

I used [Polymarket’s public data](https://docs.polymarket.com/migrate/data-api-v1-to-v2) to group fills by account and resolved tennis winner market. The sample uses ATP and WTA series events listed from May 1 to Dec 15, including smaller tournaments. The first BUY timestamp gives one observed side per market. I excluded ambiguous simultaneous first buys. Later buys, sales and payouts do not enter the first-side prediction. These accounts were selected from public discussion and cannot represent all traders.

| Account | First buys graded | After listed start | Bought both sides at some point | First side won | At least six hours early |
|---|---:|---:|---:|---:|---:|
| [TRCM](https://polymarket.com/profile/0x42c99f38d2b951b0dc8e8bd5371fa80c9dd19623) | 7,524 | 6,630 | 4,358 | 3,939 | 74/137 right |
| [beachboy4](https://polymarket.com/profile/0xc2e7800b5af46e6093872b177b7a5e7f0563be51) | 24 | 8 | 0 | 17 | 1/2 right |

The second account bought Ben Shelton at about 24¢ roughly two hours before the listed start against Alcaraz, and Shelton won. Its 85¢ Anisimova purchase shortly before the listed start against Potapova lost. A handful of selections cannot establish a stable rule. “After listed start” is a timing proxy because tennis starts move.

**Attempt to infer TRCM’s rule.** Given that the account traded a match, I trained a direction classifier on 1,293 earlier first buys using pre-match price, ranking, overall and surface Elo, serve, return, form and my model forecast. I restricted this test to first buys less than five hours before the listed start or later, so the price snapshot came first. Of 562 matched examples from Sept 1 onward, 523 first buys were at or after the listed start. The classifier matched the account 315 times (56.0%). Simply guessing the earlier market underdog matched it 322 times (57.3%). That tendency was already visible on 712 of 1,293 earlier examples.

The imitation predicted just 210 winners. The actual first side won 285 times, and the earlier market favorite won 371 times. A trader can hedge, react to a score, or exit before settlement. These records do not identify a private algorithm, a trader’s net position or profitability. [Held-out buys and predicted sides](results/imitation.csv)

## Pre-match model and indicators

I used 64,598 source rows from [TennisMyLife](https://stats.tennismylife.org/tennis-match-database), 2015–2026, for noncommercial research. Separate ATP and WTA logistic models used player differences, no intercept and a fixed alphabetical orientation. Swapping the two players reverses the probability. I used 2015–17 for history, fitted 28,938 examples from 2018 through Dec 15, 2023, and froze coefficients for 2024–26. Ratings and rolling statistics continued to update from earlier results. Both players needed usable ranks. I excluded reported retirements, walkovers, defaults and missing or unsupported surfaces.

Some source dates are tournament starts and others are match dates. A result could only enter a later forecast after 16 days, sacrificing current-tournament information and some recency. Historical ranks, ages, format and court were treated as available by match time. This is a retrospective reconstruction from current archives. Historical ranks and schedules can be revised, and actual first-point timestamps were unavailable.

| Rule | Correct / 15,863 | Accuracy | Brier |
|---|---:|---:|---:|
| Higher-ranked player | 10,193 | 64.3% | .2184 |
| Overall Elo | 10,252 | 64.6% | .2173 |
| Equal overall and surface Elo blend | 10,245 | 64.6% | .2167 |
| Rank plus learned overall and surface Elo weights | 10,348 | 65.2% | .2136 |
| Same three plus serve and return point rates | 10,328 | 65.1% | .2137 |
| Full model | 10,437 | **65.8%** | **.2123** |

The full model beat ranking by 1.54 percentage points. The approximate 95% interval was +0.91 to +2.17 points. Versus Polymarket it was −1.98 points (−3.24 to −0.61), and versus Kalshi −3.60 (−6.58 to −0.65). I resampled paired forecasts 5,000 times by tournament name, tour and year. Repeated players across tournaments and model exploration can make these intervals optimistic.

**Strength and surface.** The [Kovalchik Elo update](https://vuir.vu.edu.au/34652/1/jqas-2015-0059.pdf) uses a player-specific step of 250 divided by (5 + prior matches) raised to 0.4. I started at 1,500, kept separate court ratings and tested the [Tennis Abstract 50/50 blend](https://www.tennisabstract.com/blog/2019/12/03/an-introduction-to-tennis-elo/). Removing surface Elo from the full model cost 59 correct picks. Removing rank cost 45.

**Serve and return.** I pooled 365 days of service and return points with 200 prior points centered at 64% service wins for ATP and 58% for WTA. The model also considered first-serve accuracy, first- and second-serve points won, aces, double faults and break points saved. These estimates shrink toward fixed defaults when data are sparse, an approach motivated by [serve estimation research](https://doi.org/10.3233/JSA-200345). Dropping the two aggregate rates alone cost seven correct picks. Overlapping indicators can substitute for one another.

**Form and workload.** I included outcomes relative to Elo expectation over ten prior matches, minutes from source dates 16–42 days earlier, time since previous eligible appearance, age, prior experience, head-to-head record and a best-of-five Elo interaction. The first three together added 24 correct calls. Minutes are a proxy for earlier workload and cannot measure immediate fatigue. See [workload research](https://research.rug.nl/en/publications/winning-in-straight-sets-helps-in-grand-slam-tennis/).

**Confidence matters.** For 5,413 picks with 50–60% confidence, 54.5% won. With at least 80% confidence, 1,924 of 2,225 won (86.5%). That high-confidence subset covered only 14% of the test. On the 365 such matches in the Polymarket comparison, both the model and the favorite got 312 right. [All pre-match forecasts](results/prematch.csv) · [Results by year, tour, court and indicator group](results/metrics.csv)

## Two separate tests after set one

1. **Reconstructed public method.** [Commodus67](https://commodus67.github.io/tennis-match-winner-api) describes a Bradley–Terry probability from ranking points, shrunk toward 50%, followed by a set simulation. I estimated the undisclosed exponent and shrinkage on earlier matches. ATP estimates were 0.874 and 16.5%, WTA 0.960 and 19.4%. I solved for a constant independent set probability and calculated the remaining-set probabilities exactly. In 15,894 eligible 2024–26 matches with ranking points and parseable scores, this got 12,794 right (80.5%). Picking the first-set winner got 12,806 (80.6%). This sample has different eligibility rules from the pre-match model. [Results](results/sets.txt)
2. **Point-by-point model.** Separate logistic models trained on 2,588 Wimbledon and US Open matches from 2015–21. Test data covered 1,406 eligible singles matches from 2022–24. Following the first-set winner got 1,100 right. Adding game margin, prior Elo and ranking got 1,121. Adding serve points won, aces, double faults, unforced errors, break opportunities and the last ten points reached 1,126 (80.1%). The full model backed the trailing player 92 times and was right 59 times. ATP accuracy improved from 74.8% to 78.9%. WTA slipped from 81.6% to 81.2%. Incomplete matches and unmatched or inconsistent records were excluded. [Results](results/first-set.txt) · [Forecasts](results/after_set_one_predictions.csv)

Neither test used live exchange quotes. These analyses cannot establish that the models outperformed people who could already see the score. Other public implementations use [Bayesian serve updates and Markov scoring](https://github.com/hughosh/kalshi-bot) or [simulate a reference market](https://github.com/mikemayo55/kalshi-tennis-edge/blob/main/STRATEGY.md). A [prospective Polymarket study](https://arxiv.org/abs/2612.08019) also found that model disagreements could reflect overconfidence. [ZenHodl’s correction](https://zenhodl.net/blog/polymarket-trading-results-335-trades) illustrates the risks of evaluating a small advertised sample.

## Audit and reproduction

The exchange comparison uses [Polymarket history](https://docs.polymarket.com/api-reference/markets/get-a-tokens-price-history) as of the hour rounded down six hours before the archived listed start. I excluded settlement points and observations older than one day at cutoff. Historical buckets were up to three hours wide. The median observation timestamp was four hours before the cutoff. [Kalshi historical candles](https://docs.kalshi.com/api-reference/historical/get-historical-market-candlesticks) supplied the bid/ask midpoint at that cutoff with spread at most 10¢. To limit API requests I sampled Kalshi deterministically using Polymarket condition IDs divisible by four. The Kalshi sample therefore requires a corresponding Polymarket listing. Both samples exclude 50/50 ties and require unambiguous normalized player names, dates and consistent outcomes. Missing quotes and exclusions may bias coverage. Prices measure consensus and are not guaranteed execution prices.

[Matched rows](results/markets.csv) include rows with missing prices for audit. In those rows and the pre-match file, probabilities refer to player A and y is 1 when A won. In the point-by-point file probabilities refer to the first-set leader. The imitation column is the probability TRCM chose A. All numeric timestamps are UTC epoch seconds. [Detailed comparisons](results/comparisons.txt) · [Account totals](results/accounts.txt)

To reproduce, run from this directory in a fresh Python environment. The scripts save downloads and intermediate tables in the current directory. A new run can differ because public data, retention and archived schedules change. The included results are from the Dec 17 snapshot. Python 3.14 was used.

```sh
python3 -m pip install -r requirements.txt
mkdir -p replay
cd replay
python3 ../collect.py
shasum -a 256 -c ../results/inputs.sha256
python3 ../events.py
python3 ../sample.py
python3 ../prematch.py
python3 ../wallets.py
python3 ../evaluate.py
python3 ../combine.py
python3 ../set_model.py
python3 ../after_set_one.py
```

The point-by-point data are by Jeff Sackmann / Tennis Abstract, via the [micahp archive](https://github.com/micahp/tennis-point-by-point-archive) of [Grand Slam points](https://github.com/JeffSackmann/tennis_slam_pointbypoint), [ATP](https://github.com/JeffSackmann/tennis_atp) and [WTA](https://github.com/JeffSackmann/tennis_wta) results. The adapted first-set data retain [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). TennisMyLife inputs are for [noncommercial analysis](https://github.com/Tennismylife/TML-Database). Source archives are downloaded separately.
