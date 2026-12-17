# Contributing to Alcaraz

Contributions are welcome — especially bug fixes, offline unit/leakage tests,
CLI polish, documentation clarity, and clean reproducible modeling improvements.

## Setup

Alcaraz uses `uv` with Python 3.12–3.14 (`requires-python = ">=3.12,<3.15"`). Core modules
(`src/tennislab/` and `tools/`) do **not** depend on `pandas`; keep dependencies minimal
and avoid changing `uv.lock` unless strictly necessary.

```sh
make setup
uv run alcaraz predict "Player A" "Player B" --surface hard --demo
```

If you are using Python 3.12 or 3.13 locally instead of the pinned `3.14.6` in
`.python-version`, pass `--python 3.12` (or set `UV_PYTHON=3.12`). Legacy V3 XGBoost
tests live behind an optional extra (`uv sync --locked --group dev --extra legacy`) so the
default install stays compact without `xgboost`.

## Verification checks

Run the relevant checks locally before opening a pull request; CI runs `make check`:

```sh
make lint              # ruff check . && ruff format --check .
make test              # uv run pytest (strictly offline, synthetic)
make numbers           # verify all 7 pages configured in docs/numbers.json (2 bindings + 5 templates)
make reproduce-v5      # end-to-end V5 replay, 3-family fit, heads, symmetry (~4s)
make check             # all of the above + reproduce-small, reproduce-tier, reproduce-current
```

If you update committed benchmark JSONs under `docs/benchmarks/`, regenerate the SVG
figures with:

```sh
make results-figure    # stdlib-only: renders README and benchmark SVG figures
```

If you edit any number in the pages tracked by `docs/numbers.json` (`README.md`,
`docs/METHODS.md`, or the five template-rendered pages in `docs/templates/`), update its
binding in `docs/numbers.json` (or re-render with
`uv run python tools/check_readme_numbers.py --render`) so `make numbers` passes. Never
type an unbacked benchmark number into `README.md`.

## Repository & scientific-integrity rules

1. **No raw data, odds, or trained weights in Git.** Never commit Sackmann CSVs,
   Tennis Abstract captures, `tennis-data` workbooks, sportsbook/exchange payloads, or
   trained bundles (`data/models/` is gitignored). Do not commit pickle or `.joblib`
   blobs inside `data/sample_v5/` or tests. See [DATA_LICENSES.md](DATA_LICENSES.md).
2. **No host paths or import hacks.** `tests/test_repo_hygiene.py` rejects absolute host
   paths (such as user home or temp directories), `sys.path` mutations, and dynamic file
   imports in tracked files.
3. **Zero network calls in tests.** Tests and `make reproduce-*` targets must pass
   completely offline using synthetic or replay fixtures. Never run live crawls against
   Tennis Abstract, Wikipedia, sportsbooks, or exchanges.
4. **Causality and holdout custody.**
   - Every leakage detector enters CI only after failing a planted-leak control.
   - In Alcaraz 5.0, Option C same-event precedence may replay *only* strictly earlier
     completed non-round-robin rounds from the same `tourney_id` on scratch clones
     (leaving global persistent state untouched at `D−2`).
   - Do not evaluate or retune V5 on sealed `<= 2025` benchmark scripts using 2026+ data
     (the 2026 ATP Main Tour partition was scored once retrospectively after
     `v5.0.0-prefreeze` — see [docs/2026_EVALUATION.md](docs/2026_EVALUATION.md);
     `allow_post_2025=False` remains the default guard in code to protect reproducible
     `<= 2025` benchmarks).
   - Always separate exact `D−2` parity from Option C same-event precedence in tables
     and claims.
5. **Exact orientation symmetry.** Win-probability outputs must satisfy
   `P(A, B) + P(B, A) = 1`; props and match-level completion risk must be invariant under
   swapping `A` and `B`.
6. **Aggregate-only completion-risk display.** The `I20` completion-risk head must expose
   *only* aggregate match-level probabilities and settlement-rule notes in public CLI,
   JSON, API (`predict_match`), and UI outputs. Never print or return per-player
   retirement probabilities, keys, badges, or injury speculation.
7. **Keep V1–V4 frozen.** Do not change historical V1–V4 outputs, configs (`configs/v3/`,
   `configs/v4/`), or committed benchmark receipts (`docs/benchmarks/v4_2017_2025.json`,
   `blind_2026.json`, etc.).
8. **Keep personal information out of the repository.** Do not commit email text,
   message IDs, or personal contact details.

## Pull request checklist

- [ ] Small, focused change with tests covering new behavior or bug fixes.
- [ ] `make lint` and `make test` pass.
- [ ] `make numbers` passes (if any page or template listed in `docs/numbers.json` changed).
- [ ] `make reproduce-v5` passes (if V5 code or `data/sample_v5/` changed).
- [ ] No untracked raw data, `data/models/`, or temporary files staged.
