# Alcaraz

Pre-match ATP tennis probability forecasts built from public match statistics alone — no betting odds, injury reports, or scouting notes.

Across 21,361 priced ATP matches from 2017 to 2025, **Alcaraz 5.0** closes 90.5% of the log-loss gap between Elo and Pinnacle closing prices on the exact `D−2` parity clock (0.5924 vs 0.5890, 67.3% winners; −0.0074 [−0.0091, −0.0058] vs BuildOak on identical files and timing, ahead in all 9 seasons) and 91.2% with `Option C` same-event precedence (0.5922 vs 0.5890, cutting 55% of V2's remaining gap to Pinnacle). Version 5.0 also adds two strictly separate calibrated heads (BO3 tiebreak/totals and aggregate-only match completion risk), a repaired Tennis Abstract `player-classic.cgi` live updater, and a zero-setup `alcaraz predict` CLI and Python API. After tagging commit [`6df41b3`](https://github.com/riddlejack/Alcaraz/commit/6df41b39b160a14834a1437b98ed34984349629d) (`v5.0.0-prefreeze`), a frozen one-shot out-of-time test on ATP 2026 using `2025-12-30` `Option C`-trained weights and zero retuning trailed Betfair Exchange by +0.0038 (95% CI spans zero) on Jan–Jun 2026 (n = 1,158): `v5_d2` (`enable_precedence=False` on the frozen bundle, distinct from the `D−2`-trained 2017–2025 arm above) scored 0.5824 (89.1% of the Elo-to-market gap closed, 69.9% winners) and `v5_optc` scored 0.5847 (82.5% closed, 69.8% winners) vs 0.5786 for Betfair Exchange (and 0.5842 for frozen V4 at [`6efc649`](https://github.com/riddlejack/Alcaraz/commit/6efc64968a8736ed2a7305171b3c30544ca80fa0)). Across all 2,540 completed standard ATP matches in 2026 (Jan–Nov), `v5_d2` scored 0.5963 and `v5_optc` 0.5977 vs 0.6082 for standalone Kalman V2.5 and 0.6277 for Elo.

[Quickstart](#quickstart) · [Explainer film](#explainer-film) · [Results](#results) · [Frozen 2026 test](#frozen-one-shot-out-of-time-test-on-atp-2026) · [How it works](#how-alcaraz-50-works) · [What happens when you try to bet it?](#what-happens-when-you-try-to-bet-it) · [Version history](#version-history) · [Run it](#run-it) · [Methods](docs/METHODS.md)

## Quickstart

Try the CLI on a fresh clone using the MIT-licensed synthetic demo bundle (zero external data or downloads required):

```sh
make setup
uv run alcaraz predict "Player A" "Player B" --surface hard --demo
```

Or build a local gitignored V5 bundle from your own Sackmann-layout archive and query real players:

```sh
uv run alcaraz train-v5 --archive /path/to/archive.tar.gz --output data/models/v5 --max-year 2025 --cutoff-date 2025-12-30
uv run alcaraz predict "Alcaraz" "Sinner" --surface hard
```

## Explainer film

https://github.com/user-attachments/assets/1095693a-0755-4327-9e9c-451894451475

*Ten-minute walkthrough of how Alcaraz was built, where each jump in accuracy came from, and why public statistics stop short of beating the closing line. The film covers the earlier V2 release on 2017–2024 (18,882 priced matches: Elo 0.624, Alcaraz V2 0.594, Pinnacle 0.587; 0.5961 through 2025); the charts, tables, and architecture below reflect the current V5 release (21,361 priced matches: Elo 0.6249, Alcaraz 5.0 `Option C` 0.5922, Pinnacle 0.5890).*

## Results

Log loss scores predicted probabilities, where lower is better and a coin flip scores 0.693. Every comparison below is paired on identical matches using strictly `<= 2025` data, with 95% calendar-week block-bootstrap intervals (8-week blocks; stratified match-level intervals also recorded in JSON). **Exact `D−2` parity** (`v5_d2`) and **`Option C` same-event precedence** (`current`) are always reported separately so timing comparisons stay apples-to-apples. Full V5 receipts live in [v5_2017_2025.json](docs/benchmarks/v5_2017_2025.json), [v5_props_2022_2025.json](docs/benchmarks/v5_props_2022_2025.json), and [v5_hazard_2022_2025.json](docs/benchmarks/v5_hazard_2022_2025.json); the locked 2026 frozen out-of-time receipts live in [blind_2026_v5.json](docs/benchmarks/blind_2026_v5.json) (V5, full season, with exploratory `post_scoring_addenda` appended separately) and [blind_2026.json](docs/benchmarks/blind_2026.json) (V4, Jan–Jun); earlier V1–V4 receipts live in [v4_2017_2025.json](docs/benchmarks/v4_2017_2025.json), [v3_2017_2025.json](docs/benchmarks/v3_2017_2025.json), [RESULTS.md](docs/RESULTS.md), and [CURRENT_2017_2025_RESULTS.md](docs/benchmarks/CURRENT_2017_2025_RESULTS.md).

![Top: ATP log loss built block by block on 21,361 priced matches from 2017 to 2025, from Elo to Alcaraz 5.0 (D−2 parity and Option C) and Pinnacle. Bottom: Alcaraz 5.0 minus public systems in paired log loss with 95% intervals.](docs/assets/alcaraz-results.svg)

### Step-by-step climb (21,361 priced ATP matches, 2017–2025)

| Model | Clock | Log loss | Winners picked |
|---|---|---:|---:|
| Elo ratings only, no fitting | `D−2` | 0.6249 | 64.4% |
| + boosted trees on results, rankings, and workload | `D−2` | 0.6142 | 65.3% |
| + player traits and opponent-adjusted serve/return states | `D−2` | 0.6077 | 66.0% |
| + qualifying, Challenger, and Futures history | `D−2` | 0.6004 | 66.4% |
| + draw entry status and tournament level (V1) | `D−2` | 0.5993 | 66.6% |
| + averaged with an all-tier Kalman model (V2) | `D−2` | 0.5961 | 66.9% |
| + Kalman V2 and three-family unified model (V3) | `D−2` | 0.5936 | 67.2% |
| + CatBoost-offset + Tour-LR-v2 on Kalman V2.5 (V4) | `D−2` | 0.5924 | 67.2% |
| Alcaraz 5.0 (frozen spec + hygiene fixes, parity) | `D−2` | 0.5924 | 67.3% |
| **Alcaraz 5.0 (`Option C` same-event precedence)** | `D−2 + OptC` | **0.5922** | **67.2%** |
| Pinnacle closing price, normalised | Closing | 0.5890 | 67.9% |

*Five-decimal detail for the top rungs: V4 0.59242, V5 `D−2` 0.59245, V5 `Option C` 0.59219, Pinnacle 0.58903. V3 aggregates carry forward from [v4_2017_2025.json](docs/benchmarks/v4_2017_2025.json) after verifying exact continuity across all shared models.*

- **Honest `D−2` vs `Option C` readout:** On exact `D−2` parity, V5 matches V4 within noise (+0.0000 [−0.0002, +0.0003] 8-week block bootstrap; 67.3% vs 67.2% winners) while eliminating annual candidate-menu selection (one frozen hyperparameter spec per family) and using a conservative 0.5 fallback on 2 identity-corrected rows where V4 fell back to V1. Adding `Option C` same-event precedence (triggered on 48.8% of primary matches) yields −0.0002 [−0.0009, +0.0005] vs V4 (ahead in 7 of 9 seasons; 4 of 4 in 2022–2025 at −0.00035 [−0.0012, +0.0005]) and −0.0003 [−0.0009, +0.0004] vs its exact `V5 (D−2)` twin (6 of 9 seasons). Because the `match_date` `D−2` clock already releases two-day-old rounds in Slams and two-week Masters, **the 95% CI spans zero on the `match_date` panel**. On the earlier 2015–2016 window (4,799 matches; overlaps `Option C` development — see below), V5 trails V4: `V5 (D−2)` − V4 is +0.0004 [+0.0001, +0.0007] (0 of 2 seasons better; interval excludes zero) and `Option C` − V4 is +0.0002 [−0.0010, +0.0014] (0 of 2 better); across all 11 seasons from 2015 to 2025 (26,160 matches), `V5 (D−2)` beats V4 in 3 of 11 seasons (+0.0001 [−0.0002, +0.0003]) while `Option C` beats V4 in 7 of 11 (−0.0001 [−0.0008, +0.0005]). Against earlier versions on 2017–2025, V5 `Option C` beats V2 by −0.0039 [−0.0053, −0.0026] and V1 by −0.0071 [−0.0087, −0.0055] (9 of 9 seasons against both; −0.0014 point difference vs V3).
- **Where `Option C` helps (tournament-end clock; standalone K2.5; marginal, `t ≈ 2`):** On the stricter `event_end_quote` clock — where global state stays frozen until tournament end, matching real-time forecasting before weekly CSVs post (68.3%–69.3% precedence coverage) — standalone Kalman V2.5 (not the full shipped three-family ensemble) improves by +0.91 mnats [+0.05, +1.77] (t = 2.08) on 2012–2019 (20,351 matches) and +1.16 mnats [+0.02, +2.30] (t = 2.01) on 2021–2024 (10,361 matches).

### Head-to-head against public models

Each row compares Alcaraz 5.0 against one public system on the exact matches that system could score (8-week block-bootstrap 95% CIs; negative values favor Alcaraz). The first row is **strict `D−2` parity**; rows marked `Option C` include strictly earlier completed same-event rounds (exact `V5 (D−2)` rows against every rival are also in [v5_2017_2025.json](docs/benchmarks/v5_2017_2025.json)).

| Public model | Matches | Alcaraz 5.0 minus rival [95% CI] |
|---|---|---:|
| [BuildOak](https://github.com/buildoak/tennis-xgboost-autoresearch) XGBoost, same files & `D−2` timing *(V5 `D−2` parity)* | 21,521 ATP, 2017–25 | **−0.0074 [−0.0091, −0.0058]** |
| BuildOak XGBoost, same files *(V5 `Option C`)* | 21,521 ATP, 2017–25 | **−0.0076 [−0.0095, −0.0059]** |
| BuildOak as released, its own data and setup *(V5 `Option C`)* | 21,521 ATP, 2017–25 | **−0.0121 [−0.0143, −0.0099]** |
| [tennis-ai](https://github.com/hikmatazimzade/tennis-ai) CatBoost, refitted each season *(V5 `Option C`)* | 18,888 ATP, 2017–24 | **−0.0160 [−0.0193, −0.0126]** |
| tennis-ai CatBoost given our lower-tier files *(V5 `Option C`)* | 18,888 ATP, 2017–24 | **−0.0123 [−0.0148, −0.0097]** |
| [tennis_elo](https://github.com/yaobviously/tennis_elo) ridge and LightGBM stack, look-ahead removed *(V5 `Option C`)* | 13,883 ATP, 2017–23 | **−0.0118 [−0.0147, −0.0091]** |
| Five Elo and ranking baselines ([FiveThirtyEight, Kovalchik, WElo, pooled Elo, ranking logistic](docs/benchmarks/G_L_2017_2025_RESULTS.md)) *(V5 `Option C`)* | 21,521 ATP, 2017–25 | **−0.0312 to −0.0414** |
| [Ultimate Tennis Statistics](https://github.com/mcekovic/tennis-crystal-ball) formula *(V5 `Option C`)* | 5,270 ATP, 2024–25 | −0.0336 (derived, ±0.0091) |
| [Ingram's Bayesian point model](https://github.com/martiningram/tennis_bayes_point_based) *(V5 `Option C`)* | 5,270 ATP, 2024–25 | −0.0531 (derived, ±0.0107) |

![Alcaraz 5.0 (D−2 parity) minus BuildOak on the same files and timing rule by season across 21,521 ATP matches, ahead in all nine seasons.](docs/assets/alcaraz-by-season.svg)

### Two separate calibrated heads (Alcaraz 5.0, OOS 2022–2025)

Both secondary heads are completely decoupled from the moneyline probability:

- **BO3 props (`PLATT(GH_FULL)` + `Option C`, [v5_props_2022_2025.json](docs/benchmarks/v5_props_2022_2025.json)):** Trained on 2017–2021 (9,068 matches) and evaluated OOS on 8,488 completed ATP Tour BO3 matches (2022–2025). Tiebreak-in-match (`≥1 TB`) scores 0.6446 (beating `D−2` Platt 0.6450 by −0.0004 [−0.0007, −0.0001], and base rate 0.6663); totals score 0.6718 (`O21.5`), 0.6797 (`O22.5`), and 0.6688 (`O23.5`); expected total games achieves 4.98 MAE (mean 23.7 vs actual 23.6). Omitted cleanly for BO5 matches.
- **Match completion / settlement risk (`I20`, [v5_hazard_2022_2025.json](docs/benchmarks/v5_hazard_2022_2025.json)):** Strictly causal expanding walk-forward L2 logistic regression (`l2=0.001`, Futures and `PLAYED_UNSPLIT` excluded). Across 2022–2025 OOS (54,017 matches / 108,034 player-sides), internal side-level AUC is 0.643 overall (0.640 ATP Tour, calibration slope 1.007); aggregate match-level AUC is 0.607 overall (calibration slope 0.881; 0.580 and slope 0.748 on ATP Tour). **Display guardrail:** public CLI, JSON, and API outputs expose *only* aggregate match-level completion risk and `<1` set vs `>=1` set settlement notes — never per-player retirement probabilities or injury badges.

### Frozen one-shot out-of-time test on ATP 2026

After pushing annotated tag `v5.0.0-prefreeze` at commit [`6df41b3`](https://github.com/riddlejack/Alcaraz/commit/6df41b39b160a14834a1437b98ed34984349629d) (`2026-12-15T21:58:07Z`), **Alcaraz 5.0** was evaluated once on the 2026 ATP Tour season using the frozen `2025-12-30` bundle weights and 2023–2025 calibration slopes — zero 2026 training rows, zero refitting, and zero retuning ([blind_2026_v5.json](docs/benchmarks/blind_2026_v5.json)). **Custody and framing:** this is a frozen one-shot retrospective out-of-time test ("frozen before scoring"), not a prospective test — every 2026 match was already played before `2026-12-15`, Tranche 1 and T2A files sat on local disk during V5 development (blind to V5's frozen weights, not to the researchers; only T2B results were fetched after the freeze), V4's Jan–Jun [blind_2026.json](docs/benchmarks/blind_2026.json) was already committed on `2026-12-13`, and a pre-run Elo parity check selected V5's Tranche 1 feature convention (see disclosures below). V4's locked Jan–Jun receipt at commit `6efc649` remains untouched (`tennis-data` replaced Pinnacle with Betfair Exchange closing prices in early 2026).

<details>
<summary>Custody, hash chain &amp; audit disclosures</summary>

- **Prior exposure &amp; disk state:** V4's [blind_2026.json](docs/benchmarks/blind_2026.json) (Tranche 1 aggregates and per-slice breakdowns) was committed on `2026-12-13`, while T1/T2A source files remained on local disk during V5 development; only T2B results were fetched after the freeze.
- **Pre-run Elo parity check:** Before scoring V5, a parity script checked Tranche 1 Elo log loss under two date/indoor conventions to match `blind_2026.json` and picked the convention used to build V5's Tranche 1 features.
- **Tag &amp; bundle weight hashes:** Because `data/models/` is gitignored, `6df41b3` and `v5.0.0-prefreeze` commit to code and configs rather than the bundle's weight hashes (the bundle's file mtimes are `07:38Z`, before `6df41b3` at `08:15Z`, which updated `ensemble_v5.py` inference and `hazard_v5.py` week labels, and before the `21:58Z` push; all 13 SHA-256 digests were recorded before reading 2026 data and stored in `blind_2026_v5.json`).
- **Canaries &amp; post-prediction checks:** Pre-scoring canaries (history immutability, future mutation, `host_ioc`, and `Option C` rollback, including feature-pipeline swap symmetry on 57 Roland Garros and 60 US Open rows) passed before scoring; post-prediction checks (Tranche 1 immutability in the merged replay and a batch swap-symmetry check, which holds by model construction) passed before aggregating metrics.
- **Shared frozen weights (`v5_d2` vs `v5_optc`):** Both 2026 `v5_d2` (`enable_precedence=False`, distinct from the `D−2`-trained 2017–2025 arm above) and `v5_optc` (`enable_precedence=True`) reuse those exact frozen `Option C`-trained weights.
- **Post-scoring addenda:** Exploratory post-scoring diagnostics (including the odds sensitivity table and full audit disclosures) live strictly under the separate `post_scoring_addenda` key of `blind_2026_v5.json` so removing it reproduces the unmodified base script receipt byte-for-byte.

</details>

#### Tranche 1 — Jan–Jun 2026 (`2026-01-04` to `2026-06-07`, `ARCHIVE01` Sackmann)

| Model (frozen prior to 2026) | Betfair Exch (n = 1,158) | Winners | Market Avg (n = 1,252) | Winners | All completed (n = 1,278) |
|---|---:|---:|---:|---:|---:|
| Elo ratings only, no fitting | 0.6134 | 67.1% | 0.6140 | 66.9% | 0.6176 |
| Kalman V2.5 standalone (BO3/BO5) | 0.6022 | 66.8% | 0.6005 | 67.0% | 0.6053 |
| Alcaraz 3.0 (frozen, `blind_2026.json`) | 0.5843 | 69.6% | 0.5823 | 69.9% | 0.5873 |
| Alcaraz 4.0 (frozen, `blind_2026.json`) | 0.5842 | 69.7% | 0.5825 | 70.0% | 0.5872 |
| **Alcaraz 5.0 `D−2` (`6df41b3`, `OptC` weights, no prec.)** | **0.5824** | **69.9%** | **0.5811** | **70.1%** | **0.5859** |
| **Alcaraz 5.0 `Option C` (`6df41b3`)** | **0.5847** | **69.8%** | **0.5828** | **70.1%** | **0.5876** |
| Closing market price, normalised | 0.5786 | 69.7% | 0.5772 | 70.4% | — |

*Exact same `tennis-data` closing rows (`<1e-15` market log-loss difference vs [blind_2026.json](docs/benchmarks/blind_2026.json)). V5's replay fixes a 1-row Australian Open vs United Cup join mismatch and applies V5's indoor/unsplit hygiene — and the standalone Kalman V2.5 baseline uses V5's frozen `BO3`/`BO5` logistic slopes (means of the frozen Tour-LR-v2 models) — shifting the Elo/K2.5 baselines slightly relative to `blind_2026.json` (0.6132 / 0.6026 on Betfair Exchange). Frozen V4 weights and per-match 2026 forecasts were not retained on disk, so V4/V3 are compared on Tranche 1 aggregates only.*

#### Tranche 2 (Jun–Nov 2026, `TennisMyLife`) and Full-Year 2026

| Model (same frozen `2025-12-30` weights) | T2A Betfair raw (n = 471) | T2A Betfair excl. inverted (n = 470) | T2B unpriced (n = 784) | T2 all std (n = 1,262) | Full year std (n = 2,540) |
|---|---:|---:|---:|---:|---:|
| Elo ratings only, no fitting | 0.6398 | 0.6409 | 0.6317 | 0.6378 (63.9%) | 0.6277 (65.2%) |
| Kalman V2.5 standalone (BO3/BO5) | 0.5997 | 0.6006 | 0.6165 | 0.6112 (65.5%) | 0.6082 (66.0%) |
| **Alcaraz 5.0 `D−2`** | **0.5976** (66.9%) | **0.5985** | **0.6104** | **0.6069** (65.8%) | **0.5963** (67.7%) |
| **Alcaraz 5.0 `Option C`** | **0.5985** (67.5%) | **0.5994** | **0.6113** | **0.6078** (65.9%) | **0.5977** (67.8%) |
| Betfair Exchange closing, normalised | 0.6127 (65.6%) | 0.6100 | — | — | — |

- **Tranche 1 vs closing line and V4:** On Betfair Exchange (n = 1,158, 21 weeks), `v5_d2` beat Elo by −0.0310 [−0.0490, −0.0135] (89.1% of the Elo-to-market gap closed; trailed Betfair by +0.0038 [−0.0048, +0.0128]; −0.0017 vs V4's aggregate) and `v5_optc` closed 82.5% (+0.0061 [−0.0023, +0.0140] vs Betfair; +0.0005 vs V4). On Market Avg (n = 1,252, 23 weeks), `v5_d2` closed 89.5% (+0.0039 [−0.0040, +0.0118]; −0.0014 vs V4) and `v5_optc` closed 84.7% (+0.0056 [−0.0019, +0.0126]; +0.0004 vs V4).
- **Honest `Option C` vs `D−2` readout on 2026:** Unlike 2017–2025, `v5_optc` trailed `v5_d2` slightly in log loss in both halves (+0.0017 [−0.0013, +0.0046] on Tranche 1, n = 1,278; +0.0009 [−0.0016, +0.0032] on Tranche 2, n = 1,262; +0.0013 [−0.0006, +0.0032] across all 2,540 standard matches over 46 weeks). Every 95% CI spans zero, and `v5_optc` picked 2 more winners overall (67.8% vs 67.7%). Against Elo on full-year standard matches, `v5_d2` gained −0.0313 [−0.0433, −0.0193] and `v5_optc` gained −0.0300.
- **Tranche 2 null result vs Kalman V2.5:** Across all 1,262 completed standard Tranche 2 matches, V5 did not significantly beat its own standalone Kalman V2.5 component (`v5_d2` −0.0043 [−0.0124, +0.0043], `v5_optc` −0.0034 [−0.0113, +0.0047]; on T2B unpriced n = 784, `v5_d2` −0.0060 [−0.0153, +0.0026]). Across the full year (n = 2,540), V5 did beat Kalman V2.5 (`v5_d2` −0.0119 [−0.0186, −0.0051], `v5_optc` −0.0105 [−0.0171, −0.0041]). On T2A Betfair raw (n = 471), standalone Kalman V2.5 alone also beat Betfair (0.5997 vs 0.6127; 0.6006 vs 0.6100 excluding the inverted-odds row), pointing to market-side variance/noise rather than V5 ensemble skill.
- **Odds coverage, post-scoring sensitivity, and pooled Jan–Aug closing line:** A fresh download of `tennis-data.co.uk/2026/2026.xlsx` returned a Cloudflare HTTP 403 challenge (not bypassed). Priced completed T2A matches (`2026-06-08` to `2026-08-02`, 8 weeks, Grass/Wimbledon through Washington; n = 477 Market Avg, n = 471 Betfair Exchange) therefore come from a local August `tennis-data` snapshot (which runs through `2026-08-03`). One completed match inside the T2A window (`2026-0418/31`, Washington final, `2026-08-03`) is unpriced due to a blank comment and inverted winner in `tennis-data`, and T2B unpriced completed matches run `2026-08-02` to `2026-11-22` (n = 784, starting `2026-08-02` for two Canada Masters R128 matches; `477 + 1 + 784 = 1,262`). An exploratory, outcome-informed audit under `post_scoring_addenda` found one odds-inversion defect (`2026-540/125`, Wimbledon SF, `2026-07-10`: rank-3 favorite priced as underdog across all books). Separately, 6 T2A Market Avg rows and 94 T1 Market Avg rows lack Betfair Exchange coverage (two T2A rows involve large upsets, not demonstrated defects; raw T2A Market Avg n = 477 was 0.6012 / 0.6021 vs 0.6215). Primary tables keep unfiltered cohorts. On T2A Betfair excluding the single inverted row (n = 470, 8 weekly clusters — too few for reliable block-bootstrap CIs; all `<10`-week CIs are withheld in `post_scoring_addenda`), descriptive point differences are −0.0115 (`v5_d2`) and −0.0105 (`v5_optc`). Pooled across all priced Jan–Aug matches, raw Betfair (n = 1,629: 0.5868 / 0.5887 vs 0.5885), Betfair excluding the inverted row (n = 1,628, 29 weeks: 0.5871 / 0.5890 vs 0.5877; `v5_d2` −0.0006 [−0.0079, +0.0069], `v5_optc` +0.0013 [−0.0060, +0.0085]), Market Avg symmetrically excluding only the inverted row (n = 1,728: 0.5869 / 0.5884 vs 0.5887; `v5_d2` −0.0018 [−0.0091, +0.0058]), and Market Avg symmetrically requiring Betfair presence (n = 1,628: `v5_d2` −0.0013 [−0.0079, +0.0061]) are all statistical dead heats whose CIs span zero. **Do not interpret the 8-week T2A grass swing as evidence of beating closing lines.**
- **Two decoupled heads on full-year 2026:** Frozen BO3 props (n = 2,055 completed BO3 matches, Jan–Nov) scored 0.6526 (`Option C`) / 0.6528 (`D−2`) on `≥1 TB` vs 0.6767 prior base rate (2017–2021 training rate), 0.6716 (`O21.5`), 0.6780 (`O22.5`), and 0.6694 (`O23.5`), with 5.13 MAE on `e_games` (mean 23.9 vs actual 23.8). Frozen `I20` completion risk (n = 13,479 started Tour/Challenger/Qualifying matches, 488 retirements) achieved aggregate match-level AUC 0.620 (calibration slope 1.064, −3.51 mnats vs prior; internal side-level AUC 0.646); on ATP Tour alone (n = 2,581, 65 retirements), match-level AUC was 0.605 (slope 0.939; 0.539 in Tranche 1, 0.667 in Tranche 2; internal side-level AUC 0.633).
- **Source boundary, TML clock uncertainty, and caveats:** Full-year 2026 crosses a source boundary at `2026-06-08` from `ARCHIVE01` Sackmann to `TennisMyLife` (personal, educational, non-commercial research use only; aggregates only, zero raw CSVs tracked or redistributed — see [DATA_LICENSES.md](DATA_LICENSES.md)). Consistent with [docs/DATA.md](docs/DATA.md), `TennisMyLife` dates are **not** an unconditional availability upper bound (historical cross-checks show offsets down to −59 days). On the 2026 Jan–Aug `tennis-data` overlap (n = 1,784), `TML − tennis-data` offsets were −1 day (2 rows), 0 (1,538), +1 (243), and +2 (1): no −2 day or worse offset appeared, so there is no same-day leak in evidence, but roughly 14% of T2B rows likely run on an effective `D−1` clock (±1–2 day clock uncertainty; future-mutation canaries cannot detect inaccurate source dates). Post-June serve stats passed validation on 1,310 of 1,311 (99.92%) played non-team Tour matches plus 4,559 Challenger and 623 Qualifying matches; ITF Futures are absent after `2026-06-01`, and 15 December Next Gen Finals (`Fast4`) matches are scored separately from standard cohorts (3 malformed/duplicate qualifying rows quarantined; Wikipedia final-date cross-checks and full provenance notes live in [blind_2026_v5.json](docs/benchmarks/blind_2026_v5.json)).

## How Alcaraz 5.0 works

Alcaraz 5.0 (`3fam_OptionC_K25`) is a self-contained, streaming three-family ensemble built on one leak-free all-tier replay starting in 1991 (tour, qualifying, Challenger, and Futures; Davis Cup and team events replayed for state only). Every win-probability output is strictly orientation-symmetric (`P(A beats B) + P(B beats A) = 1`) via canonical player-ID ordering, and props and completion risk are swap-invariant. Frozen V1–V4 code, configs, and receipts stay untouched.

- **`Option C` same-event precedence (`state_v5.py`)**
  - Persistent global state (opponent-wide baselines, venue speeds, cross-event results) stays frozen at the strict `D−2` cutoff (with `+7d` conservative lower-tier release).
  - For each query, strictly earlier completed non-round-robin rounds from the *same* `tourney_id` (linking qualifying directly into the main draw) are replayed on shallow scratch player clones, globals are restored after every step, and the persistent stream is rolled back bit-exact in `finally:`. Same-round, future-round, round-robin, cross-event, unrelated-player, missing-`tourney_id`, and unknown-round rows fail closed (`V5PrecedenceError`).
- **V5-only data-hygiene fixes (frozen V4 untouched)**
  - Strips trailing `" CH"` and `" Q"` before static indoor-venue and host-IOC lookups and classifies `Carpet` as indoor when the flag is missing (keeping 2003–2004 Houston Masters Cup outdoor).
  - Tags unsplit Futures score strings with `PLAYED_UNSPLIT = 6` instead of silently stamping `is_retired = 0`, preserving played-outcome Elo without diluting `ret_last` or the `I20` hazard stream.
  - Audited and confirmed Alcaraz never conflates `"QF"` (quarterfinal) with qualifying rounds (`Q1`–`Q4`); guarded by `is_qualifying_round()`.
- **Unified physics + Kalman V2.5 (`kalman_v25.py`, `state_v5.py`)**
  - Opponent-adjusted serve/return Kalman V2.5 filter tuned strictly on 2000–2010 serve points (surface offsets, player-level indoor Hard offsets, correlated Clay-to-Grass prior `−0.50`, layoff rust, 5×5 Gauss-Hermite integration), paired with 5-surface coupled Elo, continuous points/games MOV Elos, Glicko RD-adaptive Elo, 180-day serve/return anatomy, 100%-mapped host-country home advantage, and workload/comeback indicators.
- **Three-family fixed log-odds blend (`ensemble_v5.py`, `configs/v5/`)**
  - **CatBoost-offset (`0.50`):** Frozen `cb_d6_i1100` oblivious trees initialized with BO3/BO5 Kalman V2.5 margins across 8-, 12-, and 16-season tour + Challenger windows (0.5925 standalone `Option C`; `challenger` weighted `0.50`).
  - **Tour-LR-v2 (`0.25`):** Zero-intercept, parent-RMS-scaled exact-antisymmetric Newton-IRLS residual-offset logistic regression (`lam=0.04`) across 8-, 12-, and 16-season tour-only windows (0.5925 standalone `Option C`).
  - **QualFreeHGB (`0.25`):** No-offset leaf-wise histogram gradient boosting (`m_l63_i650`) across 8-, 12-, and 16-season tour + Challenger windows (0.5948 standalone `Option C`; `+7d`-shifted qualifying rows excluded).
  - Combines trailing-3-season calibrated logits at fixed weights `0.50 / 0.25 / 0.25` (1.007 calibration slope).
- **Separate heads & repaired live updater**
  - **BO3 props (`props_v5.py`):** 5×5 Gauss-Hermite integration over a `141×141` exact BO3 Markov grid with Platt/linear calibration; omits `I11` same-event court pace (null/negative) and omits `FIT(1.25, -0.60)` from the moneyline core.
  - **Completion risk (`hazard_v5.py`):** `I20` walk-forward L2 logistic head with enforced aggregate-only `MatchCompletionRisk` public payload.
  - **Live updater (`src/tennislab/live/`, [docs/live.md](docs/live.md)):** Primary endpoint switched to Tennis Abstract `/cgi-bin/player-classic.cgi?p=<Slug>` (legacy `/jsmatches/<Slug>.js` is stale since `2024-10-06`), enforcing `>= 3.5s` pacing, fail-closed `STOP` / `900s` cooldown on `403`/`429`/`5xx`/`>10s`, and 18-field serve/return math validation alongside Wikipedia `draw_scope="main"|"qualifying"`.

## What happens when you try to bet it?

Short answer: **it stops before turning a reliable profit.** Full clean-source breakdown in [docs/MARKET_EFFICIENCY.md](docs/MARKET_EFFICIENCY.md) *(not legal or tax advice; raw exchange empirical pulls intentionally omitted)*:

- **Main-tour moneylines hit an information boundary:** Alcaraz 5.0 `Option C` cuts 55% of V2's remaining gap to Pinnacle yet still trails by +0.0032 [+0.0015, +0.0048] (67.2% vs 67.9% winners). Blending with closing prices did not beat calibrated Pinnacle alone, and a blind audit of the 96 largest V2-vs-market disagreements (>20-point gap) found 31 of 96 had public pre-match injury or long-layoff news against the model's favored player (e.g., Juan Martín del Potro in Buenos Aires 2022 after a 965-day layoff: Pinnacle 35%, V2 72%).
- **Challengers & qualifying:** `Option C` replicates strongly as a sports-forecasting upgrade, yet a pre-registered market test triggered its stop gate (raw probabilities trailed same-day/closing prices, spreads/depth erode noisy paper edges, and commercial live serve-point feeds exceed small retail bankrolls).
- **BO3 props:** `PLATT(GH_FULL)` markedly improves over serve-blind baselines, but loses its edge against a stripped-down venue-aware serve/return Kalman once facing 5%–8% retail overround (4.76%–7.41% one-way hold).
- **Retirement-hazard rules:** Published one-sided void rules (e.g., FanDuel IL, BetMGM IL) are real, but ATP Tour retirements are rare (heavy favorites retire at roughly half the rate of heavy underdogs), far below 4.55% pre-tax break-even at −110 (and only 18.4% of BO3 retirements happen before Set 1 ends).
- **Retail tax drag:** For casual bettors, Illinois's flat 4.95% tax on gross sportsbook winnings plus the 2026 federal 90% gambling-loss cap (IRC §165(d)) adds 3.68% drag on a fair 50/50 bet (itemizing) or 14.48% (standard deduction) *on top of* sportsbook hold.

## Version history

- **Alcaraz 5.0 (December 2026) — 0.5924 (`D−2` parity) / 0.5922 (`Option C`) log loss:** Adds `Option C` same-event precedence on scratch clones, V5-only hygiene fixes (`" CH"`/Carpet indoor, `PLAYED_UNSPLIT`), frozen single-candidate 3-family blend (`QualFreeHGB` replaces all-tier HGB), separate calibrated BO3 props (`PLATT(GH_FULL)`) and aggregate-only `I20` completion-risk heads, `player-classic.cgi` live updater, `alcaraz predict` / `train-v5` CLI + Python API, and MIT synthetic `data/sample_v5/`. Narrowed the Pinnacle gap to +0.0032 (+0.0034 on `D−2` parity); frozen one-shot out-of-time 2026 evaluation after `v5.0.0-prefreeze` (`6df41b3`) closed 89.1% (`D−2` on frozen `OptC` weights) / 82.5% (`Option C`) of the Jan–Jun Betfair gap and scored 0.5963 / 0.5977 across all 2,540 completed standard 2026 matches (vs 0.6082 Kalman V2.5 and 0.6277 Elo).
- **Alcaraz 4.0 (December 2026) — 0.5924 log loss (−0.0011 vs V3; 25% of V3→Pinnacle closed, 52% from V2):** Introduces Kalman V2.5, 5-surface/MOV Elos, 100%-mapped host-country home advantage, oblivious-tree CatBoost-offset (0.50), and Newton-IRLS residual-offset Tour-LR-v2 (0.25) alongside no-offset HGB (0.25). Beats V3 in 9 of 9 seasons from 2017 to 2025 and 11 of 11 from 2015 to 2025 (2015–2016 lockbox −0.0004, 2 of 2 seasons; 2022–2025 forward holdout −0.0012 [−0.0019, −0.0005], 4 of 4 seasons) and widened the Fair BuildOak lead to −0.0075 [−0.0093, −0.0058].
- **Alcaraz 3.0 (December 2026) — 0.5936 log loss (−0.0026 vs V2; 36% of V2→Pinnacle closed):** Replaced the V1/V2 pool with a self-contained three-family model (0.45 all-tier HGB + 0.35 XGBoost-offset + 0.20 tour-only L2-logistic) on the unified `D−2` table with Kalman V2 (5×5 Gauss-Hermite), coupled surface Elo, `D−2` team-event replay, and 180-day serve/return anatomy. Beat V2 in 9 of 9 seasons (−0.0026 [−0.0036, −0.0015]) and Fair BuildOak by −0.0064 [−0.0081, −0.0047] (9 of 9 seasons).
- **Alcaraz V1–V2 (2026) — 0.5993 → 0.5961 log loss:** Built the leak-free all-tier feature ladder (qualifying, Challenger, Futures, draw entry status, tournament level) and introduced the all-tier Kalman blend covered in the explainer film.

## Methodology, limits, and null results

- **Holdout discipline and prospective checks:** V3 and V4 development used 2017–2021 only (with Kalman V2/V2.5 tuned strictly on 2000–2010 serve points), keeping 2015–2016 and 2022–2025 held out for V3/V4 confirmation. For V5, `Option C` was developed on 2012–2019 and audited on 2021–2024, so 2015–2016 overlaps V5 development and is **not** a clean V5 holdout (and V5 trails V4 there; see above). V4 was evaluated once out-of-time on Jan–Jun 2026 after commit `6efc649`; V5 was evaluated once out-of-time on full-year 2026 after pushing annotated tag `v5.0.0-prefreeze` (`6df41b3`) with zero retuning (retrospective, since 2026 matches were played before `2026-12-15` and T1/T2A files were on local disk during development; see the 2026 section above), while `allow_post_2025=False` remains the default guard in code.
- **Leakage controls tested against planted leaks:** Independent reviews caught five real defects during earlier development, including round-order date leakage and a 24-test suite that missed planted leaks. Detectors enter CI only after failing a planted-leak control (see [METHODS.md](docs/METHODS.md)). `tests/test_v5_alltier.py` verifies `Option C` invariance, fail-closed rejection on planted same-round/future-round/cross-event/RR/already-released leaks, bit-exact rollback, `PLAYED_UNSPLIT` preservation, V4 non-regression, orientation symmetry, `I20` aggregate-only output, and the 2026 custody guard.
- **Earlier 2024–2025 BuildOak corrections:** Historical V2 trailed Fair BuildOak slightly in 2024 (+0.0021 [−0.0016, +0.0060]) and had a selection-label bug in its first 2025 pass (corrected from −0.0050 [−0.0111, +0.0008] to −0.0062 [−0.0110, −0.0018] on 2,559 matches; nine-season V2 total −0.0037 to −0.0038). Alcaraz 5.0 (`D−2` parity) holds −0.0045 in 2024 and −0.0107 [−0.0162, −0.0060] in 2025 (−0.0074 across all 9 seasons).
- **What did not work:** A registered 110-setting tuning pass changed log loss by −0.0000 [−0.0004, +0.0003] and picked the smallest 7-leaf trees every season. `I11` same-event court pace (null/negative on BO3 props), injecting `FIT(1.25, -0.60)` into the moneyline core, larger trees, eight-model stacking, weather features, standalone fatigue blocks, market-as-teacher distillation, hard V1 layoff gates, tour-only HGB, multi-seed HGB bagging, continuous point-share regression (`XGB_pts`), post-hoc 2-parameter BO5 re-calibration, and adding Challengers to Tour-LR-v2 all failed to earn promotion. The full 145-entry leaderboard and 133-entry experiment log live in `data/registries/`.
- **Scope:** Alcaraz 5.0 covers ATP men's singles only. WTA benchmarks, Green Code Wimbledon 2025 comparisons, IBM Match Insights checks, and earlier checkpoints are linked from [RESULTS.md](docs/RESULTS.md) and [MODEL_RELEASE.md](docs/MODEL_RELEASE.md).

## Run it

The repository holds 68k lines of Python and 898 tests in a locked `uv` environment (`requires-python = ">=3.14,<3.15"`).

```sh
make setup
make reproduce-v5        # V5 replay, 3-family fit, heads & symmetry on synthetic data (~5s)
make check               # lint, full pytest, make numbers, and all four reproduce-* targets
```

### CLI and Python API

`alcaraz` is installed alongside `tennislab` (zero breaking change). Supports fuzzy player-name resolution with `"Did you mean...?"` suggestions, `--json`, `--file matches.csv`, `--best-of 3|5`, `--indoor`/`--outdoor`, `--tournament`, and `--date`:

```sh
uv run alcaraz predict "Alcaraz" "Sinner" --surface hard
uv run alcaraz predict "Alcaraz" "Sinner" --surface clay --best-of 5 --json
uv run alcaraz predict --file matches.csv --demo
```

```python
import tennislab

pred = tennislab.predict_match("Player A", "Player B", surface="hard", demo=True)
print(pred.moneyline, pred.props_bo3, pred.completion_risk.to_dict())
```

To train a local gitignored V5 bundle from a Sackmann-layout `.tar.gz` or directory:

```sh
uv run alcaraz train-v5 \
  --archive /path/to/archive.tar.gz \
  --output data/models/v5 \
  --max-year 2025 \
  --cutoff-date 2025-12-30
```

To regenerate the earlier V1/V2 2017–2025 forecasts on real match data (kept out of Git under source terms; see [DATA.md](docs/DATA.md)), set `TENNISLAB_WORKSPACE` and run:

```sh
uv run tennislab chain write-configs --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab chain run --config configs/chains/atp_refit2025_2017_2025.json
uv run tennislab current table --config configs/current/atp_table.json
uv run tennislab current fit --config configs/current/atp_alltier.json
uv run tennislab current pool --config configs/current/atp_pool.json
```

The legacy table takes about 90 seconds and the all-tier fit about 15 minutes on a 14-core machine (`TENNISLAB_ALLTIER_WORKERS` sets concurrency).

## Repository layout

- `src/` : core forecasting, state replay, Kalman V1/V2/V2.5, V3/V4 modules, Alcaraz 5.0 (`state_v5.py`, `ensemble_v5.py`, `props_v5.py`, `hazard_v5.py`, `format_v5.py`), live updater, calibration, leakage checks, and CLI (`alcaraz` / `tennislab`).
- `configs/` : chain, model, V3 (`configs/v3/`), V4 (`configs/v4/`), V5 (`configs/v5/`), live, benchmark, and sample reproduction configs.
- `data/` : synthetic fixtures (`data/sample/`, `data/sample_tier/`, MIT `data/sample_v5/`), manifests, and committed experiment registries (`data/registries/`). Trained local bundles live under gitignored `data/models/`.
- `docs/` : methodology ([METHODS.md](docs/METHODS.md)), market-efficiency audit ([MARKET_EFFICIENCY.md](docs/MARKET_EFFICIENCY.md)), live workflow ([live.md](docs/live.md)), full tables ([RESULTS.md](docs/RESULTS.md)), benchmark JSONs (`docs/benchmarks/`), SVG figures (`docs/assets/`), and data provenance ([DATA.md](docs/DATA.md)).
- `tests/` : offline unit, integration, live-replay, and planted-leak regression suite (898 tests).
- `tools/` : demo fixture generator, benchmark aggregation, SVG figure renderer, and README number verification (`make numbers`).

See [CONTRIBUTING.md](CONTRIBUTING.md) for development checks and scientific-integrity guidelines.

## License and data

Code and synthetic fixtures (`data/sample_v5/**`) are MIT licensed ([LICENSE](LICENSE)). Historical match, ranking, and player records come from Jeff Sackmann / Tennis Abstract (originally published under CC BY-NC-SA 4.0; upstream bulk GitHub repos went 404 around June 2026, so benchmarks consume a local hash-pinned `ARCHIVE01` mirror that is not redistributed). Note that `TennisMyLife` is **non-commercial only** (not MIT) as of December 2026 — post-June 2026 aggregates in [blind_2026_v5.json](docs/benchmarks/blind_2026_v5.json) use [TennisMyLife](https://stats.tennismylife.org/tennis-match-database) solely under its personal, educational, and non-commercial research terms with zero raw CSVs redistributed — and trained local model weights (`data/models/v5/`) are kept out of Git. Full source terms and attribution details live in [DATA_LICENSES.md](DATA_LICENSES.md). The XGBoost benchmark adapts [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch).
