# Alcaraz

Pre-match ATP tennis probability forecasts built from public match statistics alone, with no betting odds, injury reports, or scouting notes.

Across 21,361 priced ATP matches from 2017 to 2025, Alcaraz closes about 80% of the log-loss gap between Elo and Pinnacle closing prices, beats every public model it was tested against (including BuildOak on identical files and timing, −0.0038 [−0.0056, −0.0020]), and finishes 0.0071 log loss behind the betting market. The project started as a response to Green Code's *I Trained AI to Predict Sports*.

[Explainer film](#explainer-film) · [Results](#results) · [How it works](#how-it-works) · [Why it trails the market](#why-it-still-trails-the-betting-market) · [Run it](#run-it) · [Methods](docs/METHODS.md)

## Explainer film

https://github.com/user-attachments/assets/fc4decf0-f977-436c-bca9-7232b55c1f1d

*Ten-minute walkthrough of how Alcaraz was built, where each jump in accuracy came from, and why public statistics stop short of beating the closing line. The film reports the 2017–2024 window (18,882 priced matches: Elo 0.624, Alcaraz 0.594, Pinnacle 0.587); the tables below include 2025 as well (21,361 priced matches: 0.6249, 0.5961, 0.5890).*

## Results

Log loss scores predicted probabilities, where lower is better and a coin flip scores 0.693. Every comparison below is paired on identical matches, with 95% intervals from a calendar-week block bootstrap (match-level stratified bootstrap for the ladder). Full season-by-season tables and receipts live in [RESULTS.md](docs/RESULTS.md) and [CURRENT_2017_2025_RESULTS.md](docs/benchmarks/CURRENT_2017_2025_RESULTS.md).

![Top: ATP log loss built block by block on 21,361 priced matches from 2017 to 2025, from Elo to Alcaraz and Pinnacle. Bottom: Alcaraz minus seven public systems in paired log loss with 95% intervals.](docs/assets/alcaraz-results.svg)

### Step-by-step climb (21,361 priced ATP matches, 2017–2025)

| Model | Log loss | Winners picked |
|---|---:|---:|
| Elo ratings only, no fitting | 0.6249 | 64.4% |
| + boosted trees on results, rankings, and workload | 0.6142 | 65.3% |
| + player traits and opponent-adjusted serve/return states | 0.6077 | 66.0% |
| + qualifying, Challenger, and Futures history | 0.6004 | 66.4% |
| + draw entry status and tournament level (V1) | 0.5993 | 66.6% |
| **Averaged with an all-tier second model (Alcaraz)** | **0.5961** | **66.9%** |
| Pinnacle closing price, normalised | 0.5890 | 67.9% |

Every rung improves over the one above it with a 95% interval excluding zero. Pooling with the second model beats V1 by −0.0031 [−0.0039, −0.0024] and comes out ahead in 9 of 9 seasons.

### Head-to-head against public models

Each row compares Alcaraz against one public system on the exact matches that system could score. Negative values favor Alcaraz.

| Public model | Matches | Alcaraz minus rival [95% CI] |
|---|---|---:|
| [BuildOak](https://github.com/buildoak/tennis-xgboost-autoresearch) XGBoost, same files and timing rule | 21,521 ATP, 2017–25 | **−0.0038 [−0.0056, −0.0020]** |
| BuildOak as released, its own data and setup | 21,521 ATP, 2017–25 | **−0.0083 [−0.0105, −0.0060]** |
| [tennis-ai](https://github.com/hikmatazimzade/tennis-ai) CatBoost, refitted each season | 18,888 ATP, 2017–24 | **−0.0124 [−0.0155, −0.0092]** |
| tennis-ai CatBoost given our lower-tier files | 18,888 ATP, 2017–24 | **−0.0087 [−0.0112, −0.0061]** |
| [tennis_elo](https://github.com/yaobviously/tennis_elo) ridge and LightGBM stack (look-ahead removed) | 13,883 ATP, 2017–23 | **−0.0081 [−0.0104, −0.0059]** |
| Five Elo and ranking baselines ([FiveThirtyEight, Kovalchik, WElo, pooled Elo, ranking logistic](docs/benchmarks/G_L_2017_2025_RESULTS.md)) | 21,521 ATP, 2017–25 | **−0.0274 to −0.0376** |
| [Ultimate Tennis Statistics](https://github.com/mcekovic/tennis-crystal-ball) formula | 5,270 ATP, 2024–25 | −0.0280 (derived, ±0.0074) |
| [Ingram's Bayesian point model](https://github.com/martiningram/tennis_bayes_point_based) | 5,270 ATP, 2024–25 | −0.0475 (derived, ±0.0091) |

![Alcaraz minus BuildOak on the same files and timing rule by season across 21,521 ATP matches, ahead in eight of nine seasons and behind in 2024.](docs/assets/alcaraz-by-season.svg)

## How it works

Alcaraz averages two differently built models of the same public tennis record, refitted every season strictly on past seasons with a two-day lag (`D−2`) on match results so historical tournament-week dates never leak future play.

**V1 (main-tour boosted model)** is a histogram gradient-boosting classifier over 57 inputs built in the five stages above: overall and surface Elo, rankings and workload, opponent-adjusted serve and return ratings replayed across tour serve points, lower-tier history from qualifying/Challenger/Futures matches, and published draw context (entry status such as qualifier, lucky loser, or wild card, plus tournament level). It fits on the prior five seasons and calibrates on the prior three.

**V2 (all-tier Kalman model)** trains directly on tour, qualifying, and Challenger matches from an all-tier table starting in 1991 across 8-, 12-, and 16-season windows. Its main addition is an opponent-adjusted Kalman filter for serve and return strength whose uncertainty widens while a player is idle and shrinks after each match, paired with exact point-to-game-to-set-to-match probability chains fed into the trees. Its filter settings were tuned only on 2000–2010 serve points.

**Fixed 50/50 log-odds blend.** For every match, Alcaraz takes the equal-weight mean of both models' log-odds (`sigmoid(0.5 * logit(V1) + 0.5 * logit(V2))`), with weights fixed before testing and never fitted on outcomes. When the models disagree, the blend places the forecast between their two estimates.

## Why it still trails the betting market

Alcaraz picks 66.9% of winners against Pinnacle's 67.9%, trailing by +0.0071 [+0.0053, +0.0089] log loss across all nine seasons. Combining the model with closing prices did not beat calibrated Pinnacle alone, and systematic tests across subgroup betting rules and outside signals (including Wikipedia popularity) turned no reliable profit.

To see what the remaining gap actually contains, we audited the 96 largest model-vs-market disagreements from 2017 to 2025 (probability gap above 20 points), reviewed blind to odds and outcomes. Roughly a third (31 of 96) had public pre-match injury or long-layoff news against the model's favored player. The clearest example was Juan Martín del Potro in Buenos Aires in 2022: after four knee surgeries and a 965-day layoff, he told reporters days before the match that it was likely a farewell rather than a comeback. Pinnacle priced him at 35%; the public box score still gave him 72%, and he lost in straight sets.

## Methodology, limits, and null results

- **Retrospective benchmark, not a blind live record.** Every season through 2025 was scored for V1 before V2 was built; 2024, 2015–2016, and 2025 checks were registered and hashed before forecasts were generated. Earlier versions logged two live forecasts under a [hash-chained ledger](docs/live.md), and the current pooled version has no scored live record yet.
- **2024 and 2025 caveats.** On identical files and timing, BuildOak edged Alcaraz in 2024 (+0.0021 [−0.0016, +0.0060]). On 2025, the initial pre-registered run had a bug where 2024 selection labels were blanked as `-1`, reading level against BuildOak (−0.0050 [−0.0111, +0.0008]); restoring the 2024 labels gave −0.0062 [−0.0110, −0.0018] on 2,559 matches. Across 2017–2025 the result against BuildOak is −0.0037 before the fix and −0.0038 after.
- **Leakage controls tested against planted leaks.** Independent reviews caught five real defects during development (including round-order date leakage and a 24-test suite that missed planted leaks); detectors now enter CI only after failing a planted-leak control. See [METHODS.md](docs/METHODS.md).
- **What did not work.** A registered 110-setting tuning pass changed log loss by −0.0000 [−0.0004, +0.0003] and picked the smallest 7-leaf trees every season. Larger trees, eight-model stacking, weather features, fatigue blocks, and market-as-teacher distillation all failed to earn promotion; the full 145-entry leaderboard and 133-entry experiment log live in `data/registries/`.
- **Scope.** The current pooled version covers ATP men's singles only. WTA benchmarks, Green Code Wimbledon 2025 comparisons, IBM Match Insights checks, and earlier model checkpoints are linked from [RESULTS.md](docs/RESULTS.md) and [MODEL_RELEASE.md](docs/MODEL_RELEASE.md).

## Run it

The repository holds 56k lines of Python and 824 tests in a locked `uv` environment. Reproduce both pipelines end to end on the committed synthetic sample:

```sh
make setup
make reproduce-small     # V1 pipeline on a synthetic sample (~1 min)
make reproduce-current   # V1 + V2 + pooled Alcaraz on a synthetic sample (~3 min)
```

To regenerate the full 2017–2025 forecasts on real match data (kept out of Git under source terms; see [DATA.md](docs/DATA.md)), set `TENNISLAB_WORKSPACE` and run:

```sh
uv run tennislab chain write-configs --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab chain run --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab current table --config configs/current/atp_table.json
uv run tennislab current fit --config configs/current/atp_alltier.json
uv run tennislab current pool --config configs/current/atp_pool.json
```

The table takes about 90 seconds and the all-tier fit about 15 minutes on a 14-core machine (`TENNISLAB_ALLTIER_WORKERS` sets concurrency), writing forecasts to `data/runs/current_atp/pool/current/`.

## Repository layout

- `src/` : core forecasting, state replay, calibration, leakage checks, and CLI (`tennislab`).
- `configs/` : chain, model, benchmark, and sample reproduction configs.
- `data/` : synthetic fixtures and committed experiment registries (`data/registries/`).
- `docs/` : methodology ([METHODS.md](docs/METHODS.md)), full tables ([RESULTS.md](docs/RESULTS.md)), benchmark JSONs and receipts (`docs/benchmarks/`), and data provenance ([DATA.md](docs/DATA.md)).
- `tests/` : unit, integration, and planted-leak regression suite (824 tests).
- `tools/` : benchmark aggregation, figure rendering, and README number verification (`make numbers`).

## License and data

Code is MIT licensed ([LICENSE](LICENSE)). Historical match, ranking, and player records come from Jeff Sackmann / Tennis Abstract under CC BY-NC-SA 4.0 ([DATA_LICENSES.md](DATA_LICENSES.md)). The XGBoost benchmark adapts [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch).
