# Alcaraz

Pre-match ATP tennis probability forecasts built from public match statistics alone, with no betting odds, injury reports, or scouting notes.

Across 21,361 priced ATP matches from 2017 to 2025, Alcaraz 4.0 closes about 91% of the log-loss gap between Elo and Pinnacle closing prices, beats every public model it was tested against (including BuildOak on identical files and timing, −0.0075 [−0.0093, −0.0058], ahead in all 9 seasons), and finishes 0.0034 log loss behind the betting market. The project started as a response to Green Code's *I Trained AI to Predict Sports*.

[Explainer film](#explainer-film) · [Update log](#update-log) · [Results](#results) · [How it works](#how-it-works) · [Why it trails the market](#why-it-still-trails-the-betting-market) · [Run it](#run-it) · [Methods](docs/METHODS.md)

## Explainer film

https://github.com/user-attachments/assets/1095693a-0755-4327-9e9c-451894451475

*Ten-minute walkthrough of how Alcaraz was built, where each jump in accuracy came from, and why public statistics stop short of beating the closing line. The film covers the earlier V2 release on 2017–2024 (18,882 priced matches: Elo 0.624, Alcaraz V2 0.594, Pinnacle 0.587; 0.5961 through 2025); the update log, charts, and tables below reflect the current V4 release (21,361 priced matches: 0.6249, 0.5924, 0.5890).*

## Update log

**Alcaraz 4.0 (December 2026) — 0.5924 log loss (−0.0011 vs V3, closing 25% of the remaining V3→Pinnacle gap and 52% from V2)**

Replaces V3's XGBoost-offset and zero-offset logistic legs with oblivious-tree CatBoost-offset (`0.50`) and Newton-IRLS residual-offset Tour-LR-v2 (`0.25`), retaining no-offset all-tier HGB (`0.25`) for low-correlation structural diversity. Beats V3 in all 9 seasons from 2017 to 2025 (−0.0011 [−0.0016, −0.0006]) and all 11 seasons from 2015 to 2025 (−0.0010 [−0.0015, −0.0005]), holds on both untouched holdouts (2015–2016 lockbox −0.0004, 2 of 2 seasons; 2022–2025 forward holdout −0.0012 [−0.0019, −0.0005], 4 of 4 seasons), and widens the paired Fair BuildOak lead to −0.0075 [−0.0093, −0.0058] (9 of 9 seasons).

What drove the improvement:
- **Kalman V2.5 + 5-surface coupled physics:** Tuned strictly on 2000–2010 serve points (`kalman_v25.py`); adds player-level indoor Hard offsets, a correlated Clay-to-Grass prior (`−0.50`), static indoor venue completion (keeping the 2003–2004 Houston Masters Cup outdoor), 5-surface coupled Elo, continuous points/games margin-of-victory Elos (completed matches only), 100%-mapped host-country/WC/Q home advantage, and YTD workload (`features_v4.py`).
- **Oblivious trees + BO3/BO5 residual offset + clean training tiers:** CatBoost oblivious trees initialized with separate training-fold BO3/BO5 Kalman V2.5 margins (`0.5928` standalone) fix V3's Slam BO5 underconfidence while training strictly on tour and Challenger rows (`challenger` weighted `0.50`; qualifying rows remain in the conservative `+7d` feature replay but are excluded from training rows to avoid post-main-draw timestamp artifacts).
- **Exact-antisymmetric offset Tour-LR-v2:** Replacing zero-offset L2-logistic with Newton-IRLS residual-offset logistic regression anchored on BO3/BO5 Kalman V2.5, with parent-RMS scaling of sparse context interactions and signed `log1p` compression (`0.5928` standalone, `1.007` ensemble calibration slope; `ensemble_v4.py`).

**Alcaraz 3.0 (December 2026) — 0.5936 log loss (−0.0026 vs V2, closing 36% of the remaining gap to Pinnacle)**

Replaced the V1/V2 blend with a self-contained three-family model (`0.45` all-tier HGB + `0.35` XGBoost with a Kalman V2 base margin + `0.20` tour-only L2-logistic) on the unified `D−2` all-tier table, introducing Kalman V2 + 5×5 Gauss-Hermite integration, coupled surface-offset Elo, `D−2` team-event replay, and 180-day serve/return anatomy (`kalman_v2.py`, `features_v3.py`, `ensemble_v3.py`). Beat V2 in all 9 seasons (−0.0026 [−0.0036, −0.0015]) and flipped 2024 against Fair BuildOak (−0.0064 [−0.0081, −0.0047], 9 of 9 seasons).

## Results

Log loss scores predicted probabilities, where lower is better and a coin flip scores 0.693. Every comparison below is paired on identical matches, with 95% intervals from a calendar-week block bootstrap (match-level stratified bootstrap for the ladder). Full V4 benchmark tables live in [v4_2017_2025.json](docs/benchmarks/v4_2017_2025.json); earlier V1/V2/V3 receipts live in [v3_2017_2025.json](docs/benchmarks/v3_2017_2025.json), [RESULTS.md](docs/RESULTS.md), and [CURRENT_2017_2025_RESULTS.md](docs/benchmarks/CURRENT_2017_2025_RESULTS.md).

![Top: ATP log loss built block by block on 21,361 priced matches from 2017 to 2025, from Elo to Alcaraz 4.0 and Pinnacle. Bottom: Alcaraz 4.0 minus seven public systems in paired log loss with 95% intervals.](docs/assets/alcaraz-results.svg)

### Step-by-step climb (21,361 priced ATP matches, 2017–2025)

| Model | Log loss | Winners picked |
|---|---:|---:|
| Elo ratings only, no fitting | 0.6249 | 64.4% |
| + boosted trees on results, rankings, and workload | 0.6142 | 65.3% |
| + player traits and opponent-adjusted serve/return states | 0.6077 | 66.0% |
| + qualifying, Challenger, and Futures history | 0.6004 | 66.4% |
| + draw entry status and tournament level (V1) | 0.5993 | 66.6% |
| + averaged with an all-tier Kalman model (V2) | 0.5961 | 66.9% |
| + Kalman V2 and three-family unified model (V3) | 0.5936 | 67.2% |
| **CatBoost-offset + Tour-LR-v2 + HGB on Kalman V2.5 (Alcaraz 4.0)** | **0.5924** | **67.2%** |
| Pinnacle closing price, normalised | 0.5890 | 67.9% |

Every rung improves over the one above it with a 95% interval excluding zero. Alcaraz 4.0 beats V3 by −0.0011 [−0.0016, −0.0006], V2 by −0.0037 [−0.0048, −0.0025], and V1 by −0.0068 [−0.0084, −0.0054], coming out ahead in 9 of 9 seasons against all three.

### Head-to-head against public models

Each row compares Alcaraz 4.0 against one public system on the exact matches that system could score. Negative values favor Alcaraz.

| Public model | Matches | Alcaraz 4.0 minus rival [95% CI] |
|---|---|---:|
| [BuildOak](https://github.com/buildoak/tennis-xgboost-autoresearch) XGBoost, same files and timing rule | 21,521 ATP, 2017–25 | **−0.0075 [−0.0093, −0.0058]** |
| BuildOak as released, its own data and setup | 21,521 ATP, 2017–25 | **−0.0119 [−0.0142, −0.0097]** |
| [tennis-ai](https://github.com/hikmatazimzade/tennis-ai) CatBoost, refitted each season | 18,888 ATP, 2017–24 | **−0.0158 [−0.0191, −0.0124]** |
| tennis-ai CatBoost given our lower-tier files | 18,888 ATP, 2017–24 | **−0.0121 [−0.0146, −0.0095]** |
| [tennis_elo](https://github.com/yaobviously/tennis_elo) ridge and LightGBM stack (look-ahead removed) | 13,883 ATP, 2017–23 | **−0.0117 [−0.0143, −0.0090]** |
| Five Elo and ranking baselines ([FiveThirtyEight, Kovalchik, WElo, pooled Elo, ranking logistic](docs/benchmarks/G_L_2017_2025_RESULTS.md)) | 21,521 ATP, 2017–25 | **−0.0310 to −0.0413** |
| [Ultimate Tennis Statistics](https://github.com/mcekovic/tennis-crystal-ball) formula | 5,270 ATP, 2024–25 | −0.0335 (derived, ±0.0089) |
| [Ingram's Bayesian point model](https://github.com/martiningram/tennis_bayes_point_based) | 5,270 ATP, 2024–25 | −0.0530 (derived, ±0.0106) |

![Alcaraz 4.0 minus BuildOak on the same files and timing rule by season across 21,521 ATP matches, ahead in all nine seasons.](docs/assets/alcaraz-by-season.svg)

## How it works

Alcaraz 4.0 blends three differently structured, orientation-symmetric models built on one leak-free all-tier table starting in 1991 (tour, qualifying, Challenger, and Futures; team events replayed for state only).

- **Leak-free refit schedule**
  - Every family refits before each season using only prior seasons, selecting its candidate and nonnegative calibration slope strictly on the preceding three seasons.
  - Match results enter with a two-day lag (`D−2`, and a conservative `+7d` lag for lower-tier files) so historical tournament-week dates never leak future play.
- **Unified feature table + Kalman V2.5**
  - Replays 5-surface coupled Elo (`elo + surf_delta + indoor_delta` with Clay→Grass prior), continuous completed-match points/games MOV Elos, Glicko RD-adaptive Elo, opponent-adjusted serve/return Kalman V2.5 states (tuned strictly on 2000–2010 serve points) with 5×5 Gauss-Hermite integration, 180-day serve/return anatomy, host-country/WC/Q home advantage, court-time workload, and comeback/layoff features.
- **Three-family fixed log-odds blend**
  - **CatBoost-offset (`0.50`):** Swap-augmented oblivious trees initialized with training-fold calibrated BO3/BO5 Kalman V2.5 margins over 8-, 12-, and 16-season tour + Challenger windows (`0.5928` standalone).
  - **Tour-LR-v2 (`0.25`):** Zero-intercept, parent-RMS-scaled exact-antisymmetric Newton-IRLS residual-offset logistic regression anchored on BO3/BO5 Kalman V2.5 over 8-, 12-, and 16-season tour-only windows (`0.5928` standalone).
  - **All-tier HGB (`0.25`):** Retained no-offset leaf-wise histogram gradient boosting (`W_p2`) over 8-, 12-, and 16-season windows (`0.5946` standalone), preserving low-correlation diversity against the two Kalman-offset legs.
  - Combines calibrated logits with fixed weights `0.50 / 0.25 / 0.25` — no legacy V1 pipeline required (earlier V1, V2, and V3 code remains intact for full reproducibility).

## Why it still trails the betting market

- **The gap to Pinnacle**
  - Alcaraz 4.0 picks 67.2% of winners against Pinnacle's 67.9%, trailing by +0.0034 [+0.0017, +0.0051] log loss across all nine seasons.
  - Combining the model with closing prices did not beat calibrated Pinnacle alone, and subgroup betting rules and outside signals (including Wikipedia popularity) turned no reliable profit.
- **Blind audit of large disagreements**
  - Auditing the 96 largest V2-vs-market gaps from 2017 to 2025 (probability difference above 20 points), blind to odds and outcomes, showed roughly a third (31 of 96) had public pre-match injury or long-layoff news against the model's favored player.
  - Layoff, indoor, Grass-prior, and BO5 modeling in V3 and V4 removes over half of V2's remaining gap to Pinnacle, leaving primarily pre-match injury news, training-court reports, and intra-tournament `D−2` lag separating public box scores from closing lines.
- **Example: Juan Martín del Potro in Buenos Aires (2022)**
  - Returning after four knee surgeries and a 965-day layoff, he told reporters days beforehand that the match was likely a farewell rather than a comeback.
  - Pinnacle priced him at 35%; the V2 box-score model gave him 72%, and he lost in straight sets.

## Methodology, limits, and null results

- **Retrospective benchmark, not a blind live record**
  - Development for V3 and V4 used 2017–2021 only, with Kalman V2/V2.5 parameters locked on 2000–2010 serve points; 2015–2016 and 2022–2025 were held out for confirmation, and ATP 2026 remains sealed prior to this release.
  - Earlier versions logged two live forecasts under a [hash-chained ledger](docs/live.md); V4 has no scored live record yet.
- **2024 and 2025 BuildOak comparisons**
  - Earlier V2 trailed Fair BuildOak slightly in 2024 (+0.0021 [−0.0016, +0.0060]) and had a selection-label bug in its first pre-registered 2025 pass (restoring 2024 selection labels moved V2 from −0.0050 [−0.0111, +0.0008] to −0.0062 [−0.0110, −0.0018] on 2,559 matches; nine-season total −0.0037 to −0.0038).
  - Alcaraz 4.0 widens 2024 to −0.0038 and 2025 to −0.0110 [−0.0165, −0.0063], finishing ahead in all 9 seasons (−0.0075 overall).
- **Leakage controls tested against planted leaks**
  - Independent reviews caught five real defects during development, including round-order date leakage and a 24-test suite that missed planted leaks.
  - Detectors now enter CI only after failing a planted-leak control (see [METHODS.md](docs/METHODS.md)), and V4 adds planted-leak and orientation-symmetry tests for Kalman V2.5, V4 features, CatBoost-offset, and Tour-LR-v2 (`tests/test_v4_alltier.py`), alongside excluding `+7d`-shifted qualifying rows from CatBoost training.
- **What did not work**
  - A registered 110-setting tuning pass changed log loss by −0.0000 [−0.0004, +0.0003] and picked the smallest 7-leaf trees every season.
  - Larger trees, eight-model stacking, weather features, standalone fatigue blocks, market-as-teacher distillation, hard V1 layoff gates, tour-only HGB, multi-seed HGB bagging, continuous point-share regression (`XGB_pts`), post-hoc 2-parameter BO5 re-calibration, and adding Challengers to Tour-LR-v2 all failed to earn promotion.
  - The full 145-entry leaderboard and 133-entry experiment log live in `data/registries/`.
- **Scope**
  - Alcaraz 4.0 covers ATP men's singles only.
  - WTA benchmarks, Green Code Wimbledon 2025 comparisons, IBM Match Insights checks, and earlier checkpoints are linked from [RESULTS.md](docs/RESULTS.md) and [MODEL_RELEASE.md](docs/MODEL_RELEASE.md).

## Run it

The repository holds 60k lines of Python and 835 tests in a locked `uv` environment. Reproduce the earlier pipelines end to end on the committed synthetic sample, or run the V4 unit, leakage, and symmetry suite:

```sh
make setup
make reproduce-small     # V1 pipeline on a synthetic sample (~1 min)
make reproduce-current   # V1 + V2 + pooled Alcaraz on a synthetic sample (~3 min)
uv run pytest tests/test_v4_alltier.py tests/test_v3_alltier.py  # V4 & V3 leak/symmetry checks
```

To regenerate the V1/V2 2017–2025 forecasts on real match data (kept out of Git under source terms; see [DATA.md](docs/DATA.md)), set `TENNISLAB_WORKSPACE` and run:

```sh
uv run tennislab chain write-configs --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab chain run --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab current table --config configs/current/atp_table.json
uv run tennislab current fit --config configs/current/atp_alltier.json
uv run tennislab current pool --config configs/current/atp_pool.json
```

The table takes about 90 seconds and the all-tier fit about 15 minutes on a 14-core machine (`TENNISLAB_ALLTIER_WORKERS` sets concurrency), writing forecasts to `data/runs/current_atp/pool/current/`. The V4 Kalman V2.5 filter, feature blocks, and three-family learners live in `src/tennislab/alltier/{kalman_v25,features_v4,ensemble_v4}.py` with locked specifications in `configs/v4/`.

## Repository layout

- `src/` : core forecasting, state replay, Kalman V1/V2/V2.5, V3/V4 features and three-family ensembles, calibration, leakage checks, and CLI (`tennislab`).
- `configs/` : chain, model, V3 (`configs/v3/`), V4 (`configs/v4/`), benchmark, and sample reproduction configs.
- `data/` : synthetic fixtures and committed experiment registries (`data/registries/`).
- `docs/` : methodology ([METHODS.md](docs/METHODS.md)), full tables ([RESULTS.md](docs/RESULTS.md)), benchmark JSONs and receipts (`docs/benchmarks/`), and data provenance ([DATA.md](docs/DATA.md)).
- `tests/` : unit, integration, and planted-leak regression suite (835 tests).
- `tools/` : benchmark aggregation, figure rendering, and README number verification (`make numbers`).

## License and data

Code is MIT licensed ([LICENSE](LICENSE)). Historical match, ranking, and player records come from Jeff Sackmann / Tennis Abstract under CC BY-NC-SA 4.0 ([DATA_LICENSES.md](DATA_LICENSES.md)). The XGBoost benchmark adapts [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch).
