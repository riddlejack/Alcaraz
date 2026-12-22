# Fitted model release packaging

## Current Alcaraz 5.0 release (`models-v5-2026-12-15-r3`)

The [`models-v5-2026-12-15-r3` release](https://github.com/riddlejack/Alcaraz/releases/tag/models-v5-2026-12-15-r3)
packages a ready-to-run, pickle-free **Alcaraz 5.0** ATP men's singles bundle through
`data_cutoff = 2026-12-15` for offline inference (not a benchmark checkpoint; frozen
retrospective scores remain in `docs/benchmarks/v5_2017_2025.json` and
`docs/benchmarks/blind_2026_v5.json`). The trained models are the `r2` ones, byte for byte.
`r3` replaces the player state: the first release and `r2` held per-match lists and a
head-to-head table, contrary to what this page said, and are withdrawn.

- **Archive:** `alcaraz-v5-2026-12-15-r3.tar.gz` (`6,939,892` bytes / `6.9 MB`, deterministic `tar.gz`, 15 files)
- **SHA-256:** `79524823a7b8385b98de7c3746e6bdfc34d6d9df219118ad9d4391a4747a7539`
- **Models:** three CatBoost offset models (`models/cb_w{8,12,16}_*.cbm`), three
  HistGradientBoosting models as strict gzipped JSON (`models/hgb_w{8,12,16}_*.json.gz`,
  no `.joblib` or pickle files), `models/tour_lr_v2.json`, `props.json`, `hazard_head.json`.
- **Player state:** `state.json.gz` and `hazard_state.json.gz` hold flat tables with one row per
  player, per player and surface, or per player and event: ratings, averages, totals and counts.
  Results, ratings and serve/return numbers appear only when at least five matches stand behind
  them, all are rounded, and the last match is given only as whole weeks before the cutoff.
  Totals that overlap (all surfaces and each surface, last 25 and last 10) differ by no match or by
  at least five, so subtracting one from another does not leave a single match.
  `directory.json.gz` holds names, country, hand, height, birth date, ranking and match counts for
  `13,819` players. **No** match rows, match dates, scores, boxscores, odds or head-to-head table,
  and **zero** TennisMyLife rows. The format is `src/tennislab/alltier/public_state.py`.
- **Effect on forecasts:** on 2,160 tour matches of January-September 2026, log loss moved from 0.5980 to 0.5985 (change
  +0.0005, 95% range -0.0004 to +0.0015) and a forecast by 0.8 points on average, against the full local
  state with head-to-head.
- **Coverage:** state built from `876,575` ATP rows (`1991`-`2026-12-15`), including `35,473` 2026 matches.
- **Licence:** [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) (**non-commercial use
  only**), separate from the MIT-licensed code. See [`DATA_LICENSES.md`](../DATA_LICENSES.md).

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
curl -fsSLO https://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15-r3/alcaraz-v5-2026-12-15-r3.tar.gz
curl -fsSLO https://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15-r3/SHA256SUMS
(sha256sum -c SHA256SUMS || shasum -a 256 -c SHA256SUMS) && tar -xzf alcaraz-v5-2026-12-15-r3.tar.gz -C data/models/v5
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

### Withdrawn releases

- `models-v5-2026-12-15` and `models-v5-2026-12-15-r2`: withdrawn in December 2026 because their
  state files held match records. If you have one, please delete it and use `r3`.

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
