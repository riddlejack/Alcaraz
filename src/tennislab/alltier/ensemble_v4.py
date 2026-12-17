"""Alcaraz 4.0 three-family ensemble (CatBoost-offset + Tour-LR-v2 + HGB).

Replaces Alcaraz 3.0's XGBoost-offset and zero-offset Tour-LR legs with two stronger, cleaner
families while retaining the no-offset leaf-wise HGB leg (``W_p2``) for structural diversity:

1. **CatBoost-offset (``catboost_offset``, weight 0.50):** Swap-augmented oblivious (symmetric)
   trees (:class:`catboost.CatBoostClassifier`) initialized with training-fold calibrated separate
   BO3/BO5 Kalman V2.5 5x5 Gauss-Hermite ``baseline`` margins, trained strictly on
   ``("tour", "challenger")`` rows (``challenger`` weighted ``0.50``; qualifying rows remain in
   the conservative ``D-2``/``+7d`` historical feature replay but are excluded from training rows
   to eliminate post-main-draw timestamp artifacts) over 8-, 12-, and 16-season windows.
2. **Tour-LR-v2 (``tour_lr_v2``, weight 0.25):** Tour-only exact-antisymmetric Newton-IRLS
   residual-offset L2-logistic regression anchored on the unpenalized training-fold BO3/BO5
   Kalman V2.5 logit, with signed ``log1p`` skew compression and parent-RMS scaling of sparse
   surface/indoor/BO5 context interactions over 8-, 12-, and 16-season windows
   (satisfies ``p(-x, -m) = 1 - p(x, m)`` to ``< 1e-12`` by construction).
3. **All-tier HGB (``hgb``, weight 0.25):** Existing Alcaraz 3.0 no-offset leaf-wise
   :class:`sklearn.ensemble.HistGradientBoostingClassifier` (``W_p2``) over 8-, 12-, and
   16-season windows, providing low-correlation diversity against the two Kalman-offset legs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from catboost import CatBoostClassifier, Pool
from scipy import optimize

from tennislab.alltier import pool
from tennislab.chain.common import ChainError
from tennislab.models import pipeline

V4_TRAIN_TIERS_CATBOOST: tuple[str, ...] = ("tour", "challenger")
V4_CHALLENGER_WEIGHT: float = 0.50

PRUNE_SIGNED_V4: frozenset[str] = frozenset(
    {
        "elo_blend_logit",
        "elo_surface_logit",
        "p2a_surf_blend_logit",
        "p2a_surf_spec_logit",
        "p2b_k2_tot_serve_diff",
        "p2b_k2_tot_return_diff",
        "p2b_k2_vs_elo_diff",
        "act_days_since_diff",
        "act_n14_diff",
        "cb_midseason_log_ex30_diff",
        "cb_last_layoff_log_diff",
        "cb_matches_since_layoff_diff",
        "k_match_logit",
        "k_point_logit_diff",
        "k_serve_diff",
        "k_return_diff",
        "k_var_diff",
    }
)

SKEWED_PREFIXES_V4: tuple[str, ...] = (
    "act_",
    "p2a_te_days_since",
    "p2a_te_n14",
    "p2c_mins_",
    "p2c_last_mins",
    "p4b_ytd_",
    "p4b_surf_played",
    "w02_season_n",
    "w02_streak",
)

CATBOOST_V4_MENU: dict[str, dict[str, Any]] = {
    "cb_d5_i900": {
        "depth": 5,
        "iterations": 900,
        "learning_rate": 0.03,
        "l2_leaf_reg": 25.0,
        "subsample": 0.80,
        "rsm": 0.70,
        "random_seed": 71101,
        "loss_function": "Logloss",
        "verbose": 0,
        "allow_writing_files": False,
    },
    "cb_d6_i1100": {
        "depth": 6,
        "iterations": 1100,
        "learning_rate": 0.028,
        "l2_leaf_reg": 35.0,
        "subsample": 0.80,
        "rsm": 0.70,
        "random_seed": 71101,
        "loss_function": "Logloss",
        "verbose": 0,
        "allow_writing_files": False,
    },
}

TOUR_LR_V2_LAMBDAS: dict[str, float] = {
    "l_002": 0.002,
    "l_005": 0.005,
    "l_015": 0.015,
    "l_040": 0.040,
    "l_100": 0.100,
}

V4_WINDOWS: dict[str, tuple[int, ...]] = {
    "catboost_offset": (8, 12, 16),
    "tour_lr_v2": (8, 12, 16),
    "hgb": (8, 12, 16),
}

V4_POOL_WEIGHTS: dict[str, float] = {
    "catboost_offset": 0.50,
    "tour_lr_v2": 0.25,
    "hgb": 0.25,
}


def signed_log1p(x: np.ndarray) -> np.ndarray:
    """Odd monotone compression ``sign(x) * log1p(|x|)`` preserving exact antisymmetry."""
    arr = np.asarray(x, dtype=np.float64)
    return np.sign(arr) * np.log1p(np.abs(arr))


def fit_bo_margin_slopes(
    anchor: np.ndarray,
    best_of: np.ndarray,
    y: np.ndarray,
    weights: np.ndarray | None = None,
) -> tuple[float, float]:
    """Fit separate nonnegative training-fold anchor slopes ``(s_bo3, s_bo5)``."""
    z = np.asarray(anchor, dtype=np.float64)
    bo = np.asarray(best_of, dtype=np.float64)
    yt = np.asarray(y, dtype=np.float64)
    wt = (
        np.ones(len(z), dtype=np.float64)
        if weights is None
        else np.asarray(weights, dtype=np.float64)
    )
    if len(z) == 0 or not (len(z) == len(bo) == len(yt) == len(wt)):
        raise ChainError("invalid lengths for BO3/BO5 margin slope fit")

    def _fit_one(zm: np.ndarray, ym: np.ndarray, wm: np.ndarray) -> float:
        if len(zm) < 50:
            return 1.0
        w_tot = float(wm.sum())
        if not np.isfinite(w_tot) or w_tot <= 0.0:
            return 1.0
        wn = wm / w_tot

        def deriv(s: float) -> float:
            return float(np.sum(wn * zm * (pipeline.sigmoid(s * zm) - ym)))

        if deriv(0.0) >= 0.0:
            return 0.0
        hi = 1.0
        while deriv(hi) <= 0.0 and hi < 1e4:
            hi *= 2.0
        if deriv(hi) <= 0.0:
            return float(hi)
        return float(optimize.brentq(deriv, 0.0, hi, xtol=1e-11, rtol=1e-13))

    m5 = bo == 5.0
    m3 = ~m5
    s3 = _fit_one(z[m3], yt[m3], wt[m3])
    s5 = _fit_one(z[m5], yt[m5], wt[m5]) if int(m5.sum()) >= 200 else s3
    return s3, s5


def fit_offset_l2_lr_newton(
    x_tr: np.ndarray,
    margin_tr: np.ndarray,
    y_tr: np.ndarray,
    weights: np.ndarray,
    lam: float,
    *,
    max_iter: int = 20,
    tol: float = 1e-10,
) -> np.ndarray:
    """Exact damped Newton-IRLS for zero-intercept L2-regularized offset logistic regression."""
    wn = (weights / weights.sum()).astype(np.float64)
    y = np.asarray(y_tr, dtype=np.float64)
    x = np.asarray(x_tr, dtype=np.float64)
    m = np.asarray(margin_tr, dtype=np.float64)
    d = x.shape[1]
    coef = np.zeros(d, dtype=np.float64)
    eye = float(lam) * np.eye(d, dtype=np.float64)

    for _ in range(max_iter):
        z = m + x @ coef
        p = pipeline.sigmoid(z)
        grad = x.T @ (wn * (p - y)) + float(lam) * coef
        if float(np.max(np.abs(grad))) < tol:
            break
        w_curv = np.maximum(wn * p * (1.0 - p), 1e-12)
        hess = (x.T * w_curv) @ x + eye
        step = np.linalg.solve(hess, grad)
        cur_loss = float(np.sum(wn * (np.logaddexp(0.0, z) - y * z))) + 0.5 * float(lam) * float(
            coef @ coef
        )
        alpha = 1.0
        while alpha > 1e-4:
            cand = coef - alpha * step
            zc = m + x @ cand
            loss_c = float(np.sum(wn * (np.logaddexp(0.0, zc) - y * zc))) + 0.5 * float(
                lam
            ) * float(cand @ cand)
            if loss_c <= cur_loss + 1e-12:
                coef = cand
                break
            alpha *= 0.5
        else:
            break
    return coef


def fit_predict_tour_lr_v2_antisymmetric(
    s_tr: np.ndarray,
    inter_tr: np.ndarray,
    parent_idx: Sequence[int],
    anchor_tr: np.ndarray,
    bo_tr: np.ndarray,
    y_tr: np.ndarray,
    s_te: np.ndarray,
    inter_te: np.ndarray,
    anchor_te: np.ndarray,
    bo_te: np.ndarray,
    lam: float,
    *,
    weights_tr: np.ndarray | None = None,
    clip_z: float = 8.0,
) -> tuple[np.ndarray, tuple[float, float]]:
    """Parent-RMS-scaled exact-antisymmetric offset-LR with BO3/BO5 Kalman V2.5 anchor."""
    tr_s = np.asarray(s_tr, dtype=np.float64)
    te_s = np.asarray(s_te, dtype=np.float64)
    tr_i = np.asarray(inter_tr, dtype=np.float64)
    te_i = np.asarray(inter_te, dtype=np.float64)
    wt = (
        np.ones(len(tr_s), dtype=np.float64)
        if weights_tr is None
        else np.asarray(weights_tr, dtype=np.float64)
    )

    rms_s = np.sqrt(np.average(tr_s * tr_s, axis=0, weights=wt))
    rms_s = np.where(rms_s > 1e-8, rms_s, 1.0)
    if tr_i.shape[1] > 0:
        rms_i = np.array([rms_s[idx] for idx in parent_idx], dtype=np.float64)
        x_tr = np.hstack(
            [np.clip(tr_s / rms_s, -clip_z, clip_z), np.clip(tr_i / rms_i, -clip_z, clip_z)]
        )
        x_te = np.hstack(
            [np.clip(te_s / rms_s, -clip_z, clip_z), np.clip(te_i / rms_i, -clip_z, clip_z)]
        )
    else:
        x_tr = np.clip(tr_s / rms_s, -clip_z, clip_z)
        x_te = np.clip(te_s / rms_s, -clip_z, clip_z)

    s3, s5 = fit_bo_margin_slopes(anchor_tr, bo_tr, y_tr, wt)
    m_tr = np.where(np.asarray(bo_tr, dtype=np.float64) == 5.0, s5, s3) * np.asarray(
        anchor_tr, dtype=np.float64
    )
    m_te = np.where(np.asarray(bo_te, dtype=np.float64) == 5.0, s5, s3) * np.asarray(
        anchor_te, dtype=np.float64
    )

    coef = fit_offset_l2_lr_newton(x_tr, m_tr, y_tr, wt, lam)
    p1 = pipeline.sigmoid(m_te + x_te @ coef)
    p2 = pipeline.sigmoid(-m_te + (-x_te) @ coef)
    if len(p1) and float(np.max(np.abs(p1 + p2 - 1.0))) >= 1e-12:
        raise ChainError("Tour-LR-v2 exact antisymmetry check failed")
    return p1, (s3, s5)


def fit_predict_catboost_offset_symmetric(
    sig_tr: np.ndarray,
    ctx_tr: np.ndarray,
    y_tr: np.ndarray,
    anchor_tr: np.ndarray,
    bo_tr: np.ndarray,
    sig_te: np.ndarray,
    ctx_te: np.ndarray,
    anchor_te: np.ndarray,
    bo_te: np.ndarray,
    params: Mapping[str, Any],
    *,
    weights_tr: np.ndarray | None = None,
) -> tuple[np.ndarray, tuple[float, float]]:
    """Swap-augmented CatBoost oblivious trees with calibrated BO3/BO5 Kalman V2.5 baseline."""
    wt_raw = (
        np.ones(len(y_tr), dtype=np.float64)
        if weights_tr is None
        else np.asarray(weights_tr, dtype=np.float64)
    )
    s3, s5 = fit_bo_margin_slopes(anchor_tr, bo_tr, y_tr, wt_raw)
    m_tr = np.where(np.asarray(bo_tr, dtype=np.float64) == 5.0, s5, s3) * np.asarray(
        anchor_tr, dtype=np.float64
    )
    m_te = np.where(np.asarray(bo_te, dtype=np.float64) == 5.0, s5, s3) * np.asarray(
        anchor_te, dtype=np.float64
    )

    x_tr = np.vstack((np.hstack((sig_tr, ctx_tr)), np.hstack((-sig_tr, ctx_tr))))
    y_aug = np.concatenate((y_tr, 1 - y_tr)).astype(int)
    m_aug = np.concatenate((m_tr, -m_tr))
    wt_aug = np.concatenate((0.5 * wt_raw, 0.5 * wt_raw)).astype(np.float32)

    tr_pool = Pool(x_tr, label=y_aug, weight=wt_aug, baseline=m_aug)
    te_p1 = Pool(np.hstack((sig_te, ctx_te)), baseline=m_te)
    te_p2 = Pool(np.hstack((-sig_te, ctx_te)), baseline=-m_te)

    est = CatBoostClassifier(**dict(params))
    est.fit(tr_pool)
    p1 = est.predict_proba(te_p1)[:, 1]
    p2 = est.predict_proba(te_p2)[:, 1]
    if len(p1) and float(np.mean(np.abs(p1 + p2 - 1.0))) >= 0.03:
        raise ChainError("CatBoost-offset raw symmetry check failed")
    return 0.5 * (p1 + 1.0 - p2), (s3, s5)


def pool_v4_logits(
    p_catboost: np.ndarray,
    p_lr_v2: np.ndarray,
    p_hgb: np.ndarray,
    weights: Mapping[str, float] = V4_POOL_WEIGHTS,
) -> np.ndarray:
    """Combine the three calibrated Alcaraz 4.0 family probabilities in log-odds."""
    if set(weights) != {"catboost_offset", "tour_lr_v2", "hgb"}:
        raise pool.PoolError("V4 pool weights must name 'catboost_offset', 'tour_lr_v2', and 'hgb'")
    w_vals = [float(v) for v in weights.values()]
    if any(not np.isfinite(v) or v < 0.0 for v in w_vals):
        raise pool.PoolError(f"V4 pool weights must be finite and nonnegative, got {dict(weights)}")
    w_sum = sum(w_vals)
    if not np.isclose(w_sum, 1.0, atol=1e-9):
        raise pool.PoolError(f"V4 pool weights must sum to 1.0, got {w_sum}")
    z = (
        float(weights["catboost_offset"]) * pool.logit(np.asarray(p_catboost, dtype=np.float64))
        + float(weights["tour_lr_v2"]) * pool.logit(np.asarray(p_lr_v2, dtype=np.float64))
        + float(weights["hgb"]) * pool.logit(np.asarray(p_hgb, dtype=np.float64))
    )
    return pipeline.sigmoid(z)
