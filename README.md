# Alcaraz

Pre-match ATP tennis probability forecasts built from public match statistics alone — no betting odds, injury reports, or scouting notes.

Across 21,361 priced ATP matches from 2017 to 2025, Alcaraz 4.0 closes 91% of the log-loss gap between Elo and Pinnacle closing prices (0.5924 vs 0.5890), beats every public model it was tested against (including BuildOak on identical files and timing, −0.0075 [−0.0093, −0.0058], ahead in all 9 seasons), and cuts more than half (52%) of the remaining gap from V2. After freezing the release at commit [`6efc649`](https://github.com/riddlejack/Alcaraz/commit/6efc64968a8736ed2a7305171b3c30544ca80fa0), a one-shot blind prospective test on Jan–Jun 2026 closes 84% of the gap to Betfair Exchange (0.5842 vs 0.5786, tying its 69.7% winner accuracy) and 86% of the gap to the market average. The project started as a response to Green Code's *I Trained AI to Predict Sports*.

[Explainer film](#explainer-film) · [Results](#results) · [Blind 2026 test](#blind-prospective-test-on-atp-2026) · [How it works](#how-alcaraz-40-works) · [Why it trails the market](#why-it-still-trails-the-betting-market) · [Version history](#version-history) · [Run it](#run-it) · [Methods](docs/METHODS.md)

## Explainer film

https://github.com/user-attachments/assets/1095693a-0755-4327-9e9c-451894451475

*Ten-minute walkthrough of how Alcaraz was built, where each jump in accuracy came from, and why public statistics stop short of beating the closing line. The film covers the earlier V2 release on 2017–2024 (18,882 priced matches: Elo 0.624, Alcaraz V2 0.594, Pinnacle 0.587; 0.5961 through 2025); the charts, tables, and architecture below reflect the current V4 release (21,361 priced matches: 0.6249, 0.5924, 0.5890).*

## Results

Log loss scores predicted probabilities, where lower is better and a coin flip scores 0.693. Every comparison below is paired on identical matches, with 95% intervals from a calendar-week block bootstrap (match-level stratified bootstrap for the ladder). Full V4 benchmark tables live in [v4_2017_2025.json](docs/benchmarks/v4_2017_2025.json) and the frozen 2026 prospective receipt lives in [blind_2026.json](docs/benchmarks/blind_2026.json); earlier V1/V2/V3 receipts live in [v3_2017_2025.json](docs/benchmarks/v3_2017_2025.json), [RESULTS.md](docs/RESULTS.md), and [CURRENT_2017_2025_RESULTS.md](docs/benchmarks/CURRENT_2017_2025_RESULTS.md).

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

Every rung improves over the one above it with a 95% interval excluding zero. Alcaraz 4.0 beats V3 by −0.0011 [−0.0016, −0.0006], V2 by −0.0037 [−0.0048, −0.0025], and V1 by −0.0068 [−0.0084, −0.0054] across 2017–2025 (9 of 9 seasons against all three), and beats V3 across all 11 seasons from 2015 to 2025 (−0.0010 [−0.0015, −0.0005]).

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

### Blind prospective test on ATP 2026

After freezing and pushing Alcaraz 4.0 at commit `6efc649`, the locked model was evaluated once on unseen ATP 2026 matches from the Australian Open through Roland Garros (`2026-01-04` to `2026-06-07`) with zero 2026 training rows and selections fixed strictly on 2023–2025. Because `tennis-data` replaced Pinnacle with Betfair Exchange closing prices in early 2026, both Betfair Exchange and the closing market average are shown ([blind_2026.json](docs/benchmarks/blind_2026.json)).

| Model (frozen at `6efc649` / `46a500d`) | Betfair Exch cohort (n = 1,158) | Winners | Market Avg cohort (n = 1,252) | Winners |
|---|---:|---:|---:|---:|
| Elo ratings only, no fitting | 0.6132 | 67.0% | 0.6138 | 66.9% |
| Kalman V2.5 standalone (BO3/BO5) | 0.6026 | 66.8% | 0.6010 | 66.9% |
| Alcaraz 3.0 (frozen) | 0.5843 | 69.6% | 0.5823 | 69.9% |
| **Alcaraz 4.0 (frozen)** | **0.5842** | **69.7%** | **0.5825** | **70.0%** |
| Closing market price, normalised | 0.5786 | 69.7% | 0.5772 | 70.4% |

- **Holds against the closing line:** Alcaraz 4.0 beats Elo by −0.0290 [−0.0405, −0.0172] on Betfair Exchange matches (closing 84% of the Elo-to-market gap, trailing Betfair Exchange by +0.0055 [−0.0028, +0.0131] and tying its 69.7% accuracy) and by −0.0313 [−0.0420, −0.0192] on the full Market Avg cohort (86% closed, +0.0053 [−0.0026, +0.0123]).
- **Honest V4 vs V3 readout on half a season:** On these 23 pre-Grass weeks (before Wimbledon, where V4's Clay-to-Grass prior added its largest historical surface gain), V4 and V3 are statistically indistinguishable in log loss (−0.0001 [−0.0022, +0.0022] on Betfair Exchange, −0.0001 [−0.0021, +0.0020] across all 1,278 completed Sackmann matches, +0.0002 [−0.0018, +0.0023] on Market Avg). V4 beats V3 on Brier score and winner accuracy in all four cohorts, and beats Market Avg on 30+-day layoffs (0.5435 vs 0.5551, n = 62).

## How Alcaraz 4.0 works

Alcaraz 4.0 is a self-contained three-family ensemble built on one leak-free all-tier feature table starting in 1991 (tour, qualifying, Challenger, and Futures; Davis Cup and team events replayed for state only). Every component is strictly orientation-symmetric (`P(A beats B) + P(B beats A) = 1`).

- **Strict `D−2` causal refit schedule**
  - Every leg refits before each season using only prior seasons (`date <= YYYY−1-12-30`), choosing its candidate and nonnegative calibration slope strictly on the preceding three seasons.
  - Match results enter with a two-day lag (`D−2`, and a conservative `+7d` release lag for lower-tier files) so tournament-week dates can never leak future rounds.
- **Unified physics + Kalman V2.5 (`kalman_v25.py`, `features_v4.py`)**
  - **Kalman V2.5 serve/return filter:** Tuned strictly on 2000–2010 serve points; tracks opponent-adjusted serve and return skills with surface offsets, player-level indoor Hard offsets, a correlated Clay-to-Grass prior (`−0.50`), layoff rust, and 5×5 Gauss-Hermite integration for match-level win probabilities.
  - **5-surface coupled Elo & margin of victory:** Coupled Elo (`overall + surface + indoor`), continuous completed-match points and games margin-of-victory Elos, and Glicko RD-adaptive Elo.
  - **Context & workload:** 180-day serve/return anatomy, 100%-mapped host-country/WC/Q home advantage, static indoor venue completion (keeping the 2003–2004 Houston Masters Cup outdoor), court-time wear, YTD workload, and comeback/layoff indicators.
- **Three-family fixed log-odds blend (`ensemble_v4.py`)**
  - **CatBoost-offset (`0.50`):** Swap-augmented oblivious trees initialized with training-fold calibrated BO3/BO5 Kalman V2.5 margins across 8-, 12-, and 16-season tour + Challenger windows (`0.5928` standalone; `challenger` weighted `0.50`, `+7d`-shifted qualifying rows excluded from training).
  - **Tour-LR-v2 (`0.25`):** Zero-intercept, parent-RMS-scaled exact-antisymmetric Newton-IRLS residual-offset logistic regression anchored on BO3/BO5 Kalman V2.5 with signed `log1p` compression across 8-, 12-, and 16-season tour-only windows (`0.5928` standalone).
  - **All-tier HGB (`0.25`):** No-offset leaf-wise histogram gradient boosting (`W_p2`) across 8-, 12-, and 16-season windows (`0.5946` standalone), retained for low-correlation structural diversity against the two Kalman-offset legs.
  - Combines calibrated logits at fixed weights `0.50 / 0.25 / 0.25` (`1.007` ensemble calibration slope, no legacy V1 pipeline required; earlier V1–V3 code remains intact for reproducibility).

## Why it still trails the betting market

- **Half of V2's gap is gone — leaving the true information boundary**
  - Moving from V2 to V4 closed 52% of V2's remaining gap to Pinnacle, cutting the 2017–2025 deficit to +0.0034 [+0.0017, +0.0051] (67.2% winners vs Pinnacle's 67.9%).
  - Better physics (BO3/BO5 margins, indoor Hard splits, Grass priors, and layoff states) removed most of the modeling gap; what remains is mainly pre-match information that never appears in public box scores — unannounced injuries, practice-court news, and intra-tournament `D−2` lag.
  - Combining the model with closing prices did not beat calibrated Pinnacle alone, and subgroup betting rules and outside signals (including Wikipedia popularity) turned no reliable profit.
- **Blind audit of large disagreements**
  - Auditing the 96 largest V2-vs-market gaps from 2017 to 2025 (probability difference above 20 points), blind to odds and outcomes, showed roughly a third (31 of 96) had public pre-match injury or long-layoff news against the model's favored player.
- **Example: Juan Martín del Potro in Buenos Aires (2022)**
  - Returning after four knee surgeries and a 965-day layoff, he told reporters days beforehand that the match was likely a farewell rather than a comeback. Pinnacle priced him at 35%; the V2 box-score model gave him 72%, and he lost in straight sets.

## Version history

- **Alcaraz 4.0 (December 2026) — 0.5924 log loss (−0.0011 vs V3; 25% of V3→Pinnacle closed, 52% from V2):** Introduces Kalman V2.5, 5-surface/MOV Elos, 100%-mapped host-country home advantage, oblivious-tree CatBoost-offset (`0.50`), and Newton-IRLS residual-offset Tour-LR-v2 (`0.25`) alongside no-offset HGB (`0.25`). Beats V3 in 9 of 9 seasons from 2017 to 2025 and 11 of 11 from 2015 to 2025, holding on both untouched retrospective holdouts (2015–2016 lockbox −0.0004, 2 of 2 seasons; 2022–2025 forward holdout −0.0012 [−0.0019, −0.0005], 4 of 4 seasons) and widening the Fair BuildOak lead to −0.0075 [−0.0093, −0.0058].
- **Alcaraz 3.0 (December 2026) — 0.5936 log loss (−0.0026 vs V2; 36% of V2→Pinnacle closed):** Replaced the V1/V2 pool with a self-contained three-family model (`0.45` all-tier HGB + `0.35` XGBoost-offset + `0.20` tour-only L2-logistic) on the unified `D−2` table with Kalman V2 (5×5 Gauss-Hermite), coupled surface Elo, `D−2` team-event replay, and 180-day serve/return anatomy. Beat V2 in 9 of 9 seasons (−0.0026 [−0.0036, −0.0015]) and flipped 2024 against Fair BuildOak (−0.0064 [−0.0081, −0.0047], 9 of 9 seasons).
- **Alcaraz V1–V2 (2026) — 0.5993 → 0.5961 log loss:** Built the leak-free all-tier feature ladder (qualifying, Challenger, Futures, draw entry status, tournament level) and introduced the all-tier Kalman blend covered in the explainer film.

## Methodology, limits, and null results

- **Holdout discipline and prospective checks**
  - V3 and V4 development used 2017–2021 only, with Kalman V2/V2.5 tuned strictly on 2000–2010 serve points; 2015–2016 and 2022–2025 were held out for retrospective confirmation, and Jan–Jun 2026 was evaluated once blindly after commit `6efc649` was pushed.
  - Earlier versions logged two live forecasts under a [hash-chained ledger](docs/live.md).
- **Leakage controls tested against planted leaks**
  - Independent reviews caught five real defects during development, including round-order date leakage and a 24-test suite that missed planted leaks.
  - Detectors now enter CI only after failing a planted-leak control (see [METHODS.md](docs/METHODS.md)). V4 adds planted-leak and orientation-symmetry tests for Kalman V2.5, V4 features, CatBoost-offset, and Tour-LR-v2 (`tests/test_v4_alltier.py`), and excludes `+7d`-shifted qualifying rows from CatBoost training to avoid post-main-draw timestamp artifacts.
- **Earlier 2024–2025 BuildOak corrections**
  - Historical V2 trailed Fair BuildOak slightly in 2024 (+0.0021 [−0.0016, +0.0060]) and had a selection-label bug in its first 2025 pass (corrected from −0.0050 [−0.0111, +0.0008] to −0.0062 [−0.0110, −0.0018] on 2,559 matches; nine-season V2 total −0.0037 to −0.0038). Alcaraz 4.0 widens 2024 to −0.0038 and 2025 to −0.0110 [−0.0165, −0.0063] (−0.0075 across all 9 seasons).
- **What did not work**
  - A registered 110-setting tuning pass changed log loss by −0.0000 [−0.0004, +0.0003] and picked the smallest 7-leaf trees every season.
  - Larger trees, eight-model stacking, weather features, standalone fatigue blocks, market-as-teacher distillation, hard V1 layoff gates, tour-only HGB, multi-seed HGB bagging, continuous point-share regression (`XGB_pts`), post-hoc 2-parameter BO5 re-calibration, and adding Challengers to Tour-LR-v2 all failed to earn promotion.
  - The full 145-entry leaderboard and 133-entry experiment log live in `data/registries/`.
- **Scope**
  - Alcaraz 4.0 covers ATP men's singles only. WTA benchmarks, Green Code Wimbledon 2025 comparisons, IBM Match Insights checks, and earlier checkpoints are linked from [RESULTS.md](docs/RESULTS.md) and [MODEL_RELEASE.md](docs/MODEL_RELEASE.md).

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
