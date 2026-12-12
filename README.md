# Alcaraz

Pre-match ATP tennis probability forecasts built from public match statistics alone, with no betting odds, injury reports, or scouting notes.

Across 21,361 priced ATP matches from 2017 to 2025, Alcaraz 3.0 closes about 87% of the log-loss gap between Elo and Pinnacle closing prices, beats every public model it was tested against (including BuildOak on identical files and timing, −0.0064 [−0.0081, −0.0047], ahead in all 9 seasons), and finishes 0.0045 log loss behind the betting market. The project started as a response to Green Code's *I Trained AI to Predict Sports*.

[Explainer film](#explainer-film) · [Update log](#update-log) · [Results](#results) · [How it works](#how-it-works) · [Why it trails the market](#why-it-still-trails-the-betting-market) · [Run it](#run-it) · [Methods](docs/METHODS.md)

## Explainer film

https://github.com/user-attachments/assets/1095693a-0755-4327-9e9c-451894451475

*Ten-minute walkthrough of how Alcaraz was built, where each jump in accuracy came from, and why public statistics stop short of beating the closing line. The film covers the earlier V2 release on 2017–2024 (18,882 priced matches: Elo 0.624, Alcaraz V2 0.594, Pinnacle 0.587; 0.5961 through 2025); the update log, charts, and tables below reflect the current V3 release (21,361 priced matches: 0.6249, 0.5936, 0.5890).*

## Update log

**Alcaraz 3.0 (December 2026) — 0.5936 log loss (−0.0026 vs V2, closing 36% of the remaining gap to Pinnacle)**

Replaces the V1/V2 blend with a self-contained three-family model (`0.45` all-tier HGB + `0.35` all-tier XGBoost with a Kalman V2 base margin + `0.20` tour-only L2-logistic) on the same strict `D−2` public match record, retiring the older V1 model. Beats V2 in all 9 seasons from 2017 to 2025 (−0.0026 [−0.0036, −0.0015]), holds on the untouched 2015–2016 lockbox (−0.0022 [−0.0043, −0.0003], 2 of 2 seasons), and flips 2024 against BuildOak on identical files and timing (now ahead in 9 of 9 seasons, −0.0064 [−0.0081, −0.0047]).

What drove the improvement:
- **Kalman V2 + 5×5 Gauss-Hermite integration:** Tuned strictly on 2000–2010 serve points (`kalman_v2.py`); separates serve vs return variance, adds match-level overdispersion, Ornstein-Uhlenbeck decay, mid-season layoff and comeback-window rust, persistent venue court speed, and integrates posterior uncertainty over match win probabilities instead of plugging in point estimates.
- **Coupled surface-offset Elo & team-event replay:** Replaces a decoupled surface Elo (which drifted on sparse Grass histories) with `elo + surf_delta`, replays Davis Cup / ATP Cup / Laver Cup under the `D−2` cutoff to remove phantom layoffs, and fixes an event/season form indexing bug (`features_v3.py`).
- **Serve/return anatomy & court-time workload:** Adds 180-day decayed first-serve, second-serve, ace, double-fault, break-point, tiebreak, and surface serve/return rates plus consistent estimated match minutes.
- **Model-family diversity:** Pairing HGB with residual-learning XGBoost (`base_margin` from calibrated Kalman V2) and a zero-intercept exact-antisymmetric tour logistic regression brings calibration slope to 1.004 (`ensemble_v3.py`).

## Results

Log loss scores predicted probabilities, where lower is better and a coin flip scores 0.693. Every comparison below is paired on identical matches, with 95% intervals from a calendar-week block bootstrap (match-level stratified bootstrap for the ladder). Full V3 benchmark tables live in [v3_2017_2025.json](docs/benchmarks/v3_2017_2025.json); earlier V1/V2 receipts live in [RESULTS.md](docs/RESULTS.md) and [CURRENT_2017_2025_RESULTS.md](docs/benchmarks/CURRENT_2017_2025_RESULTS.md).

![Top: ATP log loss built block by block on 21,361 priced matches from 2017 to 2025, from Elo to Alcaraz 3.0 and Pinnacle. Bottom: Alcaraz 3.0 minus seven public systems in paired log loss with 95% intervals.](docs/assets/alcaraz-results.svg)

### Step-by-step climb (21,361 priced ATP matches, 2017–2025)

| Model | Log loss | Winners picked |
|---|---:|---:|
| Elo ratings only, no fitting | 0.6249 | 64.4% |
| + boosted trees on results, rankings, and workload | 0.6142 | 65.3% |
| + player traits and opponent-adjusted serve/return states | 0.6077 | 66.0% |
| + qualifying, Challenger, and Futures history | 0.6004 | 66.4% |
| + draw entry status and tournament level (V1) | 0.5993 | 66.6% |
| + averaged with an all-tier Kalman model (V2) | 0.5961 | 66.9% |
| **Three-family model on unified all-tier table (Alcaraz 3.0)** | **0.5936** | **67.2%** |
| Pinnacle closing price, normalised | 0.5890 | 67.9% |

Every rung improves over the one above it with a 95% interval excluding zero. Alcaraz 3.0 beats V2 by −0.0026 [−0.0036, −0.0015] and V1 by −0.0057 [−0.0072, −0.0042], coming out ahead in 9 of 9 seasons against both.

### Head-to-head against public models

Each row compares Alcaraz 3.0 against one public system on the exact matches that system could score. Negative values favor Alcaraz.

| Public model | Matches | Alcaraz 3.0 minus rival [95% CI] |
|---|---|---:|
| [BuildOak](https://github.com/buildoak/tennis-xgboost-autoresearch) XGBoost, same files and timing rule | 21,521 ATP, 2017–25 | **−0.0064 [−0.0081, −0.0047]** |
| BuildOak as released, its own data and setup | 21,521 ATP, 2017–25 | **−0.0108 [−0.0131, −0.0085]** |
| [tennis-ai](https://github.com/hikmatazimzade/tennis-ai) CatBoost, refitted each season | 18,888 ATP, 2017–24 | **−0.0145 [−0.0180, −0.0111]** |
| tennis-ai CatBoost given our lower-tier files | 18,888 ATP, 2017–24 | **−0.0108 [−0.0135, −0.0082]** |
| [tennis_elo](https://github.com/yaobviously/tennis_elo) ridge and LightGBM stack (look-ahead removed) | 13,883 ATP, 2017–23 | **−0.0105 [−0.0131, −0.0080]** |
| Five Elo and ranking baselines ([FiveThirtyEight, Kovalchik, WElo, pooled Elo, ranking logistic](docs/benchmarks/G_L_2017_2025_RESULTS.md)) | 21,521 ATP, 2017–25 | **−0.0299 to −0.0402** |
| [Ultimate Tennis Statistics](https://github.com/mcekovic/tennis-crystal-ball) formula | 5,270 ATP, 2024–25 | −0.0322 (derived, ±0.0089) |
| [Ingram's Bayesian point model](https://github.com/martiningram/tennis_bayes_point_based) | 5,270 ATP, 2024–25 | −0.0517 (derived, ±0.0105) |

![Alcaraz 3.0 minus BuildOak on the same files and timing rule by season across 21,521 ATP matches, ahead in all nine seasons.](docs/assets/alcaraz-by-season.svg)

## How it works

Alcaraz 3.0 blends three differently structured, orientation-symmetric models built on one leak-free all-tier table starting in 1991 (tour, qualifying, Challenger, and Futures; team events replayed for state only).

- **Leak-free refit schedule**
  - Every family refits before each season using only prior seasons, selecting its candidate and calibration slope strictly on the preceding three seasons.
  - Match results enter with a two-day lag (`D−2`) so historical tournament-week dates never leak future play.
- **Unified feature table + Kalman V2**
  - Replays coupled surface-offset Elo (`elo + surf_delta`), Glicko RD-adaptive Elo, opponent-adjusted serve/return Kalman V2 states (tuned only on 2000–2010 serve points) with 5×5 Gauss-Hermite match-probability integration, 180-day serve/return anatomy, court-time workload, and comeback/layoff features.
- **Three-family fixed log-odds blend**
  - **All-tier HGB (`0.45`):** Swap-augmented histogram gradient boosting with column subsampling (`max_features=0.80`) over 8-, 12-, and 16-season windows (`0.5946` standalone).
  - **All-tier XGB-offset (`0.35`):** Swap-augmented XGBoost initialized with a training-fold calibrated Kalman V2 `base_margin` over 8-, 12-, and 16-season windows (`0.5939` standalone).
  - **Tour-only L2-logistic (`0.20`):** Zero-intercept, RMS-scaled exact-antisymmetric logistic regression on pruned signed features plus eight context interactions over 8- and 12-season tour-only windows (`0.5945` standalone).
  - Combines calibrated logits with fixed weights `0.45 / 0.35 / 0.20` — no legacy V1 pipeline required (earlier V1 and V2 code remains intact for full reproducibility).

## Why it still trails the betting market

- **The gap to Pinnacle**
  - Alcaraz 3.0 picks 67.2% of winners against Pinnacle's 67.9%, trailing by +0.0045 [+0.0028, +0.0062] log loss across all nine seasons.
  - Combining the model with closing prices did not beat calibrated Pinnacle alone, and subgroup betting rules and outside signals (including Wikipedia popularity) turned no reliable profit.
- **Blind audit of large disagreements**
  - Auditing the 96 largest V2-vs-market gaps from 2017 to 2025 (probability difference above 20 points), blind to odds and outcomes, showed roughly a third (31 of 96) had public pre-match injury or long-layoff news against the model's favored player.
  - Layoff and comeback-window modeling in V3 removes much of the structural layoff error, but private pre-match injury news, training-court reports, and exact intra-tournament `D−2` lag still separate public box scores from closing lines.
- **Example: Juan Martín del Potro in Buenos Aires (2022)**
  - Returning after four knee surgeries and a 965-day layoff, he told reporters days beforehand that the match was likely a farewell rather than a comeback.
  - Pinnacle priced him at 35%; the V2 box-score model gave him 72%, and he lost in straight sets.

## Methodology, limits, and null results

- **Retrospective benchmark, not a blind live record**
  - Development for V3 used 2017–2021 only, with Kalman V2 parameters locked on 2000–2010 serve points; 2015–2016 and 2022–2025 were held out for confirmation, and ATP 2026 remains sealed.
  - Earlier versions logged two live forecasts under a [hash-chained ledger](docs/live.md); V3 has no scored live record yet.
- **2024 and 2025 BuildOak comparisons**
  - Earlier V2 trailed Fair BuildOak slightly in 2024 (+0.0021 [−0.0016, +0.0060]) and had a selection-label bug in its first pre-registered 2025 pass (restoring 2024 selection labels moved V2 from −0.0050 [−0.0111, +0.0008] to −0.0062 [−0.0110, −0.0018] on 2,559 matches; nine-season total −0.0037 to −0.0038).
  - Alcaraz 3.0 flips 2024 to −0.0015 and widens 2025 to −0.0108 [−0.0161, −0.0061], finishing ahead in all 9 seasons (−0.0064 overall).
- **Leakage controls tested against planted leaks**
  - Independent reviews caught five real defects during development, including round-order date leakage and a 24-test suite that missed planted leaks.
  - Detectors now enter CI only after failing a planted-leak control (see [METHODS.md](docs/METHODS.md)), and V3 adds planted-leak and orientation-symmetry tests for Kalman V2, V3 features, and all three learners (`tests/test_v3_alltier.py`).
- **What did not work**
  - A registered 110-setting tuning pass changed log loss by −0.0000 [−0.0004, +0.0003] and picked the smallest 7-leaf trees every season.
  - Larger trees, eight-model stacking, weather features, standalone fatigue blocks, market-as-teacher distillation, hard V1 layoff gates, tour-only HGB on V3 features, and multi-seed HGB bagging all failed to earn promotion.
  - The full 145-entry leaderboard and 133-entry experiment log live in `data/registries/`.
- **Scope**
  - Alcaraz 3.0 covers ATP men's singles only.
  - WTA benchmarks, Green Code Wimbledon 2025 comparisons, IBM Match Insights checks, and earlier checkpoints are linked from [RESULTS.md](docs/RESULTS.md) and [MODEL_RELEASE.md](docs/MODEL_RELEASE.md).

## Run it

The repository holds 59k lines of Python and 830 tests in a locked `uv` environment. Reproduce the earlier pipelines end to end on the committed synthetic sample, or run the V3 unit, leakage, and symmetry suite:

```sh
make setup
make reproduce-small     # V1 pipeline on a synthetic sample (~1 min)
make reproduce-current   # V1 + V2 + pooled Alcaraz on a synthetic sample (~3 min)
uv run pytest tests/test_v3_alltier.py  # V3 Kalman V2, features, and 3-family ensemble checks
```

To regenerate the V1/V2 2017–2025 forecasts on real match data (kept out of Git under source terms; see [DATA.md](docs/DATA.md)), set `TENNISLAB_WORKSPACE` and run:

```sh
uv run tennislab chain write-configs --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab chain run --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab current table --config configs/current/atp_table.json
uv run tennislab current fit --config configs/current/atp_alltier.json
uv run tennislab current pool --config configs/current/atp_pool.json
```

The table takes about 90 seconds and the all-tier fit about 15 minutes on a 14-core machine (`TENNISLAB_ALLTIER_WORKERS` sets concurrency), writing forecasts to `data/runs/current_atp/pool/current/`. The V3 Kalman V2 filter, feature blocks, and three-family learners live in `src/tennislab/alltier/{kalman_v2,features_v3,ensemble_v3}.py` with locked specifications in `configs/v3/`.

## Repository layout

- `src/` : core forecasting, state replay, Kalman V1/V2, V3 features and three-family ensemble, calibration, leakage checks, and CLI (`tennislab`).
- `configs/` : chain, model, V3 (`configs/v3/`), benchmark, and sample reproduction configs.
- `data/` : synthetic fixtures and committed experiment registries (`data/registries/`).
- `docs/` : methodology ([METHODS.md](docs/METHODS.md)), full tables ([RESULTS.md](docs/RESULTS.md)), benchmark JSONs and receipts (`docs/benchmarks/`), and data provenance ([DATA.md](docs/DATA.md)).
- `tests/` : unit, integration, and planted-leak regression suite (830 tests).
- `tools/` : benchmark aggregation, figure rendering, and README number verification (`make numbers`).

## License and data

Code is MIT licensed ([LICENSE](LICENSE)). Historical match, ranking, and player records come from Jeff Sackmann / Tennis Abstract under CC BY-NC-SA 4.0 ([DATA_LICENSES.md](DATA_LICENSES.md)). The XGBoost benchmark adapts [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch).
