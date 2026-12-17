"""Alcaraz 3.0 self-contained three-family ensemble (HGB + XGB-offset + Tour-LR).

Combines three structurally distinct, orientation-symmetric learners trained strictly on
past seasons from the unified D-2 all-tier feature table (no legacy V1 dependency):

1. **All-tier HGB (``W_p2``, weight 0.45):** Swap-augmented
   :class:`sklearn.ensemble.HistGradientBoostingClassifier` with column subsampling
   (``max_features=0.80``) over 8-, 12-, and 16-season windows.
2. **All-tier XGB-offset (``XGB_off``, weight 0.35):** Swap-augmented
   :class:`xgboost.XGBClassifier` initialized with a training-fold calibrated Kalman V2
   5x5 Gauss-Hermite ``base_margin = s_cal * p2b_k2_match_logit_att`` (negated on the
   swapped copy so trees learn clean non-linear residuals over the physical point model),
   over 8-, 12-, and 16-season windows.
3. **Tour-only exact-antisymmetric L2-Logistic (``Tour_LR``, weight 0.20):**
   Zero-intercept, RMS-scaled logistic regression on collinear-pruned signed features
   plus 8 signed-times-context interaction terms over 8- and 12-season tour-only windows
   (satisfies ``p(-x) = 1 - p(x)`` to ``< 1e-12`` by construction).

Each family selects its per-window candidate and nonnegative log-odds calibration slope
strictly on the preceding three seasons, averages its windows in log-odds, and combines
with fixed log-odds weights ``(0.45, 0.35, 0.20)``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
from scipy import optimize
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

from tennislab.alltier import pool
from tennislab.chain.common import ChainError
from tennislab.models import pipeline

BASE_HGB_V3: dict[str, Any] = {
    "early_stopping": False,
    "l2_regularization": 10.0,
    "learning_rate": 0.04,
    "loss": "log_loss",
    "max_bins": 255,
    "max_depth": None,
    "max_features": 0.80,
    "random_state": 71101,
}

HGB_V3_MENU: dict[str, dict[str, Any]] = {
    "m_l31_i450": {
        **BASE_HGB_V3,
        "max_leaf_nodes": 31,
        "max_iter": 450,
        "min_samples_leaf": 200,
        "l2_regularization": 12.0,
    },
    "m_l63_i650": {
        **BASE_HGB_V3,
        "max_leaf_nodes": 63,
        "max_iter": 650,
        "min_samples_leaf": 400,
        "l2_regularization": 15.0,
    },
}

XGB_OFFSET_MENU: dict[str, dict[str, Any]] = {
    "xgb_d4_i450": {
        "max_depth": 4,
        "n_estimators": 450,
        "learning_rate": 0.03,
        "min_child_weight": 80.0,
        "reg_lambda": 25.0,
        "reg_alpha": 1.0,
        "colsample_bytree": 0.75,
        "subsample": 0.80,
        "tree_method": "hist",
        "objective": "binary:logistic",
        "eval_metric": "logloss",
        "random_state": 71101,
    },
    "xgb_d6_i550": {
        "max_depth": 6,
        "n_estimators": 550,
        "learning_rate": 0.03,
        "min_child_weight": 150.0,
        "reg_lambda": 40.0,
        "reg_alpha": 2.0,
        "colsample_bytree": 0.75,
        "subsample": 0.80,
        "tree_method": "hist",
        "objective": "binary:logistic",
        "eval_metric": "logloss",
        "random_state": 71101,
    },
}

TOUR_LR_GRID: dict[str, float] = {
    "lr_c001": 0.001,
    "lr_c003": 0.003,
    "lr_c01": 0.01,
    "lr_c03": 0.03,
    "lr_c10": 0.10,
}

V3_WINDOWS: dict[str, tuple[int, ...]] = {
    "hgb": (8, 12, 16),
    "xgb_offset": (8, 12, 16),
    "tour_lr": (8, 12),
}

V3_POOL_WEIGHTS: dict[str, float] = {
    "hgb": 0.45,
    "xgb_offset": 0.35,
    "tour_lr": 0.20,
}


def fit_scalar_margin_slope(margin: np.ndarray, y: np.ndarray) -> float:
    """Fit a nonnegative scalar slope ``s >= 0`` minimizing mean log loss of ``sigmoid(s * margin)``."""
    z = np.asarray(margin, dtype=np.float64)
    yt = np.asarray(y, dtype=np.float64)
    if len(z) == 0 or len(z) != len(yt):
        raise ChainError("invalid margin or label length for scalar slope fit")

    def deriv(s: float) -> float:
        return float(np.mean(z * (pipeline.sigmoid(s * z) - yt)))

    if deriv(0.0) >= 0.0:
        return 0.0
    upper = 1.0
    while deriv(upper) <= 0.0 and upper < 1_048_576.0:
        upper *= 2.0
    if deriv(upper) <= 0.0:
        return float(upper)
    return float(optimize.brentq(deriv, 0.0, upper, xtol=1e-12, rtol=1e-14))


def fit_predict_hgb_symmetric(
    sig_tr: np.ndarray,
    ctx_tr: np.ndarray,
    y_tr: np.ndarray,
    sig_te: np.ndarray,
    ctx_te: np.ndarray,
    params: Mapping[str, Any],
) -> np.ndarray:
    """Swap-augmented HGB fit and swap-symmetrized prediction."""
    x_tr = np.vstack((np.hstack((sig_tr, ctx_tr)), np.hstack((-sig_tr, ctx_tr))))
    y_aug = np.concatenate((y_tr, 1 - y_tr)).astype(int)
    weights = np.full(len(y_aug), 0.5, dtype=np.float64)
    est = HistGradientBoostingClassifier(**dict(params)).fit(x_tr, y_aug, sample_weight=weights)
    p1 = est.predict_proba(np.hstack((sig_te, ctx_te)))[:, 1]
    p2 = est.predict_proba(np.hstack((-sig_te, ctx_te)))[:, 1]
    return 0.5 * (p1 + 1.0 - p2)


def fit_predict_xgb_offset_symmetric(
    sig_tr: np.ndarray,
    ctx_tr: np.ndarray,
    y_tr: np.ndarray,
    margin_tr: np.ndarray,
    sig_te: np.ndarray,
    ctx_te: np.ndarray,
    margin_te: np.ndarray,
    params: Mapping[str, Any],
) -> tuple[np.ndarray, float]:
    """Swap-augmented XGBoost with training-fold calibrated Kalman V2 GH ``base_margin``."""
    s_cal = fit_scalar_margin_slope(margin_tr, y_tr)
    m_tr = s_cal * np.asarray(margin_tr, dtype=np.float64)
    m_te = s_cal * np.asarray(margin_te, dtype=np.float64)

    x_tr = np.vstack((np.hstack((sig_tr, ctx_tr)), np.hstack((-sig_tr, ctx_tr))))
    y_aug = np.concatenate((y_tr, 1 - y_tr)).astype(int)
    m_aug = np.concatenate((m_tr, -m_tr))
    weights = np.full(len(y_aug), 0.5, dtype=np.float32)

    try:
        import xgboost as xgb
    except ImportError as error:
        raise ImportError(
            "Alcaraz 3.0 XGBoost support requires the optional 'legacy' extra "
            "(install with: uv sync --extra legacy  or  pip install 'tennis-lab[legacy]')"
        ) from error

    est = xgb.XGBClassifier(**dict(params))
    est.fit(x_tr, y_aug, sample_weight=weights, base_margin=m_aug)
    p1 = est.predict_proba(np.hstack((sig_te, ctx_te)), base_margin=m_te)[:, 1]
    p2 = est.predict_proba(np.hstack((-sig_te, ctx_te)), base_margin=-m_te)[:, 1]
    return 0.5 * (p1 + 1.0 - p2), s_cal


def fit_predict_tour_lr_antisymmetric(
    s_tr: np.ndarray,
    y_tr: np.ndarray,
    s_te: np.ndarray,
    c_reg: float,
    *,
    clip_z: float = 8.0,
    max_iter: int = 500,
) -> np.ndarray:
    """Zero-intercept RMS-scaled L2-Logistic regression with exact antisymmetry check."""
    tr = np.asarray(s_tr, dtype=np.float64)
    te = np.asarray(s_te, dtype=np.float64)
    rms = np.sqrt(np.mean(tr * tr, axis=0))
    rms = np.where(rms > 1e-8, rms, 1.0)
    x_tr = np.clip(tr / rms, -clip_z, clip_z)
    x_te = np.clip(te / rms, -clip_z, clip_z)

    est = LogisticRegression(
        C=float(c_reg),
        fit_intercept=False,
        max_iter=max_iter,
        solver="lbfgs",
    ).fit(x_tr, np.asarray(y_tr, dtype=int))
    p1 = est.predict_proba(x_te)[:, 1]
    p2 = est.predict_proba(-x_te)[:, 1]
    if len(p1) and float(np.max(np.abs(p1 + p2 - 1.0))) >= 1e-12:
        raise ChainError("Tour-LR antisymmetry check failed")
    return p1


def pool_v3_logits(
    p_hgb: np.ndarray,
    p_xgb: np.ndarray,
    p_lr: np.ndarray,
    weights: Mapping[str, float] = V3_POOL_WEIGHTS,
) -> np.ndarray:
    """Combine the three calibrated Alcaraz 3.0 family probabilities in log-odds."""
    if set(weights) != {"hgb", "xgb_offset", "tour_lr"}:
        raise pool.PoolError("V3 pool weights must name 'hgb', 'xgb_offset', and 'tour_lr'")
    w_sum = sum(float(v) for v in weights.values())
    if not np.isclose(w_sum, 1.0, atol=1e-9):
        raise pool.PoolError(f"V3 pool weights must sum to 1.0, got {w_sum}")
    z = (
        float(weights["hgb"]) * pool.logit(np.asarray(p_hgb, dtype=np.float64))
        + float(weights["xgb_offset"]) * pool.logit(np.asarray(p_xgb, dtype=np.float64))
        + float(weights["tour_lr"]) * pool.logit(np.asarray(p_lr, dtype=np.float64))
    )
    return pipeline.sigmoid(z)
