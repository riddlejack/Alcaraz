# Alcaraz

**Open-source ATP tennis forecasting from box scores alone.**

Alcaraz 5.0 predicts men's singles match winners, best-of-3 props, and match completion risk with no betting odds, injury reports, or scouting notes. Across 21,361 matches (2017–2025), it closes 91.2% of the gap from Elo to Pinnacle (90.5% on a strict two-day lag) and beats every public model we tested, yet still trails the closing line.

[Try it](#try-it-in-30-seconds) · [Results](#results) · [2026 test](#frozen-2026-test) · [How it works](#how-it-works) · [Can you bet it?](#can-you-bet-it) · [Film](#explainer-film) · [License](#license-and-data)

## Try it in 30 seconds

```sh
make setup
uv run alcaraz predict "Player A" "Player B" --surface hard --demo
```

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ ALCARAZ 5.0  ·  MATCH CARD  [DEMO — SYNTHETIC DATA]                        │
│ Hard  ·  Outdoor  ·  BO3  ·  2024-12-31                                    │
├────────────────────────────────────────────────────────────────────────────┤
│ WIN PROBABILITY & FAIR ODDS                                                │
│ Player A (#2)               51.6%  ████████████░░░░░░░░░░░░   1.94    -107 │
│ Player B (#4)               48.4%  ████████████░░░░░░░░░░░░   2.06    +107 │
├────────────────────────────────────────────────────────────────────────────┤
│ PROPS  ·  SEPARATE HEAD (BO3)                                              │
│ Tiebreak in match (≥1 TB)                   47.8%   2.09    +109           │
│ Expected total games (BO3)                  25.4 games                     │
│ Over 21.5 games (BO3)                       70.6%   1.42    -240           │
│ Over 22.5 games (BO3)                       61.8%   1.62    -162           │
│ Over 23.5 games (BO3)                       51.5%   1.94    -106           │
├────────────────────────────────────────────────────────────────────────────┤
│ COMPLETION RISK  ·  AGGREGATE MATCH-LEVEL ONLY                             │
│ Match completion risk: 16.3% (~3.0% before Set 1 ends, ~13.3% after Set 1) │
│ 1-ball rules settle on retirement (~16.3%); 1-set rules void before Set 1  │
│ ends (~3.0%) and settle after (~13.3%).                                    │
├────────────────────────────────────────────────────────────────────────────┤
│ TOP DRIVERS                                                                │
│ Surface & indoor fit         → Player B           +0.26  5-surf Elo +1     │
│ Ranking, age & H2H           → Player A           +0.16  rank, age, H2H    │
│ Serve / return anatomy       → Player A           +0.14  180d 1st/2nd/BP   │
│ Recent form & workload       → Player B           +0.10  form & layoff     │
├────────────────────────────────────────────────────────────────────────────┤
│ Data cutoff: 2024-12-30  ·  Same-event prior rounds: 0  ·  Research only.  │
└────────────────────────────────────────────────────────────────────────────┘
```

*The 16.3% retirement rate above is an artifact of the synthetic demo data (real ATP Tour is about 3.0%).*

**Why `--demo` exists:** Jeff Sackmann's bulk GitHub CSV repos went 404 around June 2026, and trained real-player weights stay out of Git under source terms. Point `alcaraz train-v5` at your own Sackmann-layout archive to query real players like Alcaraz and Sinner.

## What you can do with it

- **Predict matches:** Win probabilities, implied fair odds, and top drivers with fuzzy name lookup (`--best-of`, `--indoor`/`--outdoor`, `--tournament`, `--date`, `--json`, `--file matches.csv`).
- **Score BO3 props:** Separate calibrated head for tiebreaks (`≥1 TB`), expected total games, and Over `21.5` / `22.5` / `23.5` (omitted on BO5).
- **Estimate completion risk:** Separate head for aggregate match-level completion risk before and after Set 1, never per-player retirement probabilities or injury badges.

```sh
# Train locally from your own archive, then predict real players
uv run alcaraz train-v5 --archive /path/to/archive.tar.gz --output data/models/v5 --max-year 2025 --cutoff-date 2025-12-30
uv run alcaraz predict "Alcaraz" "Sinner" --surface clay --best-of 5 --json
```

```python
import tennislab

pred = tennislab.predict_match("Player A", "Player B", surface="hard", demo=True)
print(pred.moneyline, pred.props_bo3, pred.completion_risk.to_dict())
```

Requires `uv` and Python `>=3.14,<3.15`. Run `make reproduce-v5` for a synthetic end-to-end check (`~5s`), or `make check` for lint, 898 tests, `make numbers`, and all four reproduction suites. For live updates, see [docs/live.md](docs/live.md).

## Results

Lower log loss is better (a coin flip is 0.693). All intervals are 95% 8-week block bootstrap on strictly `<= 2025` data; V5 `Option C` still trails Pinnacle by +0.0032 [+0.0015, +0.0048].

![ATP log-loss climb from Elo to Pinnacle and paired comparisons against public models](docs/assets/alcaraz-results.svg)

### Step-by-step climb (21,361 matches, 2017–2025)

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

On `D−2` parity, V5 ties V4 within noise (+0.0000 [−0.0002, +0.0003]) while replacing annual tuning selection with one frozen spec per family. `Option C` moves −0.0003 [−0.0009, +0.0004] vs V5 `D−2`, so its 95% CI spans zero on the `match_date` panel; five-decimal splits, the weaker 2015–2016 window, and V1–V4 history live in [docs/V5_DETAILS.md](docs/V5_DETAILS.md).

### Against public models

Paired on identical matches (negative favors Alcaraz). The BuildOak parity row is ahead in all 9 seasons; other rows use `Option C` (exact `D−2` rows and extra variants live in [docs/V5_DETAILS.md](docs/V5_DETAILS.md) and [v5_2017_2025.json](docs/benchmarks/v5_2017_2025.json)).

| Public model | Matches | V5 minus rival [95% CI] |
|---|---|---:|
| [BuildOak](https://github.com/buildoak/tennis-xgboost-autoresearch), same files & `D−2` *(parity)* | 21,521 (2017–25) | **−0.0074 [−0.0091, −0.0058]** |
| [tennis-ai](https://github.com/hikmatazimzade/tennis-ai), our lower-tier files | 18,888 (2017–24) | **−0.0123 [−0.0148, −0.0097]** |
| [tennis_elo](https://github.com/yaobviously/tennis_elo), no look-ahead | 13,883 (2017–23) | **−0.0118 [−0.0147, −0.0091]** |
| Five Elo and ranking [baselines](docs/benchmarks/G_L_2017_2025_RESULTS.md) | 21,521 (2017–25) | **−0.0312 to −0.0414** |
| [UTS](https://github.com/mcekovic/tennis-crystal-ball) / [Ingram](https://github.com/martiningram/tennis_bayes_point_based) Bayesian | 5,270 (2024–25) | −0.0336 / −0.0531 (derived) |

![Alcaraz 5.0 minus BuildOak by season on identical files and D−2 timing, 2017–2025](docs/assets/alcaraz-by-season.svg)

On 2022–2025 out-of-sample tests, the decoupled BO3 props head scores 0.6446 on `≥1 TB` vs 0.6663 base rate (4.98 MAE, 8,488 matches, [receipt](docs/benchmarks/v5_props_2022_2025.json)), and `I20` completion risk reaches 0.607 match-level AUC overall / 0.580 ATP Tour (54,017 matches, [receipt](docs/benchmarks/v5_hazard_2022_2025.json)).

## Frozen 2026 test

After tagging `v5.0.0-prefreeze` ([`6df41b3`](https://github.com/riddlejack/Alcaraz/commit/6df41b39b160a14834a1437b98ed34984349629d)), V5 ran once on ATP 2026 using frozen `2025-12-30` `Option C` weights and zero retuning. This test is **retrospective** (frozen before scoring, not prospective): matches had already finished, Jan–Aug files sat on local disk during development, and only Aug–Nov results arrived after the freeze.

| Model (frozen weights) | Jan–Jun T1 (1,158) | Jun–Aug T2A (471) | Aug–Nov T2B (784) | Full year (2,540) |
|---|---:|---:|---:|---:|
| Elo ratings only | 0.6134 | 0.6398 | 0.6317 | 0.6277 |
| Kalman V2.5 standalone | 0.6022 | 0.5997 | 0.6165 | 0.6082 |
| Alcaraz 4.0 (`6efc649`) | 0.5842 | — | — | — |
| **V5 `v5_d2` (no prec.)** | **0.5824** | **0.5976** | **0.6104** | **0.5963** |
| **V5 `v5_optc`** | **0.5847** | **0.5985** | **0.6113** | **0.5977** |
| Betfair Exchange closing | 0.5786 | 0.6127 | — | — |

- **No win over the closing line.** On Jan–Jun T1 (`tennis-data` switched from Pinnacle to Betfair Exchange), `v5_d2` trailed by +0.0038 [−0.0048, +0.0128] (89.1% closed; `v5_optc` 82.5%). The 8-week T2A grass swing is noise (Kalman V2.5 beat Betfair there too), and pooled Jan–Aug minus one inverted-odds row (1,628 matches) is a dead heat: 0.5871 (`v5_d2`) and 0.5890 (`v5_optc`) vs 0.5877 Betfair (CIs span zero).
- **Precedence trailed slightly.** Both arms share the frozen `Option C` weights (`v5_d2` disables precedence). `v5_optc` trailed `v5_d2` in both halves (+0.0013 [−0.0006, +0.0032] full year; CI spans zero).
- **Coverage and custody.** Aug–Nov T2B is unpriced, and post-June matches come from `TennisMyLife` (non-commercial only); V5 did not significantly beat Kalman V2.5 on T2 alone. Full custody notes (including the `2026-12-13` V4 commit, pre-run Elo parity check, and hash chain), odds-sensitivity checks, and 2026 head scores live in [docs/2026_EVALUATION.md](docs/2026_EVALUATION.md) and [blind_2026_v5.json](docs/benchmarks/blind_2026_v5.json).

## How it works

Alcaraz 5.0 replays men's matches from 1991 across Tour, qualifying, Challenger, and Futures. Every win probability is strictly symmetric (`P(A beats B) + P(B beats A) = 1`).

- **State replay:** Global state freezes at `D−2` (`+7d` for lower tiers). `Option C` replays earlier completed rounds from the same tournament on scratch clones and rolls back bit-exact; same-round, future, and round-robin rows fail closed.
- **Kalman V2.5:** Opponent-adjusted serve and return ratings (tuned on 2000–2010 serve points) with surface/indoor offsets, layoff rust, coupled Elo, and home advantage.
- **Three-family blend:** Fixed `0.50` CatBoost-offset, `0.25` Tour-LR-v2, and `0.25` QualFreeHGB, calibrated on trailing seasons.
- **Separate heads:** BO3 props integrate over an exact Markov grid; completion risk (`I20`) fits walk-forward L2 logistic regression and outputs aggregate risk only.
- **Planted-leak checks:** Detectors enter CI only after catching a planted leak. Earlier reviews caught five real defects; `tests/test_v5_alltier.py` enforces rollback, symmetry, and `allow_post_2025=False`.

Hyperparameters, hygiene fixes, null results, and legacy V1–V2 commands live in [docs/V5_DETAILS.md](docs/V5_DETAILS.md) and [docs/METHODS.md](docs/METHODS.md).

## Can you bet it?

**No.** Every betting hypothesis hit its stop gate before turning a reliable profit ([docs/MARKET_EFFICIENCY.md](docs/MARKET_EFFICIENCY.md); not legal or tax advice).

- **Markets price injury news:** Blending with closing prices did not beat Pinnacle alone. In a blind audit of the 96 largest V2 disagreements (>20 points), 31 had public injury or layoff news against the model's pick, like Juan Martín del Potro in Buenos Aires 2022 after a 965-day layoff (Pinnacle 35%, V2 72%).
- **Friction eats small edges:** Challengers, qualifying, and BO3 props lose once spreads and 5%–8% retail overround (4.76%–7.41% one-way hold) apply.
- **Retirements are too rare:** One-sided void rules sit below the 4.55% break-even at −110, and only 18.4% of BO3 retirements end before Set 1 finishes.
- **Taxes stack on hold:** Illinois's 4.95% gross-winnings tax plus the 2026 federal 90% loss cap adds 3.68% drag (itemizing) or 14.48% (standard deduction) on a fair even bet.

## Explainer film

https://github.com/user-attachments/assets/1095693a-0755-4327-9e9c-451894451475

*Ten-minute walkthrough of how Alcaraz was built and why public stats fall short of closing lines. Covers the earlier V2 release on 2017–2024 (18,882 matches: Elo 0.624, V2 0.594, Pinnacle 0.587); the tables above reflect V5.*

## Docs and layout

Alcaraz 5.0 covers ATP men's singles only (68k lines of Python; see [CONTRIBUTING.md](CONTRIBUTING.md)).

- **`src/`:** Engine, Kalman V1–V2.5, V3–V5 modules, live updater, and `alcaraz` / `tennislab` CLI.
- **`configs/`, `data/`:** Configs, synthetic fixtures (`data/sample_v5/`), and registries (`data/registries/`); local weights stay in `data/models/`.
- **`tests/`, `tools/`:** 898 offline and planted-leak tests, figure renderers, and `make numbers`.
- **`docs/`:** [V5_DETAILS.md](docs/V5_DETAILS.md), [2026_EVALUATION.md](docs/2026_EVALUATION.md), [MARKET_EFFICIENCY.md](docs/MARKET_EFFICIENCY.md), [METHODS.md](docs/METHODS.md), [RESULTS.md](docs/RESULTS.md), [DATA.md](docs/DATA.md), [live.md](docs/live.md), and `docs/benchmarks/`.

## License and data

Code and synthetic fixtures (`data/sample_v5/**`) are MIT licensed ([LICENSE](LICENSE)). Historical match records come from Jeff Sackmann / Tennis Abstract (`CC BY-NC-SA 4.0`); upstream bulk GitHub repos went 404 around June 2026, so benchmarks read a local `ARCHIVE01` mirror (not redistributed).

Post-June 2026 aggregates use [TennisMyLife](https://stats.tennismylife.org/tennis-match-database) under its **non-commercial only** (not MIT) terms, and live draws use Wikipedia (`CC BY-SA 4.0`). Raw data and trained weights (`data/models/v5/`) stay out of Git; full terms and attribution live in [DATA_LICENSES.md](DATA_LICENSES.md). The XGBoost benchmark adapts [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch).
