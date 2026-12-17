# Fitted model release packaging

## Current Alcaraz 5.0 release (`models-v5-2026-12-15-r2`)

The [`models-v5-2026-12-15-r2` release](https://github.com/riddlejack/Alcaraz/releases/tag/models-v5-2026-12-15-r2)
packages a ready-to-run, pickle-free **Alcaraz 5.0** ATP men's singles bundle through
`data_cutoff = 2026-12-15` for offline inference (not a benchmark checkpoint; frozen
retrospective scores remain in `docs/benchmarks/v5_2017_2025.json` and
`docs/benchmarks/blind_2026_v5.json`). Revision `r2` rebuilds the same `2026-12-15` cutoff
from the same retained inputs with era-split player-ID disambiguation (`118808 → 209226`,
`103031 → 211655` for `2020+`), 13 verified 2026 score-string fixes, Wimbledon `Q3`
`best_of=5` (16 rows), 2026 Davis Cup Finals indoor flags (14 rows), `tourney_day`
match-row rank freshness, and 52-week ranking-points edge-case fixes. The earlier
`models-v5-2026-12-15` tag remains untouched for reproducibility.

- **Archive:** `alcaraz-v5-2026-12-15-r2.tar.gz` (`22,062,660` bytes / `22.1 MB` / `21.0 MiB`,
  deterministic `tar.gz`, 15 files)
- **SHA-256:** `74432494548a9bf7b8d27687132c66fb12dc2716707eaacd2b2a04bda98fa2ba`
- **Checksum asset:** `SHA256SUMS` (plus per-file `SHA256SUMS.txt` and `NOTICE.txt` inside the archive)
- **Format & security:** Three CatBoost offset models (`models/cb_w{8,12,16}_*.cbm`), three
  HistGradientBoosting models exported as strict RFC 8259 gzipped JSON
  (`models/hgb_w{8,12,16}_*.json.gz`, format `hgb-json-1` — **zero `.joblib` or pickle files**),
  `models/tour_lr_v2.json`, `props.json`, `hazard_head.json`, `hazard_state.json.gz`,
  `state.json.gz`, `directory.json.gz` (`13,819` players), and `manifest.json`. Contains only
  learned parameters, compacted numeric rating/state floats, and basic player bios/IDs — **no**
  raw match rows, scores, boxscores, odds, or tournament tables, and **zero** TennisMyLife rows.
  (The bundled `.cbm` headers retain only CatBoost's upstream CI build path string; no local
  host paths appear in any file.) `V5Bundle.load()` refuses legacy `.joblib` HGB members,
  symlinks, path traversal, non-finite JSON constants, cyclic trees, and oversized gzip payloads
  by default.
- **Coverage:** Replays `876,575` ATP rows (`1991`–`2026-12-15`), including `35,473`
  deduplicated 2026 matches (`2,893` Tour through Next Gen Finals `2026-12-09`, `13,609`
  qualifying/Challenger including `6/6` `2026-12-07` Challengers, and `18,971` ITF Futures
  including `9/10` `2026-12-07` Futures posted upstream; `M15 Antalya`
  `2026-M-ITF-TUR-2026-032` was absent upstream at collection time, and `2026-12-14`-week
  events remain in progress until `2026-12-20`). Post-`2026-06-08` weekly ATP ranking points
  are deterministically reconstructed from the public 2024–2026 ATP Rulebook singles points
  table and Wikipedia Challenger tier labels (`CC BY-SA 4.0`; `2,316 / 2,338` populated on
  `2026-12-14`, `685,694` ranking rows applied). All 15 verified duplicate Sackmann player
  IDs plus 2 era-split overrides (`2020+`) are unified (`434` pre-2026 match rows and `763`
  ranking rows remapped).
- **Licence:** Distributed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)
  (**non-commercial use only**), separately from the MIT-licensed repository code. See
  [`DATA_LICENSES.md`](../DATA_LICENSES.md) for full attribution and source hashes.

Install and verify with one command (`alcaraz pull-weights` enforces HTTPS-only GitHub hosts,
verifies outer `SHA256SUMS` and inner `SHA256SUMS.txt` exact file sets, blocks links and
pickle/joblib files, and swaps into `data/models/v5/` atomically with automatic backup):

```sh
uv run alcaraz pull-weights
uv run alcaraz predict "Alcaraz" "Sinner" --surface clay --best-of 5 --json
```

Or download and verify manually (Linux `sha256sum` or macOS `shasum -a 256`):

```sh
mkdir -p data/models/v5
curl -fsSLO https://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15-r2/alcaraz-v5-2026-12-15-r2.tar.gz
curl -fsSLO https://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15-r2/SHA256SUMS
(sha256sum -c SHA256SUMS || shasum -a 256 -c SHA256SUMS) && tar -xzf alcaraz-v5-2026-12-15-r2.tar.gz -C data/models/v5
(cd data/models/v5 && (sha256sum -c SHA256SUMS.txt || shasum -a 256 -c SHA256SUMS.txt))
uv run alcaraz predict "Alcaraz" "Sinner" --surface clay --best-of 5 --json
```

### Stepping an existing V5 bundle forward locally (`alcaraz update-v5`)

To advance a local bundle's player states and directory without retraining or network calls,
pass your own Sackmann-layout match CSVs (and optional `atp_players.csv` / ranking CSVs):

```sh
uv run alcaraz update-v5 --matches /path/to/atp_matches_2027.csv --rankings /path/to/atp_rankings_current.csv --dry-run
uv run alcaraz update-v5 --matches /path/to/atp_matches_2027.csv --rankings /path/to/atp_rankings_current.csv
```

`update-v5` keeps `models/` untouched (hardlinked across backups), tracks a two-key
`ingest_ledger.json.gz` for exact idempotency, quarantines unresolved/conflicting rows to CSV,
updates `SHA256SUMS.txt`, marks `modified_from_release = true`, and supports `--rollback`.

### Prior Alcaraz 5.0 release (immutable)

- `models-v5-2026-12-15` (`alcaraz-v5-2026-12-15.tar.gz`, `22,070,735` bytes, SHA-256
  `7b83a40bd97dcd0cb06d475f81098be6c8cbfbb3368ddd6e2f37c84d7e7c8256`): initial `2026-12-15`
  release before the `r2` data-quality rebuild.

---

## Legacy September 2026 release (V1/V2 checkpoints)

**This earlier release holds V1/V2 checkpoints, not Alcaraz 5.0.** Its ATP
checkpoints stop at the full-tier rung, before the entry-status block that completed V1,
and it contains neither Alcaraz V2 nor V2's second model. Alcaraz V2 exists as research
forecasts only; see [CURRENT_2017_2025_RESULTS.md](benchmarks/CURRENT_2017_2025_RESULTS.md).

The release builder builds a deterministic local bundle from the accepted,
immutable archive run outputs. It selects only the model products used by the accepted
historical forecasts:

- ATP HGB base/P0, full/P1 and full-tier checkpoints for target years 2017–2024;
- WTA HGB base and full checkpoints from WTA01 for 2019–2024 and WTA02 for 2025–2026;
- the primary CONFIRM2026 pooled-Elo state through 2026-09-10, whose latest applied source
  date is 2026-08-31.

The HGB calibration slope is not stored in `model.joblib`. The builder binds the selected
candidate and copies that separately learned slope from each run's `selection_complete.json`.
For every checkpoint it reloads the byte-identical fitted estimator through the existing
`tennislab.models.numerical.FittedProcedure`, predicts the already-accepted historical target
feature rows, applies the accepted slope, and requires both raw and calibrated prediction CSV
hashes to match. It reads no labels and computes no scores.

The object audit covers every included checkpoint. It rejects absolute/private path strings,
raw-looking row/label/odds/winner fields, and matrix-like retained arrays. The accepted objects
contain model configuration, ordered feature names and learned estimator state; HGB thresholds
and tree nodes are learned parameters, not retained source rows. Training-key membership files,
feature rows, labels and odds are excluded.

Verify an unpacked bundle without accessing the archive:

```sh
uv run python -c 'from tennislab.models.release import verify_bundle; print(verify_bundle("/path/to/tennislab-accepted-models-2026-09-14-r2")["release_id"])'
```

`src/tennislab/models/release.py` verifies the complete manifest (accepting an optional
`expected_manifest_sha256` pin) and the selected model digest from a single raw-byte read
into `joblib.load(io.BytesIO(raw))` to prevent TOCTOU tampering; `tennislab forecast`
requires a pinned `model_release.manifest_sha256` in its live config. When loading a bundle
manually, pass `expected_manifest_sha256` or verify the official tarball checksum through a
trusted channel before loading it. The loader accepts a constructed HGB feature row and reuses the existing
fitted-model `predict` method. It also restores the Elo state into the existing `PooledElo` class.

The bundled Elo state has numeric source player IDs but no name-key entries. Use source IDs for
Elo inference; unresolved name-only calls fail instead of silently cold-starting. HGB artifacts
are not a complete player-name forecasting application. `REQUIRED_STATE.json` names the missing
identity/feature state and the existing producer for each piece. Packaging that state is a
separate dependency; weights alone must not be described as a current model or as ready for
name-to-probability inference.

## Published model release

The [2026-09-14-r2 bundle](https://github.com/riddlejack/Alcaraz/releases/tag/models-2026-09-14)
is publicly available. [Integrated CI34915514677](https://github.com/riddlejack/Alcaraz/actions/runs/34915514677)
passed for release code `6bd88a62ee3d3c782b4b9c62bb56e67dc0340bdf`. An unauthenticated
download reproduced the exact release bytes and checksum.
Its SHA-256 is `bbe0337006e298897f6dda0ed87f0717d8a451e465235d95078916def74bcfc4`
(3,573,067 bytes). This is the full accepted checkpoint collection described above; no
model was retrained, reduced, or replaced for distribution. It contains 40 fitted models,
40 fit manifests and the pooled-Elo state, all byte-identical to the original candidate.

Release review checked the complete 102-file tar inventory, all model/state hashes, all
40 HGB inference interfaces on asymmetric artificial rows, and the corrected Elo identity
handling. The five focused tests pass. The original 40-checkpoint historical parity covers
92,946 checkpoint-prediction rows, with zero difference; this count includes repeated matches
across checkpoints and is not a unique-match count or a new performance evaluation.

The learned parameters and aggregate state in this exact bundle are distributed under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/), separately from the MIT
loader code. Source attribution and source-specific terms remain in the bundle notice and
[`DATA_LICENSES.md`](../DATA_LICENSES.md). This disposition resolves the artifact-specific
review marked pending when the immutable candidate was built. It grants no additional
rights to the underlying databases and includes no raw match tables or provider payloads.

This review covers the specified release contents. It does not certify arbitrary future
checkpoints, formal privacy guarantees, a complete player-name application or new scientific
performance. The [ranking/Elo comparison](benchmarks/G_L_RESULTS.md) is complete. The
separate four-arm improvement campaign is also complete and independently accepted as
negative/inconclusive; it did not nominate or promote a replacement.
See [`CAMPAIGN_E_RESULTS.md`](CAMPAIGN_E_RESULTS.md) for the accepted result boundary.

The [experimental campaign companion](https://github.com/riddlejack/Alcaraz/releases/tag/campaign-e-research-models-2026-09-15)
is also public and verified by anonymous download. It preserves all 140 numerical
estimators, 140 fit manifests, and 14 fold decisions, with a keyed prepared-feature loader.
See [`CAMPAIGN_E_MODEL_RELEASE.md`](CAMPAIGN_E_MODEL_RELEASE.md) for its checksum and
inference requirements. The accepted incumbent remains the default.
