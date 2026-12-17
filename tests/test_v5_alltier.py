"""Integrity, causality, symmetry, hygiene, head, and CLI tests for Alcaraz 5.0.

Strictly offline and synthetic (zero real player rows, zero 2026 data access).
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import json
import math
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import tennislab
from tennislab import cli
from tennislab.alltier import (
    ensemble_v5,
    features_v4,
    format_v5,
    hazard_v5,
    kalman_v25,
    pointmodel,
    props_v5,
    state_v5,
    table,
)
from tennislab.alltier.source import to_day

# ------------------------------------------------------------------ helpers


def _make_record(
    *,
    row_id: str,
    tourney_id: str,
    tourney_name: str = "Test Open",
    tourney_level: str = "A",
    tier: str = "tour",
    surface: str = "Hard",
    indoor: int = 0,
    best_of: int = 3,
    draw_size: float = 32.0,
    round_name: str = "R32",
    match_num: int = 1,
    query_day: int,
    avail_day: int | None = None,
    winner_id: int = 1,
    loser_id: int = 2,
    score: str = "6-4 6-3",
    w_svpt: float = 60.0,
    w_svwon: float = 44.0,
    l_svpt: float = 62.0,
    l_svwon: float = 34.0,
    is_team: bool = False,
    unsplit_played: bool = False,
) -> state_v5.MatchRecord:
    a_day = query_day if avail_day is None else avail_day
    q_yr, q_mo, q_doy = state_v5._date_parts(query_day)
    a_yr, a_mo, _ = state_v5._date_parts(a_day)
    st, gw, gl, sw, sl, tbw, tbl = state_v5.parse_score_v5(
        score, unsplit_played=unsplit_played, tier=tier
    )
    ret_known = st in (table.COMPLETED, table.RETIRED)
    played = st not in (table.WALKOVER, table.UNKNOWN, state_v5.PLAYED_UNSPLIT) or unsplit_played
    comp_or_ret = ret_known or (st == state_v5.PLAYED_UNSPLIT and unsplit_played)
    stats_ok = ret_known and w_svpt > 0 and l_svpt > 0 and w_svwon <= w_svpt and l_svwon <= l_svpt
    return state_v5.MatchRecord(
        row_id=row_id,
        family="atp_tour"
        if tier == "tour"
        else ("atp_futures" if tier == "futures" else "atp_qual_chall"),
        season=q_yr,
        tier=tier,
        tourney_id=tourney_id,
        tourney_name=tourney_name,
        tourney_level=tourney_level,
        match_num=match_num,
        surface=surface,
        indoor=indoor,
        best_of=best_of,
        draw_size=draw_size,
        round_name=round_name,
        round_sort=state_v5.ROUND_SORT.get(round_name, 99),
        tourney_day=query_day,
        query_day=query_day,
        avail_day=a_day,
        year=q_yr,
        month=q_mo,
        doy=q_doy,
        avail_year=a_yr,
        avail_month=a_mo,
        is_team=is_team,
        is_united_cup=tourney_id.endswith("-9900"),
        venue_code=tourney_id.split("-", 1)[1]
        if (tier == "tour" and not is_team and "-" in tourney_id)
        else None,
        host_ioc=state_v5.resolve_host_ioc_v5(tourney_name, q_yr),
        lab_match_id="",
        player_a=min(winner_id, loser_id),
        player_b=max(winner_id, loser_id),
        winner_id=winner_id,
        loser_id=loser_id,
        status=st,
        unsplit_played=unsplit_played,
        played=played,
        comp_or_ret=comp_or_ret,
        is_comp=st == table.COMPLETED,
        is_ret=st == table.RETIRED,
        is_wo=st == table.WALKOVER,
        ret_status_known=ret_known,
        gw=float(gw),
        gl=float(gl),
        sw=sw,
        sl=sl,
        tb_w=tbw,
        tb_l=tbl,
        any_tb=1 if (tbw + tbl) > 0 else 0,
        minutes=85.0 if stats_ok else math.nan,
        est_mins=85.0 if stats_ok else 0.0,
        stats_ok=stats_ok,
        anat_ok=stats_ok,
        bp_ok=stats_ok,
        w_svpt=w_svpt if stats_ok else 0.0,
        w_svwon=w_svwon if stats_ok else 0.0,
        w_1stin=38.0 if stats_ok else 0.0,
        w_1stwon=min(32.0, w_svwon) if stats_ok else 0.0,
        w_2ndwon=max(0.0, w_svwon - 32.0) if stats_ok else 0.0,
        w_ace=6.0 if stats_ok else 0.0,
        w_df=2.0 if stats_ok else 0.0,
        w_bps=3.0 if stats_ok else 0.0,
        w_bpf=4.0 if stats_ok else 0.0,
        l_svpt=l_svpt if stats_ok else 0.0,
        l_svwon=l_svwon if stats_ok else 0.0,
        l_1stin=36.0 if stats_ok else 0.0,
        l_1stwon=min(24.0, l_svwon) if stats_ok else 0.0,
        l_2ndwon=max(0.0, l_svwon - 24.0) if stats_ok else 0.0,
        l_ace=3.0 if stats_ok else 0.0,
        l_df=4.0 if stats_ok else 0.0,
        l_bps=2.0 if stats_ok else 0.0,
        l_bpf=6.0 if stats_ok else 0.0,
        w_rank=20.0,
        l_rank=50.0,
        w_rank_pts=2000.0,
        l_rank_pts=900.0,
        w_age=24.0,
        l_age=26.0,
        w_ht=188.0,
        l_ht=184.0,
        w_hand="R",
        l_hand="L",
        w_ioc="USA",
        l_ioc="ESP",
        w_entry="",
        l_entry="",
        w_seed=4.0,
        l_seed=math.nan,
    )


def _assert_no_per_player_retirement_keys(obj: Any, path: str = "root") -> None:
    forbidden_exact = {"r_a", "r_b", "ret_a", "ret_b", "side_a", "side_b"}
    forbidden_fragments = (
        "player_a_risk",
        "player_b_risk",
        "player_a_ret",
        "player_b_ret",
        "p_ret_a",
        "p_ret_b",
        "hazard_a",
        "hazard_b",
        "injury",
    )
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            assert kl not in forbidden_exact, f"Forbidden per-player risk key {k!r} at {path}"
            if "completion_risk" in path:
                assert "player" not in kl and "name" not in kl and "side" not in kl, (
                    f"Forbidden player-scoped key {k!r} at {path}"
                )
            for frag in forbidden_fragments:
                assert frag not in kl, f"Forbidden per-player risk key {k!r} at {path}"
            _assert_no_per_player_retirement_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_per_player_retirement_keys(item, f"{path}[{idx}]")


# ------------------------------------------------------------------ 1. Bug-fix regressions & V4 non-regression


def test_fill_indoor_static_v5_and_v4_untouched() -> None:
    indoor_in = np.array([-1, -1, -1, -1, -1, -1, 0, -1], dtype=np.int8)
    names = [
        "Rotterdam CH",
        "Paris Masters Q",
        "Lyon CH",
        "Any Venue CH",
        "Masters Cup",
        "Tour Finals",
        "Rotterdam CH",
        "Bergamo CH",
    ]
    surfaces = ["Hard", "Hard", "Clay", "Carpet", "Hard", "Hard", "Hard", "Hard"]
    seasons = [2023, 2023, 2023, 2006, 2003, 2004, 2023, 2024]

    v5_out = state_v5.fill_indoor_static_v5(indoor_in, names, surfaces, seasons)
    assert v5_out.tolist() == [1, 1, -1, 1, 0, 0, 0, 1]

    # Frozen V4 fill_indoor_static must remain strictly untouched (does NOT strip " CH" or force Carpet).
    v4_out = kalman_v25.fill_indoor_static(indoor_in, names, surfaces, seasons)
    assert v4_out[0] == -1, "V4 fill_indoor_static was mutated for ' CH'!"
    assert v4_out[1] == 1
    assert v4_out[3] == -1, "V4 fill_indoor_static was mutated for Carpet!"
    assert v4_out[4] == 0 and v4_out[5] == 0
    assert v4_out[7] == -1


def test_resolve_host_ioc_v5_and_v4_untouched() -> None:
    assert state_v5.resolve_host_ioc_v5("Astana CH", 2023) == "KAZ"
    assert state_v5.resolve_host_ioc_v5("Paris Masters Q", 2024) == "FRA"
    assert state_v5.resolve_host_ioc_v5("Rotterdam CH Q", 2024) == "NED"
    # V4 resolver stays unchanged.
    assert features_v4.resolve_host_ioc("Astana CH", 2023) is None


def test_qf_is_not_qualifying_round() -> None:
    for q_rnd in ("Q1", "Q2", "Q3", "Q4"):
        assert state_v5.is_qualifying_round(q_rnd)
    for main_rnd in ("QF", "SF", "F", "R16", "R32", "R64", "R128", "RR", "BR"):
        assert not state_v5.is_qualifying_round(main_rnd)


def test_futures_played_unsplit_sentinel_does_not_dilute_retirement_state() -> None:
    d0 = to_day(dt.date(2024, 3, 1))
    d1 = to_day(dt.date(2024, 3, 10))
    d2 = to_day(dt.date(2024, 3, 20))
    d3 = to_day(dt.date(2024, 3, 30))

    st, *_ = state_v5.parse_score_v5("Played", tier="futures")
    assert st == state_v5.PLAYED_UNSPLIT
    st_blank, *_ = state_v5.parse_score_v5("", tier="futures")
    assert st_blank == state_v5.PLAYED_UNSPLIT
    st_flag, *_ = state_v5.parse_score_v5("", unsplit_played=True)
    assert st_flag == state_v5.PLAYED_UNSPLIT

    # Player 2 retires on d0, then plays an unsplit Futures match on d1 (unknown ret status),
    # then a query runs on d2. ret_last MUST remain 1.0 (not overwritten with 0.0!).
    r_ret = _make_record(
        row_id="t:1",
        tourney_id="2024-100",
        query_day=d0,
        winner_id=1,
        loser_id=2,
        score="6-4 2-0 RET",
    )
    r_unsplit = _make_record(
        row_id="f:1",
        tourney_id="2024-900",
        tier="futures",
        tourney_level="15",
        query_day=d1,
        winner_id=3,
        loser_id=2,
        score="Played",
        unsplit_played=True,
    )
    r_comp = _make_record(
        row_id="t:2", tourney_id="2024-101", query_day=d2, winner_id=2, loser_id=3, score="6-3 6-4"
    )

    streams = state_v5.V5StreamBundle()
    streams.release(r_ret)
    assert streams.p1b.players[2].ret_last == 1.0
    streams.release(r_unsplit)
    assert streams.p1b.players[2].ret_last == 1.0, "PLAYED_UNSPLIT diluted ret_last to 0.0!"
    assert len(streams.base.players[2].ret) == 1
    assert streams.base.players[2].elo != 1400.0  # played outcome still updates Elo

    # A known completed match DOES reset ret_last to 0.0.
    streams.release(r_comp)
    assert streams.p1b.players[2].ret_last == 0.0

    # HazardStreamV5 completely ignores PLAYED_UNSPLIT & Futures rows (no denominator inflation).
    hs = hazard_v5.HazardStreamV5()
    for r in (r_ret, r_unsplit):
        hs.observe_match(
            day=r.query_day,
            tourney_id=r.tourney_id,
            round_sort=r.round_sort,
            tier=r.tier,
            status=r.status,
            winner_id=r.winner_id,
            loser_id=r.loser_id,
            best_of=r.best_of,
            completed_sets=r.sw + r.sl,
            total_games=int(r.gw + r.gl),
            minutes=r.minutes,
        )
    # Also test a tour-tier PLAYED_UNSPLIT row directly: must also be ignored.
    hs.observe_match(
        day=d3,
        tourney_id="2024-102",
        round_sort=8,
        tier="tour",
        status=state_v5.PLAYED_UNSPLIT,
        winner_id=2,
        loser_id=3,
        best_of=3,
        completed_sets=0,
        total_games=0,
        minutes=math.nan,
    )
    feat = hs.extract_side_features(
        pid=2,
        opp_id=1,
        day=d3 + 5,
        month=4,
        tourney_id="2024-200",
        round_name="R32",
        round_sort=8,
        tier="tour",
        tourney_level="A",
        surface="Hard",
        indoor=0,
        best_of=3,
    )
    idx_eb = hazard_v5.HAZARD_FEATURE_NAMES.index("career_ret_rate_eb")
    # Only the 1 retired tour match was observed: (1 + 0.45) / (1 + 30.0).
    assert math.isclose(feat[idx_eb], 1.45 / 31.0, rel_tol=1e-12)


# ------------------------------------------------------------------ 2. Option C causality, rollback & planted-leak controls


def test_option_c_planted_leak_controls_and_rollback() -> None:
    d_prev = to_day(dt.date(2024, 5, 1))
    d_r32 = to_day(dt.date(2024, 5, 14))
    d_r16 = to_day(dt.date(2024, 5, 15))
    d_qf = to_day(dt.date(2024, 5, 16))
    d_q_avail = to_day(dt.date(2024, 5, 20))  # conservative +7d qualifying release

    prior_global = _make_record(
        row_id="t:prev", tourney_id="2024-100", query_day=d_prev, winner_id=1, loser_id=5
    )
    qual_earlier = _make_record(
        row_id="q:1",
        tourney_id="2024-500",
        tier="qualifying",
        round_name="Q3",
        query_day=d_q_avail,
        avail_day=d_q_avail,
        winner_id=1,
        loser_id=6,
        w_svwon=52.0,
    )
    r32_earlier = _make_record(
        row_id="t:r32a",
        tourney_id="2024-500",
        round_name="R32",
        query_day=d_r32,
        avail_day=d_r32,
        winner_id=1,
        loser_id=7,
        w_svwon=50.0,
    )
    r16_target = _make_record(
        row_id="t:r16a",
        tourney_id="2024-500",
        round_name="R16",
        query_day=d_r16,
        avail_day=d_r16,
        winner_id=1,
        loser_id=2,
    )
    r16_same_round = _make_record(
        row_id="t:r16b",
        tourney_id="2024-500",
        round_name="R16",
        match_num=2,
        query_day=d_r16,
        avail_day=d_r16,
        winner_id=2,
        loser_id=8,
    )
    qf_future = _make_record(
        row_id="t:qfa",
        tourney_id="2024-500",
        round_name="QF",
        query_day=d_qf,
        avail_day=d_qf,
        winner_id=1,
        loser_id=3,
    )
    other_event_r32 = _make_record(
        row_id="t:other",
        tourney_id="2024-422",
        round_name="R32",
        query_day=d_r32,
        avail_day=d_r32,
        winner_id=1,
        loser_id=9,
    )
    rr_earlier = _make_record(
        row_id="t:rr",
        tourney_id="2024-500",
        round_name="RR",
        query_day=d_r32,
        avail_day=d_r32,
        winner_id=1,
        loser_id=10,
    )

    base_records = [
        prior_global,
        qual_earlier,
        r32_earlier,
        r16_target,
        r16_same_round,
        qf_future,
        other_event_r32,
        rr_earlier,
    ]
    ds_optc, _ = state_v5.build_v5_feature_dataset(
        base_records, enable_precedence=True, min_emit_year=2024, max_emit_year=2024
    )
    ds_d2, _ = state_v5.build_v5_feature_dataset(
        base_records, enable_precedence=False, min_emit_year=2024, max_emit_year=2024
    )

    def _row_idx(ds: dict[str, Any], rid: str) -> int:
        return int(np.flatnonzero(ds["row_id"] == rid)[0])

    i_oc = _row_idx(ds_optc, "t:r16a")
    i_d2 = _row_idx(ds_d2, "t:r16a")
    # Earlier Q3 + R32 were unreleased at D-2 (d_r16 - 2), so Option C MUST include them (and change features).
    assert ds_optc["prec_n_qual"][i_oc] == 1
    assert ds_optc["prec_n_main"][i_oc] == 1
    assert ds_d2["prec_n_qual"][i_d2] == 0 and ds_d2["prec_n_main"][i_d2] == 0
    assert not np.allclose(ds_optc["signed"][i_oc], ds_d2["signed"][i_d2], equal_nan=True)

    # Planted-leak invariance: mutating same-round, future-round, RR, and cross-event matches
    # MUST NOT alter t:r16a's Option C feature vector by a single bit!
    mutated = copy.deepcopy(base_records)
    for r in mutated:
        if r.row_id in ("t:r16b", "t:qfa", "t:other", "t:rr"):
            r.winner_id, r.loser_id = r.loser_id, r.winner_id
            r.w_svwon = 59.0
    ds_mut, _ = state_v5.build_v5_feature_dataset(
        mutated, enable_precedence=True, min_emit_year=2024, max_emit_year=2024
    )
    i_mut = _row_idx(ds_mut, "t:r16a")
    np.testing.assert_array_equal(ds_optc["signed"][i_oc], ds_mut["signed"][i_mut])
    np.testing.assert_array_equal(ds_optc["context"][i_oc], ds_mut["context"][i_mut])

    # Mutating strictly earlier R32 DOES change Option C (and does NOT change D-2!).
    mut_r32 = copy.deepcopy(base_records)
    for r in mut_r32:
        if r.row_id == "t:r32a":
            r.winner_id, r.loser_id = r.loser_id, r.winner_id
    ds_mut_oc, _ = state_v5.build_v5_feature_dataset(
        mut_r32, enable_precedence=True, min_emit_year=2024, max_emit_year=2024
    )
    ds_mut_d2, _ = state_v5.build_v5_feature_dataset(
        mut_r32, enable_precedence=False, min_emit_year=2024, max_emit_year=2024
    )
    assert not np.allclose(
        ds_optc["signed"][i_oc], ds_mut_oc["signed"][_row_idx(ds_mut_oc, "t:r16a")], equal_nan=True
    )
    np.testing.assert_array_equal(
        ds_d2["signed"][i_d2], ds_mut_d2["signed"][_row_idx(ds_mut_d2, "t:r16a")]
    )

    # Planted-leak detector control: passing a leaky row directly into apply_precedence_and_extract MUST fail!
    streams = state_v5.V5StreamBundle()
    streams.release(prior_global)
    streams.release(
        _make_record(
            row_id="t:prev2", tourney_id="2024-100", query_day=d_prev, winner_id=2, loser_id=4
        )
    )
    q_r16 = state_v5.query_from_record(r16_target)
    cut_loc = d_r16 - 2
    fp_before = streams.state_fingerprint()
    full_state_before = json.dumps(streams.to_dict(), sort_keys=True)

    for leaky_row in (r16_same_round, qf_future, other_event_r32, rr_earlier, prior_global):
        with pytest.raises(state_v5.V5PrecedenceError):
            state_v5.apply_precedence_and_extract(streams, [leaky_row], q_r16, cut_loc=cut_loc)

    # Missing target tourney_id or unknown round_name must also fail closed when precedence rows are supplied.
    with pytest.raises(state_v5.V5PrecedenceError):
        state_v5.apply_precedence_and_extract(
            streams, [r32_earlier], replace(q_r16, tourney_id=None), cut_loc=cut_loc
        )
    with pytest.raises(state_v5.V5PrecedenceError):
        state_v5.apply_precedence_and_extract(
            streams,
            [r32_earlier],
            replace(q_r16, round_name="UNKNOWN", round_sort=99),
            cut_loc=cut_loc,
        )

    # Valid Option C leaves persistent stream bit-exact untouched (including frozen globals).
    sv_oc, cv_oc, _ = state_v5.apply_precedence_and_extract(
        streams, [qual_earlier, r32_earlier], q_r16, cut_loc=cut_loc
    )
    assert streams.state_fingerprint() == fp_before
    assert json.dumps(streams.to_dict(), sort_keys=True) == full_state_before
    # Reversing input precedence order produces identical features.
    sv_rev, cv_rev, _ = state_v5.apply_precedence_and_extract(
        streams, [r32_earlier, qual_earlier], q_r16, cut_loc=cut_loc
    )
    np.testing.assert_array_equal(sv_oc, sv_rev)
    np.testing.assert_array_equal(cv_oc, cv_rev)


def test_state_v5_exact_orientation_symmetry() -> None:
    d0 = to_day(dt.date(2024, 4, 1))
    d1 = to_day(dt.date(2024, 4, 10))
    d2 = to_day(dt.date(2024, 4, 11))
    streams = state_v5.V5StreamBundle()
    streams.release(
        _make_record(row_id="t:1", tourney_id="2024-100", query_day=d0, winner_id=10, loser_id=20)
    )
    prec = _make_record(
        row_id="t:2",
        tourney_id="2024-200",
        round_name="R32",
        query_day=d1,
        winner_id=10,
        loser_id=30,
    )

    r_ab = _make_record(
        row_id="t:3",
        tourney_id="2024-200",
        round_name="R16",
        query_day=d2,
        winner_id=10,
        loser_id=20,
    )
    r_ba = replace(r_ab, player_a=20, player_b=10)
    sa, ca, _ = state_v5.apply_precedence_and_extract(
        streams, [prec], state_v5.query_from_record(r_ab), cut_loc=d2 - 2
    )
    sb, cb, _ = state_v5.apply_precedence_and_extract(
        streams, [prec], state_v5.query_from_record(r_ba), cut_loc=d2 - 2
    )
    np.testing.assert_array_equal(np.isnan(sa), np.isnan(sb))
    np.testing.assert_array_equal(np.isnan(ca), np.isnan(cb))
    fin = np.isfinite(sa) & np.isfinite(sb)
    assert np.max(np.abs(sa[fin] + sb[fin])) < 1e-12
    fin_c = np.isfinite(ca) & np.isfinite(cb)
    assert np.max(np.abs(ca[fin_c] - cb[fin_c])) < 1e-12


def test_custody_guard_blocks_2026_by_default(tmp_path: Path) -> None:
    import io
    import tarfile

    arch = tmp_path / "arch" / "atp"
    arch.mkdir(parents=True)
    sealed = arch / "atp_matches_2026.csv"
    sealed.write_text("tourney_id\n2026-580\n", encoding="utf-8")
    (arch / "atp_rankings_current.csv").write_text(
        "ranking_date,rank,player,points\n20260105,1,1,9000\n", encoding="utf-8"
    )
    (arch / "atp_matches_2025.csv").write_text(
        "tourney_id,tourney_name,surface,draw_size,tourney_level,tourney_date,match_num,"
        "winner_id,loser_id,score,best_of,round\n"
        "2025-100,Sample,Hard,32,A,20250110,1,1,2,6-4 6-4,3,R32\n",
        encoding="utf-8",
    )
    with pytest.raises(state_v5.V5CustodyError):
        state_v5.load_archive_records_v5(tmp_path / "arch", min_year=2025, max_year=2026)
    with pytest.raises(state_v5.V5CustodyError):
        state_v5.load_archive_records_v5(
            tmp_path / "arch", min_year=2025, max_year=2025, cutoff_date="2026-01-05"
        )
    with pytest.raises(state_v5.V5CustodyError):
        ensemble_v5.train_v5_bundle(tmp_path / "arch", tmp_path / "out", max_year=2026)

    # Under max_year=2025, directory loader skips 2026 & atp_rankings_current.csv completely.
    recs, _, meta = state_v5.load_archive_records_v5(
        tmp_path / "arch", min_year=2025, max_year=2025, include_rankings=True
    )
    assert len(recs) == 1 and recs[0].year == 2025
    assert meta["rankings_rows_applied"] == 0

    # Tar-mode custody check: 2026 member & _current rankings are never extracted under max_year=2025,
    # and max_year=2026 raises V5CustodyError.
    tar_path = tmp_path / "archive.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        for name in ("atp_matches_2025.csv", "atp_matches_2026.csv", "atp_rankings_current.csv"):
            raw = (arch / name).read_bytes()
            info = tarfile.TarInfo(name=f"snap/atp/{name}")
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    recs_t, _, meta_t = state_v5.load_archive_records_v5(
        tar_path, min_year=2025, max_year=2025, include_rankings=True
    )
    assert len(recs_t) == 1 and recs_t[0].year == 2025
    assert meta_t["rankings_rows_applied"] == 0
    with pytest.raises(state_v5.V5CustodyError):
        state_v5.load_archive_records_v5(tar_path, min_year=2025, max_year=2026)


# ------------------------------------------------------------------ 3. Separate heads sanity & aggregate-only guardrail


def test_props_head_markov_parity_symmetry_and_bounds() -> None:
    grids, p_min, step, n_g = props_v5.bo3_exact_props_grid(0.35, 0.85, 0.05)
    grid_vals = np.linspace(0.35, 0.85, n_g)
    pa, pb = np.meshgrid(grid_vals, grid_vals, indexing="ij")
    ref = pointmodel.match_win_prob(pa, pb, np.full_like(pa, 3.0))
    assert float(np.max(np.abs(grids["p_win_a"] - ref))) < 1e-13

    head = props_v5.PropsHeadV5.default_uncalibrated()
    out_ab = head.predict_bo3(0.75, 0.55, 0.008, 0.011)
    out_ba = head.predict_bo3(0.55, 0.75, 0.011, 0.008)
    for key in ("p_any_tb", "e_games", "p_3sets", "p_over_21_5", "p_over_22_5", "p_over_23_5"):
        assert math.isclose(out_ab[key], out_ba[key], abs_tol=1e-12), f"{key} asymmetric"
    assert 0.0 < out_ab["p_any_tb"] < 1.0
    assert 12.0 <= out_ab["e_games"] <= 39.0
    assert out_ab["p_over_21_5"] >= out_ab["p_over_22_5"] >= out_ab["p_over_23_5"]

    # Platt round-trip & no I11/FIT in moneyline feature columns.
    assert not any("i11" in c.lower() for c in state_v5.SIGNED_COLS_V5)
    assert not any("i11" in c.lower() for c in state_v5.CONTEXT_COLS_V5)
    reloaded = props_v5.PropsHeadV5.from_dict(head.to_dict())
    assert math.isclose(
        reloaded.predict_bo3(0.75, 0.55, 0.008, 0.011)["p_any_tb"], out_ab["p_any_tb"]
    )


def test_hazard_head_symmetry_bounds_and_aggregate_only_contract() -> None:
    # Build synthetic dataset with one high-retirement player to verify monotonicity & symmetry.
    rng = np.random.default_rng(7)
    n = 400
    d = len(hazard_v5.HAZARD_FEATURE_NAMES)
    x = rng.normal(size=(n, d))
    idx_ret = hazard_v5.HAZARD_FEATURE_NAMES.index("career_ret_rate_eb")
    x[:, idx_ret] = rng.uniform(0.0, 0.25, size=n)
    y = (rng.random(n) < (0.01 + 0.5 * x[:, idx_ret])).astype(float)
    model = hazard_v5.StandardizedL2LogReg.fit(x, y, l2=0.001)
    head = hazard_v5.HazardHeadV5(model=model, frac_lt1set=dict(hazard_v5.DEFAULT_FRAC_LT1SET))

    xa = np.zeros(d)
    xb = np.zeros(d)
    xa[idx_ret] = 0.01
    xb[idx_ret] = 0.20
    r_ab = head.predict_match_risk(xa, xb, tier="tour", best_of=3)
    r_ba = head.predict_match_risk(xb, xa, tier="tour", best_of=3)
    assert math.isclose(r_ab.p_incomplete, r_ba.p_incomplete, abs_tol=1e-12)
    assert 0.0 < r_ab.p_incomplete < 1.0
    assert math.isclose(r_ab.p_before_set1 + r_ab.p_after_set1, r_ab.p_incomplete, abs_tol=1e-12)
    # Higher retirement history raises match-level aggregate risk.
    x_low = np.zeros(d)
    x_low[idx_ret] = 0.01
    r_low = head.predict_match_risk(x_low, x_low, tier="tour", best_of=3)
    assert r_ab.p_incomplete > r_low.p_incomplete

    # Public dict strictly aggregate-only.
    payload = r_ab.to_dict()
    assert set(payload) == {
        "p_incomplete",
        "p_before_set1",
        "p_after_set1",
        "frac_before_set1",
        "best_of",
        "tier",
        "settlement_note",
    }
    _assert_no_per_player_retirement_keys(payload)


# ------------------------------------------------------------------ 4. Public API, demo CLI & display guardrail


def test_demo_bundle_predict_api_symmetry_and_cli(capsys, tmp_path: Path) -> None:
    pred_ab = tennislab.predict_match("Player A", "Player B", surface="hard", demo=True)
    pred_ba = tennislab.predict_match("Player B", "Player A", surface="hard", demo=True)
    assert abs(pred_ab.moneyline["p_a"] + pred_ba.moneyline["p_a"] - 1.0) < 1e-12
    assert pred_ab.props_bo3 is not None and pred_ba.props_bo3 is not None
    assert math.isclose(pred_ab.props_bo3["p_any_tb"], pred_ba.props_bo3["p_any_tb"], abs_tol=1e-12)
    assert math.isclose(
        pred_ab.completion_risk.p_incomplete, pred_ba.completion_risk.p_incomplete, abs_tol=1e-12
    )
    _assert_no_per_player_retirement_keys(pred_ab.to_dict())

    # BO5 omits BO3-only totals cleanly.
    pred_bo5 = tennislab.predict_match("Player A", "Player B", surface="clay", best_of=5, demo=True)
    assert pred_bo5.props_bo3 is None
    assert pred_bo5.props_note is not None and "BO3" in pred_bo5.props_note

    # Terminal card completion-risk section MUST NOT mention either player's name (border-to-border).
    card = format_v5.format_match_card(pred_ab.to_dict(), color=False)
    lines = card.splitlines()
    start_idx = next(
        (i for i, ln in enumerate(lines) if "completion" in ln.lower()),
        None,
    )
    assert start_idx is not None, (
        "Expected aggregate completion-risk section in formatted match card"
    )
    end_idx = next(
        (
            i
            for i in range(start_idx + 1, len(lines))
            if "├" in lines[i] or "└" in lines[i] or "+-" in lines[i]
        ),
        len(lines),
    )
    risk_section = "\n".join(lines[start_idx:end_idx])
    for forbidden_name in ("Player A", "Player B", "player a", "player b"):
        assert forbidden_name not in risk_section.lower()

    # CLI --demo (card + --json).
    rc = cli.main(["predict", "Player A", "Player B", "--surface", "hard", "--demo"])
    assert rc == 0
    out_card = capsys.readouterr().out
    assert "Player A" in out_card and "Player B" in out_card and "DEMO" in out_card

    rc = cli.main(["predict", "Player A", "Player B", "--surface", "hard", "--demo", "--json"])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    _assert_no_per_player_retirement_keys(parsed)
    assert parsed["is_demo"] is True

    # Fuzzy surname & typo/ambiguity nonzero exit.
    rc_unique = cli.main(["predict", "Vale", "Brook", "--demo", "--json"])
    assert rc_unique == 0
    parsed_u = json.loads(capsys.readouterr().out)
    assert parsed_u["player_a"]["name"] == "Jordan Vale"
    assert parsed_u["player_b"]["name"] == "Casey Brook"

    rc_amb = cli.main(["predict", "North", "Player A", "--demo"])
    assert rc_amb != 0
    err_amb = capsys.readouterr().err
    assert "Did you mean" in err_amb and "Alex North" in err_amb and "Sam North" in err_amb

    rc_typo = cli.main(["predict", "Jordan Valx", "Player A", "--demo"])
    assert rc_typo != 0
    err_typo = capsys.readouterr().err
    assert "Did you mean" in err_typo and "Jordan Vale" in err_typo

    # Batch CSV via --file.
    batch = tmp_path / "matches.csv"
    with batch.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["player_a", "player_b", "surface", "best_of", "indoor"])
        w.writerow(["Player A", "Player B", "hard", "3", "false"])
        w.writerow(["Player C", "Player D", "clay", "5", "0"])
    rc_batch = cli.main(["predict", "--file", str(batch), "--demo", "--json"])
    assert rc_batch == 0
    batch_out = json.loads(capsys.readouterr().out)
    assert len(batch_out) == 2
    assert batch_out[0]["props_bo3"] is not None
    assert batch_out[1]["props_bo3"] is None


def test_v5_stream_roundtrip_and_k25_d2_parity() -> None:
    d0 = to_day(dt.date(2024, 1, 10))
    d1 = to_day(dt.date(2024, 1, 20))
    d2 = to_day(dt.date(2024, 2, 1))
    d3 = to_day(dt.date(2024, 2, 15))
    recs = [
        _make_record(
            row_id="t:1",
            tourney_id="2024-100",
            query_day=d0,
            winner_id=1,
            loser_id=2,
            w_svwon=46.0,
            l_svwon=35.0,
        ),
        _make_record(
            row_id="t:2",
            tourney_id="2024-101",
            query_day=d1,
            winner_id=2,
            loser_id=3,
            w_svwon=42.0,
            l_svwon=33.0,
        ),
        _make_record(
            row_id="t:3",
            tourney_id="2024-102",
            query_day=d2,
            winner_id=3,
            loser_id=1,
            surface="Clay",
            w_svwon=40.0,
            l_svwon=37.0,
        ),
    ]
    bundle = state_v5.V5StreamBundle()
    for r in recs:
        bundle.release(r)
    raw = json.dumps(bundle.to_dict())
    restored = state_v5.V5StreamBundle.from_dict(json.loads(raw))
    q_rec = _make_record(row_id="t:4", tourney_id="2024-103", query_day=d3, winner_id=1, loser_id=2)
    q = state_v5.query_from_record(q_rec)
    s1, c1, k1 = bundle.extract_raw(q)
    s2, c2, k2 = restored.extract_raw(q)
    np.testing.assert_allclose(s1, s2, rtol=1e-12, atol=1e-12, equal_nan=True)
    np.testing.assert_allclose(c1, c2, rtol=1e-12, atol=1e-12, equal_nan=True)
    for a_v, b_v in zip(k1, k2, strict=True):
        if math.isnan(a_v):
            assert math.isnan(b_v)
        else:
            assert math.isclose(a_v, b_v, rel_tol=1e-12, abs_tol=1e-12)

    # Verify exact D-2 parity against frozen kalman_v25.run_filter_v25 on spaced-out matches.
    all_recs = [*recs, q_rec]
    feats, _ = kalman_v25.run_filter_v25(
        day=[r.query_day for r in all_recs],
        month=[r.month for r in all_recs],
        player_a=[r.player_a for r in all_recs],
        player_b=[r.player_b for r in all_recs],
        winner=[r.winner_id for r in all_recs],
        loser=[r.loser_id for r in all_recs],
        tiers=[r.tier for r in all_recs],
        surfaces=[r.surface for r in all_recs],
        indoor=[r.indoor for r in all_recs],
        venue_code=[r.venue_code for r in all_recs],
        is_team=[r.is_team for r in all_recs],
        played=[r.played for r in all_recs],
        stats_ok=[r.stats_ok for r in all_recs],
        winner_serve_points=[r.w_svpt for r in all_recs],
        winner_serve_won=[r.w_svwon for r in all_recs],
        loser_serve_points=[r.l_svpt for r in all_recs],
        loser_serve_won=[r.l_svwon for r in all_recs],
        settings=kalman_v25.KalmanV25Settings.locked_2000_2010(),
        emit_features=True,
    )
    assert feats is not None
    cols = kalman_v25.STATE_V25_COLUMNS
    for offset, cname in enumerate(("eta_a", "eta_b", "var_eta_a", "var_eta_b")):
        ref_val = float(feats[-1, cols.index(cname)])
        assert math.isclose(float(k1[6 + offset]), ref_val, abs_tol=1e-12), (
            f"K2.5 streaming mismatch on {cname}: {k1[6 + offset]} vs {ref_val}"
        )


def test_v5_review_regressions_date_drivers_iso_week_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. Past/equal match_date is refused to prevent look-ahead against bundle cutoff.
    with pytest.raises(ValueError, match="cutoff"):
        tennislab.predict_match("Player A", "Player B", date="2021-03-01", demo=True)
    with pytest.raises(ValueError, match="cutoff"):
        tennislab.predict_match("Player A", "Player B", date="2024-12-30", demo=True)
    ok_pred = tennislab.predict_match("Player A", "Player B", date="2024-12-31", demo=True)
    assert ok_pred.match_date == "2024-12-31"

    # 2. Driver details are oriented toward `favors` and stay identical under player swap.
    p_ab = tennislab.predict_match("Player A", "Player B", surface="hard", demo=True)
    p_ba = tennislab.predict_match("Player B", "Player A", surface="hard", demo=True)
    assert [(d["label"], d["favors"], d["detail"]) for d in p_ab.top_drivers] == [
        (d["label"], d["favors"], d["detail"]) for d in p_ba.top_drivers
    ]

    # 3. Explicit --outdoor on Carpet is respected (not overridden to indoor).
    p_carpet = tennislab.predict_match(
        "Player A", "Player B", surface="carpet", indoor=False, demo=True
    )
    assert p_carpet.indoor is False

    # 4. hazard_v5 iso_week uses Unix epoch offset (real calendar year, not year 0055).
    rec = _make_record(
        row_id="h:1",
        tourney_id="2024-100",
        query_day=to_day(dt.date(2024, 6, 10)),
        winner_id=1,
        loser_id=2,
    )
    _, _, _, h_meta, _ = hazard_v5.build_hazard_dataset([rec], min_year=2024, max_year=2024)
    assert str(h_meta["iso_week"][0]) == "2024-W24"

    # 5. --demo resolves even from an outside working directory; --tournament Wimbledon infers BO5.
    monkeypatch.chdir(tmp_path)
    rc_wim = cli.main(
        [
            "predict",
            "Player A",
            "Player B",
            "--surface",
            "grass",
            "--tournament",
            "Wimbledon",
            "--demo",
            "--json",
        ]
    )
    assert rc_wim == 0
    wim = json.loads(capsys.readouterr().out)
    assert wim["best_of"] == 5 and wim["props_bo3"] is None

    # 6. BOM-prefixed CSV works; bad row reports row number; --file + positional errors.
    bom_csv = tmp_path / "bom.csv"
    bom_csv.write_bytes(b"\xef\xbb\xbfplayer_a,player_b,surface\nPlayer A,Player B,hard\n")
    assert cli.main(["predict", "--file", str(bom_csv), "--demo", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1

    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text(
        "player_a,player_b\nPlayer A,Player B\nPlayer A,Nobody Real\n", encoding="utf-8"
    )
    assert cli.main(["predict", "--file", str(bad_csv), "--demo"]) == 2
    assert "row 3" in capsys.readouterr().err

    with pytest.raises(SystemExit):
        cli.main(["predict", "Player A", "Player B", "--file", str(bom_csv), "--demo"])

    # 7. Deduplicated precedence_applied count.
    bundle = ensemble_v5.V5Bundle.load(ensemble_v5.resolve_bundle_dir(demo=True))
    ea = bundle.directory.resolve("Player A")
    prec = _make_record(
        row_id="p:dup",
        tourney_id="2025-500",
        round_name="R32",
        query_day=to_day(dt.date(2025, 1, 2)),
        winner_id=ea.player_id,
        loser_id=bundle.directory.resolve("Player C").player_id,
    )
    pred_dup = bundle.predict(
        "Player A",
        "Player B",
        match_date="2025-01-03",
        round_name="R16",
        tourney_id="2025-500",
        precedence_matches=[prec, prec],
    )
    assert pred_dup.precedence_applied == 1


def test_clear_stale_rank_pts_and_partial_df(tmp_path: Path) -> None:
    """Opt-in clear_stale_rank_pts and allow_partial_df preserve legacy defaults and keep DF unbiased."""
    # 1. _apply_latest_rankings: default preserves stale points; flag clears on strictly newer date.
    entry_keep = state_v5.PlayerEntry(player_id=1, name="A Player")
    entry_clear = state_v5.PlayerEntry(player_id=1, name="A Player")
    rk_bytes = {
        "atp/atp_rankings_current.csv": (
            b"ranking_date,rank,player,points\n20250608,141,1,441\n20251214,34,1,\n"
        )
    }
    state_v5._apply_latest_rankings(rk_bytes, {1: entry_keep}, max_date_int=20251215)
    assert entry_keep.last_rank == 34.0 and entry_keep.last_rank_pts == 441.0
    state_v5._apply_latest_rankings(
        rk_bytes, {1: entry_clear}, max_date_int=20251215, clear_stale_rank_pts=True
    )
    assert entry_clear.last_rank == 34.0 and math.isnan(entry_clear.last_rank_pts)

    # 2. _P2ACStream: partial NaN DF updates 1stIn/ace/sv_pt without diluting sv_df_pt, and rolls back cleanly.
    arch = tmp_path / "arch" / "atp"
    arch.mkdir(parents=True)
    (arch / "atp_players.csv").write_text(
        "player_id,name_first,name_last,hand,dob,ioc,height,wikidata_id\n"
        "1,Alpha,One,R,19990101,USA,185,\n"
        "2,Beta,Two,R,19990102,ESP,185,\n",
        encoding="utf-8",
    )
    hdr = (
        "tourney_id,tourney_name,surface,draw_size,tourney_level,tourney_date,match_num,"
        "winner_id,winner_seed,winner_entry,winner_name,winner_hand,winner_ht,winner_ioc,winner_age,"
        "loser_id,loser_seed,loser_entry,loser_name,loser_hand,loser_ht,loser_ioc,loser_age,"
        "score,best_of,round,minutes,"
        "w_ace,w_df,w_svpt,w_1stIn,w_1stWon,w_2ndWon,w_SvGms,w_bpSaved,w_bpFaced,"
        "l_ace,l_df,l_svpt,l_1stIn,l_1stWon,l_2ndWon,l_SvGms,l_bpSaved,l_bpFaced,"
        "winner_rank,winner_rank_points,loser_rank,loser_rank_points\n"
    )
    row_full = (
        "2025-0500,Test,Hard,32,A,20250106,1,"
        "1,,,Alpha One,R,185,USA,26.0,2,,,Beta Two,R,185,ESP,26.0,"
        "6-4 6-4,3,F,80,5,4,50,30,24,10,10,2,2,3,2,50,30,20,10,10,2,4,10,2000,20,1500\n"
    )
    row_nodf = (
        "2025-0501,Test2,Hard,32,A,20250203,1,"
        "1,,,Alpha One,R,185,USA,26.1,2,,,Beta Two,R,185,ESP,26.1,"
        "6-4 6-4,3,F,80,6,,60,36,28,12,10,1,1,2,3,50,30,20,10,10,2,4,8,,18,\n"
    )
    (arch / "atp_matches_2025.csv").write_text(hdr + row_full + row_nodf, encoding="utf-8")
    recs_def, dir_def, _ = state_v5.load_archive_records_v5(
        tmp_path / "arch", min_year=2025, max_year=2025
    )
    assert [r.anat_ok for r in recs_def] == [True, False]
    assert dir_def[1].last_rank == 8.0 and dir_def[1].last_rank_pts == 2000.0

    recs_p, dir_p, _ = state_v5.load_archive_records_v5(
        tmp_path / "arch",
        min_year=2025,
        max_year=2025,
        clear_stale_rank_pts=True,
        allow_partial_df=True,
    )
    assert [r.anat_ok for r in recs_p] == [True, True]
    assert math.isnan(recs_p[1].w_df) and recs_p[1].l_df == 3.0
    assert math.isnan(dir_p[1].last_rank_pts) and dir_p[1].last_rank == 8.0

    p2ac = state_v5._P2ACStream()
    p2ac.release(recs_p[0])
    d0 = p2ac.to_dict(None, 0)
    assert (
        len(d0["g"]) == 10 and len(d0["players"]["1"][14]) == 15
    )  # byte-compat when sv_df_pt == sv_pt
    p2ac.release(recs_p[1])
    assert (
        p2ac.players[1].sv_pt > p2ac.players[1].sv_df_pt
    )  # DF denom did NOT include the 60-pt NaN match
    assert p2ac.players[2].sv_pt == p2ac.players[2].sv_df_pt  # loser DF was finite (3.0)
    assert p2ac.g_df == 9.0 and p2ac.g_df_pt == 150.0 and p2ac.g_svpt == 210.0
    d1 = p2ac.to_dict(None, 0)
    assert (
        len(d1["g"]) == 11
        and len(d1["players"]["1"][14]) == 16
        and len(d1["players"]["2"][14]) == 15
    )
    p2ac_rt = state_v5._P2ACStream()
    p2ac_rt.load_dict(d1)
    assert p2ac_rt.g_df_pt == 150.0
    assert p2ac_rt.players[1].sv_df_pt == p2ac.players[1].sv_df_pt
    assert p2ac_rt.players[2].sv_df_pt == p2ac.players[2].sv_df_pt


def test_pure_json_hgb_parity_and_roundtrip(tmp_path: Path) -> None:
    """PureJSONHGB matches sklearn HistGradientBoostingClassifier bit-closely without pickle."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    rng = np.random.default_rng(7)
    x_tr = rng.normal(0.0, 2.0, size=(300, 12))
    x_tr[rng.random(x_tr.shape) < 0.1] = np.nan
    y_tr = (np.nan_to_num(x_tr[:, 0]) - 0.7 * np.nan_to_num(x_tr[:, 1]) > 0.0).astype(int)
    est = HistGradientBoostingClassifier(max_iter=25, max_leaf_nodes=15, random_state=7).fit(
        x_tr, y_tr
    )
    pure = ensemble_v5.PureJSONHGB.from_sklearn(est)
    payload = json.dumps(pure.to_dict(), separators=(",", ":"), allow_nan=False)
    rt = ensemble_v5.PureJSONHGB.from_dict(json.loads(payload))

    x_te = rng.normal(0.0, 3.0, size=(64, 12))
    x_te[rng.random(x_te.shape) < 0.12] = np.nan
    x_te[0, 0] = np.inf
    x_te[1, 0] = -np.inf
    # Exact threshold boundary
    nd0 = est._predictors[0][0].nodes
    for j in range(len(nd0)):
        if not nd0["is_leaf"][j]:
            x_te[2, nd0["feature_idx"][j]] = nd0["num_threshold"][j]
            break

    p_sk = est.predict_proba(x_te)
    p_batch = rt.predict_proba(x_te)
    assert np.max(np.abs(p_sk - p_batch)) < 1e-13
    # Single-row fast path
    for i in (0, 1, 2, 15):
        assert np.max(np.abs(p_sk[i : i + 1] - rt.predict_proba(x_te[i : i + 1]))) < 1e-13

    # Also verify V5Bundle.save writes .json.gz (no .joblib) when saving an HGB bundle
    demo = ensemble_v5.V5Bundle.load(ensemble_v5.resolve_bundle_dir(demo=True))
    demo.hgb_models = [ensemble_v5.QualFreeHGBModel(estimator=est, cal_slope=1.0, window_seasons=8)]
    out_dir = tmp_path / "b_json"
    demo.save(out_dir, compress_state=True)
    assert (out_dir / "models" / "hgb_w8_0.json.gz").is_file()
    assert not list((out_dir / "models").glob("*.joblib"))
    loaded = ensemble_v5.V5Bundle.load(out_dir)
    assert isinstance(loaded.hgb_models[0].estimator, ensemble_v5.PureJSONHGB)

    # Missing-only split (+inf threshold emitted by sklearn when splitting NaN vs non-NaN)
    x_miss = np.zeros((200, 1), dtype=np.float64)
    x_miss[100:, 0] = np.nan
    y_miss = (np.arange(200) >= 100).astype(int)
    est_miss = HistGradientBoostingClassifier(max_iter=5, max_leaf_nodes=4, random_state=0).fit(
        x_miss, y_miss
    )
    assert any(
        np.isinf(row_t[0].nodes["num_threshold"][row_t[0].nodes["is_leaf"] == 0]).any()
        for row_t in est_miss._predictors
    )
    rt_miss = ensemble_v5.PureJSONHGB.from_dict(
        json.loads(
            json.dumps(
                ensemble_v5.PureJSONHGB.from_sklearn(est_miss).to_dict(),
                separators=(",", ":"),
                allow_nan=False,
            )
        )
    )
    probes = np.array([[np.nan], [-np.inf], [-1.0], [0.0], [1e100], [np.inf]], dtype=np.float64)
    assert np.max(np.abs(est_miss.predict_proba(probes) - rt_miss.predict_proba(probes))) < 1e-13


def test_data_models_is_gitignored() -> None:
    out = subprocess.run(["git", "check-ignore", "-q", "data/models/v5/manifest.json"], check=False)
    assert out.returncode == 0, "data/models/ must be gitignored!"
