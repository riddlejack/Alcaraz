"""Offline tests for :mod:`tennislab.alltier.update_v5` (zero network, zero real data)."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import json
import math
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from tennislab.alltier.aliases_v5 import ALIAS_PID, ERA_PID_OVERRIDES
from tennislab.alltier.ensemble_v5 import V5Bundle, train_v5_bundle
from tennislab.alltier.pull_weights import (
    PullWeightsError,
    list_bundle_backups,
    verify_sha256sums_file,
)
from tennislab.alltier.state_v5 import V5CustodyError, compact_date, iso_day
from tennislab.alltier.update_v5 import (
    INGEST_LEDGER_SCHEMA,
    MAX_UPDATE_HISTORY,
    MINT_PID_MAX,
    MINT_PID_START,
    UpdateV5Error,
    add_update_v5_subparser,
    rollback_v5,
    run_update_v5_cli,
    update_v5,
)

SACKMANN_HEADER: list[str] = [
    "tourney_id",
    "tourney_name",
    "surface",
    "draw_size",
    "tourney_level",
    "tourney_date",
    "match_num",
    "winner_id",
    "winner_seed",
    "winner_entry",
    "winner_name",
    "winner_hand",
    "winner_ht",
    "winner_ioc",
    "winner_age",
    "loser_id",
    "loser_seed",
    "loser_entry",
    "loser_name",
    "loser_hand",
    "loser_ht",
    "loser_ioc",
    "loser_age",
    "score",
    "best_of",
    "round",
    "minutes",
    "w_ace",
    "w_df",
    "w_svpt",
    "w_1stIn",
    "w_1stWon",
    "w_2ndWon",
    "w_SvGms",
    "w_bpSaved",
    "w_bpFaced",
    "l_ace",
    "l_df",
    "l_svpt",
    "l_1stIn",
    "l_1stWon",
    "l_2ndWon",
    "l_SvGms",
    "l_bpSaved",
    "l_bpFaced",
    "winner_rank",
    "winner_rank_points",
    "loser_rank",
    "loser_rank_points",
]

SAMPLE_PLAYERS: dict[int, tuple[str, str, str, str, str, str, str]] = {
    1001: ("Player A", "R", "185", "AUS", "23.8", "2", "8900"),
    1002: ("Player B", "R", "188", "CAN", "24.4", "4", "7400"),
    1003: ("Player C", "L", "182", "ESP", "26.6", "9", "4100"),
    1004: ("Player D", "R", "198", "USA", "27.1", "14", "2950"),
    1005: ("Alex North", "R", "180", "GBR", "25.9", "28", "1650"),
    1006: ("Sam North", "L", "184", "GBR", "22.5", "44", "1180"),
    1007: ("Jordan Vale", "R", "186", "FRA", "28.3", "63", "860"),
    1008: ("Casey Brook", "R", "190", "GER", "21.7", "88", "640"),
    1009: ("Morgan Ridge", "R", "178", "JPN", "20.9", "128", "460"),
    1010: ("Taylor Crest", "R", "192", "ITA", "29.1", "162", "340"),
}


@pytest.fixture(scope="session")
def sample_v5_dir(request: pytest.FixtureRequest) -> Path:
    path = Path(request.config.rootpath) / "data" / "sample_v5"
    assert (path / "manifest.json").is_file(), "committed data/sample_v5 bundle is required"
    return path


def _copy_demo(sample_v5_dir: Path, dst: Path, *, is_demo: bool = False) -> Path:
    shutil.copytree(sample_v5_dir, dst)
    if not is_demo:
        mp = dst / "manifest.json"
        doc = json.loads(mp.read_text(encoding="utf-8"))
        doc["is_demo"] = False
        mp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return dst


def _make_row(
    *,
    tourney_id: str = "2025-580",
    tourney_name: str = "Australian Open",
    surface: str = "Hard",
    draw_size: str = "128",
    tourney_level: str = "G",
    tourney_date: str = "20250113",
    match_num: str = "100",
    winner_id: str | int = 1001,
    loser_id: str | int = 1002,
    score: str = "6-4 6-3",
    best_of: str = "3",
    round_name: str = "R32",
    with_stats: bool = True,
    with_ranks: bool = True,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    row = {col: "" for col in SACKMANN_HEADER}
    row.update(
        {
            "tourney_id": str(tourney_id),
            "tourney_name": str(tourney_name),
            "surface": str(surface),
            "draw_size": str(draw_size),
            "tourney_level": str(tourney_level),
            "tourney_date": str(tourney_date),
            "match_num": str(match_num),
            "winner_id": str(winner_id),
            "loser_id": str(loser_id),
            "score": str(score),
            "best_of": str(best_of),
            "round": str(round_name),
        }
    )
    for side, raw_pid in (("winner", winner_id), ("loser", loser_id)):
        pid_i = int(raw_pid) if str(raw_pid).isdigit() else -1
        info = SAMPLE_PLAYERS.get(pid_i)
        if info is not None:
            name, hand, ht, ioc, age, rnk, pts = info
            row[f"{side}_name"] = name
            row[f"{side}_hand"] = hand
            row[f"{side}_ht"] = ht
            row[f"{side}_ioc"] = ioc
            row[f"{side}_age"] = age
            if with_ranks:
                row[f"{side}_rank"] = rnk
                row[f"{side}_rank_points"] = pts
    if with_stats:
        row.update(
            {
                "minutes": "88",
                "w_ace": "9",
                "w_df": "2",
                "w_svpt": "60",
                "w_1stIn": "40",
                "w_1stWon": "32",
                "w_2ndWon": "12",
                "w_SvGms": "10",
                "w_bpSaved": "3",
                "w_bpFaced": "4",
                "l_ace": "5",
                "l_df": "3",
                "l_svpt": "64",
                "l_1stIn": "38",
                "l_1stWon": "25",
                "l_2ndWon": "11",
                "l_SvGms": "9",
                "l_bpSaved": "2",
                "l_bpFaced": "5",
            }
        )
    if overrides:
        for k, v in overrides.items():
            row[k] = str(v)
    return row


def _write_csv(
    path: Path, rows: Sequence[Mapping[str, Any]], *, fieldnames: Sequence[str] | None = None
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        cols = list(SACKMANN_HEADER)
        for r in rows:
            for k in r:
                if k not in cols:
                    cols.append(k)
    else:
        cols = list(fieldnames)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols)
        writer.writeheader()
        for r in rows:
            writer.writerow({c: r.get(c, "") for c in cols})
    return path


def _parse_cli(argv: Sequence[str]) -> argparse.Namespace:
    root = argparse.ArgumentParser(prog="alcaraz")
    sub = root.add_subparsers(dest="command", required=True)
    add_update_v5_subparser(sub)
    return root.parse_args(["update-v5", *argv])


def _load_ledger_from_bundle(bundle_dir: Path) -> dict[str, Any]:
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    rel = manifest["files"]["ingest_ledger"]
    lp = bundle_dir / rel
    if rel.endswith(".gz"):
        with gzip.open(lp, "rt", encoding="utf-8") as handle:
            return json.load(handle)
    return json.loads(lp.read_text(encoding="utf-8"))


def _copy_collision_free_2024_archive(sample_v5_dir: Path, dst_archive: Path) -> int:
    """Copy synthetic_archive, pruning the few synthetic same-round pair duplicates in 2024.

    ``tools/make_sample_v5.py`` samples 10 players with replacement inside each round, so
    a handful of 2024 rows share ``(tier, min_pid, max_pid, round)`` in the same event.
    """
    src_atp = sample_v5_dir / "synthetic_archive" / "atp"
    dst_atp = dst_archive / "atp"
    dst_atp.mkdir(parents=True, exist_ok=True)
    kept_2024 = 0
    seen_canon: dict[tuple[str, int, int, str], list[int]] = defaultdict(list)
    for src in sorted(src_atp.iterdir()):
        if not src.is_file():
            continue
        if "2024" not in src.name:
            shutil.copy2(src, dst_atp / src.name)
            continue
        with src.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fields = list(reader.fieldnames or [])
            rows = list(reader)
        cleaned: list[dict[str, str]] = []
        for r in rows:
            lvl = r["tourney_level"].strip()
            rnd = r["round"].strip()
            if "futures" in src.name:
                tier = "futures"
            elif "qual_chall" in src.name and lvl == "C" and rnd not in ("Q1", "Q2", "Q3", "Q4"):
                tier = "challenger"
            elif "qual_chall" in src.name:
                tier = "qualifying"
            else:
                tier = "tour"
            w, l_id = int(r["winner_id"]), int(r["loser_id"])
            tday = int(compact_date(r["tourney_date"]))
            ck = (tier, min(w, l_id), max(w, l_id), rnd.upper())
            if any(abs(tday - prev_d) <= 10 for prev_d in seen_canon[ck]):
                continue
            seen_canon[ck].append(tday)
            cleaned.append(r)
        kept_2024 += len(cleaned)
        _write_csv(dst_atp / src.name, cleaned, fieldnames=fields)
    return kept_2024


# ------------------------------------------------------------------ 1. Bit-exact equivalence


def test_bit_exact_equivalence_and_dir_scan_skips_doubles(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    archive = tmp_path / "archive"
    kept_2024 = _copy_collision_free_2024_archive(sample_v5_dir, archive)
    assert kept_2024 >= 130

    # Place 2024 singles CSVs alongside doubles/amateur CSVs that directory scanning must skip.
    inc_dir = tmp_path / "inc_2024"
    inc_dir.mkdir()
    for name in (
        "atp_matches_2024.csv",
        "atp_matches_qual_chall_2024.csv",
        "atp_matches_futures_2024.csv",
    ):
        shutil.copy2(archive / "atp" / name, inc_dir / name)
    (inc_dir / "atp_matches_doubles_2024.csv").write_text("not,a,singles,csv\n", encoding="utf-8")
    (inc_dir / "atp_matches_amateur_2024.csv").write_text("not,a,singles,csv\n", encoding="utf-8")

    dir_inc = tmp_path / "bundle_inc"
    dir_full = tmp_path / "bundle_full"
    common_train = {
        "min_year": 2020,
        "windows": (5,),
        "include_rankings": False,
        "include_catboost": False,
        "include_hgb": False,
        "fit_calibration_slopes": False,
        "compress_state": True,
        "clear_stale_rank_pts": True,
        "allow_partial_df": False,
    }
    train_v5_bundle(archive, dir_inc, max_year=2023, cutoff_date="2023-12-30", **common_train)
    train_v5_bundle(archive, dir_full, max_year=2024, cutoff_date="2024-12-30", **common_train)

    # Dry-run must match the eventual persisted fingerprint exactly and leave no artifacts.
    before_entries = {p.name for p in tmp_path.iterdir()}
    dry = update_v5(
        dir_inc,
        matches=[inc_dir],
        cutoff_date="2024-12-30",
        clear_stale_rank_pts=True,
        allow_partial_df=False,
        dry_run=True,
    )
    assert dry["status"] == "dry_run"
    assert dry["would_modify"] is True
    assert dry["counts"]["accepted"] == kept_2024
    assert {p.name for p in tmp_path.iterdir()} == before_entries

    res = update_v5(
        dir_inc,
        matches=[inc_dir],
        cutoff_date="2024-12-30",
        clear_stale_rank_pts=True,
        allow_partial_df=False,
    )
    assert res["status"] == "updated"
    assert res["counts"]["accepted"] == kept_2024
    assert res["counts"]["quarantined"] == 0
    assert res["data_cutoff"] == "2024-12-30"
    assert dry["state_fingerprint"] == res["state_fingerprint"]

    # Compressed state convention is preserved (.json.gz) and SHA256SUMS.txt covers exact set.
    m_inc = json.loads((dir_inc / "manifest.json").read_text(encoding="utf-8"))
    assert m_inc["files"]["state"] == "state.json.gz"
    assert m_inc["files"]["ingest_ledger"] == "ingest_ledger.json.gz"
    verify_sha256sums_file(dir_inc, require_exact_set=True)

    _, s_inc, h_inc, d_inc = V5Bundle.load_state_only(dir_inc)
    _, s_full, h_full, d_full = V5Bundle.load_state_only(dir_full)
    assert s_inc.cutoff_day == s_full.cutoff_day
    assert s_inc.state_fingerprint() == s_full.state_fingerprint()
    assert res["state_fingerprint"] == s_inc.state_fingerprint()
    assert h_inc.to_dict(prune_before_day=s_inc.cutoff_day - 400) == h_full.to_dict(
        prune_before_day=s_full.cutoff_day - 400
    )
    assert d_inc.to_dict() == d_full.to_dict()

    # With identical frozen model weights, predict() output is bit-for-bit identical.
    for rel in ("models/tour_lr_v2.json", "props.json", "hazard_head.json"):
        shutil.copy2(dir_inc / rel, dir_full / rel)
    p_inc = V5Bundle.load(dir_inc).predict("Player A", "Player B", match_date="2025-01-10")
    p_full = V5Bundle.load(dir_full).predict("Player A", "Player B", match_date="2025-01-10")
    assert p_inc.to_dict() == p_full.to_dict()


# ------------------------------------------------------------------ 2. Idempotency


def test_idempotency_exact_rerun_is_noop(sample_v5_dir: Path, tmp_path: Path) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    csv_path = _write_csv(
        tmp_path / "atp_matches_2025.csv",
        [_make_row(match_num="101", winner_id=1001, loser_id=1002)],
    )
    r1 = update_v5(model_dir, matches=[csv_path])
    assert r1["status"] == "updated"
    assert r1["counts"]["accepted"] == 1
    backups_after_1 = list_bundle_backups(model_dir)
    assert len(backups_after_1) == 1
    manifest_mtime_1 = (model_dir / "manifest.json").stat().st_mtime_ns

    r2 = update_v5(model_dir, matches=[csv_path])
    assert r2["status"] == "no_op"
    assert r2["would_modify"] is False
    assert r2["counts"]["accepted"] == 0
    assert r2["counts"]["skipped_duplicate"] == 1
    assert r2["counts"]["skipped_before_cutoff"] == 0
    assert r2["state_fingerprint"] == r1["state_fingerprint"]
    assert r2["backup_path"] is None
    assert list_bundle_backups(model_dir) == backups_after_1
    assert (model_dir / "manifest.json").stat().st_mtime_ns == manifest_mtime_1


# ------------------------------------------------------------------ 3. Key-2 dedup, richer stats, rematches & conflicts


def test_key2_dedup_richer_stats_rematch_and_conflicts(sample_v5_dir: Path, tmp_path: Path) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    q_path = tmp_path / "quarantine.csv"

    # Initial results-only ingest + ATP Finals RR and F rematch (both must be admitted).
    c1 = _write_csv(
        tmp_path / "batch1.csv",
        [
            _make_row(
                tourney_id="2025-580",
                tourney_date="20250113",
                match_num="101",
                round_name="QF",
                winner_id=1001,
                loser_id=1002,
                with_stats=False,
            ),
            _make_row(
                tourney_id="2025-605",
                tourney_name="Tour Finals",
                tourney_level="F",
                draw_size="8",
                tourney_date="20250210",
                match_num="1",
                round_name="RR",
                winner_id=1003,
                loser_id=1004,
            ),
            _make_row(
                tourney_id="2025-605",
                tourney_name="Tour Finals",
                tourney_level="F",
                draw_size="8",
                tourney_date="20250210",
                match_num="15",
                round_name="F",
                winner_id=1004,
                loser_id=1003,
            ),
        ],
    )
    r1 = update_v5(model_dir, matches=[c1])
    assert r1["counts"]["accepted"] == 3
    fp1 = r1["state_fingerprint"]

    # Cross-source duplicate (different tourney_id/match_num within 10d, no stats) -> skipped_duplicate.
    # Cross-source richer-stats duplicate -> skipped_duplicate_richer_stats + rollback warning.
    # Flipped winner vs ledger -> quarantined conflict.
    # Contradictory pair within the SAME batch -> BOTH quarantined as conflict.
    # Duplicate within same batch where 2nd row has stats -> keeps 2nd (richer) row.
    c2 = _write_csv(
        tmp_path / "batch2.csv",
        [
            _make_row(
                tourney_id="2025-9999",
                tourney_date="20250116",
                match_num="888",
                round_name="QF",
                winner_id=1001,
                loser_id=1002,
                with_stats=False,
            ),
            _make_row(
                tourney_id="2025-9998",
                tourney_date="20250115",
                match_num="777",
                round_name="QF",
                winner_id=1001,
                loser_id=1002,
                with_stats=True,
            ),
            _make_row(
                tourney_id="2025-9997",
                tourney_date="20250114",
                match_num="666",
                round_name="QF",
                winner_id=1002,
                loser_id=1001,
                with_stats=False,
            ),
            _make_row(
                tourney_id="2025-404",
                tourney_name="Indian Wells Masters",
                tourney_level="M",
                draw_size="96",
                tourney_date="20250303",
                match_num="10",
                round_name="R32",
                winner_id=1005,
                loser_id=1006,
            ),
            _make_row(
                tourney_id="2025-404",
                tourney_name="Indian Wells Masters",
                tourney_level="M",
                draw_size="96",
                tourney_date="20250303",
                match_num="10",
                round_name="R32",
                winner_id=1006,
                loser_id=1005,
            ),
            _make_row(
                tourney_id="2025-404",
                tourney_name="Indian Wells Masters",
                tourney_level="M",
                draw_size="96",
                tourney_date="20250303",
                match_num="11",
                round_name="R32",
                winner_id=1007,
                loser_id=1008,
                with_stats=False,
            ),
            _make_row(
                tourney_id="2025-404",
                tourney_name="Indian Wells Masters",
                tourney_level="M",
                draw_size="96",
                tourney_date="20250303",
                match_num="11",
                round_name="R32",
                winner_id=1007,
                loser_id=1008,
                with_stats=True,
            ),
        ],
    )
    r2 = update_v5(model_dir, matches=[c2], quarantine_out=q_path)
    assert r2["status"] == "updated"
    assert r2["counts"]["skipped_duplicate"] == 2  # 1 vs ledger + 1 within-batch
    assert r2["counts"]["skipped_duplicate_within_batch"] == 1
    assert r2["counts"]["skipped_duplicate_richer_stats"] == 1
    assert r2["counts"]["conflict"] == 3  # 1 vs ledger + 2 contradictory within-batch
    assert r2["counts"]["accepted"] == 1  # only 1007 vs 1008 (richer row kept)
    assert any("--rollback" in w for w in r2["warnings"])
    assert r2["state_fingerprint"] != fp1

    ledger = _load_ledger_from_bundle(model_dir)
    assert ledger["schema"] == INGEST_LEDGER_SCHEMA
    assert ledger["exact"]["atp_tour:2025-404/11"]["has_stats"] is True
    assert ledger["exact"]["atp_tour:2025-580/101"]["has_stats"] is False  # not overwritten

    with q_path.open(newline="", encoding="utf-8") as handle:
        q_rows = list(csv.DictReader(handle))
    assert len(q_rows) == 3
    assert all(row["reason"] == "conflict" for row in q_rows)


# ------------------------------------------------------------------ 4. Cutoff, late-policy & include-cutoff-day


def test_cutoff_guards_include_cutoff_day_and_late_policies(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")

    # Backwards cutoff rejected.
    with pytest.raises(UpdateV5Error, match="before current bundle cutoff"):
        update_v5(model_dir, cutoff_date="2024-12-01")

    # Future cutoff rejected without --allow-future-cutoff.
    future = (dt.datetime.now(dt.UTC).date() + dt.timedelta(days=30)).isoformat()
    with pytest.raises(UpdateV5Error, match="allow-future-cutoff"):
        update_v5(model_dir, cutoff_date=future, allow_post_2025=True)

    # --include-cutoff-day forbidden on an un-ledgered train-v5 snapshot.
    with pytest.raises(UpdateV5Error, match="ingest ledger"):
        update_v5(model_dir, include_cutoff_day=True)

    # Explicit empty advance rejected without --advance-cutoff-empty.
    with pytest.raises(UpdateV5Error, match="advance-cutoff-empty"):
        update_v5(model_dir, cutoff_date="2025-01-20")

    # Succeeds with --advance-cutoff-empty and establishes ledger coverage [2024-12-31, 2025-01-20].
    adv = update_v5(model_dir, cutoff_date="2025-01-20", advance_cutoff_empty=True)
    assert adv["status"] == "updated"
    assert adv["data_cutoff"] == "2025-01-20"
    ledger = _load_ledger_from_bundle(model_dir)
    assert ledger["covered_from_day"] == iso_day("2024-12-31")
    assert ledger["covered_to_day"] == iso_day("2025-01-20")

    # Match on the exact cutoff day (2025-01-20): skipped without flag, admitted with --include-cutoff-day.
    on_cut = _write_csv(
        tmp_path / "on_cut.csv",
        [
            _make_row(
                tourney_date="20250119",
                tourney_level="A",
                draw_size="32",
                round_name="R32",
                match_num="1",
                winner_id=1001,
                loser_id=1002,
                overrides={"match_date": "2025-01-20"},
            )
        ],
    )
    r_skip_cut = update_v5(model_dir, matches=[on_cut], use_match_date_col=True)
    assert r_skip_cut["status"] == "no_op"
    assert r_skip_cut["counts"]["skipped_late"] == 1

    r_inc_cut = update_v5(
        model_dir, matches=[on_cut], use_match_date_col=True, include_cutoff_day=True
    )
    assert r_inc_cut["status"] == "updated"
    assert r_inc_cut["counts"]["accepted"] == 1
    assert r_inc_cut["data_cutoff"] == "2025-01-20"

    # Late row inside ledger window (2025-01-10) vs pre-ledger row (2024-12-20).
    late_csv = _write_csv(
        tmp_path / "late.csv",
        [
            _make_row(
                tourney_date="20250110",
                tourney_level="A",
                draw_size="32",
                round_name="R32",
                match_num="2",
                winner_id=1003,
                loser_id=1004,
                overrides={"match_date": "2025-01-10"},
            ),
            _make_row(
                tourney_id="2024-407",
                tourney_date="20241220",
                tourney_level="A",
                draw_size="32",
                round_name="R32",
                match_num="99",
                winner_id=1005,
                loser_id=1006,
                overrides={"match_date": "2024-12-20"},
            ),
        ],
    )
    r_skip = update_v5(model_dir, matches=[late_csv], use_match_date_col=True, late_policy="skip")
    assert r_skip["status"] == "no_op"
    assert r_skip["counts"]["skipped_late"] == 1
    assert r_skip["counts"]["skipped_before_cutoff"] == 1

    with pytest.raises(UpdateV5Error, match="inside ledger-covered window"):
        update_v5(model_dir, matches=[late_csv], use_match_date_col=True, late_policy="error")

    r_rebase = update_v5(
        model_dir, matches=[late_csv], use_match_date_col=True, late_policy="rebase"
    )
    assert r_rebase["status"] == "updated"
    assert r_rebase["counts"]["rebased"] == 2
    assert r_rebase["counts"]["accepted"] == 2

    # Verify bisect date arrays remain strictly non-decreasing after rebase.
    _, streams, _, _ = V5Bundle.load_state_only(model_dir)
    for pid in (1003, 1004, 1005, 1006):
        bp = streams.base.players[pid]
        assert bp.dates == sorted(bp.dates)
        assert bp.pd == sorted(bp.pd)
        assert bp.dates[-1] == iso_day("2025-01-20")


# ------------------------------------------------------------------ 5. Demo & post-2025 guards


def test_demo_and_post_2025_guards(
    sample_v5_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo_dir = _copy_demo(sample_v5_dir, tmp_path / "demo", is_demo=True)

    # Refuses demo bundle without --allow-demo.
    with pytest.raises(UpdateV5Error, match="allow-demo"):
        update_v5(demo_dir, cutoff_date="2025-01-05", advance_cutoff_empty=True)

    # Refuses demo bundle when model_dir comes only from TENNISLAB_MODEL_DIR (not explicit).
    monkeypatch.setenv("TENNISLAB_MODEL_DIR", str(demo_dir))
    with pytest.raises(UpdateV5Error, match="explicit"):
        update_v5(None, allow_demo=True, cutoff_date="2025-01-05", advance_cutoff_empty=True)
    monkeypatch.delenv("TENNISLAB_MODEL_DIR", raising=False)

    # Refuses 2026 row on a <= 2025 bundle without --allow-post-2025.
    csv_2026 = _write_csv(
        tmp_path / "atp_matches_2026.csv",
        [_make_row(tourney_id="2026-580", tourney_date="20260112", match_num="1")],
    )
    with pytest.raises(V5CustodyError):
        update_v5(demo_dir, matches=[csv_2026], allow_demo=True)

    # Explicit --allow-demo + explicit model_dir + --allow-post-2025 succeeds.
    r1 = update_v5(demo_dir, matches=[csv_2026], allow_demo=True, allow_post_2025=True)
    assert r1["status"] == "updated"
    assert r1["allow_post_2025"] is True

    # Auto-enables allow_post_2025 once bundle cutoff is already > 2025-12-31.
    csv_2026_b = _write_csv(
        tmp_path / "atp_matches_2026_b.csv",
        [_make_row(tourney_id="2026-407", tourney_date="20260209", match_num="2")],
    )
    r2 = update_v5(demo_dir, matches=[csv_2026_b], allow_demo=True)
    assert r2["status"] == "updated"
    assert r2["allow_post_2025"] is True


# ------------------------------------------------------------------ 6. Players, aliases & minting


def test_players_aliases_era_overrides_and_minting(sample_v5_dir: Path, tmp_path: Path) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    alias_src, alias_dst = next(iter(ALIAS_PID.items()))
    era_src, (_era_yr, era_dst) = next(iter(ERA_PID_OVERRIDES.items()))

    players_csv = _write_csv(
        tmp_path / "atp_players.csv",
        [
            {
                "player_id": str(alias_dst),
                "name_first": "Canon",
                "name_last": "AliasPlayer",
                "hand": "L",
                "dob": "20010505",
                "ioc": "UKR",
                "height": "183",
            },
            {
                "player_id": str(era_dst),
                "name_first": "Young",
                "name_last": "EraPlayer",
                "hand": "R",
                "dob": "20040428",
                "ioc": "PAR",
                "height": "181",
            },
            {
                "player_id": "555555",
                "name_first": "Custom",
                "name_last": "Target",
                "hand": "R",
                "dob": "20020101",
                "ioc": "SWE",
                "height": "189",
            },
            {
                "player_id": "777777",
                "name_first": "Unrelated",
                "name_last": "Bystander",
                "hand": "R",
                "dob": "19900101",
                "ioc": "NOR",
                "height": "175",
            },
        ],
        fieldnames=["player_id", "name_first", "name_last", "hand", "dob", "ioc", "height"],
    )
    extra_aliases_csv = _write_csv(
        tmp_path / "pid_aliases.csv",
        [{"alias_id": "555556", "canonical_id": "555555"}],
        fieldnames=["alias_id", "canonical_id"],
    )
    rankings_csv = _write_csv(
        tmp_path / "rankings.csv",
        [
            {"ranking_date": "20250113", "rank": "77", "player": str(alias_src), "points": "700"},
            {"ranking_date": "20250113", "rank": "120", "player": str(era_src), "points": "480"},
            {"ranking_date": "20250113", "rank": "95", "player": "555556", "points": "590"},
        ],
        fieldnames=["ranking_date", "rank", "player", "points"],
    )

    q_path = tmp_path / "q.csv"
    matches_csv = _write_csv(
        tmp_path / "matches.csv",
        [
            # Alias + era override admitted via --players.
            _make_row(
                tourney_date="20250113",
                match_num="1",
                winner_id=alias_src,
                loser_id=era_src,
                overrides={"winner_name": "Alias Name", "loser_name": "Era Name"},
            ),
            # Custom --pid-aliases admitted via --players.
            _make_row(
                tourney_date="20250113",
                match_num="2",
                winner_id=555556,
                loser_id=1001,
                overrides={"winner_name": "Custom Old"},
            ),
            # Unknown numeric player quarantined when --mint-new-players is off.
            _make_row(
                tourney_date="20250113",
                match_num="3",
                winner_id=888888,
                loser_id=1002,
                overrides={"winner_name": "Mystery Rookie"},
            ),
        ],
    )
    r1 = update_v5(
        model_dir,
        matches=[matches_csv],
        players=players_csv,
        rankings=[rankings_csv],
        pid_aliases=extra_aliases_csv,
        quarantine_out=q_path,
    )
    assert r1["counts"]["accepted"] == 2
    assert r1["counts"]["unknown_player"] == 1
    assert r1["new_players_added"] == 3

    _, streams, _, directory = V5Bundle.load_state_only(model_dir)
    # Canonical IDs present and persisted in streams; alias/era source IDs and unrelated bystander absent.
    for pid in (alias_dst, era_dst, 555555):
        assert pid in directory.by_id
        assert pid in streams.base.players
    for absent in (alias_src, era_src, 555556, 777777, 888888):
        assert absent not in directory.by_id
    assert directory.by_id[alias_dst].last_rank == 77.0
    assert directory.by_id[era_dst].last_rank == 120.0
    assert directory.by_id[555555].last_rank == 95.0
    assert directory.by_id[555555].hand == "R"
    assert directory.by_id[555555].ioc == "SWE"
    assert directory.resolve("Custom Target").player_id == 555555

    # Now enable --mint-new-players for unknown numeric ID and blank-ID named player (reused across rows).
    mint_csv = _write_csv(
        tmp_path / "mint.csv",
        [
            _make_row(
                tourney_date="20250203",
                tourney_id="2025-407",
                tourney_level="A",
                draw_size="32",
                match_num="1",
                winner_id="",
                loser_id=888888,
                overrides={"winner_name": "Nova Rookie", "loser_name": "Mystery Rookie"},
            ),
            _make_row(
                tourney_date="20250210",
                tourney_id="2025-408",
                tourney_level="A",
                draw_size="32",
                match_num="2",
                winner_id="",
                loser_id=1001,
                overrides={"winner_name": "Nova Rookie"},
            ),
        ],
    )
    r2 = update_v5(model_dir, matches=[mint_csv], mint_new_players=True)
    assert r2["counts"]["accepted"] == 2
    assert r2["minted_players_added"] == 1
    assert r2["new_players_added"] == 2

    _, s2, _, d2 = V5Bundle.load_state_only(model_dir)
    nova = d2.resolve("Nova Rookie")
    assert MINT_PID_START <= nova.player_id < MINT_PID_MAX
    assert nova.n_total_matches == 2
    assert nova.player_id in s2.base.players
    assert d2.resolve("Mystery Rookie").player_id == 888888

    # Cycle in pid-aliases JSON is rejected.
    bad_alias = tmp_path / "bad_aliases.json"
    bad_alias.write_text(json.dumps({"1": "2", "2": "1"}), encoding="utf-8")
    with pytest.raises(UpdateV5Error, match="cycle"):
        update_v5(model_dir, pid_aliases=bad_alias)


# ------------------------------------------------------------------ 7. Rankings hydration & freshness


def test_rankings_hydration_freshness_and_clear_stale_pts(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")

    # Match row is rank-less (tourney_date=20250113, round=F -> avail_day=20250126 for Slam).
    # Pre-match Monday snapshot 20250113 gives loser 1002 rank=4 (<=50) and pts=7500.
    # Newer Monday snapshot 20250120 updates 1001 to rank=1 with BLANK points.
    rankings_csv = _write_csv(
        tmp_path / "rankings.csv",
        [
            {"ranking_date": "20250113", "rank": "2", "player": "1001", "points": "9100"},
            {"ranking_date": "20250113", "rank": "4", "player": "1002", "points": "7500"},
            {"ranking_date": "20250120", "rank": "1", "player": "1001", "points": ""},
        ],
        fieldnames=["ranking_date", "rank", "player", "points"],
    )
    match_csv = _write_csv(
        tmp_path / "slam_final.csv",
        [
            _make_row(
                tourney_id="2025-580",
                tourney_name="Australian Open",
                tourney_level="G",
                draw_size="128",
                tourney_date="20250113",
                match_num="127",
                round_name="F",
                winner_id=1001,
                loser_id=1002,
                with_ranks=False,
            )
        ],
    )

    _, s_before, _, _ = V5Bundle.load_state_only(model_dir)
    top50_before = s_before.base.players[1001].top50
    pd_len_before = len(s_before.base.players[1001].pd)

    res = update_v5(
        model_dir,
        matches=[match_csv],
        rankings=[rankings_csv],
        clear_stale_rank_pts=True,
    )
    assert res["status"] == "updated"
    assert res["counts"]["accepted"] == 1

    _, s_after, _, d_after = V5Bundle.load_state_only(model_dir)
    # Hydrated loser rank (4 <= 50) incremented winner top50 and appended pd/pv.
    assert s_after.base.players[1001].top50 == top50_before + 1
    assert len(s_after.base.players[1001].pd) >= pd_len_before
    assert s_after.base.players[1001].pd[-1] == iso_day("2025-01-26")
    assert math.isclose(s_after.base.players[1001].pv[-1], math.log1p(9100.0))

    # Newer Monday 2025-01-20 snapshot was NOT clobbered by match avail_day 2025-01-26,
    # and blank points cleared stale 9100 -> NaN because clear_stale_rank_pts=True.
    e1 = d_after.by_id[1001]
    assert e1.last_rank == 1.0
    assert e1.last_rank_day == iso_day("2025-01-20")
    assert math.isnan(e1.last_rank_pts)

    # Re-running with the exact same rankings is a strict no-op (no spurious rewrite).
    rerun = update_v5(model_dir, rankings=[rankings_csv], clear_stale_rank_pts=True)
    assert rerun["status"] == "no_op"
    assert rerun["rankings_applied"] == 0


# ------------------------------------------------------------------ 8. United Cup, venue_by_name, hardlink & history cap


def test_united_cup_venue_guard_hardlink_and_history_cap(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    lr_path = model_dir / "models" / "tour_lr_v2.json"
    lr_inode_before = lr_path.stat().st_ino
    lr_bytes_before = lr_path.read_bytes()

    # Seed update_history with 50 existing entries to verify capping at MAX_UPDATE_HISTORY.
    mp = model_dir / "manifest.json"
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    manifest["update_history"] = [{"idx": i} for i in range(MAX_UPDATE_HISTORY)]
    mp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Seed a 4-digit canonical venue code to verify 3-digit non-Slam padding matches it
    # while Grand Slam 520 stays 3-digit and synthetic tourney_id never overwrites it.
    sp = model_dir / "state.json"
    sdoc = json.loads(sp.read_text(encoding="utf-8"))
    sdoc["venue_by_name"]["indian wells masters"] = ["0404", "M", 96.0]
    sp.write_text(json.dumps(sdoc), encoding="utf-8")

    _, _, h_before, _ = V5Bundle.load_state_only(model_dir)
    hz_1001_before = h_before._states[1001].career_started

    csv_path = _write_csv(
        tmp_path / "specials.csv",
        [
            # United Cup (code 9900) must be excluded from HazardStreamV5.
            _make_row(
                tourney_id="2025-9900",
                tourney_name="United Cup",
                tourney_level="A",
                draw_size="18",
                tourney_date="20250102",
                match_num="1",
                round_name="RR",
                winner_id=1001,
                loser_id=1002,
            ),
            # Synthetic non-numeric tourney_id with blank draw_size must NOT overwrite venue_by_name.
            _make_row(
                tourney_id="2025-ext-001",
                tourney_name="Indian Wells Masters",
                tourney_level="M",
                draw_size="",
                tourney_date="20250305",
                match_num="1",
                round_name="R32",
                winner_id=1003,
                loser_id=1004,
            ),
            # Unpadded 3-digit 2025-404 aligns to bundle's canonical 0404; Slam 2025-520 stays 520.
            _make_row(
                tourney_id="2025-404",
                tourney_name="Indian Wells Masters",
                tourney_level="M",
                draw_size="96",
                tourney_date="20250305",
                match_num="2",
                round_name="R16",
                winner_id=1005,
                loser_id=1006,
            ),
            _make_row(
                tourney_id="2025-520",
                tourney_name="Roland Garros",
                tourney_level="G",
                draw_size="128",
                surface="Clay",
                tourney_date="20250526",
                match_num="1",
                round_name="R32",
                winner_id=1007,
                loser_id=1008,
            ),
        ],
    )
    res = update_v5(model_dir, matches=[csv_path])
    assert res["counts"]["accepted"] == 4
    assert res["counts"]["hazard_observed"] == 3  # United Cup skipped

    m_after, s_after, h_after, _ = V5Bundle.load_state_only(model_dir)
    assert h_after._states[1001].career_started == hz_1001_before
    assert s_after.venue_by_name["indian wells masters"] == ("0404", "M", 96.0)
    assert s_after.venue_by_name["roland garros"] == ("520", "G", 128.0)

    assert m_after["modified_from_release"] is True
    assert len(m_after["update_history"]) == MAX_UPDATE_HISTORY
    assert m_after["update_history"][0] == {"idx": 1}
    assert m_after["update_history"][-1]["data_cutoff"] == res["data_cutoff"]

    # models/ file hardlinked (same inode) and byte-identical.
    assert (model_dir / "models" / "tour_lr_v2.json").stat().st_ino == lr_inode_before
    assert (model_dir / "models" / "tour_lr_v2.json").read_bytes() == lr_bytes_before

    # SHA256SUMS.txt verified and strict JSON (no NaN/Infinity).
    verify_sha256sums_file(model_dir, require_exact_set=True)
    for rel in (
        "manifest.json",
        m_after["files"]["state"],
        m_after["files"]["hazard_state"],
        m_after["files"]["directory"],
        m_after["files"]["ingest_ledger"],
    ):
        json.loads(
            (model_dir / rel).read_text(encoding="utf-8"),
            parse_constant=lambda tok: (_ for _ in ()).throw(AssertionError(tok)),
        )


# ------------------------------------------------------------------ 9. Backup rotation, rollback & dry-run


def test_backup_rotation_rollback_and_dry_run(sample_v5_dir: Path, tmp_path: Path) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    _, s0, _, _ = V5Bundle.load_state_only(model_dir)
    fp0 = s0.state_fingerprint()

    # Dry-run creates zero files, locks, backups, or quarantine CSVs.
    q_path = tmp_path / "q.csv"
    bad_csv = _write_csv(
        tmp_path / "bad.csv",
        [_make_row(tourney_date="20250113", match_num="1", winner_id=999999, loser_id=1001)],
    )
    snap_parent = {p.name for p in tmp_path.iterdir()}
    dry = update_v5(
        model_dir,
        matches=[bad_csv],
        cutoff_date="2025-01-10",
        advance_cutoff_empty=True,
        quarantine_out=q_path,
        dry_run=True,
    )
    assert dry["status"] == "dry_run"
    assert dry["quarantine_count"] == 0  # row avail_day 2025-01-18 > cutoff 2025-01-10
    assert not q_path.exists()
    assert {p.name for p in tmp_path.iterdir()} == snap_parent

    dry_q = update_v5(model_dir, matches=[bad_csv], quarantine_out=q_path, dry_run=True)
    assert dry_q["quarantine_count"] == 1
    assert dry_q["quarantine_path"] is None
    assert not q_path.exists()
    assert {p.name for p in tmp_path.iterdir()} == snap_parent

    # Run 3 updates with keep_backups=2 -> only 2 newest backups retained.
    r1 = update_v5(model_dir, cutoff_date="2025-01-10", advance_cutoff_empty=True, keep_backups=2)
    r2 = update_v5(model_dir, cutoff_date="2025-01-20", advance_cutoff_empty=True, keep_backups=2)
    r3 = update_v5(model_dir, cutoff_date="2025-01-30", advance_cutoff_empty=True, keep_backups=2)
    assert r1["data_cutoff"] == "2025-01-10"
    assert r2["data_cutoff"] == "2025-01-20"
    assert r3["data_cutoff"] == "2025-01-30"
    backups = list_bundle_backups(model_dir)
    assert len(backups) == 2

    # Rollback dry-run reports target state without changing model_dir.
    rb_dry = rollback_v5(model_dir, dry_run=True)
    assert rb_dry["status"] == "dry_run"
    assert rb_dry["data_cutoff"] == "2025-01-20"
    assert V5Bundle.load_state_only(model_dir)[0]["data_cutoff"] == "2025-01-30"

    # Rollback to latest restores 2025-01-20 and preserves the backup directory.
    rb = rollback_v5(model_dir)
    assert rb["status"] == "rolled_back"
    assert rb["data_cutoff"] == "2025-01-20"
    assert Path(rb["backup_path"]).is_dir()
    m_rb, s_rb, _, _ = V5Bundle.load_state_only(model_dir)
    assert m_rb["data_cutoff"] == "2025-01-20"
    assert s_rb.state_fingerprint() == fp0

    # Rollback rejects symlink backup and tampered SHA256SUMS.txt.
    sym = tmp_path / "sym_bak"
    os.symlink(backups[0], sym)
    with pytest.raises(UpdateV5Error, match="symbolic link"):
        rollback_v5(model_dir, sym)

    tampered = tmp_path / "tampered_bak"
    shutil.copytree(backups[0], tampered)
    (tampered / "stray.txt").write_text("oops", encoding="utf-8")
    with pytest.raises(PullWeightsError, match="stray"):
        rollback_v5(model_dir, tampered)


# ------------------------------------------------------------------ 10. CLI & lightweight imports & edge cases


def test_cli_json_errors_and_rollback_conflicts(
    sample_v5_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    csv_path = _write_csv(
        tmp_path / "m.csv",
        [_make_row(tourney_date="20250113", match_num="1", winner_id=1001, loser_id=1002)],
    )
    rc = run_update_v5_cli(
        _parse_cli(["--model-dir", str(model_dir), "--matches", str(csv_path), "--json"])
    )
    assert rc == 0
    out = capsys.readouterr().out
    payload = json.loads(out, parse_constant=lambda t: (_ for _ in ()).throw(AssertionError(t)))
    assert payload["status"] == "updated"
    assert payload["counts"]["accepted"] == 1

    # Invalid flag combination: --rollback with --matches exits 2.
    rc_bad = run_update_v5_cli(
        _parse_cli(["--model-dir", str(model_dir), "--rollback", "--matches", str(csv_path)])
    )
    assert rc_bad == 2
    assert "alcaraz update-v5:" in capsys.readouterr().err

    # --rollback --dry-run succeeds.
    rc_rb = run_update_v5_cli(
        _parse_cli(["--model-dir", str(model_dir), "--rollback", "--dry-run", "--json"])
    )
    assert rc_rb == 0
    assert json.loads(capsys.readouterr().out)["data_cutoff"] == "2024-12-30"

    # Missing model dir exits 2.
    rc_miss = run_update_v5_cli(_parse_cli(["--model-dir", str(tmp_path / "nope")]))
    assert rc_miss == 2
    assert "alcaraz update-v5:" in capsys.readouterr().err


def test_lightweight_import_loads_no_heavy_or_network_modules() -> None:
    code = (
        "import sys, json; "
        "import tennislab.alltier.update_v5 as u; "
        "blocked = ['numpy', 'scipy', 'sklearn', 'catboost', 'joblib', "
        "'urllib.request', 'urllib.error', 'http', 'http.client', 'socket', 'ssl']; "
        "loaded = [m for m in blocked if m in sys.modules]; "
        "print(json.dumps(loaded))"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == []


def test_cold_start_returning_player_and_keep_recent_years(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")

    # Simulate player 1010 being stale (>400d) and absent from live stream dicts while in directory.
    dp = model_dir / "directory.json"
    ddoc = json.loads(dp.read_text(encoding="utf-8"))
    for row in ddoc["players"]:
        if row[0] == 1010:
            row[11] = iso_day("2020-01-01")
    # Simulate player 1009 being stale (>2y) for keep_recent_years pruning.
    for row in ddoc["players"]:
        if row[0] == 1009:
            row[11] = iso_day("2020-01-01")
    dp.write_text(json.dumps(ddoc), encoding="utf-8")

    sp = model_dir / "state.json"
    sdoc = json.loads(sp.read_text(encoding="utf-8"))
    sdoc["base"]["players"].pop("1010", None)
    sdoc["k25"]["players"].pop("1010", None)
    sdoc["k2"]["players"].pop("1010", None)
    sdoc["p4"].pop("1010", None)
    sdoc["p2ac"]["players"].pop("1010", None)
    sdoc["p1b"].pop("1010", None)
    sp.write_text(json.dumps(sdoc), encoding="utf-8")

    csv_path = _write_csv(
        tmp_path / "return.csv",
        [_make_row(tourney_date="20250113", match_num="1", winner_id=1010, loser_id=1001)],
    )
    res = update_v5(model_dir, matches=[csv_path], keep_recent_years=2, no_backup=True)
    assert res["cold_start_returning_players"] == 1
    assert res["pruned_players"] == 1
    assert any("cold-started" in w for w in res["warnings"])
    assert list_bundle_backups(model_dir) == []
    _, s_after, h_after, d_after = V5Bundle.load_state_only(model_dir)
    assert 1009 not in d_after.by_id
    assert 1009 not in s_after.base.players
    assert 1009 not in h_after._states
    assert 1010 in d_after.by_id


def test_family_inference_quarantine_reasons_walkover_and_state_options(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    mp = model_dir / "manifest.json"
    mdoc = json.loads(mp.read_text(encoding="utf-8"))
    mdoc["state_options"] = {"allow_partial_df": True, "clear_stale_rank_pts": True}
    mp.write_text(json.dumps(mdoc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    _, _, _, d0 = V5Bundle.load_state_only(model_dir)
    n_1001_before = d0.by_id[1001].n_total_matches
    alias_src, alias_dst = next(iter(ALIAS_PID.items()))

    q_path = tmp_path / "q.csv"
    mixed = _write_csv(
        tmp_path / "mixed_custom.csv",
        [
            # Futures inferred from tourney_level="15".
            _make_row(
                tourney_id="2025-991",
                tourney_name="Valley M15",
                tourney_level="15",
                draw_size="32",
                tourney_date="20250113",
                match_num="1",
                round_name="R32",
                winner_id=1001,
                loser_id=1002,
            ),
            # Qualifying inferred from round="Q1".
            _make_row(
                tourney_id="2025-407",
                tourney_name="Rotterdam Q",
                tourney_level="A",
                draw_size="32",
                tourney_date="20250210",
                match_num="2",
                round_name="Q1",
                winner_id=1003,
                loser_id=1004,
            ),
            # Walkover does NOT increment n_total_matches; new minted numeric player survives reload.
            _make_row(
                tourney_id="2025-407",
                tourney_name="Rotterdam",
                tourney_level="A",
                draw_size="32",
                tourney_date="20250210",
                match_num="3",
                round_name="R32",
                winner_id=1001,
                loser_id=666666,
                score="W/O",
                with_stats=False,
                overrides={"loser_name": "Walkover Newcomer"},
            ),
            # Invalid rows quarantined.
            _make_row(tourney_date="20250230", match_num="10"),
            _make_row(tourney_date="20250210", match_num="11", winner_id="ABC123"),
            _make_row(
                tourney_date="20250210", match_num="12", winner_id=alias_src, loser_id=alias_dst
            ),
        ],
    )
    res = update_v5(
        model_dir,
        matches=[mixed],
        mint_new_players=True,
        date_lag_days=2,
        quarantine_out=q_path,
        allow_partial_df=False,  # explicit override of inherited True
    )
    assert res["counts"]["accepted"] == 3
    assert res["counts"]["quarantined"] == 3
    assert res["state_options"] == {"allow_partial_df": False, "clear_stale_rank_pts": True}
    # Latest row: Rotterdam R32 (2025-02-10 + 1 offset + 2 lag = 2025-02-13); Q1: +7 + 2 = 2025-02-19.
    assert res["data_cutoff"] == "2025-02-19"

    ledger = _load_ledger_from_bundle(model_dir)
    assert "atp_futures:2025-991/1" in ledger["exact"]
    assert "atp_qual_chall:2025-407/2" in ledger["exact"]

    _, _, _, d1 = V5Bundle.load_state_only(model_dir)
    # 1001 played 1 futures completed match + 1 walkover (walkover does not bump n_total_matches).
    assert d1.by_id[1001].n_total_matches == n_1001_before + 1
    assert d1.resolve("Walkover Newcomer").n_total_matches == 0

    with q_path.open(newline="", encoding="utf-8") as handle:
        reasons = {r["reason"] for r in csv.DictReader(handle)}
    assert reasons == {"invalid_tourney_date", "invalid_player_id", "same_player_id"}

    # Minted player ID exhaustion fails closed when next_mint_id == MINT_PID_MAX.
    lp = model_dir / "ingest_ledger.json"
    ldoc = json.loads(lp.read_text(encoding="utf-8"))
    ldoc["next_mint_id"] = MINT_PID_MAX
    lp.write_text(json.dumps(ldoc), encoding="utf-8")
    blank_csv = _write_csv(
        tmp_path / "blank.csv",
        [
            _make_row(
                tourney_date="20250303", match_num="1", winner_id="", overrides={"winner_name": "Z"}
            )
        ],
    )
    with pytest.raises(UpdateV5Error, match="exhausted"):
        update_v5(model_dir, matches=[blank_csv], mint_new_players=True)


def test_ledger_pruning_and_no_deferred_cli_flags(sample_v5_dir: Path, tmp_path: Path) -> None:
    root = argparse.ArgumentParser(prog="alcaraz")
    sub = root.add_subparsers(dest="command", required=True)
    parser = add_update_v5_subparser(sub)
    registered = {opt for action in parser._actions for opt in action.option_strings}
    forbidden = {
        "--source",
        "--format",
        "--wiki-events",
        "--wiki-title",
        "--wiki-meta",
        "--network",
        "--replay",
        "--auto-points",
        "--seed-points",
        "--seed-points-from",
        "--name-aliases",
        "--crosswalk",
    }
    assert registered.isdisjoint(forbidden)

    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    c1 = _write_csv(
        tmp_path / "m1.csv",
        [_make_row(tourney_date="20250113", match_num="1", winner_id=1001, loser_id=1002)],
    )
    update_v5(model_dir, matches=[c1])
    assert _load_ledger_from_bundle(model_dir)["exact"]

    # Advance > 450 days into 2026 -> old ledger entry pruned and covered_from_day clamped.
    update_v5(
        model_dir,
        cutoff_date="2026-06-01",
        advance_cutoff_empty=True,
        allow_post_2025=True,
        allow_future_cutoff=True,
    )
    ledger = _load_ledger_from_bundle(model_dir)
    assert ledger["exact"] == {}
    assert ledger["canonical"] == {}
    assert ledger["covered_from_day"] == iso_day("2026-06-01") - 450


def test_validation_guards_symlink_target_and_quarantine(
    sample_v5_dir: Path, tmp_path: Path
) -> None:
    model_dir = _copy_demo(sample_v5_dir, tmp_path / "model")
    sym_target = tmp_path / "sym_model"
    os.symlink(model_dir, sym_target)
    with pytest.raises(UpdateV5Error, match="symbolic link"):
        update_v5(sym_target)

    sym_q = tmp_path / "sym_q.csv"
    os.symlink(tmp_path / "real_q.csv", sym_q)
    with pytest.raises(UpdateV5Error, match="symbolic link"):
        update_v5(model_dir, quarantine_out=sym_q)

    with pytest.raises(UpdateV5Error, match="inside the target"):
        update_v5(model_dir, quarantine_out=model_dir / "q.csv")

    with pytest.raises(UpdateV5Error, match="keep_backups"):
        update_v5(model_dir, keep_backups=-1)

    with pytest.raises(UpdateV5Error, match="keep_recent_years"):
        update_v5(model_dir, keep_recent_years=0)

    with pytest.raises(UpdateV5Error, match="YYYY-MM-DD"):
        update_v5(model_dir, cutoff_date="20250115")

    with pytest.raises(UpdateV5Error, match="not found"):
        update_v5(model_dir, matches=[tmp_path / "missing.csv"])

    bad_hdr = _write_csv(tmp_path / "bad_hdr.csv", [{"a": "1"}], fieldnames=["a"])
    with pytest.raises(UpdateV5Error, match="required columns"):
        update_v5(model_dir, matches=[bad_hdr])
