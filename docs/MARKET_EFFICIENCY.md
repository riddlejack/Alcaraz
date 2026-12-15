# What happens when you try to bet it?

*Clean-source research summary of public-data market efficiency, secondary markets,
settlement rules, and retail tax friction. **Not legal, financial, or tax advice.***

Alcaraz is a research model built from public match statistics alone. Across
2017–2025, it closes roughly nine-tenths of the log-loss gap between Elo and
Pinnacle closing prices — and beats every open-source model we tested. After
reaching that benchmark, we systematically tested whether any remaining signal
translates into a defensible, retail-executable betting edge across:

1. **ATP main-tour pre-match moneylines**
2. **ATP Challenger & qualifying moneylines** (with `Option C` same-event precedence)
3. **Best-of-3 props** (tiebreak-in-match and total games over/under)
4. **Retirement-hazard settlement rules** (one-sided voids and 1-set vs 1-ball splits)
5. **Between-set live overreaction** (first-set upsets and deciding-set comebacks)

**Bottom line:** Every single betting hypothesis failed its pre-registered stop
gate. The three useful modeling upgrades (`3fam_OptionC_K25`, the calibrated BO3
props head, and the aggregate-only `I20` completion-risk head) were kept for
Alcaraz 5.0 strictly as **open-science forecasting outputs**, not trading signals.

*(Source boundary & verification status: this page is **not** checked by `make numbers`. Figures linked to `docs/benchmarks/*.json` are committed, receipted repo outputs from `ARCHIVE01` and `tennis-data` Pinnacle references; house rules, statutory tax arithmetic, and academic citations reflect primary public sources; and items marked **internal lab note** summarize findings from separate offline Sprint 4–5 research reports whose raw inputs or per-match logs are not committed here. Raw exchange-level empirical rows and figures from Kalshi, Novig, or Polymarket are intentionally omitted pending data-terms review.)*

---

## Terminology: overround vs one-way hold

Two pricing numbers are frequently conflated in sports-betting write-ups:

- **Two-way overround ($V$):** $(1/O_A + 1/O_B) - 1$. A standard `-110 / -110`
  line ($O = 1.9091$) has $V = 4.76\%$; retail tiebreak props commonly sit at
  $V = 5\%\text{–}8\%$.
- **One-way hold / ROI drag ($h$):** $1 - p \cdot O = V / (1 + V)$ under symmetric
  proportional markup. A `-110 / -110` line has $h = 4.55\%$ (not $2.27\%$); a
  $5\%\text{–}8\%$ overround implies $h = 4.76\%\text{–}7.41\%$ ROI drag before tax.
  Half the overround ($V/2$) is comparable only to a *probability-point* edge near
  $p = 0.50$, not to ROI.

---

## 1. ATP main-tour pre-match moneylines

- **The remaining gap is an information boundary, not a tree-depth problem.**
  Moving from Alcaraz V2 (`0.5961`) to Alcaraz 4.0 (`0.5924`) closed more than half
  of the remaining gap to Pinnacle (`0.5890`) on `21,361` priced ATP matches
  (`2017–2025`), leaving a `+0.0034` deficit. Alcaraz 5.0 matches V4 on exact
  `D−2` parity (`0.5924`, `+0.0034` vs Pinnacle) with a frozen single-candidate
  spec, and adding `Option C` same-event precedence nudges log loss to `0.5922`
  (`+0.0032` `[+0.0015, +0.0048]` 8-week block bootstrap vs Pinnacle; see
  [v5_2017_2025.json](benchmarks/v5_2017_2025.json)).
- **Combining with closing prices did not beat calibrated Pinnacle alone**, and
  subgroup betting rules and outside signals (including Wikipedia pageview
  popularity) produced no reliable profit.
- **What the market knows that box scores do not:** A blind audit (hidden odds and
  outcomes) of the `96` largest V2-vs-market disagreements (`>20` percentage-point
  gap, `2017–2025`) found roughly one-third (`31 / 96`) had public pre-match injury
  or long-layoff news against the model's favored player — for example, Juan Martín
  del Potro's 2022 Buenos Aires farewell after four knee surgeries and a 965-day
  layoff (Pinnacle `35%`, V2 `72%`, lost in straight sets).

---

## 2. Challengers & qualifying (`Option C` same-event precedence)

- **Why it looked tempting:** Lower-tier events have less media coverage, thinner
  liquidity, and measurable gains from reading qualifying and earlier-round matches
  played earlier in the same tournament (`Option C` same-event precedence improved
  quote-clock log loss consistently over its exact frozen-clock twin across both
  historical ATP Tour and `2021–2024` Challengers; *internal Sprint 3 lab note*).
- **Why it stopped as a betting strategy (*internal Sprint 4 lab note; no exchange-level figures or raw pulls committed*):** Even though `Option C` replicated as a
  genuine sports-forecasting upgrade, an internal pre-registered market test against
  same-day and closing Challenger/qualifying prices triggered its
  `KILL` gate: raw box-score probabilities still trailed same-day and closing
  prices, a fixed market-anchored blend missed statistical significance against
  same-day prices and worsened mean-squared error versus closing prices (due to
  systematic favorite shortening and slight under-confidence on thin-history
  matches), and noisy paper ROI intervals crossed zero *before* accounting for wide
  Challenger bid-ask spreads, thin order-book depth, and fees.
- **Operational data barrier:** Live two-sided serve-point feeds (`svpt`, `1stWon`,
  `2ndWon`, `minutes`) have no free, commercially-permissive API. Published retail
  tiers for commercial live-stats APIs typically run roughly `$100–$150/month`
  (`$1,200–$1,800/year`, *internal Dec 2026 vendor-survey lab note*), which swamps a
  small retail bankroll on fixed cost alone before a single wager is placed.

---

## 3. Best-of-3 props: tiebreaks and total games

In Alcaraz 5.0, the separate BO3 props head (`PLATT(GH_FULL)` + `Option C`,
`src/tennislab/alltier/props_v5.py`) integrates Kalman V2.5 serve/return point
posteriors over a `141×141` exact BO3 Markov grid (matching
`pointmodel.match_win_prob` to `~10^-15`) using 5×5 Gauss-Hermite quadrature, then
applies Platt calibration (plus linear calibration for expected total games).

- **Big gain over naive baselines, zero gain over a venue-aware serve/return baseline:**
  In Alcaraz 5.0's own `<= 2025` OOS benchmark (`8,488` completed ATP Tour BO3
  matches, `2022–2025`, trained `2017–2021`, `38.4%` tiebreak rate;
  [v5_props_2022_2025.json](benchmarks/v5_props_2022_2025.json)),
  `PLATT(GH_FULL) + Option C` scores `0.64457` on BO3 tiebreak-in-match (improving
  `-0.405 mnats` over `D−2` Platt `0.64497`, `t = +2.40`), `0.67185` on `O21.5`,
  `0.67975` on `O22.5`, `0.66884` on `O23.5`, and `4.979` MAE on expected total
  games (mean `23.67` vs actual `23.57`). In Sprint 5's Pinnacle-matched BO3
  ablation (*internal Sprint 5 lab note, unreceipted in this repo*; `8,394`
  non-Fast4 matches / `8,120` Pinnacle-matched), `PLATT(GH_FULL)` (`0.64501`)
  markedly outperformed a serve-blind win-probability + surface baseline (`0.65999`)
  by `+14.99 mnats`, **yet** once compared against a stripped-down
  venue-and-indoor-aware serve/return Kalman (no indoor player offset, no
  Clay-to-Grass prior, no layoff rust), `K25 + Pinnacle` scored `-0.22 mnats`
  `[-0.54, +0.11]` and adding `Option C` scored `+0.04 mnats` `[-0.33, +0.41]`
  (top-10% realized edge `+0.11 pp [-2.99, +3.20]`; simulated ROI at `6%` overround /
  `5.66%` hold: `-6.6% [-13.6%, +0.4%]`).
- **Same-event court pace (`I11`) failed and was omitted:** Adding empirical-Bayes
  serve-point residuals from strictly prior rounds of the same tournament was
  null-to-negative (`-0.37 mnats` physics / `-1.37 mnats` regression on BO3
  tiebreak-in-match) and is intentionally excluded from Alcaraz 5.0.
- **Retail hold:** Standalone tiebreak-in-match props sit predominantly on
  recreational sportsbooks at `5%–8%` overround (`4.76%–7.41%` one-way hold),
  before tax and account limiting. *(Note: historical real-book prop closing odds
  were not available on disk, so this finding rests on synthetic-vig comparisons
  against calibrated public baselines rather than direct historical prop-odds
  execution.)*

---

## 4. Retirement hazard (`I20`) and settlement-rule math

Alcaraz 5.0 includes a strictly causal, expanding walk-forward L2 logistic
retirement-hazard model (`I20`, trained on ATP Tour, Challenger, and qualifying
matches with Futures and `PLAYED_UNSPLIT` excluded). On `2022–2025` OOS
([v5_hazard_2022_2025.json](benchmarks/v5_hazard_2022_2025.json), `108,034`
player-sides / `54,017` matches), internal side-level AUC is `0.6427` overall
(`-2.53 mnats` vs base rate, `t = +6.87`, calibration slope `0.954`) and `0.6402`
on ATP Tour (slope `1.007`); aggregate match-level AUC (the quantity exposed in
public output) is `0.6065` overall (`-2.87 mnats`, calibration slope `0.881`)
and `0.5796` on ATP Tour (`-1.15 mnats`, calibration slope `0.748`).

### Published settlement rules differ materially (Illinois check, Dec 2026)

Direct inspection of official published Illinois house rules shows three distinct
pre-match moneyline retirement regimes (note that generic web summaries often
misstate these):

| Rule family | Example venues (published IL rules) | Pre-match moneyline treatment on retirement |
|---|---|---|
| **One-sided void / cancel** | FanDuel IL (eff. 2026-10-07), BetMGM IL (live 2026-12-14) | Retiring player's wager is voided/cancelled at any point after match start; advancing player wins *(BetMGM cancels all on disqualification)* |
| **1-set completed** | DraftKings IL, Caesars IL, BetRivers IL, Circa Sports IL *(pre-match)* | Void if `< 1` full set completed; advancing player wins once Set 1 finishes *(Circa IL in-game ML requires full match completion; pre-match totals stand after 1 set)* |
| **1-ball / 1-point** | Standard US event-contract exchanges (e.g., 1-point / 1-serve) | Advancing player wins once the first point/serve is played; pre-match walkovers settle under each venue's walkover rule |

### Why the structural EV still fails

1. **Realized retirement rates are far below break-even holds:**
   Across `2015–2025` ATP matches (`126,270` started matches, `4,205`
   retirements in `v5_hazard_2022_2025.json`), historical match retirement rates
   are `2.69%` (Tour BO3; **`18.4%`** before Set 1 ends), `3.57%` (Tour BO5;
   `6.6%` before Set 1 ends), `3.61%` (Challenger; `16.7%` before Set 1), and
   `3.25%` (qualifying; `19.5%` before Set 1). Under the walk-forward logistic
   model on ATP Tour (`2022–2025` OOS, *internal Sprint 5 lab note*), **zero** player-sides
   reached `10%` predicted retirement probability (maximum `7.18%`, only
   `13.8/yr` at `>= 5%`).
2. **Closed-form break-even retirement probability ($r_A^*$) is much higher:**
   For an unhedged one-sided-void bet with fair win probability $p_A$ and decimal
   odds $O_A$, expected value is $\text{EV} = p_A O_A - 1 + r_A$, so break-even
   requires $r_A^* = 1 - p_A O_A$ (the full one-way hold):
   - Even match (`50/50`) at `-110`: **$4.55\%$** pre-tax (**$8.81\%$** after-tax,
     casual itemizer; see Section 6).
   - Favorite (`0.80`) at `-450`: **$2.22\%$** pre-tax (**$3.90\%$** after-tax).
   - Underdog (`0.35`) at `+170`: **$5.50\%$** pre-tax (**$11.08\%$** after-tax).
   - Hedged two-sided middle (`FD IL + BetMGM IL` at `-110 / -110`, $V = 4.76\%$):
     requires combined match retirement rate **$R^* = 9.09\%$** pre-tax
     (**$17.62\%$** after-tax).
   - Pure `1-set` vs `1-ball` cross-venue middles lose `81.6%` of BO3 retirements
     because only `18.4%` happen before Set 1 finishes, pushing break-even above
     `13%–26%` even at minimal friction (plus reverse-middle risk if the other
     player retires in Set 1).
3. **Favorite/underdog inversion (*internal Sprint 5 lab note*):** On ATP Tour (`2015–2025`, Pinnacle odds), heavy
   favorites ($q \ge 0.75$) retire at roughly **half** the rate of heavy underdogs
   ($q < 0.25$): **`0.89%`** vs **`1.77%`**. Where holds are lowest (favorites),
   retirements are rarest; where retirements are more common (underdogs), holds are
   widest.
4. **Even recent retirements stay low (*internal Sprint 5 lab note*):** Across all tiers (`2022–2025` OOS),
   players returning within `<= 7` days of a prior retirement retired again in only
   `3.16%` of matches (`16 / 507`; Tour only `3.46%`). Heavy recent court time
   (`>= 600` minutes in 7 days) retired in `2.50%`.
5. **Why Alcaraz 5.0 hides per-player scores:** In public CLI and API output, the
   `I20` head prints **only** the aggregate match-level completion risk
   ($1 - (1 - r_A)(1 - r_B)$), its estimated before-Set-1 / after-Set-1 split, and
   the settlement-rule note — never per-player retirement probabilities or badges —
   to avoid public injury speculation against individual athletes.

---

## 5. Between-set live updating and published literature

A common retail claim is that live markets "overreact" when a pre-match favorite
drops Set 1. Testing `20,189` completed ATP Tour BO3 matches (`2015–2025`,
Pinnacle pre-match odds; *internal Sprint 5 lab note*) shows the opposite relative to a naive i.i.d. Markov
model:

- **Losing Set 1 carries genuine diagnostic information** beyond pre-match odds
  (matchup, day-of-match form, subtle physical issues, or surface speed). A naive
  i.i.d. set-win Markov model *overprices* the Set-1 loser's comeback odds by
  **`4.1–7.8 pp`** across five of six favorite probability bins (e.g., `0.50–0.60`:
  `24.2%` actual vs `28.7%` i.i.d.; `0.70–0.80`: `39.5%` vs `44.8%`; `0.80–0.85`:
  `46.0%` vs `53.7%`; `0.90+`: `63.9%` vs `70.0%`).
- **Set-1 margin is non-monotone:** For favorites ($q \ge 0.65$, `n = 3,053`), the
  shortfall vs naive i.i.d. was `-2.08 pp` after losing a `6–7` tiebreak,
  `-3.97 pp` after losing by one break, `-7.48 pp` after losing by two breaks, and
  `-3.53 pp` after a `1–6` or `0–6` blowout (`n = 168`).
- **Published literature & statistical power:**
  - **Easton & Uylangco (2010, *Int. J. Forecasting*)** documented high in-play
    efficiency in tennis exchange markets.
  - **Brown (2014, *Economic Journal*)** found `~5.3%` cross-market discrepancies
    between Betfair win and set-score markets during 2011–2012 Wimbledon, not a
    persistent generic Set-1 overreaction edge.
  - **Bizzozero, Flepp & Franck (2018, *JEBO*, *"The effect of fast trading on price discovery and efficiency: Evidence from a betting exchange"*)** showed that fast/courtside
    traders accelerate live price discovery on Betfair — creating severe adverse selection
    during the 90–120s set break (e.g., medical timeouts visible courtside before
    public feeds).
  - **Power reality:** At `80%` power (one-sided $\alpha = 0.05$, normal approximation
    $N \approx (z_{0.95} + z_{0.80})^2 \sigma^2 / \mu^2 = 6.183\,\sigma^2 / \mu^2$),
    assuming per-unit-bet standard deviation $\sigma \approx 1.00\text{–}1.36$ across
    typical favorite-down-Set-1 decimal odds (`~2.0–3.0`), verifying a `+3%` net ROI
    requires `~6,870–12,760` bets and verifying `+1%` requires `~61,850–114,870` bets
    (for $\sigma = 1.0$, `~6,870` to `~61,850` bets) — multiple years to decades of ATP
    Tour Set-1 upsets.

---

## 6. Retail tax friction (Illinois + 2026 U.S. federal rules)

Even a small *pre-tax* edge on a regulated U.S. sportsbook is easily destroyed by
how casual gambling income is taxed *(illustrative arithmetic assuming a 24%
federal marginal rate and Illinois's flat 4.95% rate; verify with a CPA)*:

1. **Illinois flat 4.95% tax on gross sportsbook winnings (casual bettors):**
   Form IL-1040 begins from federal AGI and does not allow an itemized Schedule A
   deduction for gambling losses. On a fair `50/50` `$1` bet, Illinois takes
   **`2.475%`** of stake even at `0%` vig. *(A qualifying Schedule C professional
   gambler deducts losses prior to federal AGI, so Illinois taxes net income
   instead — still subject to the federal cap below.)*
2. **2026 federal 90% gambling-loss cap (IRC §165(d), effective Jan 1, 2026):**
   Itemizing casual bettors may deduct at most $\min(0.90 \times L, W)$ of losses;
   standard-deduction filers deduct `0%`. At a 24% federal bracket on a fair
   `50/50` bet, the 90% cap adds **`1.200%`** of stake in extra tax (`12.00%` for
   standard-deduction filers).
3. **Combined drag on a fair `50/50` sportsbook wager (on top of book hold):**
   - Casual itemizer: **`+3.68%`** (`2.475%` IL + `1.200%` federal)
   - Casual standard deduction: **`+14.48%`**
   - Schedule C professional (illustrative): **`~+2.15%`** (before self-employment
     qualification hurdles)

CFTC-regulated event contracts are frequently analyzed differently (e.g., capital
asset / net gain treatment, pending formal IRS guidance), **but** recreational
tiebreak props and one-sided retirement-void moneylines live strictly on
state-licensed sportsbooks where gambling-loss rules apply.

---

## What remains untested

"Closed at `$0` for retail execution" is narrower than "mathematically impossible
everywhere." Four specific edges were not directly tested with historical execution
data:

1. Direct historical sportsbook closing lines for Tiebreak Yes/No and BO3 totals
   (not present on disk).
2. Best-of-5 Grand Slam totals (Stone A evaluated ATP BO3 only).
3. Timestamped same-day live injury news (e.g., doubles withdrawals or medical
   timeouts — tiny annual volume and rapid account limiting).
4. Resting-maker flow and intra-game micro-markets with institutional data access.
