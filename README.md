# Alcaraz

**State-of-the-art open-source ATP tennis forecasting from public stats alone.**

Alcaraz 5.0 predicts men's singles match winners, best-of-3 props, and match completion risk with no betting odds, injury reports, or scouting notes. Across 21,361 matches (2017–2025), it closes 84–88% of the gap from a well-tuned Elo to Pinnacle (91.2% from the basic Elo in our tables, 90.5% on a strict two-day lag) and beats every public stats-only model we tested, yet still trails the closing line. Trained only on matches through 2025, it picked **367 of 485 Grand Slam match winners (75.7%)** and called all **4 of 4 Grand Slam finals** in 2026.

[Quick start](#quick-start) · [Results](#results) · [2026 test](#frozen-2026-test) · [How it works](#how-it-works) · [Can you bet it?](#can-you-bet-it) · [Film](#explainer-film) · [License](#license-and-data)

![Frozen 2026 Grand Slams scorecard showing Alcaraz 5.0 calling all four finals pre-match and picking match winners across the four majors on pre-2026 weights](docs/assets/alcaraz-2026-slams.svg)

## Quick start

```sh
git clone https://github.com/riddlejack/Alcaraz.git && cd Alcaraz
make setup   # requires uv 0.11.21 or newer (uv self update); first run downloads Python + pinned wheels (for Python 3.12: export UV_PYTHON=3.12 first)
uv run alcaraz predict "Player A" "Player B" --surface hard --demo
```

*Once `make setup` finishes, the demo prediction runs offline in seconds on the bundled synthetic fixture (`data/sample_v5/`).*

**Keep the model updated.** Without new results it loses about 0.015 log loss within a season. The download was trained through 15 December 2026, so don't score it on earlier seasons.

**Using real players offline:** Trained weights stay out of Git, and a compact (`~7 MB`), pickle-free Alcaraz 5.0 bundle (`models-v5-2026-12-15-r3`, pure-JSON HGB, zero `.joblib`, cutoff `2026-12-15`, player summaries with no match records) is published separately on [GitHub Releases](https://github.com/riddlejack/Alcaraz/releases/tag/models-v5-2026-12-15-r3) under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (non-commercial use only). Pull and verify it in one command with `uv run alcaraz pull-weights`, step it forward later with `alcaraz update-v5`, or train from scratch with `alcaraz train-v5`.

## What you can do with it

- **Predict matches:** Win probabilities, implied fair odds, and top drivers with fuzzy name lookup (`--surface`, `--best-of`, `--indoor`/`--outdoor`, `--tournament`, `--date`, `--json`, `--file matches.csv`). `--tournament` sets the surface and format of a tour event; for one it doesn't know, add `--surface`.
- **Score BO3 props:** Separate calibrated head for tiebreaks (`≥1 TB`), expected total games, and Over `21.5` / `22.5` / `23.5` (omitted on BO5).
- **Estimate completion risk:** Separate head for aggregate match-level completion risk before and after Set 1, never per-player retirement probabilities or injury badges.

```sh
# Option A: download and verify the prebuilt bundle (~7 MB, pickle-free, CC BY-NC-SA 4.0)
uv run alcaraz pull-weights
uv run alcaraz predict "Alcaraz" "Sinner" --surface clay --best-of 5 --json

# Optional: step a local bundle forward using your own Sackmann-layout CSVs (no retraining)
uv run alcaraz update-v5 --matches /path/to/atp_matches_2027.csv --rankings /path/to/atp_rankings_current.csv

# Option B: train locally from your own Sackmann-layout archive
uv run alcaraz train-v5 --archive /path/to/archive.tar.gz --output data/models/v5 --max-year 2025 --cutoff-date 2025-12-30
```

Run Python snippets inside the managed environment (`uv run python`):

```python
import tennislab

pred = tennislab.predict_match("Player A", "Player B", surface="hard", demo=True)
print(pred.moneyline, pred.props_bo3, pred.completion_risk.to_dict())
```

Requires [`uv`](https://docs.astral.sh/uv/) and Python `>=3.12,<3.15` (`.python-version` pins `3.14.6`; `export UV_PYTHON=3.12` to use Python `3.12`). `xgboost` is kept behind the optional `legacy` extra (`uv sync --locked --extra legacy`) so default installs stay compact. Run `make reproduce-v5` for a synthetic end-to-end check (`~5s`), or `make check` for lint, 1,023 tests, `make numbers`, and all four reproduction suites. For manual checksum install commands see [docs/MODEL_RELEASE.md](docs/MODEL_RELEASE.md); for the legacy V1/V2 live workflow see [docs/live.md](docs/live.md).

## Results

Lower log loss is better (a coin flip is 0.693). All intervals are 95% 8-week block bootstrap on strictly `<= 2025` data; V5 `Option C` still trails Pinnacle by +0.0032 [+0.0015, +0.0048].

![Vertical waterfall showing ATP log loss dropping from Elo to Alcaraz 5.0 and closing the gap to Pinnacle](docs/assets/alcaraz-climb.svg)

Every rung above uses a strict two-day lag (`D−2`) except `Option C` (earlier completed rounds from the same tournament) and Pinnacle. On `D−2` parity, V5 ties V4 within noise (+0.0000 [−0.0002, +0.0003]) while replacing annual tuning selection with one frozen spec per family; `Option C` moves −0.0003 [−0.0009, +0.0004] vs V5 `D−2` (95% CI spans zero on the `match_date` panel). Full Markdown tables, five-decimal splits, same-data ablations, and V1–V4 history live in [docs/V5_DETAILS.md](docs/V5_DETAILS.md) and [v5_2017_2025.json](docs/benchmarks/v5_2017_2025.json).

![Unified comparison of Alcaraz 5.0 against 29 audited public ATP tennis models showing paired as-released head-to-head runs and unaligned log-loss and Brier gaps to closing markets](docs/assets/alcaraz-models.svg)

Across 29 external repositories and papers audited through December 2026, paired head-to-head runs put Alcaraz 5.0 ahead of every public stats-only model we could score on the same matches (`tennis_elo` leak-fixed −0.0118, BuildOak −0.0121 as published and about −0.0047 like for like, `tennis-ai` as shipped −0.0128 / walk-forward −0.0160, plus derived 2024–2025 contrasts on 5,270 matches vs [UTS](https://github.com/mcekovic/tennis-crystal-ball) −0.0336 and [Ingram](https://github.com/martiningram/tennis_bayes_point_based) −0.0531). The closest public rival we have found, [umbertolonardo/tennis-prediction-model](https://github.com/umbertolonardo/tennis-prediction-model), is about 0.003 to 0.0035 log loss behind. Screened self-reported models are kept strictly separate on their own market windows (*unaligned — not paired wins*); exact commit SHAs, leak teardowns, Advaygupta's tier-mix breakdown, and odds-input exclusions live in [docs/BENCHMARK_SCREENING.md](docs/BENCHMARK_SCREENING.md) and [screened_models_2026_12.json](docs/benchmarks/screened_models_2026_12.json).

On 2022–2025 out-of-sample tests, the decoupled BO3 props head scores 0.6446 on `≥1 TB` vs 0.6663 base rate (4.98 MAE, 8,488 matches, [receipt](docs/benchmarks/v5_props_2022_2025.json)), and `I20` completion risk reaches 0.607 match-level AUC overall / 0.580 ATP Tour (54,017 matches, [receipt](docs/benchmarks/v5_hazard_2022_2025.json)).

## Frozen 2026 test

After tagging `v5.0.0-prefreeze` ([`6df41b3`](https://github.com/riddlejack/Alcaraz/commit/6df41b39b160a14834a1437b98ed34984349629d)), V5 ran once on ATP 2026 using `Option C` weights trained through `2025-12-30` and zero retuning. This test is **retrospective** (frozen before scoring, not prospective): matches had already finished, Jan–Aug files sat on local disk during development, and only Aug–Nov results arrived after the freeze. Across all 58 completed 2026 tour finals it picked 38 winners (basic Elo: 41).

![Frozen one-shot 2026 ATP evaluation showing log loss across Tranche 1, Tranche 2A, Tranche 2B, and full year](docs/assets/alcaraz-2026.svg)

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
- **Taxes stack on hold:** Illinois's 4.95% gross-winnings tax plus the 2026 federal 90% loss cap (at a 24% federal bracket) adds 3.68% drag (itemizing) or 14.48% (standard deduction) on a fair even bet.

## Explainer film

https://github.com/user-attachments/assets/1095693a-0755-4327-9e9c-451894451475

*Ten-minute walkthrough of how Alcaraz was built and why public stats fall short of closing lines. Covers the earlier V2 release on 2017–2024 (18,882 matches: Elo 0.624, V2 0.594, Pinnacle 0.587); the figures above reflect V5.*

## Docs and layout

Alcaraz 5.0 covers ATP men's singles only (75k lines of Python; see [CONTRIBUTING.md](CONTRIBUTING.md)).

- **`src/`:** Engine, Kalman V1–V2.5, V3–V5 modules, live updater, and `alcaraz` / `tennislab` CLI.
- **`configs/`, `data/`:** Configs, synthetic fixtures (`data/sample_v5/`), and registries (`data/registries/`); local weights stay in `data/models/`.
- **`tests/`, `tools/`:** 1,023 offline and planted-leak tests, deterministic SVG figure renderers, and `make numbers`.
- **`docs/`:** [V5_DETAILS.md](docs/V5_DETAILS.md), [2026_EVALUATION.md](docs/2026_EVALUATION.md), [BENCHMARK_SCREENING.md](docs/BENCHMARK_SCREENING.md), [MARKET_EFFICIENCY.md](docs/MARKET_EFFICIENCY.md), [METHODS.md](docs/METHODS.md), [RESULTS.md](docs/RESULTS.md), [DATA.md](docs/DATA.md), [live.md](docs/live.md), and `docs/benchmarks/`.

## License and data

Code and synthetic fixtures (`data/sample_v5/**`) are MIT licensed ([LICENSE](LICENSE)). Historical match records come from Jeff Sackmann / Tennis Abstract (`CC BY-NC-SA 4.0`); upstream bulk GitHub repos went 404 around June 2026, so benchmarks read a local `ARCHIVE01` mirror (not redistributed).

Post-June 2026 benchmark aggregates in `blind_2026_v5.json` use [TennisMyLife](https://stats.tennismylife.org/tennis-match-database) under its **non-commercial only** (not MIT) terms. The published `models-v5-2026-12-15-r3` bundle (`data/models/v5/`, kept out of Git; **zero** TennisMyLife rows) is released under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (non-commercial use only) from `ARCHIVE01` (`2a1ef3a848210f1067657e3399980365d734f8134463ab4114b67ef8c3d47bb4`), Tennis Abstract (`2026-09-14`–`2026-09-16` and `2026-12-16`–`2026-12-17` UTC), and Wikipedia Challenger tier labels (`CC BY-SA 4.0`; revs `1389758965`, `1392058429`); the optional live updater also reads Wikipedia draws. It carries learned weights, one row of rounded summaries per player (or per player and surface, or player and event), and basic player bios/IDs only — no match rows, match dates, scores, boxscores, or head-to-head table. Full terms and attribution live in [DATA_LICENSES.md](DATA_LICENSES.md) and [docs/MODEL_RELEASE.md](docs/MODEL_RELEASE.md). The XGBoost benchmark adapts [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch).
