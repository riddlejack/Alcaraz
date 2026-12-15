# Alcaraz 5.0 Synthetic Demo Bundle (`data/sample_v5`)

**License:** MIT (same as this repository).

Every player, match scoreline, ranking, and serve count under `data/sample_v5/` is 100% synthetic, generated deterministically by `tools/make_sample_v5.py`. It contains **zero** real player records, **zero** Jeff Sackmann archive rows, and **zero** exchange or sportsbook data.

The committed demo bundle stores plain JSON weights (no pickle, joblib, or binary model blobs) so `uv run alcaraz predict "Player A" "Player B" --surface hard --demo` runs immediately on a fresh clone. `make reproduce-v5` trains all three Alcaraz 5.0 families (`CatBoost-offset`, `Tour-LR-v2`, `QualFreeHGB`) plus the props and completion-risk heads from scratch on `synthetic_archive/` and checks the pinned outputs in `expected_v5.json`.
