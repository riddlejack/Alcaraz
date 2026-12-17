# Manual update, fixtures and settlement

> **Legacy V1/V2 workflow note:** `tennislab update` / `fixture` / `forecast` / `settle`
> targets the legacy **V1/V2** model bundles (`models-2026-09-14`), not Alcaraz 5.0. For
> **Alcaraz 5.0** offline inference and incremental local updates from Sackmann-layout CSVs,
> use `alcaraz pull-weights`, `alcaraz update-v5`, and `alcaraz predict` (see
> [MODEL_RELEASE.md](MODEL_RELEASE.md)).

The manual workflow connects a model bundle to a qualified private history snapshot
using receipted, offline-replayable updates and a hash-chained forecast ledger. The
public example configuration (`configs/live/live.json`) reports unavailable inputs until
a local history snapshot and model bundle are bound.

All six legacy configurations were exercised on two generated fixtures (ATP/WTA Elo and
five trained routes, seven forecasts in total), with independent reconstruction matching
numerical features and probabilities. The September 16 retained-input replay separately
validates serving-count fills and a partial current ATP tier increment.

**September 21, 2026 pilot.** The research archive's decisions D121 and D124 record the
first real batch issued through this workflow: Elo and ATP full-tier forecasts for two
Hangzhou qualifying matches, entered in the hash-chained ledger before the official
scheduled start. Actual start times and external timestamp proofs remain unverified, so
no forecast has a confirmed score and the pilot is not prospective performance evidence.

## Tennis Abstract serve/return updater (`player-classic.cgi`)

ATP `/jsmatches/<Slug>.js` files stopped updating upstream after **2024-10-06** and are
retained in `configs/live/live.json` strictly as a deprecated reference. In Alcaraz 5.0,
`src/tennislab/live/sources.py` targets the live classic player page as primary:

- **Primary endpoint:** `https://www.tennisabstract.com/cgi-bin/player-classic.cgi?p=<Slug>` (ATP) and `https://www.tennisabstract.com/cgi-bin/wplayer-classic.cgi?p=<Slug>` (WTA, selected automatically when `"tour": "WTA"`)
- **Deprecated endpoint:** `/jsmatches/<Slug>.js` (stale since `2024-10-06`)
- **CLI flag:** `--ta-players <players.json>` on `tennislab update` (mutually exclusive with `--serve-feed`), where `players.json` is a JSON list of `{"tour", "player_id", "slug"}` entries.
- **Parser & math validation:** Extracts `matchmx` (48-column schema) with gzip decoding and validates each player's serve block independently inside the 18-field row (`1stIn <= svpt`, `1stWon <= 1stIn`, `2ndWon <= svpt - 1stIn`, `ace <= 1stWon + 2ndWon`, `df <= svpt - 1stIn - 2ndWon`, `bpSaved <= bpFaced`; it does not cross-check opponent return counts). Malformed blocks are quarantined rather than silently imputed.
- **Politeness & fail-closed barriers:** Single-connection transport, honest email-free `User-Agent`, minimum `3.5s` pacing between requests, allowed-host allowlist (`www.tennisabstract.com` / `tennisabstract.com`), and immediate fail-closed stop plus a `900s` cooldown (`BACKOFF_UNTIL.json`) on HTTP `403`, `429`, `5xx`, or response latency `> 10s`. An operator-placed `STOP` sentinel file is also checked before requests (read-only kill switch; not written automatically).
- **Chronology & licensing caveat:** Payload dates in `matchmx` are tournament event anchors, not exact match-end clocks. Live requests require explicit `--network` opt-in and must comply with `CC BY-NC-SA 4.0` and site terms (see [DATA_LICENSES.md](../DATA_LICENSES.md)). Never commit raw responses.

Offline tests in `tests/live/test_tennisabstract_classic.py` exercise the parser, 18-field
validator, gzip decoding, cooldown/STOP barriers, and CLI replay integration using
synthetic slugs and zero network access.

## Wikipedia draws (`main` and `qualifying`)

Each event declaration in `events.json` may set `draw_scope` to `main` or `qualifying`
(`replay_live_v3`). Omission retains legacy main-draw behavior, except that metadata
identifying a qualifying event (for example, a `-Q` event id or “Qualifying” event name)
is refused until `"draw_scope": "qualifying"` is explicit. Qualifying scope requires one
unambiguous `Qualifying` / `Qualifying draw` subtree and maps a validated bracket sequence
such as `First round` → `Qualifying competition` to `Q1` → `Q2`. Unsupported or
conflicting section and round structures fail before a result version is written. The
selected scope is retained in the version's `events.json` and hash-bound by its manifest.
Wikipedia captures are governed by `CC BY-SA 4.0` and stay local.

## Commands

These commands require a prepared workspace. The `--replay` option reads retained or
synthetic responses; it never makes network requests.

```sh
uv run tennislab readiness --config configs/live/live.json

# Offline replay update (Wikipedia draws + optional Tennis Abstract player-classic.cgi fixtures)
uv run tennislab update --config configs/live/live.json \
  --events events.json --ta-players players.json --replay <dir>

# Legacy pre-parsed serve feed (mutually exclusive with --ta-players)
uv run tennislab update --config configs/live/live.json \
  --events events.json --serve-feed <dir> --replay <dir>

uv run tennislab fixture --config configs/live/live.json --input pending.csv --batch-id b1
uv run tennislab forecast --config configs/live/live.json --batch-id b1 \
  --model-bundle /path/to/model-bundle
uv run tennislab ledger verify --config configs/live/live.json
uv run tennislab settle results --config configs/live/live.json
uv run tennislab settle score --config configs/live/live.json
uv run tennislab settle report --config configs/live/live.json
```

The readiness check is read-only and reports history, snapshot, rung, ledger and
settlement state without turning missing inputs into success. For Alcaraz 5.0 downloads,
incremental local CSV stepping, inference, or local training, see
`uv run alcaraz pull-weights --help`, `uv run alcaraz update-v5 --help`,
`uv run alcaraz predict --help`, and `uv run alcaraz train-v5 --help`.

## Demonstrated contracts

The synthetic controls exercise immutable attempt receipts and retained source bytes;
version hashes; interrupted updates that never become latest; ambiguous identity and
conflict quarantine; separate results/serve/ranking freshness; typed completion,
publication, receipt and played-status eligibility; an IANA-timezone-derived `D−2` cutoff;
outcome-free fixture bytes bound to ledger qualification; confined output paths and
securely created atomic temporary files; malformed-timestamp exclusion; and Tennis
Abstract pacing, `STOP`, and cooldown lockfiles.

Both explicit and default settlement first reconcile the ledger's prior qualification
digests for the requested version. Conflicting digests refuse; one prior digest must
agree with a matching current pointer. A version with no prior qualification may be
admitted through its current pointer. Changing and rehashing a pointer cannot replace an
earlier qualification. This is consistency within a local evidence chain, not independent
holdout custody.

Duplicate issuance and ledger tampering refuse. Late or failed proofs remain unconfirmed;
provisional, final and corrected settlements remain distinct. Reports require the barrier.

[Data status](DATA.md) records real-source qualification and model-use limits.
