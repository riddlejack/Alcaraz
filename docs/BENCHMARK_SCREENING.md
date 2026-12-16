# Public Model Screening & Code Audit (December 2026)

Companion to [README.md](../README.md) and [V5_DETAILS.md](V5_DETAILS.md). Machine-readable ledger (with pinned commit SHAs): [screened_models_2026_12.json](benchmarks/screened_models_2026_12.json).

*(Scope note: this page is not checked by `make numbers`. Search covered GitHub, arXiv, and OpenAlex through `2026-12-15`. Private or paywalled systems without public benchmarks are out of scope. **Corrections welcome:** every note below is pinned to a specific commit and line range; if we misread your code or you have since fixed an issue, please open an issue or PR and we will update the entry.)*

## Why there are four separate buckets

Season mix alone swings ATP log loss by roughly `0.020` (for example, Alcaraz 5.0 scores `0.5840` in 2020 vs `0.6042` in 2025; Pinnacle scores `0.5747` vs `0.6025`). Because of that, **we never claim a win over an untested model from raw headline numbers alone**:

1. **Paired on identical matches** — the only models we count as directly beaten (see [V5_DETAILS.md](V5_DETAILS.md)).
2. **Screened, not re-run (self-reported, unaligned)** — clean stats-only models whose reported gap to Pinnacle/Betfair on their own window is already wide enough that a paired re-run was skipped.
3. **Excluded on code audit (confirmed leakage)** — repos or papers reporting strong numbers where direct inspection shows target or temporal leakage.
4. **Excluded: odds-input or non-ATP scope** — models that feed bookmaker odds directly as input features (so their raw score tracks the market rather than independent statistics), or evaluate outside ATP tennis.

For scale, **Alcaraz 5.0** (zero odds) posts:
- **2017–2025 (`n = 21,361`):** `0.5922` LL (`Option C`) / `0.5924` (`D−2`) vs Pinnacle `0.5890` (**`+0.0032`** / **`+0.0034`** LL gap; `91.2%` / `90.5%` of Elo→Pinnacle closed).
- **2020–2025 (`n = 13,972`):** `0.5914` LL (`Option C`) / `0.5916` (`D−2`) vs Pinnacle `0.5879` (**`+0.0035`** / **`+0.0037`** LL gap).
- **Jan–Jun 2026 frozen T1 (`n = 1,158` Betfair):** `0.5824` LL / `0.1991` Brier (`v5_d2`) vs Betfair `0.5786` LL / `0.1978` Brier (**`+0.0038`** LL / **`+0.0014`** Brier gap; `v5_optc` is `0.5847` / `0.2003`, `+0.0061` / `+0.0025`).
- **Full-year 2026 frozen (`n = 2,540`):** `0.5963` LL / `0.2054` Brier / `67.7%` acc (`v5_d2`); `0.5977` / `0.2060` / `67.8%` (`v5_optc`).

---

## 1. Already-paired rivals (all unchanged as of `2026-12-15`)

Full paired 95% block-bootstrap deltas for V5 live in [V5_DETAILS.md](V5_DETAILS.md#full-public-model-comparison-table) and [EXTERNAL_2024_2025_RESULTS.md](benchmarks/EXTERNAL_2024_2025_RESULTS.md).

| Repository | Pinned commit | Last push | License | Receipt |
|---|---|---|---:|---|
| [buildoak/tennis-xgboost-autoresearch](https://github.com/buildoak/tennis-xgboost-autoresearch) | `237d1e7ae020` | `2026-03-17` | MIT | [v5_2017_2025.json](benchmarks/v5_2017_2025.json) |
| [hikmatazimzade/tennis-ai](https://github.com/hikmatazimzade/tennis-ai) | `c3606ab9403f` | `2025-07-03` | MIT | [v5_2017_2025.json](benchmarks/v5_2017_2025.json) |
| [yaobviously/tennis_elo](https://github.com/yaobviously/tennis_elo) *(look-ahead removed)* | `3a1a80b0646f` | `2023-08-24` | None | [v5_2017_2025.json](benchmarks/v5_2017_2025.json) |
| [mcekovic/tennis-crystal-ball](https://github.com/mcekovic/tennis-crystal-ball) *(UTS formula)* | `fcda1e607deb` | `2022-02-22` | Apache-2.0 | [v5_2017_2025.json](benchmarks/v5_2017_2025.json) |
| [martiningram/tennis_bayes_point_based](https://github.com/martiningram/tennis_bayes_point_based) | `d57d0a94eda4` | `2020-04-02` | None | [v5_2017_2025.json](benchmarks/v5_2017_2025.json) |
| [Faxulous/tennisgnn_predictions](https://github.com/Faxulous/tennisgnn_predictions) | `6676d7308c5d` | `2025-06-18` | None | [EXTERNAL_2024_2025_RESULTS.json](benchmarks/EXTERNAL_2024_2025_RESULTS.json) |

### Prior upstream lab paired checks (V1-era `full_tier`, not yet re-scored against V5)

In an earlier paired audit (`SOTA01`, independently reconstructed before V5), the older V1-era `full_tier` model (`0.5986` LL on `2017–2024`, ~`0.006` LL weaker than V5) was compared against two additional published systems:

| System | Cohort | Alcaraz (V1-era) minus rival [95% CI] | Note |
|---|---|---:|---|
| Tennis Abstract Elo *(published-method rebuild)* | 18,972 ATP (`2017–2024`) | **−0.0149 [−0.0183, −0.0117]** | Ahead 8/8 seasons; recalibrated rebuild −0.0101 [−0.0124, −0.0078]. Adaptation of formula, not upstream code. |
| [Buhamra & Groll](https://arxiv.org/abs/2502.01613) RF *(clean pre-match Elo)* | 478 ATP majors (`2022`) | **−0.0354 [−0.0640, −0.0157]** | Ahead 4/4 majors (4 event clusters). See leak note below for the paper's published `82.0%`. |

---

## 2. Screened stats-only models — not re-run (self-reported, unaligned)

### 2a. With a reported Pinnacle / Betfair Exchange gap

These are **not** paired comparisons against Alcaraz; each model is shown relative to the closing market on **its own** reported sample.

| Repo / Paper | Commit | License | Model & window | Reported score | Gap to market |
|---|---|---|---|---:|---:|
| [DanielD0304/tennis-market-efficiency](https://github.com/DanielD0304/tennis-market-efficiency) | `57acbf104dc0` | None | All-tier LightGBM, ATP 2020–2026 (`n = 16,494`) | `0.5998` LL | **`+0.0107` LL** vs `0.5891` |
| [francoisguan-code/ATP-Tennis-Match-Prediction](https://github.com/francoisguan-code/ATP-Tennis-Match-Prediction) | `95aa009a9860` | None | LR (best; XGB `0.635`), ATP 2023–2024 (`n = 2,727`) | `0.624` LL / `0.215` Brier | **`+0.031` LL** / **`+0.010` Brier** |
| [Volodymyr4K/market-efficiency-lab](https://github.com/Volodymyr4K/market-efficiency-lab) *(XGB)* | `1901d4b3b1e8` | MIT-badged | All-tier rolling-WF XGB, ATP 2021–Jan 2026 | `0.2099` Brier | **`+0.0079` Brier** vs `0.2020` |
| [Volodymyr4K/market-efficiency-lab](https://github.com/Volodymyr4K/market-efficiency-lab) *(Elo)* | `1901d4b3b1e8` | MIT-badged | All-tier surface Elo, ATP 2010–Jan 2026 | `0.2032` Brier | **`+0.0083` Brier** vs `0.1949` |
| [nickdatak/Tennis-Match-Predictions](https://github.com/nickdatak/Tennis-Match-Predictions) | `3453a1034cf0` | None | Frozen XGBoost, ATP 2023+ (~8k priced) | `0.2162` Brier | **`+0.0125` Brier** vs `0.2037` |
| [Faxulous/intransitive-tennis-gnn](https://github.com/Faxulous/intransitive-tennis-gnn) *(IJF Dec 2026)* | `2574fc2888d3` | MIT | GNN (`arXiv:2510.20454v3`), ATP 500+ (`n = 6,055`) | `0.2115` Brier | **`+0.0168` Brier** vs `0.1947` |

*Notes:*
- `DanielD0304/tennis-market-efficiency` is the strongest clean stats-only newcomer found. Its `docs/BASELINE.md` reports log-loss gaps of `+0.0150` (2020), `+0.0075` (2021), `+0.0130` (2022), `+0.0170` (2023), `+0.0082` (2024), `+0.0091` (2025), and `+0.0071` (2026), and its logistic stack with the market hits `0.5891` (`+0.0000` over the market).
- `Clegg & Cartlidge` (`arXiv:2510.20454v3`, published in *International Journal of Forecasting*, Dec 2026) reports `0.214` Brier vs Pinnacle `0.198` (`+0.016`) pooled across ATP+WTA (`n = 12,052`) in `outputs/performance_summary.tex` Table 4; pooling its three printed men's rows gives `0.2115` vs `0.1947` (`+0.0168`).

### 2b. Without a market baseline (self-reported, unaligned)

| Repository | Commit | License | Window & model | Log loss | Brier | Accuracy |
|---|---|---|---|---:|---:|---:|
| [urwishpatel2003/tennis-engine](https://github.com/urwishpatel2003/tennis-engine) | `410901abb7f0` | Custom | ATP+WTA 2015–2026 (`≥20` prior, `n = 47,492`) | `0.6069` | `0.2104` | `66.2%` |
| [zimbakovtech/TennisPrediction](https://github.com/zimbakovtech/TennisPrediction) | `8888531a936d` | MIT | ATP 2015–2024 (XGBoost) | `0.611` | `0.212` | `65.8%` |
| [lianglonghuang007/tennis-predictor](https://github.com/lianglonghuang007/tennis-predictor) | `4678180e7f56` | None | Jul 2025–Jul 2026 (LightGBM, `n = 2,952`) | `0.615` | `0.214` | `65.9%` |
| [aditya0si/vibe-odds](https://github.com/aditya0si/vibe-odds) *(GBM)* | `de19002066fe` | MIT | ATP 2024–2025 *(served ensemble also adds ~19% market)* | — | `0.2141` | `65.3%` |

### 2c. Case study: why `Advaygupta/Tennis_project` (`0.5810` LL) is a tier-mix effect, not a leak

[Advaygupta/Tennis_project](https://github.com/Advaygupta/Tennis_project) (`4e5c49883749`, `2026-11-24`, no license) reports `0.5810` LL / `0.1989` Brier / `69.05%` acc for V2.1 (equal-weight CatBoost/LightGBM/XGBoost/SGD, 10-day reference-date lag, no betting odds) across `51,666` test matches (`2024-07-08` to `2026-06-01`). **Direct inspection finds no leakage in its 154 audited historical features** (`36,960 / 36,960` sampled values are independently verified within `4.55e-13` inside the repo's own temporal audit).

Instead, its headline `0.5810` is Simpson's paradox from **tier mix**. From its own `validation/paired_evaluation/results/summary.json` and `validation/scoring/historical/results/event_rule_inventory.csv.gz`, only **`9.4%` (`4,876 / 51,666`)** of the test set is ATP main-draw singles (`2,599` A + `1,459` M + `758` G + `60` F); **`46.9%` (`24,227`)** is ITF Futures (`M15`/`M25`), where wider skill mismatches yield much lower log loss:

| Stratum (Advaygupta V2.1) | Code | Matches | Share | Log loss | Brier | Accuracy |
|---|---|---:|---:|---:|---:|---:|
| ITF M25 Futures | `25` | 8,897 | 17.2% | `0.5341` | `0.1788` | `73.25%` |
| ITF M15 Futures | `15` | 15,330 | 29.7% | `0.5663` | `0.1920` | `70.89%` |
| **ITF M15 + M25 pooled** | `15+25` | **24,227** | **46.9%** | **`0.5545`** | **`0.1872`** | **`71.75%`** |
| Challengers | `C` | 20,114 | 38.9% | `0.6034` | `0.2085` | `66.99%` |
| Grand Slams + qual | `G` | 1,429 | 2.8% | `0.5705` | `0.1952` | `68.65%` |
| ATP 250/500 + qual | `A` | 3,677 | 7.1% | `0.6126` | `0.2130` | `65.84%` |
| Tour Finals / Next Gen | `F` | 60 | 0.1% | `0.6264` | `0.2212` | `60.00%` |
| Masters 1000 + qual | `M` | 1,994 | 3.9% | `0.6305` | `0.2211` | `63.34%` |
| **ATP Tour + qual pooled** | `A+M+G+F` | **7,160** | **13.9%** | **`0.6093`** | **`0.2118`** | **`65.66%`** |
| *Headline (all tiers, incl. 104 D + 61 O)* | `ALL` | *51,666* | *100.0%* | *`0.5810`* | *`0.1989`* | *`69.05%`* |

The repo publishes no Pinnacle/Elo baseline and no main-draw-only split (the `7,160` `A+M+G+F` pool still contains `2,284` qualifying rows). For rough scale (unaligned), Alcaraz 5.0 scores `0.5870` (2024, `n = 2,671`), `0.6042` (2025, `n = 2,479`), and `0.5824` (Jan–Jun 2026 `v5_d2`, `n = 1,158`) on ATP main draw.

---

## 3. Excluded on code audit — confirmed leakage

Each entry below records the exact commit, lines, and mechanism observed in source code.

### `levysimon/tennis-elo-project` (`0a054042c496`) — unflipped winner-oriented H2H
- **Claim:** `0.5857` log loss on `2022–2026` (`n = 9,859`, `README.md:55`).
- **Mechanism:**
  1. `scripts/7confrontation.py:82,87-89,105-106` computes two signed head-to-head features strictly from the **winner's** perspective: `(w_wins + 1.0) / (n_total + 2.0) - 0.5` (`h2h_smoothed_diff` and `h2h_surface_smoothed_diff`).
  2. `scripts/8build_dataset.py:62,72,140-169` symmetrizes columns using `PREFIX_PAIRS = [("winner_", "loser_"), ("w_", "l_")]` and `SPECIAL_RECOMPUTED_COLUMNS = {"elo_prob_winner"}`. Neither H2H column matches, so both are copied unmodified into `shared[key] = value` (`L165`) regardless of whether `player1` won or lost.
  3. `scripts/9modeling.py:55-57,100-109` sets `OTHER_LEAKAGE_EXACT_COLS = {'player1_elo_win_prob'}` and leaves both H2H columns out of `drop_cols`, so `select_dtypes` passes both into XGBoost (`L138`).
  4. **Confirmation in-repo:** its own XGBoost gain table (`README.md:109,114`) ranks `h2h_smoothed_diff` **#5 (`41.1` gain)** and `h2h_surface_smoothed_diff` **#10 (`25.9` gain)**.

### `briahnloo/tennis-match-prediction` (`7ad70e482b8e`) — unsorted same-event Elo updates
- **Claim:** `0.5688` log loss / `0.773` ROC-AUC / `69.8%` acc using 9 features (`outputs/leak_free_results.json`; `README.md:9` reports `0.770` AUC for 2-feature rank + Elo logistic regression).
- **Mechanism:** `train_leak_free_model.py:58` executes `matches_df.sort_values('tourney_date')` (pandas's default unstable quicksort, with no `round` or `match_num` tie-breaker) and updates Elo ratings immediately after each row (`lines 125–134`). Because every match in a tournament shares the same `tourney_date`, later-round winners' Elo updates leak into earlier-round predictions of the same event.

### `Aitor-Quint-04/TennisMatrix` (`ce92bcda2624`) — future-year CV and tree-0 target leakage
- **Claim:** `0.224` log loss / `0.964` AUC / `89.0%` acc on 2000–2025 CV, and `0.379` log loss / `0.915` AUC / `82.1%` acc on the 2023–2025 holdout (`0.9878` AUC on 2023 Grand Slams; `README.md:341-345` and `MODEL/model1.ipynb` cells 12–13).
- **Mechanism:**
  1. `MODEL/model1.ipynb` cell 10 performs leave-one-year-out cross-validation (`train_mask = ~val_mask`), training on future seasons to predict earlier ones.
  2. Cells 6–9 set `X = df.drop(columns=["match_result"])` and pass every remaining numeric column straight through (`remainder="passthrough"`). On the chronological 2023–2025 holdout, XGBoost already hits **`valid-auc = 0.894` on boosting iteration 0** (`0.946` after dropping `id` in cell 13), demonstrating a target-leaking feature inside the unpublished ETL CSV.

### `Buhamra & Groll` (`arXiv:2502.01613`, *EJASA* Oct 2025) — end-of-match Elo
- **Claim:** `82.0%` accuracy / `0.151` Brier score on the 2022 men's Grand Slams.
- **Mechanism:** In the upstream `SOTA01` audit (`n = 478` completed 2022 major matches), feeding end-of-match Elo (including the match's own outcome) reproduced `79.0%` acc / `0.147` Brier / `0.4504` LL (`80.8%` / `0.140` with `ranger` leaf size 10), while switching solely to clean pre-match Elo dropped the forest to `70.9%` acc / `0.185` Brier / `0.5520` LL (`+0.1015` LL leak shift).

*(Note: `yaobviously/tennis_elo` had a separate look-ahead bug — standardizing a serve feature using each player's full-career mean and standard deviation — which we patched before running the paired benchmark in Section 1.)*

---

## 4. Excluded: betting-odds inputs or non-ATP scope

Models that ingest bookmaker odds as input features are not statistics-only models (a one-line script returning de-vigged Pinnacle closing odds achieves `0.5890` LL on 2017–2025). None of the audited repos beats the closing market line it feeds in.

| Repo / Paper | Commit | License | Category | Reported score | Note |
|---|---|---|---|---|---|
| [gmalbert/tennis-predictions](https://github.com/gmalbert/tennis-predictions) | `38d59a8fe602` | GPL-3.0 | Opening odds input | `0.6209` LL / `0.2149` Brier (`66.3%`, live CI run `49686919992`, `2025+`, `n = 5,233`) | `mkt_prob_diff` is its #1 RF feature (`9.6%` importance). Its `0.5395` LL / `77.5%` note (`docs/CURRENT_MODEL_BACKTEST_AUDIT_2026.md`) covers 613 completed winner-oriented rows with no odds or pre-match timestamp. Own 2025 all-tier audit: Elo + Bet365 open `0.6283` vs Bet365 open alone `0.6224`. |
| [pietroschiona/trading_alpha_tennis](https://github.com/pietroschiona/trading_alpha_tennis) | `a835aae1e3d0` | Apache-2.0 | Opening odds input | `0.2357` Brier vs `0.2167` market (`1,789` bets) | Post-leak-fix walk-forward (2017–2025, `71%` opening-odds coverage); `+0.0190` Brier worse than market, ROI `−8.05%`. |
| [SandroHub013/UnaBetting](https://github.com/SandroHub013/UnaBetting) | `89197207f86a` | MIT | Closing odds input | `0.6006` LL routed (`0.5818` real-odds subset, `2025+`) | Uses de-vigged closing odds (`B365`/`PS`/`Avg`) as input features; no paired market LL printed; author states disagreements lose to vig ("no predictive edge"). |
| [gianmarcogandini/tennis_prediction](https://github.com/gianmarcogandini/tennis_prediction) | `7372de2513bf` | None | Closing odds input | `0.5885` LL / `0.2024` Brier (`n = 4,146`, Nov 2024–Jul 2026) | Uses closing `tennis-data` odds; **`+0.0003` LL worse** than raw market (`0.5883` / `0.2023`). |
| [marcoreyess22/tennis-ml](https://github.com/marcoreyess22/tennis-ml) | `b17e72dd76de` | Custom | Odds input | `0.606` LL / `0.210` Brier / `67.5%` acc (ATP) | Models market probability + residual. |
| [Ariana-Sauvan/Tennis-Match-Prediction](https://github.com/Ariana-Sauvan/Tennis-Match-Prediction) | `58927646251e` | None | Closing odds input | `~70.7%` acc (`2026`, no LL/Brier) | Uses closing `prob_diff`; ties picking the bookmaker favorite (`70.7%`). |
| [Penn, Michael & Bhatt](https://arxiv.org/abs/2508.15956) | `mpenn114/rss-wimbledon-2025` | None | Past odds graph | `−0.71 pp` acc vs bookmakers (`1,684` Slams, 2024–2025) | Forecasts pre-tournament odds from historical bookmaker odds. |
| [mkosovic1981/beat-elo-tennis-ml](https://github.com/mkosovic1981/beat-elo-tennis-ml) | `7f0c3a83ad7d` | None | Non-ATP league | `0.157` Brier / `76.5%` acc (`~18k` matches) | Recreational Croatian league (Tenis Liga Split), not ATP. |

---

## 5. Other 2025–2026 papers checked

- **Yushkov (`arXiv:2612.08019`, Dec 2026):** Prospective test on Apr–Jun 2026; clean ML rebuild trails the market (`0.229` vs `0.209` Brier).
- **Schwaderer et al. (`arXiv:2607.23509`, Jul 2026):** TDA + graph-theoretic random forest on ATP 2000–2025 (`66.2%` acc / `0.719` AUC).
- **Xie & Muppidi (`arXiv:2609.07617`, Sep 2026):** Live in-play prediction (25%/50%/75% match progress), not pre-match.
- **Asztalos et al. (*Scientific Reports*, May 2026) & Tüű-Szabó & Kóczy (*Fuzzy Optim. Decis. Mak.*, Feb 2025):** Network hierarchy (Elo-level) and Mamdani fuzzy inference (benchmarked only against WElo).
