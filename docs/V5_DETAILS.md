# Alcaraz 5.0 — Technical Details, Contrasts & History

Companion to [README.md](../README.md) holding the detailed 2017–2025 contrasts, architecture specs, secondary-head metrics, version history, rejected ideas, and legacy V1–V2 commands. Machine-readable receipts live in [v5_2017_2025.json](benchmarks/v5_2017_2025.json), [v5_props_2022_2025.json](benchmarks/v5_props_2022_2025.json), [v5_hazard_2022_2025.json](benchmarks/v5_hazard_2022_2025.json), [v4_2017_2025.json](benchmarks/v4_2017_2025.json), [v3_2017_2025.json](benchmarks/v3_2017_2025.json), [RESULTS.md](RESULTS.md), and [CURRENT_2017_2025_RESULTS.md](benchmarks/CURRENT_2017_2025_RESULTS.md).

*(Scope note: this companion page is not checked by `make numbers`; figures are carried over verbatim from the `v5.0.1` README and backed by the linked JSON receipts.)*

## 2017–2025 paired contrasts (`n = 21,361`)

All intervals below are 95% calendar-week block bootstrap (8-week blocks; stratified match-level intervals are also recorded in JSON). Exact `D−2` parity (`v5_d2`) and `Option C` same-event precedence (`current`) are always reported separately.

### Full step-by-step climb (`n = 21,361`, 2017–2025)

Every rung uses a strict two-day lag (`D−2`) except `Option C` (which adds earlier completed rounds from the same tournament) and Pinnacle.

| Model | Log loss | Winners |
|---|---:|---:|
| Elo ratings only | 0.6249 | 64.4% |
| + boosted trees (results, rankings, workload) | 0.6142 | 65.3% |
| + opponent-adjusted serve/return states | 0.6077 | 66.0% |
| + qualifying, Challenger, and Futures | 0.6004 | 66.4% |
| + entry status and level (V1) | 0.5993 | 66.6% |
| + all-tier Kalman blend (V2) | 0.5961 | 66.9% |
| + Kalman V2, three-family model (V3) | 0.5936 | 67.2% |
| + CatBoost-offset + Tour-LR-v2 (V4) | 0.5924 | 67.2% |
| Alcaraz 5.0 (`D−2` parity) | 0.5924 | 67.3% |
| **Alcaraz 5.0 (`Option C` precedence)** | **0.5922** | **67.2%** |
| Pinnacle closing, normalised | 0.5890 | 67.9% |

### Five-decimal top rungs

V3 aggregates carry forward from [v4_2017_2025.json](benchmarks/v4_2017_2025.json) after verifying exact continuity across all shared models.

| Model | Clock | Log loss (5dp) |
|---|---|---:|
| Alcaraz 4.0 (V4) | `D−2` | 0.59242 |
| Alcaraz 5.0 (`D−2` parity) | `D−2` | 0.59245 |
| Alcaraz 5.0 (`Option C`) | `D−2 + OptC` | 0.59219 |
| Pinnacle closing, normalised | Closing | 0.58903 |

### `D−2` parity vs `Option C` and earlier versions

- **V5 `D−2` vs V4 (2017–2025):** +0.0000 [−0.0002, +0.0003] (67.3% vs 67.2% winners), eliminating annual candidate-menu selection (one frozen hyperparameter spec per family) and using a conservative 0.5 fallback on 2 identity-corrected rows where V4 fell back to V1.
- **V5 `Option C` vs V4 and V5 `D−2` (2017–2025):** `Option C` triggers on 48.8% of primary matches. It scores −0.0002 [−0.0009, +0.0005] vs V4 (ahead in 7 of 9 seasons; 4 of 4 in 2022–2025 at −0.00035 [−0.0012, +0.0005]) and −0.0003 [−0.0009, +0.0004] vs its exact `V5 (D−2)` twin (6 of 9 seasons). Because the `match_date` `D−2` clock already releases two-day-old rounds in Slams and two-week Masters, **the 95% CI spans zero on the `match_date` panel**.
- **2015–2016 window (4,799 matches; overlaps `Option C` development):** Not a clean V5 holdout. V5 trails V4: `V5 (D−2) − V4` is +0.0004 [+0.0001, +0.0007] (0 of 2 seasons better; interval excludes zero) and `Option C − V4` is +0.0002 [−0.0010, +0.0014] (0 of 2 better).
- **All 11 seasons (2015–2025, 26,160 matches):** `V5 (D−2)` beats V4 in 3 of 11 seasons (+0.0001 [−0.0002, +0.0003]); `Option C` beats V4 in 7 of 11 (−0.0001 [−0.0008, +0.0005]).
- **Vs earlier versions (2017–2025):** V5 `Option C` cuts 55% of V2's remaining gap to Pinnacle (0.5961 → 0.5922), beating V2 by −0.0039 [−0.0053, −0.0026] and V1 by −0.0071 [−0.0087, −0.0055] (9 of 9 seasons against both), and −0.0014 point difference vs V3.
- **Stricter `event_end_quote` clock (standalone Kalman V2.5, marginal `t ≈ 2`):** When global state stays frozen until tournament end (68.3%–69.3% precedence coverage), standalone Kalman V2.5 (not the full shipped three-family ensemble) improves by `+0.91 mnats [+0.05, +1.77]` (`t = 2.08`, 20,351 matches, 2012–2019) and `+1.16 mnats [+0.02, +2.30]` (`t = 2.01`, 10,361 matches, 2021–2024).

## Full public-model comparison table

All rows are paired on identical matches (8-week block-bootstrap 95% CIs; negative favors Alcaraz). Exact `V5 (D−2)` parity rows against every rival are stored in [v5_2017_2025.json](benchmarks/v5_2017_2025.json). Screened (unaligned) newcomers and commit-pinned code-audit exclusions live separately in [BENCHMARK_SCREENING.md](BENCHMARK_SCREENING.md).

| Public model | Matches | Alcaraz 5.0 minus rival [95% CI] |
|---|---|---:|
| [BuildOak](https://github.com/buildoak/tennis-xgboost-autoresearch) XGBoost, same files & `D−2` timing *(V5 `D−2` parity)* | 21,521 ATP, 2017–25 | **−0.0074 [−0.0091, −0.0058]** |
| BuildOak XGBoost, same files *(V5 `Option C`)* | 21,521 ATP, 2017–25 | **−0.0076 [−0.0095, −0.0059]** |
| BuildOak as released, its own data and setup *(V5 `Option C`)* | 21,521 ATP, 2017–25 | **−0.0121 [−0.0143, −0.0099]** |
| [tennis-ai](https://github.com/hikmatazimzade/tennis-ai) CatBoost, refitted each season *(V5 `Option C`)* | 18,888 ATP, 2017–24 | **−0.0160 [−0.0193, −0.0126]** |
| tennis-ai CatBoost given our lower-tier files *(V5 `Option C`)* | 18,888 ATP, 2017–24 | **−0.0123 [−0.0148, −0.0097]** |
| [tennis_elo](https://github.com/yaobviously/tennis_elo) ridge and LightGBM stack, look-ahead removed *(V5 `Option C`)* | 13,883 ATP, 2017–23 | **−0.0118 [−0.0147, −0.0091]** |
| Five Elo and ranking baselines ([FiveThirtyEight, Kovalchik, WElo, pooled Elo, ranking logistic](benchmarks/G_L_2017_2025_RESULTS.md)) *(V5 `Option C`)* | 21,521 ATP, 2017–25 | **−0.0312 to −0.0414** |
| [Ultimate Tennis Statistics](https://github.com/mcekovic/tennis-crystal-ball) formula *(V5 `Option C`)* | 5,270 ATP, 2024–25 | −0.0336 (derived, ±0.0091) |
| [Ingram's Bayesian point model](https://github.com/martiningram/tennis_bayes_point_based) *(V5 `Option C`)* | 5,270 ATP, 2024–25 | −0.0531 (derived, ±0.0107) |

### Earlier 2024–2025 BuildOak corrections

Historical V2 trailed Fair BuildOak slightly in 2024 (+0.0021 [−0.0016, +0.0060]) and had a selection-label bug in its first 2025 pass (corrected from −0.0050 [−0.0111, +0.0008] to −0.0062 [−0.0110, −0.0018] on 2,559 matches; nine-season V2 total −0.0037 to −0.0038). Alcaraz 5.0 (`D−2` parity) holds −0.0045 in 2024 and −0.0107 [−0.0162, −0.0060] in 2025 (−0.0074 across all 9 seasons).

## Decoupled secondary heads (OOS 2022–2025)

Both secondary heads are completely decoupled from the moneyline probability and are swap-invariant:

- **BO3 props (`PLATT(GH_FULL)` + `Option C`, [v5_props_2022_2025.json](benchmarks/v5_props_2022_2025.json)):** Trained on 2017–2021 (9,068 matches) and evaluated OOS on 8,488 completed ATP Tour BO3 matches (2022–2025). Tiebreak-in-match (`≥1 TB`) scores 0.6446 (beating `D−2` Platt 0.6450 by −0.0004 [−0.0007, −0.0001], and base rate 0.6663); totals score 0.6718 (`O21.5`), 0.6797 (`O22.5`), and 0.6688 (`O23.5`); expected total games achieves 4.98 MAE (mean 23.7 vs actual 23.6). Omitted cleanly for BO5 matches.
- **Match completion risk (`I20`, [v5_hazard_2022_2025.json](benchmarks/v5_hazard_2022_2025.json)):** Strictly causal expanding walk-forward L2 logistic regression (`l2=0.001`, Futures and `PLAYED_UNSPLIT` excluded). Across 2022–2025 OOS (54,017 matches / 108,034 player-sides), internal side-level AUC is 0.643 overall (0.640 ATP Tour, calibration slope 1.007); aggregate match-level AUC is 0.607 overall (calibration slope 0.881; 0.580 and slope 0.748 on ATP Tour). Public CLI, JSON, and API outputs expose only aggregate match-level completion risk (`MatchCompletionRisk`) and `<1` set vs `>=1` set settlement notes — never per-player retirement probabilities or injury badges.

## Architecture & specifications (`3fam_OptionC_K25`)

All-tier replay starts in 1991 (tour, qualifying, Challenger, and Futures; Davis Cup and team events replayed for state only). Orientation symmetry is enforced via canonical player-ID ordering. Frozen V1–V4 code, configs, and receipts remain untouched.

- **`Option C` same-event precedence (`state_v5.py`):** Persistent global state stays frozen at `D−2` (`+7d` conservative lower-tier release). For each query, strictly earlier completed non-round-robin rounds from the same `tourney_id` (linking qualifying directly into the main draw) are replayed on shallow scratch player clones, globals are restored after every step, and the persistent stream rolls back bit-exact in `finally:`. Same-round, future-round, round-robin, cross-event, unrelated-player, missing-`tourney_id`, and unknown-round rows fail closed (`V5PrecedenceError`).
- **V5-only data-hygiene fixes (frozen V4 untouched; see [DATA.md](DATA.md)):**
  - Strips trailing `" CH"` and `" Q"` before static indoor-venue and host-IOC lookups; classifies `Carpet` as indoor when the flag is missing (keeping 2003–2004 Houston Masters Cup outdoor).
  - Tags unsplit Futures score strings with `PLAYED_UNSPLIT = 6` instead of stamping `is_retired = 0`, preserving played-outcome Elo without diluting `ret_last` or the `I20` hazard stream.
  - Guarded by `is_qualifying_round()` so `"QF"` is never conflated with qualifying rounds (`Q1`–`Q4`).
- **Kalman V2.5 (`kalman_v25.py`, `state_v5.py`):** Opponent-adjusted serve/return filter tuned strictly on 2000–2010 serve points (surface offsets, player-level indoor Hard offsets, correlated Clay-to-Grass prior −0.50, layoff rust, 5×5 Gauss-Hermite integration), paired with 5-surface coupled Elo, continuous points/games MOV Elos, Glicko RD-adaptive Elo, 180-day serve/return anatomy, 100%-mapped host-country home advantage, and workload/comeback indicators.
- **Three-family fixed log-odds blend (`ensemble_v5.py`, `configs/v5/`):**
  - **CatBoost-offset (0.50):** Frozen `cb_d6_i1100` oblivious trees initialized with BO3/BO5 Kalman V2.5 margins across 8-, 12-, and 16-season tour + Challenger windows (0.5925 standalone `Option C`; `challenger` weighted 0.50).
  - **Tour-LR-v2 (0.25):** Zero-intercept, parent-RMS-scaled exact-antisymmetric Newton-IRLS residual-offset logistic regression (`lam=0.04`) across 8-, 12-, and 16-season tour-only windows (0.5925 standalone `Option C`).
  - **QualFreeHGB (0.25):** No-offset leaf-wise histogram gradient boosting (`m_l63_i650`) across 8-, 12-, and 16-season tour + Challenger windows (0.5948 standalone `Option C`; `+7d`-shifted qualifying rows excluded).
  - Combines trailing-3-season calibrated logits at fixed weights `0.50 / 0.25 / 0.25` (1.007 calibration slope).
- **Props & live updater:**
  - `props_v5.py`: 5×5 Gauss-Hermite integration over a `141×141` exact BO3 Markov grid with Platt/linear calibration; omits `I11` same-event court pace (null/negative) and omits `FIT(1.25, -0.60)` from the moneyline core.
  - `src/tennislab/live/` ([live.md](live.md)): primary endpoint switched to Tennis Abstract `/cgi-bin/player-classic.cgi?p=<Slug>` (legacy `/jsmatches/<Slug>.js` stale since `2024-10-06`), enforcing `>= 3.5s` pacing, fail-closed `STOP` / `900s` cooldown on 403/429/`5xx`/`>10s`, and 18-field serve/return math validation alongside Wikipedia `draw_scope="main"|"qualifying"`.

## Version history

- **Alcaraz 5.0 (December 2026) — 0.5924 (`D−2` parity) / 0.5922 (`Option C`):** Adds `Option C` same-event precedence on scratch clones, V5-only hygiene fixes, frozen single-candidate 3-family blend (`QualFreeHGB` replaces all-tier HGB), separate calibrated BO3 props and aggregate-only `I20` completion-risk heads, `player-classic.cgi` live updater, `alcaraz` CLI + Python API, and MIT synthetic `data/sample_v5/`. Narrowed the Pinnacle gap to +0.0032 (+0.0034 on `D−2` parity).
- **Alcaraz 4.0 (December 2026) — 0.5924 (−0.0011 vs V3; 25% of V3→Pinnacle closed, 52% from V2):** Introduces Kalman V2.5, 5-surface/MOV Elos, 100%-mapped host-country home advantage, oblivious-tree CatBoost-offset (0.50), and Newton-IRLS residual-offset Tour-LR-v2 (0.25) alongside no-offset HGB (0.25). Beats V3 in 9 of 9 seasons (2017–2025) and 11 of 11 (2015–2025); 2015–2016 lockbox −0.0004 (2 of 2); 2022–2025 forward holdout −0.0012 [−0.0019, −0.0005] (4 of 4); Fair BuildOak −0.0075 [−0.0093, −0.0058].
- **Alcaraz 3.0 (December 2026) — 0.5936 (−0.0026 vs V2; 36% of V2→Pinnacle closed):** Self-contained three-family model (0.45 all-tier HGB + 0.35 XGBoost-offset + 0.20 tour-only L2-logistic) on the unified `D−2` table with Kalman V2 (5×5 Gauss-Hermite), coupled surface Elo, `D−2` team-event replay, and 180-day serve/return anatomy. Beats V2 in 9 of 9 seasons (−0.0026 [−0.0036, −0.0015]) and Fair BuildOak by −0.0064 [−0.0081, −0.0047] (9 of 9).
- **Alcaraz V1–V2 (2026) — 0.5993 → 0.5961:** Leak-free all-tier feature ladder and all-tier Kalman blend covered in the explainer film (18,882 matches on 2017–2024: Elo 0.624, V2 0.594, Pinnacle 0.587; 0.5961 through 2025).

## Holdout discipline, planted leaks & null results

- **Holdout windows:** V3 and V4 development used 2017–2021 only (Kalman V2/V2.5 tuned strictly on 2000–2010 serve points), keeping 2015–2016 and 2022–2025 held out for confirmation. For V5, `Option C` was developed on 2012–2019 and audited on 2021–2024, so 2015–2016 overlaps V5 development and is not a clean V5 holdout. `allow_post_2025=False` remains the default guard in code.
- **Leakage controls:** Independent reviews caught five real defects during earlier development, including round-order date leakage and a 24-test suite that missed planted leaks. Detectors enter CI only after failing a planted-leak control (see [METHODS.md](METHODS.md)).
- **What did not work:** A registered 110-setting tuning pass changed log loss by −0.0000 [−0.0004, +0.0003] and picked the smallest 7-leaf trees every season. `I11` same-event court pace, injecting `FIT(1.25, -0.60)` into the moneyline core, larger trees, 8-model stacking, weather features, standalone fatigue blocks, market-as-teacher distillation, hard V1 layoff gates, tour-only HGB, multi-seed HGB bagging, continuous point-share regression (`XGB_pts`), post-hoc 2-parameter BO5 re-calibration, and adding Challengers to Tour-LR-v2 all failed to earn promotion. The full 145-entry leaderboard and 133-entry experiment log live in `data/registries/`.
- **Other checkpoints & scope:** WTA benchmarks, Green Code Wimbledon 2025 comparisons, IBM Match Insights checks, and earlier checkpoints are linked from [RESULTS.md](RESULTS.md) and [MODEL_RELEASE.md](MODEL_RELEASE.md).

## Legacy V1/V2 reproduction commands

To regenerate the earlier V1/V2 2017–2025 forecasts on real match data (kept out of Git under source terms; see [DATA.md](DATA.md)), set `TENNISLAB_WORKSPACE` and run:

```sh
uv run tennislab chain write-configs --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab chain run --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab current table --config configs/current/atp_table.json
uv run tennislab current fit --config configs/current/atp_alltier.json
uv run tennislab current pool --config configs/current/atp_pool.json
```

The legacy table takes about 90 seconds and the all-tier fit about 15 minutes on a 14-core machine (`TENNISLAB_ALLTIER_WORKERS` sets concurrency).
