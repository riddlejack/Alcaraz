"""Unit, planted-leak, and orientation-symmetry tests for Alcaraz 4.0 modules."""

from __future__ import annotations

import datetime as dt

import numpy as np

from tennislab.alltier import ensemble_v4, features_v4, kalman_v25


def _synthetic_p4_arrays(n: int = 96, seed: int = 707) -> dict[str, object]:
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

    is_team = [i % 13 == 0 for i in range(n)]
    tiers = ["tour" if (i % 3 != 0 or is_team[i]) else "challenger" for i in range(n)]
    surfaces = [["Hard", "Clay", "Grass"][i % 3] for i in range(n)]
    indoor = [1 if (surfaces[i] == "Hard" and i % 2 == 0) else 0 for i in range(n)]
    vcode = [f"V{i % 4}" if (tiers[i] == "tour" and not is_team[i]) else None for i in range(n)]
    wsv = [float(rng.integers(55, 95)) for _ in range(n)]
    lsv = [float(rng.integers(55, 95)) for _ in range(n)]
    wsp = [round(0.65 * s) for s in wsv]
    lsp = [round(0.59 * s) for s in lsv]

    iocs = ["ESP", "FRA", "USA", "GBR", "AUS", "ITA", "GER", "SUI", "SRB"]
    ents = ["", "", "", "WC", "Q", "LL"]
    host_list = ["ESP", "FRA", "USA", "GBR", "AUS", None]

    return {
        "M": days,
        "MO": [d.month for d in dates],
        "season": [d.year for d in dates],
        "A": pa,
        "B": pb,
        "W": w,
        "L": lo,
        "tiers": tiers,
        "surf": surfaces,
        "bo": np.array([5.0 if i % 9 == 0 else 3.0 for i in range(n)], dtype=np.float64),
        "indoor": indoor,
        "vcode": vcode,
        "is_team": is_team,
        "played": [True] * n,
        "comp_or_ret": [True] * n,
        "is_comp": [i % 17 != 0 for i in range(n)],
        "stats_ok": [True] * n,
        "wsv": wsv,
        "wsp": wsp,
        "lsv": lsv,
        "lsp": lsp,
        "gw": [float(rng.integers(12, 19)) for _ in range(n)],
        "gl": [float(rng.integers(4, 13)) for _ in range(n)],
        "est_mins": [float(rng.integers(60, 175)) for _ in range(n)],
        "host_ioc": [host_list[i % len(host_list)] for i in range(n)],
        "a_ioc": [iocs[a % len(iocs)] for a in pa],
        "b_ioc": [iocs[b % len(iocs)] for b in pb],
        "a_ent": [ents[i % len(ents)] for i in range(n)],
        "b_ent": [ents[(i + 2) % len(ents)] for i in range(n)],
    }


def test_fill_indoor_static_respects_surface_and_houston_masters_cup() -> None:
    ind = [-1, -1, -1, -1, -1, 0]
    names = [
        "Paris Masters",
        "Lyon",
        "Masters Cup",
        "Masters Cup",
        "Tour Finals",
        "Rotterdam",
    ]
    surfaces = ["Hard", "Clay", "Hard", "Hard", "Hard", "Hard"]
    seasons = [2004, 2022, 2003, 2004, 2019, 2020]
    filled = kalman_v25.fill_indoor_static(ind, names, surfaces, seasons)
    # Paris Masters -> indoor; Lyon Clay stays unknown (-1); 2003/2004 Houston Masters Cup -> outdoor (0);
    # 2019 London Tour Finals -> indoor; explicit 0 is never overwritten.
    assert list(filled) == [1, -1, 0, 0, 1, 0]


def test_resolve_host_ioc_handles_relocated_finals_and_qualifying_suffix() -> None:
    assert features_v4.resolve_host_ioc("Tour Finals", 2019) == "GBR"
    assert features_v4.resolve_host_ioc("Tour Finals", 2023) == "ITA"
    assert features_v4.resolve_host_ioc("Masters Cup", 2004) == "USA"
    assert features_v4.resolve_host_ioc("NextGen Finals", 2022) == "ITA"
    assert features_v4.resolve_host_ioc("NextGen Finals", 2024) == "KSA"
    assert features_v4.resolve_host_ioc("Wimbledon Q", 2024) == "GBR"


def test_kalman_v25_d2_barrier_and_indoor_grass_prior() -> None:
    arr = _synthetic_p4_arrays(n=88, seed=11)
    settings = kalman_v25.KalmanV25Settings.locked_2000_2010()
    days = np.array(arr["M"])
    cutoff = int(np.median(days))

    state_a, metrics_a = kalman_v25.run_filter_v25(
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
    assert state_a.shape == (88, len(kalman_v25.STATE_V25_COLUMNS))
    assert metrics_a["pts"] > 0 and np.isfinite(metrics_a["marg_ll"])
    # Additive indoor Hard offsets must activate on indoor Hard matches.
    assert np.any(state_a[:, 16] != 0.0) and np.any(state_a[:, 17] != 0.0)

    # Planted future mutation: flip serve-point outcomes on or after cutoff.
    arr_mut = {k: (list(v) if isinstance(v, list) else v.copy()) for k, v in arr.items()}
    for idx in np.flatnonzero(days >= cutoff):
        arr_mut["wsp"][idx] = max(0.0, arr_mut["wsv"][idx] - arr_mut["wsp"][idx])
        arr_mut["lsp"][idx] = max(0.0, arr_mut["lsv"][idx] - arr_mut["lsp"][idx])

    state_b, _ = kalman_v25.run_filter_v25(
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
    pre = days < cutoff + kalman_v25.LAG_DAYS
    assert np.array_equal(state_a[pre], state_b[pre])
    assert not np.array_equal(state_a[~pre], state_b[~pre])


def test_p4_blocks_no_future_leak_and_exact_antisymmetry() -> None:
    arr = _synthetic_p4_arrays(n=96, seed=41)
    s0, c0, snames, cnames = features_v4.compute_p4_blocks(arr)
    keep = ~np.array(arr["is_team"], dtype=bool)
    assert s0.shape == (int(keep.sum()), 18)
    assert c0.shape == (int(keep.sum()), 3)
    assert len(snames) == 18 and len(cnames) == 3
    assert "p4b_event_matches_diff" not in snames
    assert np.isfinite(s0).all() and np.isfinite(c0).all()

    # Planted future mutation invariance under D-2 barrier.
    days = np.array(arr["M"])
    cutoff = int(np.median(days))
    arr_mut = {k: (list(v) if isinstance(v, list) else v.copy()) for k, v in arr.items()}
    for idx in np.flatnonzero(days >= cutoff):
        arr_mut["W"][idx], arr_mut["L"][idx] = arr_mut["L"][idx], arr_mut["W"][idx]
        arr_mut["wsp"][idx] = max(0.0, arr_mut["wsv"][idx] - arr_mut["wsp"][idx])
        arr_mut["lsp"][idx] = max(0.0, arr_mut["lsv"][idx] - arr_mut["lsp"][idx])
        arr_mut["gw"][idx], arr_mut["gl"][idx] = arr_mut["gl"][idx], arr_mut["gw"][idx]
        arr_mut["est_mins"][idx] = 230.0
    s_mut, c_mut, _, _ = features_v4.compute_p4_blocks(arr_mut)
    pre_keep = days[keep] < cutoff + features_v4.LAG_DAYS
    assert np.array_equal(s0[pre_keep], s_mut[pre_keep])
    assert np.array_equal(c0[pre_keep], c_mut[pre_keep])
    assert not np.array_equal(s0[~pre_keep], s_mut[~pre_keep])

    # Swap A <-> B on non-team rows -> exact negation of signed, invariance of context.
    non_team = np.flatnonzero(keep)
    swap_keep_pos = [4, 16, 28, 44, 62]
    arr_sw = {k: (list(v) if isinstance(v, list) else v.copy()) for k, v in arr.items()}
    for pos in swap_keep_pos:
        idx = int(non_team[pos])
        arr_sw["A"][idx], arr_sw["B"][idx] = arr_sw["B"][idx], arr_sw["A"][idx]
        arr_sw["a_ioc"][idx], arr_sw["b_ioc"][idx] = arr_sw["b_ioc"][idx], arr_sw["a_ioc"][idx]
        arr_sw["a_ent"][idx], arr_sw["b_ent"][idx] = arr_sw["b_ent"][idx], arr_sw["a_ent"][idx]
    s_sw, c_sw, _, _ = features_v4.compute_p4_blocks(arr_sw)
    assert float(np.max(np.abs(s0[swap_keep_pos] + s_sw[swap_keep_pos]))) < 1e-12
    assert float(np.max(np.abs(c0[swap_keep_pos] - c_sw[swap_keep_pos]))) < 1e-12


def test_ensemble_v4_learners_symmetry_and_pooling() -> None:
    rng = np.random.default_rng(202612)
    n_tr, n_te = 320, 48
    sig_tr = rng.normal(size=(n_tr, 6))
    ctx_tr = rng.normal(size=(n_tr, 3))
    bo_tr = np.where(np.arange(n_tr) % 4 == 0, 5.0, 3.0)
    anchor_tr = 0.85 * sig_tr[:, 0] + 0.25 * sig_tr[:, 1]
    true_z = np.where(bo_tr == 5.0, 1.15, 0.90) * anchor_tr + 0.15 * sig_tr[:, 2]
    y_tr = (rng.random(n_tr) < (1.0 / (1.0 + np.exp(-true_z)))).astype(int)
    wt_tr = np.where(np.arange(n_tr) % 3 == 0, 1.0, 0.50)

    sig_te = rng.normal(size=(n_te, 6))
    ctx_te = rng.normal(size=(n_te, 3))
    bo_te = np.where(np.arange(n_te) % 4 == 0, 5.0, 3.0)
    anchor_te = 0.85 * sig_te[:, 0] + 0.25 * sig_te[:, 1]

    # 1. CatBoost-offset symmetry canary
    cb_fast = {
        "depth": 4,
        "iterations": 30,
        "learning_rate": 0.08,
        "l2_leaf_reg": 15.0,
        "random_seed": 71101,
        "loss_function": "Logloss",
        "verbose": 0,
        "thread_count": 2,
        "allow_writing_files": False,
    }
    p_cb, (s3_cb, s5_cb) = ensemble_v4.fit_predict_catboost_offset_symmetric(
        sig_tr,
        ctx_tr,
        y_tr,
        anchor_tr,
        bo_tr,
        sig_te,
        ctx_te,
        anchor_te,
        bo_te,
        cb_fast,
        weights_tr=wt_tr,
    )
    p_cb_sw, _ = ensemble_v4.fit_predict_catboost_offset_symmetric(
        sig_tr,
        ctx_tr,
        y_tr,
        anchor_tr,
        bo_tr,
        -sig_te,
        ctx_te,
        -anchor_te,
        bo_te,
        cb_fast,
        weights_tr=wt_tr,
    )
    assert s3_cb > 0.0 and s5_cb > 0.0
    assert float(np.max(np.abs(p_cb + p_cb_sw - 1.0))) < 1e-12

    # 2. Tour-LR-v2 exact antisymmetry (< 1e-12) with parent-RMS interactions
    inter_tr = np.column_stack([sig_tr[:, 0] * (bo_tr == 5.0), sig_tr[:, 1] * (ctx_tr[:, 0] > 0)])
    inter_te = np.column_stack([sig_te[:, 0] * (bo_te == 5.0), sig_te[:, 1] * (ctx_te[:, 0] > 0)])
    p_lr, (s3_lr, s5_lr) = ensemble_v4.fit_predict_tour_lr_v2_antisymmetric(
        sig_tr,
        inter_tr,
        [0, 1],
        anchor_tr,
        bo_tr,
        y_tr,
        sig_te,
        inter_te,
        anchor_te,
        bo_te,
        lam=0.04,
    )
    p_lr_sw, _ = ensemble_v4.fit_predict_tour_lr_v2_antisymmetric(
        sig_tr,
        inter_tr,
        [0, 1],
        anchor_tr,
        bo_tr,
        y_tr,
        -sig_te,
        -inter_te,
        -anchor_te,
        bo_te,
        lam=0.04,
    )
    assert s3_lr > 0.0 and s5_lr > 0.0
    assert float(np.max(np.abs(p_lr + p_lr_sw - 1.0))) < 1e-12

    # 3. Fixed 0.50 / 0.25 / 0.25 log-odds pool preserves exact orientation symmetry
    p_hgb = np.clip(1.0 / (1.0 + np.exp(-anchor_te)), 0.05, 0.95)
    p_pool = ensemble_v4.pool_v4_logits(p_cb, p_lr, p_hgb)
    p_pool_sw = ensemble_v4.pool_v4_logits(p_cb_sw, p_lr_sw, 1.0 - p_hgb)
    assert float(np.max(np.abs(p_pool + p_pool_sw - 1.0))) < 1e-12
