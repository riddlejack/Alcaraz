# Data licences and redistribution

The package code is MIT-licensed under `LICENSE`. Source data is governed separately.
Permission to collect, permission to model, and permission to redistribute are different
questions; this repository follows the narrowest applicable boundary.

## Repository rule

The intended public boundary may contain code, source receipts and hashes, identity/event
mappings, aggregates, forecasts, scores, and synthetic acceptance fixtures. It is not
intended to contain raw provider files, exchange/sportsbook payloads, or row-level
reproductions of a source. Every published derived table must name its source and
applicable terms.

## Sources

| Source | Governing record | Treatment in this repository |
|---|---|---|
| Jeff Sackmann, `tennis_atp` and `tennis_wta` | CC BY-NC-SA 4.0 *(upstream GitHub repos returned HTTP 404 starting around June 2026; see below)* | Consumed locally from the hash-pinned mirror named by `data/manifests/ARCHIVE01.json` (including the qualifying/Challenger and Futures files used by Alcaraz V2–V5). The mirror is not redistributed. Any table carrying derived match, ranking, or player rows remains governed by the underlying licence and attribution. |
| Jeff Sackmann, Match Charting Project | CC BY-NC-SA 4.0 *(remained public after the ~June 2026 bulk-repo 404s)* | Used for limited corroboration in the research archive, not as a current product-model input. Any future derived table must preserve attribution and the same licence. |
| Jeff Sackmann / Tennis Abstract (`tennisabstract.com`) | CC BY-NC-SA 4.0 / site terms (non-commercial) | **Not** integrated into the accepted retrospective benchmark runs (which use `ARCHIVE01`). Supported in the optional live parser for `/cgi-bin/player-classic.cgi?p=<Slug>` (replaces legacy `/jsmatches/<Slug>.js`, stale since 2024-10-06), subject to site terms. Raw responses and row-level derived tables are never tracked here. |
| tennis-data.co.uk annual results and odds workbooks | Provider/site terms; no redistribution right granted | Local input and descriptive market reference only. No odds, full result rows, or row-level derived reproduction is published. Event-name mapping metadata is permitted under the rebuild's R3 boundary. |
| Wikipedia draw and calendar pages | CC BY-SA 4.0 | Parsed locally for historical bridge rows and live main/qualifying draw updates (`replay_live_v3`). Small mapping tables may be tracked with source attribution; raw page captures are not copied into the product. |
| TennisMyLife yearly and ongoing files (`stats.tennismylife.org`) | **Non-commercial / personal / educational only — NOT MIT** *(Dec 2026 update; supersedes the earlier R23 MIT note)* | As of December 2026, `stats.tennismylife.org/tennis-match-database` restricts use to personal, educational, and non-commercial research only, prohibiting commercial use (including training or validating models for commercial services, publishing probabilities on ad-supported sites, or offering paid features) and raw CSV redistribution without prior express written permission. Retained comparisons also show date-offset defects (`docs/DATA.md`; not an availability upper bound). Consumed **locally only** for the non-commercial out-of-time 2026 Tranche 2 aggregate evaluation (`docs/benchmarks/blind_2026_v5.json`, aggregates only) and optional local personal-research end-of-2026 bundle refresh; **not** used in `<= 2025` benchmarks (`v5_2017_2025.json`), and no raw TML CSV or row-level derived table is tracked or redistributed. |
| The Odds API, exchange APIs, and Software Heritage payloads | Provider-specific terms (many restrict archiving, redistribution, or ML training) | Payloads stay strictly local and are never tracked. |
| ATP/WTA official feeds and ITF | No automated-use authority established under the reviewed terms/bot boundary | Not collected or redistributed by this product. |

### Notes on the 2026 source updates

- **Sackmann GitHub repository availability (~June 2026):** Jeff Sackmann's canonical bulk CSV repositories (`tennis_atp`, `tennis_wta`, and `tennis_slam_pointbypoint`) began returning HTTP 404 around June 2026 (`tennis_MatchChartingProject` remained public). Historical benchmarks in this repo reproduce against the hash-pinned local snapshot described in `data/manifests/ARCHIVE01.json`.
- **Tennis Abstract (`tennisabstract.com`):** Content remains governed by CC BY-NC-SA 4.0 and Tennis Abstract's site terms. Raw pages and row-level derived tables are never redistributed here. The optional updater defaults to offline `--replay` fixtures and enforces a single connection, `>= 3.5s` minimum pacing, and fail-closed backoff on `403`/`429`/`5xx`/`>10s`; do not crawl or overload the site.
- **TennisMyLife (supersedes R23):** An earlier version of this table recorded an MIT statement under rebuild decision R23 alongside a conflicting older README. A December 2026 review of `stats.tennismylife.org/tennis-match-database` (captured `2026-12-15`) confirmed the database is restricted to personal, educational, and non-commercial research use only. Raw TML CSVs and row-level derived tables are never tracked or redistributed; TML files may be consumed locally solely for non-commercial personal/academic research (such as the post-June 2026 aggregate evaluation in `docs/benchmarks/blind_2026_v5.json` or an optional local non-commercial bundle refresh). Any commercial use — including training or validating models for commercial services, publishing probabilities on ad-supported websites, or offering paid features — requires prior express written permission from TennisMyLife (or excluding TML rows entirely).
- **Trained local model weights (`data/models/`):** Trained Alcaraz 5.0 bundles produced by `alcaraz train-v5` are gitignored under `data/models/v5/` and are **not** committed or distributed here. Because a live-ready bundle is fitted on local `ARCHIVE01` records and stores compacted player-state summaries derived from match histories, any future distribution is evaluated separately against the no-redistribution boundary above.

## Public attribution

> Data by [Jeff Sackmann / Tennis Abstract](https://www.tennisabstract.com/), originally
> distributed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

The separate Tennis Abstract player-data collection is not part of the accepted
retrospective model runs described here. When any future qualified Tennis
Abstract-derived release is created, append the exact collection start/end dates and
source-version hashes to this block and to the product README.

## Current tracked data inventory

| Path | Contents | Redistribution basis |
|---|---|---|
| `data/sample/**`, `data/sample_tier/**` | Synthetic acceptance fixtures and expected results (V1–V2) | MIT |
| `data/sample_v5/**` | 100% synthetic Alcaraz 5.0 archive (`synthetic_archive/`), plain-JSON demo bundle, and `expected_v5.json` generated by `tools/make_sample_v5.py` (zero real player rows, zero Sackmann or exchange data) | MIT |
| `tests/live/**` | Synthetic manual workflow, `player-classic.cgi` offline replay fixtures, and adversarial controls | MIT |
| `tests/test_dynamics_numerical_repair.py` | Independently generated, seeded synthetic numerical regression; provenance in `tests/fixtures/README.md` | MIT |
| `data/mappings/wta_event_map/*.csv` | Event/edition and identifier mapping metadata; no odds or full result rows | R3 mapping boundary; Sackmann-derived columns under CC BY-NC-SA 4.0 |
| `data/manifests/**` | Hashes, receipts, bindings, and crosswalk metadata; not raw source payloads | Metadata only; underlying source terms still govern |
| `data/registries/**` | Project-generated experiment and score records | MIT, subject to cited source-result limits |
| `docs/benchmarks/*.json` | Aggregate benchmark metrics, paired contrasts, and calibration summaries (no row-level match or odds records) | MIT, subject to cited source-result limits |

The archive files `td_row_date_defects.csv` and `winner_orientation_conflicts.csv` were
deliberately not copied because they reproduce tennis-data result rows. Other candidate
crosswalk and coverage files not required by the product trunk were also left out.

## Local gitignored workspace outputs

These are local workspace outputs, never tracked redistributable datasets:

| Path | Provenance and treatment |
|---|---|
| `data/models/v5/` | Locally trained Alcaraz 5.0 bundle (model weights, calibrated heads, compacted player state, and player directory) built from a user-supplied `ARCHIVE01`-layout archive (and, if locally refreshed through end-of-2026 using `TennisMyLife`, strictly non-commercial personal research only; the frozen `data/models/v5_20251230_frozen/` backup uses `ARCHIVE01` only). Strictly local and gitignored. |
| `data/live/versions/*/results.csv` | Parsed English Wikipedia draw articles (main and qualifying); retain article URL and revision attribution under CC BY-SA 4.0. Raw wikitext stays local. |
| `data/live/versions/*/serve_state.csv` | Tennis Abstract serve/return coverage (`/cgi-bin/player-classic.cgi`); retain Jeff Sackmann / Tennis Abstract attribution and keep raw responses local. |

## Attribution

Match, ranking, and player data © Jeff Sackmann / Tennis Abstract, originally published
under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
Wikipedia-derived material remains subject to
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
Post-June 2026 non-commercial research aggregates in `docs/benchmarks/blind_2026_v5.json`
use match data from [TennisMyLife](https://stats.tennismylife.org/tennis-match-database)
under its personal, educational, and non-commercial research terms (no raw CSVs redistributed).
