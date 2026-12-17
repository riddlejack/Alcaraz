"""Unit, planted-leak, and orientation-symmetry tests for Alcaraz 3.0 modules."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from tennislab.alltier import ensemble_v3, features_v3, kalman_v2, pointmodel


def _synthetic_p1b_meta(n: int = 80, seed: int = 42) -> dict[str, list]:
    rng = np.random.default_rng(seed)
    base_day = (dt.date(2019, 1, 1) - dt.date(1970, 1, 1)).days
    days = sorted(int(base_day + rng.integers(0, 400)) for _ in range(n))
    dates = [dt.date(1970, 1, 1) + dt.timedelta(days=d) for d in days]
    pa = [int(rng.integers(1, 9)) for _ in range(n)]
    pb = []
    for a in pa:
        b = int(rng.integers(1, 9))
        while b == a:
            b = int(rng.integers(1, 9))
        pb.append(b)
    tiers = ["tour" if i % 4 != 0 else "challenger" for i in range(n)]
    evks = [f"E{i % 5}" if t == "tour" else None for i, t in enumerate(tiers)]
    surfaces = [["Hard", "Clay", "Grass"][i % 3] for i in range(n)]
    return {
        "M": days,
        "YR": [d.year for d in dates],
        "MO": [d.month for d in dates],
        "DOY": [d.timetuple().tm_yday - 1 for d in dates],
        "EVK": evks,
        "tier": tiers,
        "level": ["G" if i % 9 == 0 else "A" for i in range(n)],
        "bo": [5 if i % 9 == 0 else 3 for i in range(n)],
        "surf": surfaces,
        "pa": pa,
        "pb": pb,
        "a_won": [bool(rng.integers(0, 2)) for _ in range(n)],
        "is_comp": [True] * n,
        "is_ret": [i % 17 == 0 for i in range(n)],
        "is_wo": [False] * n,
    }


def _synthetic_p2_arrays(n: int = 90, seed: int = 123) -> dict[str, object]:
    rng = np.random.default_rng(seed)
    base_day = (dt.date(2019, 1, 1) - dt.date(1970, 1, 1)).days
    days = sorted(int(base_day + rng.integers(0, 420)) for _ in range(n))
    dates = [dt.date(1970, 1, 1) + dt.timedelta(days=d) for d in days]
    pa, pb, w, lo = [], [], [], []
    for _ in range(n):
        a = int(rng.integers(1, 10))
        b = int(rng.integers(1, 10))
        while b == a:
            b = int(rng.integers(1, 10))
        pa.append(a)
        pb.append(b)
        if rng.random() < 0.5:
            w.append(a)
            lo.append(b)
        else:
            w.append(b)
            lo.append(a)
    is_team = [i % 11 == 0 for i in range(n)]
    tiers = ["tour" if (i % 3 != 0 or is_team[i]) else "challenger" for i in range(n)]
    surfaces = [["Hard", "Clay", "Grass"][i % 3] for i in range(n)]
    indoor = [1 if (surfaces[i] == "Hard" and i % 2 == 0) else 0 for i in range(n)]
    vcode = [f"V{i % 4}" if (tiers[i] == "tour" and not is_team[i]) else None for i in range(n)]

    wsv = [float(rng.integers(55, 95)) for _ in range(n)]
    lsv = [float(rng.integers(55, 95)) for _ in range(n)]
    w_1in = [round(0.62 * s) for s in wsv]
    l_1in = [round(0.60 * s) for s in lsv]
    w_1w = [round(0.75 * x) for x in w_1in]
    l_1w = [round(0.68 * x) for x in l_1in]
    w_2w = [round(0.55 * (s - x)) for s, x in zip(wsv, w_1in, strict=True)]
    l_2w = [round(0.48 * (s - x)) for s, x in zip(lsv, l_1in, strict=True)]
    wsp = [a + b for a, b in zip(w_1w, w_2w, strict=True)]
    lsp = [a + b for a, b in zip(l_1w, l_2w, strict=True)]
    return {
        "M": days,
        "MO": [d.month for d in dates],
        "A": pa,
        "B": pb,
        "W": w,
        "L": lo,
        "tiers": tiers,
        "surf": surfaces,
        "bo": np.array([5 if i % 10 == 0 else 3 for i in range(n)], dtype=np.float64),
        "indoor": indoor,
        "vcode": vcode,
        "is_team": is_team,
        "played": [True] * n,
        "comp_or_ret": [True] * n,
        "stats_ok": [True] * n,
        "anat_ok": [True] * n,
        "bp_ok": [True] * n,
        "wsv": wsv,
        "wsp": wsp,
        "lsv": lsv,
        "lsp": lsp,
        "w_1in": w_1in,
        "w_1w": w_1w,
        "w_2w": w_2w,
        "l_1in": l_1in,
        "l_1w": l_1w,
        "l_2w": l_2w,
        "w_ace": [float(rng.integers(2, 12)) for _ in range(n)],
        "w_df": [float(rng.integers(0, 5)) for _ in range(n)],
        "l_ace": [float(rng.integers(1, 10)) for _ in range(n)],
        "l_df": [float(rng.integers(0, 6)) for _ in range(n)],
        "w_bps": [3.0] * n,
        "w_bpf": [5.0] * n,
        "l_bps": [2.0] * n,
        "l_bpf": [6.0] * n,
        "est_mins": [float(rng.integers(60, 180)) for _ in range(n)],
        "tbw": [1 if i % 5 == 0 else 0 for i in range(n)],
        "tbl": [1 if i % 7 == 0 else 0 for i in range(n)],
    }


def test_gh5_match_logit_attenuates_variance_and_is_antisymmetric() -> None:
    ea = np.array([0.70, 0.55, 0.40])
    eb = np.array([0.45, 0.55, 0.65])
    va = np.array([0.04, 0.02, 0.05])
    vb = np.array([0.02, 0.02, 0.01])
    bo = np.array([3.0, 5.0, 5.0])

    raw = pointmodel.match_logit(1.0 / (1.0 + np.exp(-ea)), 1.0 / (1.0 + np.exp(-eb)), bo)
    att = kalman_v2.gh5_match_logit(ea, eb, va, vb, 0.025, bo)
    att_swap = kalman_v2.gh5_match_logit(eb, ea, vb, va, 0.025, bo)

    assert np.max(np.abs(att + att_swap)) < 1e-12
    # Positive variance attenuates extreme logits strictly toward 0.
    assert abs(att[0]) < abs(raw[0])
    assert abs(att[2]) < abs(raw[2])
    assert abs(att[1]) < 1e-12


def test_kalman_v2_d2_barrier_and_team_event_replay() -> None:
    arr = _synthetic_p2_arrays(n=80, seed=7)
    settings = kalman_v2.KalmanV2Settings.locked_2000_2010()
    days = np.array(arr["M"])
    cutoff = int(np.median(days))

    state_a, metrics_a = kalman_v2.run_filter_v2(
        day=arr["M"],
        month=arr["MO"],
        player_a=arr["A"],
        player_b=arr["B"],
        winner=arr["W"],
        loser=arr["L"],
        tiers=arr["tiers"],
        surfaces=arr["surf"],
        indoor=arr["indoor"],
        venue_code=arr["vcode"],
        is_team=arr["is_team"],
        played=arr["played"],
        stats_ok=arr["stats_ok"],
        winner_serve_points=arr["wsv"],
        winner_serve_won=arr["wsp"],
        loser_serve_points=arr["lsv"],
        loser_serve_won=arr["lsp"],
        settings=settings,
        score_window=(int(days[0]), int(days[-1])),
    )
    assert state_a is not None
    assert metrics_a["pts"] > 0
    assert np.isfinite(metrics_a["bin_ll"]) and np.isfinite(metrics_a["marg_ll"])

    # Planted future mutation: perturb serve points won on or after cutoff (non-vacuous!).
    arr_mut = {k: (list(v) if isinstance(v, list) else v.copy()) for k, v in arr.items()}
    for idx in np.flatnonzero(days >= cutoff):
        arr_mut["wsp"][idx] = max(0.0, arr_mut["wsv"][idx] - arr_mut["wsp"][idx])
        arr_mut["lsp"][idx] = max(0.0, arr_mut["lsv"][idx] - arr_mut["lsp"][idx])

    state_b, _ = kalman_v2.run_filter_v2(
        day=arr_mut["M"],
        month=arr_mut["MO"],
        player_a=arr_mut["A"],
        player_b=arr_mut["B"],
        winner=arr_mut["W"],
        loser=arr_mut["L"],
        tiers=arr_mut["tiers"],
        surfaces=arr_mut["surf"],
        indoor=arr_mut["indoor"],
        venue_code=arr_mut["vcode"],
        is_team=arr_mut["is_team"],
        played=arr_mut["played"],
        stats_ok=arr_mut["stats_ok"],
        winner_serve_points=arr_mut["wsv"],
        winner_serve_won=arr_mut["wsp"],
        loser_serve_points=arr_mut["lsv"],
        loser_serve_won=arr_mut["lsp"],
        settings=settings,
    )
    assert state_b is not None
    pre = days < cutoff + kalman_v2.LAG_DAYS
    assert np.array_equal(state_a[pre], state_b[pre])
    assert not np.array_equal(state_a[~pre], state_b[~pre])


def test_p1b_additions_no_future_leak_and_exact_antisymmetry() -> None:
    meta = _synthetic_p1b_meta(n=80, seed=19)
    s0, c0, snames, cnames = features_v3.compute_p1b_additions(meta)
    assert s0.shape == (80, len(snames))
    assert c0.shape == (80, len(cnames))
    # Patched W02 event and season counts must be populated (regresses old index-shadowing bug).
    assert np.any(s0[:, snames.index("w02_ev_n_diff")] != 0.0)
    assert np.any(s0[:, snames.index("w02_season_n_diff")] != 0.0)

    # Planted future mutation check.
    days = np.array(meta["M"])
    cutoff = int(np.median(days))
    meta_mut = {k: list(v) for k, v in meta.items()}
    for idx in np.flatnonzero(days >= cutoff):
        meta_mut["a_won"][idx] = not meta_mut["a_won"][idx]
    s_mut, c_mut, _, _ = features_v3.compute_p1b_additions(meta_mut)
    pre = days < cutoff + features_v3.LAG_DAYS
    assert np.array_equal(s0[pre], s_mut[pre])
    assert np.array_equal(c0[pre], c_mut[pre])
    assert not np.array_equal(s0[~pre], s_mut[~pre])

    # Swap A <-> B on a subset of rows -> exact negation of signed, invariance of context.
    swap_idx = [10, 25, 40, 55, 70]
    meta_sw = {k: list(v) for k, v in meta.items()}
    for idx in swap_idx:
        meta_sw["pa"][idx], meta_sw["pb"][idx] = meta_sw["pb"][idx], meta_sw["pa"][idx]
        meta_sw["a_won"][idx] = not meta_sw["a_won"][idx]
    s_sw, c_sw, _, _ = features_v3.compute_p1b_additions(meta_sw)
    assert float(np.max(np.abs(s0[swap_idx] + s_sw[swap_idx]))) < 1e-12
    assert float(np.max(np.abs(c0[swap_idx] - c_sw[swap_idx]))) < 1e-12


def test_p2_blocks_no_future_leak_and_exact_antisymmetry() -> None:
    arr = _synthetic_p2_arrays(n=90, seed=31)
    s0, c0, snames, cnames = features_v3.compute_p2_blocks(arr)
    keep = ~np.array(arr["is_team"], dtype=bool)
    assert s0.shape == (int(keep.sum()), 40)
    assert c0.shape == (int(keep.sum()), 12)
    assert np.isfinite(s0).all() and np.isfinite(c0).all()

    # Future mutation invariance.
    days = np.array(arr["M"])
    cutoff = int(np.median(days))
    arr_mut = {k: (list(v) if isinstance(v, list) else v.copy()) for k, v in arr.items()}
    for idx in np.flatnonzero(days >= cutoff):
        arr_mut["W"][idx], arr_mut["L"][idx] = arr_mut["L"][idx], arr_mut["W"][idx]
        arr_mut["est_mins"][idx] = 240.0
        arr_mut["tbw"][idx], arr_mut["tbl"][idx] = arr_mut["tbl"][idx], arr_mut["tbw"][idx]
    s_mut, c_mut, _, _ = features_v3.compute_p2_blocks(arr_mut)
    pre_keep = days[keep] < cutoff + features_v3.LAG_DAYS
    assert np.array_equal(s0[pre_keep], s_mut[pre_keep])
    assert np.array_equal(c0[pre_keep], c_mut[pre_keep])
    assert not np.array_equal(s0[~pre_keep], s_mut[~pre_keep])

    # Swap A <-> B on non-team rows -> exact negation of signed and invariance of context.
    non_team = np.flatnonzero(keep)
    swap_keep_pos = [5, 15, 30, 45, 60]
    arr_sw = {k: (list(v) if isinstance(v, list) else v.copy()) for k, v in arr.items()}
    for pos in swap_keep_pos:
        idx = int(non_team[pos])
        arr_sw["A"][idx], arr_sw["B"][idx] = arr_sw["B"][idx], arr_sw["A"][idx]
    s_sw, c_sw, _, _ = features_v3.compute_p2_blocks(arr_sw)
    assert float(np.max(np.abs(s0[swap_keep_pos] + s_sw[swap_keep_pos]))) < 1e-12
    assert float(np.max(np.abs(c0[swap_keep_pos] - c_sw[swap_keep_pos]))) < 1e-12
    assert len(snames) == 40 and len(cnames) == 12


def test_parse_tiebreaks_and_minutes_proxy() -> None:
    st, gw, gl, tbw, tbl = features_v3.parse_tiebreaks("7-6(4) 6-7(8) 6-4")
    assert (st, gw, gl, tbw, tbl) == (0, 19, 17, 1, 1)
    est = features_v3.estimate_match_minutes(
        minutes_raw=np.array([95.0, np.nan, np.nan, np.nan]),
        status=np.array([0, 0, 0, 3]),
        stats_ok=np.array([True, True, False, False]),
        total_serve_points=np.array([140.0, 150.0, 0.0, 0.0]),
        total_games=np.array([22.0, 24.0, 20.0, 0.0]),
    )
    assert est[0] == pytest.approx(95.0)
    assert est[1] == pytest.approx(102.0)
    assert est[2] == pytest.approx(82.0)
    assert est[3] == 0.0


def test_ensemble_v3_learners_symmetry_and_pooling() -> None:
    rng = np.random.default_rng(2026)
    n_tr, n_te = 240, 40
    sig_tr = rng.normal(size=(n_tr, 6))
    ctx_tr = rng.normal(size=(n_tr, 3))
    margin_tr = 0.8 * sig_tr[:, 0] + 0.3 * sig_tr[:, 1]
    y_tr = (rng.random(n_tr) < (1.0 / (1.0 + np.exp(-margin_tr)))).astype(int)

    sig_te = rng.normal(size=(n_te, 6))
    ctx_te = rng.normal(size=(n_te, 3))
    margin_te = 0.8 * sig_te[:, 0] + 0.3 * sig_te[:, 1]

    # 1. HGB swap symmetry
    hgb_fast = {"max_iter": 20, "max_leaf_nodes": 7, "min_samples_leaf": 10, "random_state": 1}
    p_hgb = ensemble_v3.fit_predict_hgb_symmetric(sig_tr, ctx_tr, y_tr, sig_te, ctx_te, hgb_fast)
    p_hgb_sw = ensemble_v3.fit_predict_hgb_symmetric(
        sig_tr, ctx_tr, y_tr, -sig_te, ctx_te, hgb_fast
    )
    assert float(np.max(np.abs(p_hgb + p_hgb_sw - 1.0))) < 1e-12

    # 2. Tour-LR exact antisymmetry (< 1e-12)
    p_lr = ensemble_v3.fit_predict_tour_lr_antisymmetric(sig_tr, y_tr, sig_te, c_reg=0.05)
    p_lr_sw = ensemble_v3.fit_predict_tour_lr_antisymmetric(sig_tr, y_tr, -sig_te, c_reg=0.05)
    assert float(np.max(np.abs(p_lr + p_lr_sw - 1.0))) < 1e-12

    # 3. XGBoost calibrated base_margin symmetry canary (< 1e-6; optional legacy extra)
    pytest.importorskip("xgboost")
    xgb_fast = {
        "max_depth": 3,
        "n_estimators": 20,
        "learning_rate": 0.1,
        "tree_method": "hist",
        "objective": "binary:logistic",
        "random_state": 1,
        "n_jobs": 1,
    }
    p_xgb, s_cal = ensemble_v3.fit_predict_xgb_offset_symmetric(
        sig_tr, ctx_tr, y_tr, margin_tr, sig_te, ctx_te, margin_te, xgb_fast
    )
    p_xgb_sw, _ = ensemble_v3.fit_predict_xgb_offset_symmetric(
        sig_tr, ctx_tr, y_tr, margin_tr, -sig_te, ctx_te, -margin_te, xgb_fast
    )
    assert s_cal > 0.0
    assert float(np.max(np.abs(p_xgb + p_xgb_sw - 1.0))) < 1e-6

    # 4. Fixed 0.45 / 0.35 / 0.20 log-odds pool preserves exact orientation symmetry
    p_pool = ensemble_v3.pool_v3_logits(p_hgb, p_xgb, p_lr)
    p_pool_sw = ensemble_v3.pool_v3_logits(p_hgb_sw, p_xgb_sw, p_lr_sw)
    assert float(np.max(np.abs(p_pool + p_pool_sw - 1.0))) < 1e-6
