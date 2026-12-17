# Frozen One-Shot Out-of-Time Evaluation — ATP 2026

Companion to [README.md](../README.md) with the complete Tranche 1 and Tranche 2 tables, custody disclosures, odds-sensitivity audit, 2026 secondary-head scores, and `TennisMyLife` clock notes. Machine-readable receipts live in [blind_2026_v5.json](benchmarks/blind_2026_v5.json) (V5, full season, with exploratory `post_scoring_addenda` appended separately) and [blind_2026.json](benchmarks/blind_2026.json) (V4, Jan–Jun, locked at `6efc649`).

*(Scope note: this companion page is not checked by `make numbers`; figures are carried over verbatim from the `v5.0.1` README and backed by the linked JSON receipts.)*

## Custody, framing & hash-chain disclosures

After pushing annotated tag `v5.0.0-prefreeze` at commit [`6df41b3`](https://github.com/riddlejack/Alcaraz/commit/6df41b39b160a14834a1437b98ed34984349629d) (`2026-12-15T21:58:07Z`), Alcaraz 5.0 was evaluated once on the 2026 ATP Tour season using the frozen `2025-12-30` bundle weights and 2023–2025 calibration slopes — zero 2026 training rows, zero refitting, and zero retuning.

- **Retrospective, not prospective:** Every 2026 match was already played before `2026-12-15`. This is a frozen one-shot retrospective out-of-time test ("frozen before scoring"), not a prospective test.
- **Prior exposure & disk state:** V4's [blind_2026.json](benchmarks/blind_2026.json) (Tranche 1 aggregates and per-slice breakdowns) was committed on `2026-12-13`, and Tranche 1 and T2A source files sat on local disk during V5 development (blind to V5's frozen weights, not to the researchers; only T2B results were fetched after the freeze).
- **Pre-run Elo parity check:** Before scoring V5, a parity script checked Tranche 1 Elo log loss under two date/indoor conventions to match `blind_2026.json` and picked the convention used to build V5's Tranche 1 features.
- **History-rewrite re-anchor:** A `2026-12-16` documentation-only history rewrite (touching only Markdown docs and a `configs/live/live.json` note field) re-anchored `v5.0.0-prefreeze` to `6df41b3` from the original `frozen_commit_sha` (`dc88b22f...`) recorded inside the unmodified `blind_2026_v5.json` base receipt (`base_receipt_sha256` `c40ebed3...`). All code and model trees at `v5.0.0-prefreeze` are byte-identical (`src/` tree `48bb9545...`, `configs/v5/` tree `9d067b7b...`, plus `data/`, `tests/`, and `tools/`).
- **Tag & bundle weight hashes:** Because `data/models/` is gitignored, `6df41b3` and `v5.0.0-prefreeze` commit to code and configs rather than the bundle's weight hashes. The bundle's file mtimes are `07:38Z` (before `6df41b3` at `08:15Z`, which updated `ensemble_v5.py` inference and `hazard_v5.py` week labels, and before the `21:58Z` push); all 13 SHA-256 digests were recorded before reading 2026 data and stored in `blind_2026_v5.json`.
- **Canaries & post-prediction checks:** Pre-scoring canaries (history immutability, future mutation, `host_ioc`, and `Option C` rollback, including feature-pipeline swap symmetry on 57 Roland Garros and 60 US Open rows) passed before scoring. Post-prediction checks (Tranche 1 immutability in the merged replay and a batch swap-symmetry check, which holds by model construction) passed before aggregating metrics.
- **Shared frozen weights (`v5_d2` vs `v5_optc`):** Both 2026 `v5_d2` (`enable_precedence=False`, distinct from the `D−2`-trained 2017–2025 arm) and `v5_optc` (`enable_precedence=True`) reuse those exact frozen `Option C`-trained weights.
- **Post-scoring addenda:** Exploratory post-scoring diagnostics (including the odds sensitivity table and full audit disclosures) live strictly under the separate `post_scoring_addenda` key of `blind_2026_v5.json` so removing it reproduces the unmodified base script receipt byte-for-byte.

## Tranche 1 — Jan–Jun 2026 (`2026-01-04` to `2026-06-07`, `ARCHIVE01` Sackmann)

V4's locked Jan–Jun receipt at commit `6efc649` remains untouched in [blind_2026.json](benchmarks/blind_2026.json) (`tennis-data` replaced Pinnacle with Betfair Exchange closing prices in early 2026).

| Model (frozen prior to 2026) | Betfair Exch (n = 1,158) | Winners | Market Avg (n = 1,252) | Winners | All completed (n = 1,278) |
|---|---:|---:|---:|---:|---:|
| Elo ratings only, no fitting | 0.6134 | 67.1% | 0.6140 | 66.9% | 0.6176 |
| Kalman V2.5 standalone (BO3/BO5) | 0.6022 | 66.8% | 0.6005 | 67.0% | 0.6053 |
| Alcaraz 3.0 (frozen, `blind_2026.json`) | 0.5843 | 69.6% | 0.5823 | 69.9% | 0.5873 |
| Alcaraz 4.0 (frozen, `blind_2026.json`) | 0.5842 | 69.7% | 0.5825 | 70.0% | 0.5872 |
| **Alcaraz 5.0 `D−2` (`6df41b3`, `OptC` weights, no prec.)** | **0.5824** | **69.9%** | **0.5811** | **70.1%** | **0.5859** |
| **Alcaraz 5.0 `Option C` (`6df41b3`)** | **0.5847** | **69.8%** | **0.5828** | **70.1%** | **0.5876** |
| Closing market price, normalised | 0.5786 | 69.7% | 0.5772 | 70.4% | — |

Exact same `tennis-data` closing rows (`<1e-15` market log-loss difference vs [blind_2026.json](benchmarks/blind_2026.json)). V5's replay fixes a 1-row Australian Open vs United Cup join mismatch and applies V5's indoor/unsplit hygiene — and the standalone Kalman V2.5 baseline uses V5's frozen `BO3`/`BO5` logistic slopes (means of the frozen Tour-LR-v2 models) — shifting the Elo/K2.5 baselines slightly relative to `blind_2026.json` (0.6132 / 0.6026 on Betfair Exchange). Frozen V4 weights and per-match 2026 forecasts were not retained on disk, so V4/V3 are compared on Tranche 1 aggregates only.

### Tranche 1 contrasts

- **Betfair Exchange (`n = 1,158`, 21 weeks):** `v5_d2` beat Elo by −0.0310 [−0.0490, −0.0135] (89.1% of the Elo-to-market gap closed; trailed Betfair by +0.0038 [−0.0048, +0.0128]; −0.0017 vs V4's aggregate). `v5_optc` closed 82.5% (+0.0061 [−0.0023, +0.0140] vs Betfair; +0.0005 vs V4).
- **Market Avg (`n = 1,252`, 23 weeks):** `v5_d2` closed 89.5% (+0.0039 [−0.0040, +0.0118]; −0.0014 vs V4). `v5_optc` closed 84.7% (+0.0056 [−0.0019, +0.0126]; +0.0004 vs V4).

## Tranche 2 (Jun–Nov 2026, `TennisMyLife`) & Full-Year 2026

| Model (same frozen `2025-12-30` weights) | T2A Betfair raw (n = 471) | T2A Betfair excl. inverted (n = 470) | T2B unpriced (n = 784) | T2 all std (n = 1,262) | Full year std (n = 2,540) |
|---|---:|---:|---:|---:|---:|
| Elo ratings only, no fitting | 0.6398 | 0.6409 | 0.6317 | 0.6378 (63.9%) | 0.6277 (65.2%) |
| Kalman V2.5 standalone (BO3/BO5) | 0.5997 | 0.6006 | 0.6165 | 0.6112 (65.5%) | 0.6082 (66.0%) |
| **Alcaraz 5.0 `D−2`** | **0.5976** (66.9%) | **0.5985** | **0.6104** | **0.6069** (65.8%) | **0.5963** (67.7%) |
| **Alcaraz 5.0 `Option C`** | **0.5985** (67.5%) | **0.5994** | **0.6113** | **0.6078** (65.9%) | **0.5977** (67.8%) |
| Betfair Exchange closing, normalised | 0.6127 (65.6%) | 0.6100 | — | — | — |

### Tranche 2 & full-year contrasts

- **`Option C` vs `D−2`:** Unlike 2017–2025, `v5_optc` trailed `v5_d2` slightly in log loss in both halves (+0.0017 [−0.0013, +0.0046] on Tranche 1, `n = 1,278`; +0.0009 [−0.0016, +0.0032] on Tranche 2, `n = 1,262`; +0.0013 [−0.0006, +0.0032] across all 2,540 standard matches over 46 weeks). Every 95% CI spans zero, and `v5_optc` picked 2 more winners overall (67.8% vs 67.7%).
- **Vs Elo (full year, `n = 2,540`):** `v5_d2` gained −0.0313 [−0.0433, −0.0193]; `v5_optc` gained −0.0300.
- **Tranche 2 null result vs Kalman V2.5:** Across all 1,262 completed standard Tranche 2 matches, V5 did not significantly beat its own standalone Kalman V2.5 component (`v5_d2` −0.0043 [−0.0124, +0.0043], `v5_optc` −0.0034 [−0.0113, +0.0047]; on T2B unpriced `n = 784`, `v5_d2` −0.0060 [−0.0153, +0.0026]). Across the full year (`n = 2,540`), V5 did beat Kalman V2.5 (`v5_d2` −0.0119 [−0.0186, −0.0051], `v5_optc` −0.0105 [−0.0171, −0.0041]). On T2A Betfair raw (`n = 471`), standalone Kalman V2.5 also beat Betfair (0.5997 vs 0.6127; 0.6006 vs 0.6100 excluding the inverted-odds row), pointing to market-side variance rather than V5 ensemble skill.

## Odds coverage & post-scoring sensitivity audit

- **Missing T2B closing odds:** A fresh download of `tennis-data.co.uk/2026/2026.xlsx` returned a Cloudflare HTTP 403 challenge (not bypassed). Priced completed T2A matches (`2026-06-08` to `2026-08-02`, 8 weeks, Grass/Wimbledon through Washington; `n = 477` Market Avg, `n = 471` Betfair Exchange) come from a local August `tennis-data` snapshot running through `2026-08-03`.
- **Unpriced T2 counts:** One completed match inside the T2A window (`2026-0418/31`, Washington final, `2026-08-03`) is unpriced due to a blank comment and inverted winner in `tennis-data`. T2B unpriced completed matches run `2026-08-02` to `2026-11-22` (`n = 784`, starting `2026-08-02` for two Canada Masters R128 matches; `477 + 1 + 784 = 1,262`).
- **Inverted-odds row:** An exploratory, outcome-informed audit under `post_scoring_addenda` found one odds-inversion defect (`2026-540/125`, Wimbledon SF, `2026-07-10`: rank-3 favorite priced as underdog across all books). Primary tables keep unfiltered cohorts.
- **Market Avg rows without Betfair:** 6 T2A Market Avg rows and 94 T1 Market Avg rows lack Betfair Exchange coverage (two T2A rows involve large upsets, not demonstrated defects; raw T2A Market Avg `n = 477` was 0.6012 / 0.6021 vs 0.6215).
- **T2A excl. inverted (`n = 470`, 8 weekly clusters):** Too few clusters for reliable block-bootstrap CIs; all `<10`-week CIs are withheld in `post_scoring_addenda`. Descriptive point differences are −0.0115 (`v5_d2`) and −0.0105 (`v5_optc`). **Do not interpret the 8-week T2A grass swing as evidence of beating closing lines.**
- **Pooled Jan–Aug priced cohorts (all statistical dead heats; CIs span zero):**
  - Raw Betfair (`n = 1,629`): 0.5868 (`v5_d2`) / 0.5887 (`v5_optc`) vs 0.5885.
  - Betfair excl. inverted row (`n = 1,628`, 29 weeks): 0.5871 / 0.5890 vs 0.5877 (`v5_d2` −0.0006 [−0.0079, +0.0069], `v5_optc` +0.0013 [−0.0060, +0.0085]).
  - Market Avg symmetrically excl. inverted row (`n = 1,728`): 0.5869 / 0.5884 vs 0.5887 (`v5_d2` −0.0018 [−0.0091, +0.0058]).
  - Market Avg symmetrically requiring Betfair presence (`n = 1,628`): `v5_d2` −0.0013 [−0.0079, +0.0061].

## Two decoupled heads on full-year 2026

- **BO3 props (`n = 2,055` completed BO3 matches, Jan–Nov):** `≥1 TB` scored 0.6526 (`Option C`) / 0.6528 (`D−2`) vs 0.6767 prior base rate (2017–2021 training rate); totals 0.6716 (`O21.5`), 0.6780 (`O22.5`), 0.6694 (`O23.5`); `e_games` 5.13 MAE (mean 23.9 vs actual 23.8).
- **`I20` completion risk:** Across `n = 13,479` started Tour/Challenger/Qualifying matches (488 retirements), aggregate match-level AUC was 0.620 (calibration slope 1.064, −3.51 mnats vs prior; internal side-level AUC 0.646). On ATP Tour alone (`n = 2,581`, 65 retirements), match-level AUC was 0.605 (slope 0.939; 0.539 in Tranche 1, 0.667 in Tranche 2; internal side-level AUC 0.633).

## Source boundary & `TennisMyLife` clock uncertainty

- **Source switch (`2026-06-08`):** Full-year 2026 crosses from `ARCHIVE01` Sackmann to `TennisMyLife` (personal, educational, non-commercial research use only; aggregates only, zero raw CSVs tracked or redistributed — see [DATA_LICENSES.md](../DATA_LICENSES.md)).
- **Clock uncertainty:** Consistent with [DATA.md](DATA.md), `TennisMyLife` dates are **not** an unconditional availability upper bound (historical cross-checks show offsets down to −59 days). On the 2026 Jan–Aug `tennis-data` overlap (`n = 1,784`), `TML − tennis-data` offsets were −1 day (2 rows), 0 (1,538), +1 (243), and +2 (1): no −2 day or worse offset appeared, so no same-day leak is in evidence, but roughly 14% of T2B rows likely run on an effective `D−1` clock (`±1–2` day uncertainty; future-mutation canaries cannot detect inaccurate source dates).
- **Validation & exclusions:** Post-June serve stats passed validation on 1,310 of 1,311 (99.92%) played non-team Tour matches plus 4,559 Challenger and 623 Qualifying matches. ITF Futures are absent after `2026-06-01`, 15 December Next Gen Finals (`Fast4`) matches are scored separately from standard cohorts, and 3 malformed/duplicate qualifying rows were quarantined. Wikipedia final-date cross-checks and full provenance notes live in [blind_2026_v5.json](benchmarks/blind_2026_v5.json).
