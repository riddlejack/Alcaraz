# Data: what exists, what qualified, what the model used

Acquisition, qualification, and model integration are separate events. A downloaded file
is not automatically usable; a qualified source is not automatically part of a run; and
a commit date does not imply that a model consumed every result through that date.

## Actual model horizons

| Benchmark / accepted run | Source use | Configured horizon | Target/evaluation horizon |
|---|---|---|---|
| ATP Alcaraz 5.0 release bundle (`models-v5-2026-12-15-r3`) | `ARCHIVE01` (`1991`–`2026-06-07`) + Tennis Abstract 2026 (`2026-06-08`–`2026-12-15` cutoff; zero TennisMyLife rows) + `2026-09-14`/`2026-12-14` official ranking snapshots + deterministic 52-week ATP-rulebook-reconstructed ranking points (`2026-06-15`–`2026-12-14`, tagged `atp_rulebook_52wk_reconstructed`, using Wikipedia `CC BY-SA 4.0` Challenger tier labels). All 15 verified duplicate Sackmann player IDs plus 2 era-split overrides (`2020+`) unified (`118808 → 209226`, `103031 → 211655`); exact-integer `tourney.cgi` solver fills missing US Open and June–August Futures serve stats | All-tier replay 1991–2026 through `cutoff_date=2026-12-15` (rolling 8/12/16-season fits; `clear_stale_rank_pts=True`, `allow_partial_df=True`) | Offline inference only (not a benchmark run; includes all completed 2026 Tour events through Next Gen Finals `2026-12-09`, `6/6` `2026-12-07` Challengers, and `9/10` `2026-12-07` ITF Futures posted upstream; `2026-12-14`-week events remain in progress and release after `2026-12-21` under the `+7d` lower-tier clock) |
| ATP Alcaraz 5.0 (`v5_2017_2025.json`, `blind_2026_v5.json`) | Hash-pinned local Sackmann `ARCHIVE01` mirror (`<= 2025` training + Jan–Jun 2026 Tranche 1), local `tennis-data` closing odds (workbook through `2026-08-03`), and local non-commercial `TennisMyLife` CSVs (Jun–Nov 2026 Tranche 2; no ITF Futures after `2026-06-01`; TML dates are **not** an unconditional availability upper bound — see below, with `±1–2` day clock uncertainty on T2B) | All-tier replay 1991–2025; rolling 8/12/16-season fits; trailing 3-season slope calibration; **strictly `<= 2025` training** (zero retuning on 2026; 2026 `v5_d2` evaluates the frozen `Option C`-trained bundle with `enable_precedence=False`) | 2017–2025 primary priced ATP (`21,361` matches); 2015–2016 exploratory window (overlaps `Option C` development; not a clean V5 holdout — see [V5_DETAILS.md](V5_DETAILS.md)); 2022–2025 forward holdout; plus frozen one-shot retrospective out-of-time 2026 check after `v5.0.0-prefreeze` (`6df41b3`, tag commits to code/configs only, not the 13 gitignored bundle hashes recorded in `blind_2026_v5.json`): `1,158` Betfair / `1,252` Market Avg in Jan–Jun and `2,540` completed standard matches full-year |
| ATP Alcaraz 4.0 (`v4_2017_2025.json`, `blind_2026.json`) | Same `ARCHIVE01` 1991–2025 mirror (`<= 2025` training) + one-shot frozen blind check on Jan–Jun 2026 | Replay 1991–2025; `D−2` causal cutoff | 2017–2025 (`21,361` matches) + frozen blind Jan–Jun 2026 (`1,158` Betfair Exchange / `1,252` Market Avg) |
| ATP TIER01 attempt 002 (V1 legacy) | Hash-pinned Sackmann mirror and local tennis-data annual workbooks, with a 2024 Wikipedia bridge; lower-tier history for `full_tier` | Tour panel 2005–2024; feature history floor 2011; rankings from 2000 | 2017–2024; 18,972 all targets, 18,882 matched priced targets |
| WTA02 attempt 002 | Hash-pinned Sackmann mirror, 2025–2026 tennis-data workbooks, and 2026 Wikipedia bridge files | Panel 2007–2026; feature history floor 2011; serve-count history from 2016; rankings from 2000 | 2025–2026; 4,296 all targets, 2,344 matched priced targets |

The exact legacy chain configurations are `configs/chains/atp_tier01_2017_2024.json` and
`configs/chains/wta02_2025_2026.json`; V3, V4, and V5 specifications live under
`configs/v3/`, `configs/v4/`, and `configs/v5/`. The WTA02 2025–2026 target window is
exposed development data and carries known date/overlap defects.

Sports rungs do not use price as a predictor, but their historical population is
market-source-aligned. WTA preparation iterates matched market rows; ATP begins from
market/common-panel candidates. Primary priced-cohort results therefore do not by
themselves establish performance on the broader universe of unpriced result rows.

## Source status matrix

| Source | Acquired or observed | Qualification | Integrated into retrospective runs |
|---|---|---|---|
| Jeff Sackmann archive mirror (`ARCHIVE01`: `tennis_atp`, `tennis_wta`, rankings, players) | Frozen tar and manifest hashes retained in `data/manifests/ARCHIVE01.json`. **Note:** the canonical upstream GitHub repos (`tennis_atp`, `tennis_wta`, `tennis_slam_pointbypoint`) returned HTTP 404 starting around June 2026; `tennis_MatchChartingProject` remained public | Primary historical source with per-field limitations (see `PLAYED_UNSPLIT` sentinel below for unsplit Futures scores) | Yes. V2–V5 read men's tour, qualifying/Challenger, and Futures files from 1991. V5 enforces `allow_post_2025=False` by default so 2026 members and `atp_rankings_current.csv` are never opened during `<= 2025` training or benchmarking |
| tennis-data.co.uk annual workbooks | Versioned local workbooks and hashes | Results/date fields used under recorded semantics; prices are closing-like with unknown quote time (in early 2026, Betfair Exchange replaced Pinnacle); no redistribution right | Yes, as a local join and market reference only (never tracked in Git) |
| Wikipedia draw/calendar pages | Receipted parsed bridge files and live `replay_live_v3` updater (`draw_scope="main"\|"qualifying"`) | Results-only (`CC BY-SA 4.0`); dates are event anchors or completion bounds, not match-end clocks | Yes, in historical bridge paths and the optional live updater |
| Match Charting Project | Retained charting evidence | Charter-asserted dates and partial serve counts; selective coverage | Corroboration/audit only, not a model trunk source |
| Tennis Abstract player data (`tennisabstract.com`) | Legacy `/jsmatches/<Slug>.js` stopped updating after `2024-10-06`. Live updater and post-June 2026 refresh use `/cgi-bin/player-classic.cgi?p=<Slug>` (plus `/cgi-bin/tourney.cgi` for incomplete draw/stat tables and the `2026-12-14` ranking snapshot), subject to `CC BY-NC-SA 4.0` and site terms (see `DATA_LICENSES.md`) | Integer two-sided 18-field serve/return blocks validated mathematically (`parse_matchmx`); payload dates are event anchors, not match-end clocks; polite `>= 3.5s` pacing and fail-closed backoff required. Where `player-classic.cgi` rows omit serve counts (e.g., 2026 US Open and June–August Futures), the exact-integer `tourney.cgi` solver recovers unique integer counts; non-unique double faults remain blank rather than imputed | No accepted `<= 2025` retrospective benchmark run uses this collection; it feeds the optional local live updater and the post-`2026-06-07` portion of the `models-v5-2026-12-15-r3` release bundle |
| TennisMyLife yearly and ongoing files (`stats.tennismylife.org`) | Downloaded 172-file zip plus retained read-only comparisons | **Licensing update (Dec 2026):** NOT MIT — explicitly restricted to personal, educational, and non-commercial use only (superseding R23; see `DATA_LICENSES.md`). Also retains early and late date-offset defects (table below) | Local-only for the non-commercial one-shot 2026 Tranche 2 retrospective evaluation (`docs/benchmarks/blind_2026_v5.json`, aggregates only). Not used in `<= 2025` benchmarks (`v5_2017_2025.json`) or any released Alcaraz 5.0 model bundle (zero TML rows) |
| ATP/WTA official feeds and ITF | Limited read-only probes | Automated access not authorised under the reviewed terms/bot boundary | No |

## Alcaraz 5.0 data-hygiene fixes (V5 path only)

To preserve byte-exact parity for frozen V1–V4 runs, these fixes live strictly on the V5
replay path (`src/tennislab/alltier/state_v5.py`):

1. **Indoor classification (`" CH"` / `" Q"` suffix & Carpet):** Strips trailing `" CH"` and `" Q"` before static indoor-venue and host-IOC lookups, classifies `Carpet` as indoor when the indoor flag is missing, and adds static indoor Challenger venues while keeping the 2003–2004 Houston Masters Cup outdoor.
2. **Unsplit Futures sentinel (`PLAYED_UNSPLIT`):** Unsplit Futures score strings (e.g., `"Played"` or blank played rows) are tagged with `PLAYED_UNSPLIT = 6` instead of silently stamping `is_retired = 0`. They still update played-outcome Elo, while keeping retirement-recency features (`ret_last`) and the `I20` completion-risk stream undiluted.
3. **Round-label `"QF"` audit:** Verified that Alcaraz never confuses quarterfinals (`"QF"`) with qualifying rounds (`Q1`–`Q4`); that defect existed only in an external adapter. V5 adds an explicit `is_qualifying_round()` guard and regression test.
4. **Opt-in stale-points clearing (`clear_stale_rank_pts=False` default):** When enabled on post-June 2026 runs, clears `last_rank_pts` to `NaN` whenever a player's rank advances on a strictly newer date without points, preventing stale historical points from pairing with a newer rank.
5. **Opt-in partial double-fault decoupling (`allow_partial_df=False` default):** When enabled, decouples double-fault rate (`sv_df_pt` / `g_df_pt`) from the rest of the serve-anatomy stream so matches with exact `svpt`/`1stIn`/`1stWon`/`2ndWon`/`ace`/`bp` counts and blank `df` still update serve anatomy without diluting double-fault denominators.

## Date evidence is not one column

A pre-match feature can use a result only when its availability is admissible at the
declared cutoff. The data model distinguishes:

- event anchor;
- match or completion bound;
- source publication time, when known;
- local receipt time; and
- forecast issue time.

Alcaraz 5.0 separates two clocks explicitly in all benchmark reports:

- **Exact `D−2` parity (`v5_d2`):** identical two-day global lag (and conservative `+7d` lower-tier lag) used by V1–V4 and Fair BuildOak.
- **Option C same-event precedence (`current`):** keeps global opponent/cross-event state frozen at `D−2`, and replays strictly earlier completed non-round-robin rounds from the *same* `tourney_id` on scratch player clones (rolled back after extraction). Same-round, future-round, round-robin, and cross-event matches are rejected fail-closed.

The Tennis Abstract payload's date is an event anchor, not a match date. TennisMyLife's
2026 ATP date comparisons are mostly same-day or later than the comparison source, but
not universally so. Retained evidence includes:

| Comparison file | Population | TML date minus comparison date |
|---|---:|---|
| `acquisition/tml_zip/date_offsets.csv` | 1,538 nonblank set-B offsets | −1 day: 2; 0: 1,332; +1: 203; +2: 1 |
| `acquisition/tml/crosscheck_tachart.csv` | 132 matched men's-tour rows | −59: 1; −2: 1; −1: 4; 0: 100; +1: 25; +2: 1 |

These disagreements invalidate treating a TML date as an unconditional availability upper
bound, independently of the December 2026 non-commercial licence restriction.

## Coverage that shaped the features

The archive's generated coverage matrix reports the raw historical source inventory,
not the rows used by one model:

| Archive inventory, 2000–2024 unless noted | Rows | Complete usable serve block |
|---|---:|---:|
| ATP singles across investigated families | 644,990 | 28.6% |
| WTA singles across investigated families | 530,860 | 7.8% |

The WTA inventory also contains 30,320 partial rows. Independent reconstruction corrected
one important sub-count: 26,618 WTA rows from 2003–2015 are missing exactly `SvGms`, not
26,687. Those gaps are why the accepted WTA configuration begins serve-count history in
2016. Men's Futures and much early Challenger/qualifying history lack the same blocks.

Sources: archive `acquisition/COVERAGE_SUMMARY.md`, generated
`acquisition/coverage_matrix.csv`, and `LANE_A_reconstruction_result.md`. “No source
qualified among those investigated” is narrower than “the data does not exist.”

## Redistribution rule

The intended public product boundary carries code, manifests and hashes, mapping/alias
tables, aggregates, forecasts, scores, and synthetic acceptance fixtures (`data/sample/**`,
`data/sample_tier/**`, `data/sample_v5/**`). Odds-provider rows, exchange payloads, raw
Tennis Abstract captures, and locally trained bundles (`data/models/v5/`) remain outside
Git. The pickle-free `models-v5-2026-12-15-r3` bundle (learned weights, one
row of rounded summaries per player, and basic player bios/IDs only — zero match rows, match
dates, scores, boxscores, or head-to-head records) is distributed separately on GitHub Releases under `CC BY-NC-SA 4.0`
(non-commercial use only). See `DATA_LICENSES.md` and `docs/MODEL_RELEASE.md` for full
terms, checksums, and inventory.
