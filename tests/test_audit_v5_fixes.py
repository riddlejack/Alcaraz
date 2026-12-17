"""Regression tests for Audit #1 and #2 V5, core, numerical, and CLI hardening fixes.

Strictly offline and synthetic (zero real player rows, zero network calls).
"""

from __future__ import annotations

import copy
import csv
import gzip
import io
import json
import math
import shutil
import sys
import tarfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from tennislab import cli, reproduce
from tennislab.alltier import (
    aliases_v5,
    ensemble_v4,
    ensemble_v5,
    format_v5,
    hazard_v5,
    kalman_v2,
    model,
    pointmodel,
    pool,
    props_v5,
    source,
    stages,
    state_v5,
    table,
)
from tennislab.chain.common import ChainError, atomic_csv, atomic_json, canonical_json

DEMO_DIR = Path("data/sample_v5")


def _copy_demo(tmp_path: Path) -> Path:
    dst = tmp_path / "bundle"
    shutil.copytree(DEMO_DIR, dst)
    return dst


def test_v5_bundle_rejects_joblib_by_default(tmp_path: Path) -> None:
    bundle_dir = _copy_demo(tmp_path)
    (bundle_dir / "models" / "evil.joblib").write_bytes(b"not-a-pickle")
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["hgb_members"] = [
        {"file": "models/evil.joblib", "cal_slope": 1.0, "window_seasons": 5}
    ]
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ChainError, match="legacy pickle/joblib"):
        ensemble_v5.V5Bundle.load(bundle_dir)


def test_v5_bundle_rejects_path_traversal_and_symlinks(tmp_path: Path) -> None:
    bundle_dir = _copy_demo(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")

    # Traversal via ".."
    m_path = bundle_dir / "manifest.json"
    base_manifest = json.loads(m_path.read_text(encoding="utf-8"))
    for bad in ("../outside.json", "/etc/passwd", "models\\tour_lr_v2.json", "models/x\x00.json"):
        m = copy.deepcopy(base_manifest)
        m["props_file"] = bad
        m_path.write_text(json.dumps(m), encoding="utf-8")
        with pytest.raises(ChainError):
            ensemble_v5.V5Bundle.load(bundle_dir)

    # Symlink member inside bundle directory
    link = bundle_dir / "link_props.json"
    link.symlink_to(outside)
    m = copy.deepcopy(base_manifest)
    m["props_file"] = "link_props.json"
    m_path.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(ChainError):
        ensemble_v5.V5Bundle.load(bundle_dir)


def test_v5_bundle_rejects_nan_json_and_nonfinite_params(tmp_path: Path) -> None:
    bundle_dir = _copy_demo(tmp_path)
    m_path = bundle_dir / "manifest.json"
    raw = m_path.read_text(encoding="utf-8").replace("0.5", "NaN", 1)
    m_path.write_text(raw, encoding="utf-8")
    with pytest.raises(ChainError):
        ensemble_v5.V5Bundle.load(bundle_dir)

    # Negative pool weight
    bundle_dir2 = _copy_demo(tmp_path / "neg")
    m2_path = bundle_dir2 / "manifest.json"
    m2 = json.loads(m2_path.read_text(encoding="utf-8"))
    m2["pool_weights"] = {"catboost_offset": -0.1, "hgb": 0.5, "tour_lr_v2": 0.6}
    m2_path.write_text(json.dumps(m2), encoding="utf-8")
    with pytest.raises(ChainError, match="nonnegative"):
        ensemble_v5.V5Bundle.load(bundle_dir2)


def test_v5_bundle_rejects_gzip_bomb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ensemble_v5, "_MAX_MEMBER_JSON_BYTES", 1024)
    bundle_dir = _copy_demo(tmp_path)
    bomb = gzip.compress(b"{" + b" " * 4096 + b"}", mtime=0)
    (bundle_dir / "props.json.gz").write_bytes(bomb)
    m_path = bundle_dir / "manifest.json"
    m = json.loads(m_path.read_text(encoding="utf-8"))
    m["props_file"] = "props.json.gz"
    m_path.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(ChainError):
        ensemble_v5.V5Bundle.load(bundle_dir)


def test_pure_json_hgb_rejects_cycles_and_bad_shapes() -> None:
    # Cycle: node 0 -> (1, 1), node 1 -> (0, 0)
    cyclic = {
        "format": "hgb-json-1",
        "baseline": 0.0,
        "n_features": 2,
        "trees": [[[0, 1], [0.5, 0.5], [False, False], [1, 0], [1, 0], [0.0, 0.0]]],
    }
    with pytest.raises(ChainError):
        ensemble_v5.PureJSONHGB.from_dict(cyclic)

    # Feature index out of range
    oob = {
        "format": "hgb-json-1",
        "baseline": 0.0,
        "n_features": 1,
        "trees": [[[2], [0.5], [False], [0], [0], [0.0]]],
    }
    with pytest.raises(ChainError):
        ensemble_v5.PureJSONHGB.from_dict(oob)

    # Valid single-leaf tree rejects wrong feature dimension at predict_proba
    valid = {
        "format": "hgb-json-1",
        "baseline": 0.0,
        "n_features": 2,
        "trees": [[[-1], [0.0], [False], [0], [0], [0.25]]],
    }
    est = ensemble_v5.PureJSONHGB.from_dict(valid)
    with pytest.raises((ValueError, ChainError)):
        est.predict_proba(np.zeros((3, 5), dtype=np.float64))


def test_v5_bundle_save_and_load_state_only_roundtrip(tmp_path: Path) -> None:
    bundle_dir = _copy_demo(tmp_path)
    manifest, streams, hstream, directory = ensemble_v5.V5Bundle.load_state_only(bundle_dir)
    fp_before = streams.state_fingerprint()
    out = tmp_path / "state_out"
    out.mkdir()
    files = ensemble_v5.V5Bundle.save_state_only(
        out, streams, hstream, directory, compress_state=True
    )
    assert files == {
        "state": "state.json.gz",
        "hazard_state": "hazard_state.json.gz",
        "directory": "directory.json.gz",
    }
    manifest2 = copy.deepcopy(manifest)
    manifest2["files"] = files
    (out / "manifest.json").write_text(json.dumps(manifest2), encoding="utf-8")
    _, streams2, _, dir2 = ensemble_v5.V5Bundle.load_state_only(out)
    assert streams2.state_fingerprint() == fp_before
    assert len(dir2.by_id) == len(directory.by_id)


def test_hazard_stream_replay_and_rollback_in_option_c() -> None:
    bundle = ensemble_v5.V5Bundle.load(DEMO_DIR)
    ea = bundle.directory.resolve("Player A")
    eb = bundle.directory.resolve("Player B")
    ec = bundle.directory.resolve("Player C")
    before_streams = bundle.streams.state_fingerprint()
    before_hazard = json.dumps(bundle.hazard_stream.to_dict(), sort_keys=True)

    next_day = bundle.streams.cutoff_day + 1
    rec = state_v5.MatchRecord(
        row_id="atp_tour:2025-9999/1",
        family="atp_tour",
        season=2025,
        tier="tour",
        tourney_id="2025-9999",
        tourney_name="Test Open",
        tourney_level="A",
        match_num=1,
        surface="Hard",
        indoor=0,
        best_of=3,
        draw_size=32.0,
        round_name="R32",
        round_sort=state_v5.ROUND_SORT["R32"],
        tourney_day=next_day,
        query_day=next_day,
        avail_day=next_day,
        year=2025,
        month=1,
        doy=1,
        avail_year=2025,
        avail_month=1,
        is_team=False,
        is_united_cup=False,
        venue_code="9999",
        host_ioc="USA",
        lab_match_id="",
        player_a=min(ea.player_id, ec.player_id),
        player_b=max(ea.player_id, ec.player_id),
        winner_id=ea.player_id,
        loser_id=ec.player_id,
        status=table.COMPLETED,
        unsplit_played=False,
        played=True,
        comp_or_ret=True,
        is_comp=True,
        is_ret=False,
        is_wo=False,
        ret_status_known=True,
        gw=12.0,
        gl=4.0,
        sw=2,
        sl=0,
        tb_w=0,
        tb_l=0,
        any_tb=0,
        minutes=75.0,
        est_mins=75.0,
        stats_ok=False,
        anat_ok=False,
        bp_ok=False,
        w_svpt=math.nan,
        w_svwon=math.nan,
        w_1stin=math.nan,
        w_1stwon=math.nan,
        w_2ndwon=math.nan,
        w_ace=math.nan,
        w_df=math.nan,
        w_bps=math.nan,
        w_bpf=math.nan,
        l_svpt=math.nan,
        l_svwon=math.nan,
        l_1stin=math.nan,
        l_1stwon=math.nan,
        l_2ndwon=math.nan,
        l_ace=math.nan,
        l_df=math.nan,
        l_bps=math.nan,
        l_bpf=math.nan,
        w_rank=10.0,
        l_rank=20.0,
        w_rank_pts=3000.0,
        l_rank_pts=2000.0,
        w_age=24.0,
        l_age=25.0,
        w_ht=185.0,
        l_ht=185.0,
        w_hand="R",
        l_hand="R",
        w_ioc="ESP",
        l_ioc="USA",
        w_entry="",
        l_entry="",
        w_seed=1.0,
        l_seed=2.0,
    )
    pred = bundle.predict_pair_ids(
        ea,
        eb,
        surface="Hard",
        best_of=3,
        match_date="2025-01-01",
        round_name="R16",
        precedence_matches=(rec,),
        tourney_id="2025-9999",
    )
    assert 0.0 < pred.moneyline["p_a"] < 1.0
    assert bundle.streams.state_fingerprint() == before_streams
    assert json.dumps(bundle.hazard_stream.to_dict(), sort_keys=True) == before_hazard


def test_predict_validation_and_tournament_defaults() -> None:
    bundle = ensemble_v5.V5Bundle.load(DEMO_DIR)
    ea = bundle.directory.resolve("Player A")
    eb = bundle.directory.resolve("Player B")
    with pytest.raises(ValueError, match="round"):
        bundle.predict_pair_ids(ea, eb, round_name="NOTAROUND")

    # Non-tour prediction accepts a known tour tournament name without corrupting venue code
    pred_ch = bundle.predict_pair_ids(ea, eb, tier="challenger", tournament="Wimbledon")
    assert 0.0 < pred_ch.moneyline["p_a"] < 1.0

    # Whitespace tournament string treated as None
    pred_ws = bundle.predict_pair_ids(ea, eb, tournament="   ")
    assert 0.0 < pred_ws.moneyline["p_a"] < 1.0

    # Case/punctuation-insensitive aliases
    for name, expected_indoor in (
        ("French Open", 0),
        ("roland-garros", 0),
        ("paris bercy", 1),
        ("Paris Masters", 1),
        ("ATP Finals", 1),
        ("Davis Cup Finals", 1),
        ("Laver Cup", 1),
    ):
        _, _, _, _, ind = state_v5.infer_tournament_defaults(
            name,
            surface="Clay" if "roland" in name.lower() or "french" in name.lower() else "Hard",
            best_of=3,
            year=2026,
        )
        assert ind == expected_indoor, (name, ind)


def test_player_directory_unicode_digit_and_duplicate_full_names() -> None:
    e1 = state_v5.PlayerEntry(player_id=1, name="Julian Alonso", ioc="ESP", last_match_day=100)
    e2 = state_v5.PlayerEntry(player_id=2, name="Julian Alonso", ioc="ESP", last_match_day=100)
    directory = state_v5.PlayerDirectory([e1, e2], cutoff_day=100)

    # Non-ASCII superscript digit must not raise ValueError in int()
    with pytest.raises(state_v5.PlayerResolutionError):
        directory.resolve("²")

    # Exact full-name collision includes disambiguating IDs
    with pytest.raises(state_v5.PlayerResolutionError) as exc:
        directory.resolve("Julian Alonso")
    assert exc.value.ambiguous
    assert any("id 1" in s for s in exc.value.suggestions)
    assert any("id 2" in s for s in exc.value.suggestions)
    assert directory.resolve("2").player_id == 2


def test_state_v5_year_guard_rankings_and_flat_tar(tmp_path: Path) -> None:
    with pytest.raises((ValueError, ChainError)):
        state_v5._assert_year_allowed(2027, max_year=2026, allow_post_2025=True, label="test")

    # Flat tarball (<prefix>/atp_matches_2024.csv, no /atp/ subdir)
    tar_path = tmp_path / "flat.tar.gz"
    csv_text = (
        b"tourney_id,tourney_name,surface,draw_size,tourney_level,tourney_date,match_num,"
        b"winner_id,winner_name,loser_id,loser_name,score,best_of,round\n"
        b"2024-0404,Test,Hard,32,A,20240101,1,1,Alpha One,2,Beta Two,6-4 6-4,3,R32\n"
    )
    with tarfile.open(tar_path, "w:gz") as tf:
        info = tarfile.TarInfo("repo/atp_matches_2024.csv")
        info.size = len(csv_text)
        tf.addfile(info, io.BytesIO(csv_text))
    recs, _, _ = state_v5.load_archive_records_v5(
        tar_path, min_year=2024, max_year=2024, cutoff_date="2024-12-30"
    )
    assert len(recs) == 1

    # clear_stale_rank_pts uses tourney_day for match-row rank freshness
    row = {
        "tourney_id": "2024-0404",
        "tourney_name": "Test",
        "surface": "Hard",
        "draw_size": "32",
        "tourney_level": "A",
        "tourney_date": "20240101",
        "match_num": "1",
        "winner_id": "1",
        "winner_name": "Alpha One",
        "loser_id": "2",
        "loser_name": "Beta Two",
        "score": "6-4 6-4",
        "best_of": "3",
        "round": "F",
        "winner_rank": "5",
        "winner_rank_points": "4000",
    }
    tday = int(source.compact_date("20240101"))
    dmap: dict[int, state_v5.PlayerEntry] = {}
    state_v5.build_records_from_rows(
        [("atp_tour", 2024, row)], dmap, clear_stale_rank_pts=True, mutate_directory=True
    )
    assert dmap[1].last_rank_day == tday


def test_aliases_v5_era_split_and_exact_map() -> None:
    assert aliases_v5.canonical_pid(214862) == 212670
    assert aliases_v5.canonical_pid(118808, year=2003) == 118808
    assert aliases_v5.canonical_pid(118808, year=2022) == 209226
    assert aliases_v5.canonical_pid(103031, year=2001) == 103031
    assert aliases_v5.canonical_pid(103031, year=2025) == 211655
    assert aliases_v5.canonical_pid_str("103031", year=2026) == "211655"
    assert aliases_v5.canonical_pid_str("103031", year=1999) == "103031"


def test_format_v5_nan_ansi_unicode_and_ascii_only() -> None:
    with pytest.raises(ValueError):
        format_v5.fair_decimal_odds(float("nan"))
    with pytest.raises(ValueError):
        format_v5.fair_american_odds(float("nan"))

    assert format_v5._display_width("ab") == 2
    assert format_v5._display_width("田中") == 4
    assert format_v5._display_width("e\u0301") == 1

    bundle = ensemble_v5.V5Bundle.load(DEMO_DIR)
    payload: dict[str, Any] = bundle.predict("Player A", "Player B", surface="hard").to_dict()
    payload["player_a"]["name"] = "\x1b[31mEvil\x1b[0m\x1b]0;title\x07\nName"
    card = format_v5.format_match_card(payload, color=False)
    assert "\x1b" not in card
    assert "Evil Name" in card or "Evil" in card

    ascii_card = format_v5.format_match_card(payload, color=False, ascii_only=True)
    ascii_card.encode("ascii")


def test_numerical_and_core_guards(tmp_path: Path) -> None:
    # pointmodel.tiebreak(1, 1) and (0, 0) avoid 0/0 NaN; NaN inputs stay NaN
    tb = pointmodel.tiebreak(np.array([1.0, 0.0, np.nan]), np.array([1.0, 0.0, 0.5]))
    assert tb[0] == pytest.approx(0.5)
    assert tb[1] == pytest.approx(0.5)
    assert math.isnan(tb[2])

    # props_v5.interp2d_bilinear NaN does not raise IndexError
    grid = np.ones((5, 5), dtype=np.float64) * 0.4
    out = props_v5.interp2d_bilinear(
        grid, np.array([np.nan, 0.5]), np.array([0.5, 0.5]), 0.3, 0.1, 5
    )
    assert math.isnan(out[0])
    assert out[1] == pytest.approx(0.4)

    # source.number rejects inf/-inf
    assert math.isnan(source.number("inf"))
    assert math.isnan(source.number("-inf"))

    # pool.mean_logit rejects empty members
    with pytest.raises(pool.PoolError):
        pool.mean_logit([])

    # table.matrix_arrays handles 0-row CSV with shape (0, k)
    header = ",".join((*table.MATRIX_META, "a", "b", "c", "level", *table.MATRIX_TARGETS)) + "\n"
    arrs = table.matrix_arrays(header, {"signed": ["a", "b"], "context": ["c"]})
    assert arrs["signed"].shape == (0, 2)
    assert arrs["context"].shape == (0, 1 + len(table.LEVELS))
    assert arrs["targets"].shape == (0, len(table.MATRIX_TARGETS))

    # kalman_v2.gh5_match_win_prob handles extreme eta and scalar/array broadcasting
    p_ext = kalman_v2.gh5_match_win_prob(
        np.array([1000.0, -1000.0]),
        np.array([0.0]),
        np.array([0.0]),
        np.array([0.0]),
        0.0,
        np.array([3.0]),
    )
    assert np.all(np.isfinite(p_ext))
    assert p_ext[0] > 0.999 and p_ext[1] < 0.001

    # ensemble_v4.pool_v4_logits rejects negative weights
    with pytest.raises((ValueError, ChainError)):
        ensemble_v4.pool_v4_logits(
            np.array([0.6]),
            np.array([0.5]),
            np.array([0.5]),
            weights={"catboost_offset": -1.0, "tour_lr_v2": 1.0, "hgb": 1.0},
        )

    # chain.common rejects NaN in canonical_json and atomic_json; atomic_csv succeeds cleanly
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})
    with pytest.raises(ValueError):
        atomic_json(tmp_path / "bad.json", {"x": float("inf")})
    atomic_csv(tmp_path / "ok.csv", ["a"], [{"a": 1}])
    assert (tmp_path / "ok.csv").read_text(encoding="utf-8").splitlines() == ["a", "1"]

    # reproduce.compare_nested flags negative/NaN tolerance and non-finite expected floats
    assert reproduce.compare_nested({"a": 1.0}, {"a": 1.0}, -0.1)
    assert reproduce.compare_nested({"a": 1.0}, {"a": 1.0}, float("nan"))
    assert reproduce.compare_nested({"a": 1.0}, {"a": float("nan")}, 0.1)

    # hazard_v5 StandardizedL2LogReg validates shapes & std > 0
    with pytest.raises(ValueError):
        hazard_v5.StandardizedL2LogReg.from_dict({"mean": [0.0], "std": [0.0], "coef": [0.0, 1.0]})

    # train_v5_bundle rejects empty windows and invalid threads
    with pytest.raises(ValueError):
        ensemble_v5.train_v5_bundle(DEMO_DIR / "synthetic_archive", tmp_path / "m", windows=())
    with pytest.raises(ValueError):
        ensemble_v5.train_v5_bundle(DEMO_DIR / "synthetic_archive", tmp_path / "m", threads=0)
    with pytest.raises(ValueError):
        ensemble_v5.train_v5_bundle(DEMO_DIR / "synthetic_archive", tmp_path / "m", threads=True)

    # resolve_bundle_dir rejects demo + model_dir
    with pytest.raises(ValueError):
        ensemble_v5.resolve_bundle_dir(tmp_path, demo=True)

    # model / stages path-traversal and workers guards
    assert model._safe_segment("ok_name", label="test") == "ok_name"
    with pytest.raises(ChainError):
        model._safe_segment("../escape", label="test")
    with pytest.raises(ChainError):
        stages.workers({"workers": "abc"})


def test_cli_prog_demo_hints_and_missing_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["alcaraz"])
    parser = cli.build_parser()
    assert parser.prog == "alcaraz"
    assert ":mod:" not in (parser.description or "")

    # Missing bundle prints pull-weights hint
    rc = cli.main(["predict", "Player A", "Player B", "--model-dir", str(tmp_path / "nope")])
    assert rc == 2
    err = capsys.readouterr().err
    assert "pull-weights" in err

    # Corrupt bundle (manifest exists, referenced file missing) reports real error instead of missing-bundle hint
    bad = _copy_demo(tmp_path)
    (bad / "props.json").unlink()
    rc = cli.main(["predict", "Player A", "Player B", "--model-dir", str(bad)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "pull-weights" not in err

    # --demo unknown player lists synthetic demo player names
    rc = cli.main(["predict", "NoSuchPlayer", "Player B", "--demo"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "Demo bundle players:" in err
    assert "Player A" in err

    # --demo and --model-dir are mutually exclusive
    with pytest.raises(SystemExit) as exc:
        cli.main(["predict", "Player A", "Player B", "--demo", "--model-dir", str(tmp_path)])
    assert exc.value.code == 2

    # Empty --file is rejected
    with pytest.raises(SystemExit) as exc:
        cli.main(["predict", "--file", ""])
    assert exc.value.code == 2


def test_cli_batch_csv_malformed_and_json_strict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Valid demo JSON is strict RFC 8259
    rc = cli.main(["predict", "Player A", "Player B", "--demo", "--json"])
    assert rc == 0
    raw = capsys.readouterr().out
    parsed = json.loads(raw, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    assert parsed["is_demo"] is True

    # Empty CSV without required columns returns exit 2
    bad_csv = tmp_path / "bad.csv"
    with bad_csv.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerow(["foo", "bar"])
    assert cli.main(["predict", "--demo", "--file", str(bad_csv)]) == 2


def test_make_sample_v5_requires_repo_root(tmp_path: Path) -> None:
    import subprocess

    script = Path("tools/make_sample_v5.py").resolve()
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "pyproject.toml" in proc.stderr
