"""Alcaraz 5.0 three-family ensemble (``3fam_OptionC_K25``), bundle I/O, and ``predict_match``.

Combines three strictly orientation-symmetric learners on top of :mod:`tennislab.alltier.state_v5`,
with the calibrated BO3 props head (:mod:`tennislab.alltier.props_v5`) and aggregate-only
completion-risk head (:mod:`tennislab.alltier.hazard_v5`) kept strictly separate from the
moneyline core (no ``I11`` court pace and no ``FIT(1.25, -0.60)`` in moneyline probabilities):

1. **CatBoost-offset (weight 0.50):** Swap-augmented oblivious trees with training-fold
   calibrated BO3/BO5 Kalman V2.5 ``baseline`` margins, trained strictly on
   ``("tour", "challenger")`` (challenger weight ``0.50``; qualifying and futures excluded).
2. **Tour-LR-v2 (weight 0.25):** Tour-only exact-antisymmetric Newton-IRLS residual-offset
   L2-logistic regression anchored on BO3/BO5 Kalman V2.5, with ``signed_log1p`` skew
   compression and 13 parent-RMS-scaled context interactions.
3. **QualFreeHGB (weight 0.25):** No-offset swap-augmented ``HistGradientBoostingClassifier``
   on the non-P4 V3-equivalent block, trained strictly on ``("tour", "challenger")``
   (qualifying and futures excluded).

Public predictions canonicalize ``(min(id_a, id_b), max(id_a, id_b))`` and swap-average tree
legs, guaranteeing ``P(A, B) + P(B, A) == 1.0`` to floating-point precision, and expose strictly
aggregate match-level completion risk (never per-player retirement probabilities).
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import math
import os
import tempfile
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

import numpy as np
from catboost import CatBoostClassifier, CatBoostError, Pool
from sklearn.ensemble import HistGradientBoostingClassifier

from tennislab.alltier import (
    ensemble_v3,
    ensemble_v4,
    hazard_v5,
    pool,
    props_v5,
    state_v5,
    tournaments_v5,
)
from tennislab.alltier.format_v5 import fair_american_odds, fair_decimal_odds
from tennislab.alltier.source import day_iso, iso_day
from tennislab.chain.common import ChainError
from tennislab.models import pipeline

MODEL_VERSION: str = "alcaraz-5.0"
BUNDLE_SCHEMA: str = "v5-bundle-1"
DEFAULT_MODEL_DIR: Path = Path("data/models/v5")
DEFAULT_DEMO_DIR: Path = Path("data/sample_v5")
DEFAULT_WINDOWS: tuple[int, ...] = (8, 12, 16)
DEFAULT_POOL_WEIGHTS: dict[str, float] = dict(ensemble_v4.V4_POOL_WEIGHTS)
TRAIN_TIERS_TREE: tuple[str, ...] = ("tour", "challenger")
CHALLENGER_WEIGHT_CB: float = ensemble_v4.V4_CHALLENGER_WEIGHT
CHALLENGER_WEIGHT_HGB: float = 1.0
DEFAULT_CB_CANDIDATE: str = "cb_d6_i1100"
DEFAULT_LR_LAMBDA: float = 0.040
DEFAULT_HGB_CANDIDATE: str = "m_l63_i650"
LOGIT_CLIP: float = 1e-6
_MAX_STATE_JSON_BYTES: int = 256 * 1024 * 1024
_MAX_MEMBER_JSON_BYTES: int = 64 * 1024 * 1024


def _reject_json_constant(token: str) -> Any:
    raise ChainError(f"Non-finite JSON constant not allowed in V5 bundle: {token!r}")


def _safe_bundle_path(
    root_real: Path, rel: object, *, suffixes: tuple[str, ...], field: str
) -> Path:
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        raise ChainError(f"V5 bundle {field} must be a non-empty relative path")
    if "\\" in rel or PureWindowsPath(rel).drive:
        raise ChainError(f"V5 bundle {field} must use POSIX relative paths: {rel!r}")
    p_rel = Path(rel)
    if p_rel.is_absolute() or p_rel.anchor or ".." in p_rel.parts:
        raise ChainError(f"V5 bundle {field} escapes bundle root: {rel!r}")
    if not rel.endswith(suffixes):
        raise ChainError(f"V5 bundle {field} has unsupported file type: {rel!r}")
    cur = root_real
    for part in p_rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ChainError(f"V5 bundle {field} traverses a symbolic link: {rel!r}")
    if not cur.exists():
        raise FileNotFoundError(f"V5 bundle missing {field}: {cur}")
    resolved = cur.resolve(strict=True)
    if not resolved.is_relative_to(root_real) or not resolved.is_file():
        raise ChainError(f"V5 bundle {field} escapes bundle root or is not a file: {rel!r}")
    return resolved


def _read_bounded_json(path: Path, *, max_bytes: int, allow_non_finite: bool = False) -> Any:
    if path.suffix == ".gz":
        with gzip.open(path, "rb") as fh:
            raw = fh.read(max_bytes + 1)
    else:
        with path.open("rb") as fh:
            raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ChainError(f"V5 bundle file exceeds {max_bytes}-byte safety limit: {path.name}")
    parse_constant = None if allow_non_finite else _reject_json_constant
    return json.loads(raw.decode("utf-8"), parse_constant=parse_constant)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ChainError(f"Refusing to overwrite symbolic link: {path}")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        handle = os.fdopen(fd, "wb")
        fd = -1
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        tmp.unlink(missing_ok=True)
        raise


# ------------------------------------------------------------------ Tour-LR-v2 matrix


def build_tour_lr_v2_matrix(
    signed: np.ndarray,
    signed_cols: Sequence[str],
    context: np.ndarray,
    context_cols: Sequence[str],
) -> tuple[np.ndarray, np.ndarray, list[str], list[str], list[int], np.ndarray, np.ndarray]:
    """Build pruned signed matrix (with ``signed_log1p``) + 13 parent-RMS interactions."""
    keep_s = [i for i, c in enumerate(signed_cols) if c not in ensemble_v4.PRUNE_SIGNED_V4]
    kept_names = [str(signed_cols[i]) for i in keep_s]
    s_raw = np.nan_to_num(np.asarray(signed[:, keep_s], dtype=np.float64), nan=0.0).copy()
    for j, nm in enumerate(kept_names):
        if nm.startswith(ensemble_v4.SKEWED_PREFIXES_V4):
            s_raw[:, j] = ensemble_v4.signed_log1p(s_raw[:, j])

    c_orig = np.asarray(context, dtype=np.float64)
    c_pos = {str(name): idx for idx, name in enumerate(context_cols)}
    s_pos = {name: idx for idx, name in enumerate(kept_names)}

    # Evaluate equality BEFORE NaN -> 0.0 (BUG4 guard).
    bo_arr = c_orig[:, c_pos["best_of"]].copy()
    bo5 = (bo_arr == 5.0).astype(np.float64)
    bo_arr = np.where(np.isfinite(bo_arr), bo_arr, 3.0)
    c_clean = np.nan_to_num(c_orig, nan=0.0)

    anchor_name = "p4b_k25_match_logit_att"
    elo_name = "p4b_elo_5surf_logit"
    pt_name = "p4b_k25_point_logit_diff"
    ds_name = "p2a_te_days_since_diff"
    mov_name = "p4b_elo_pts_mov_logit"

    anc = s_raw[:, s_pos[anchor_name]]
    elo_s = s_raw[:, s_pos[elo_name]]
    pt_d = s_raw[:, s_pos[pt_name]]
    ds_te = s_raw[:, s_pos[ds_name]]
    mov = s_raw[:, s_pos[mov_name]]

    gr = c_clean[:, c_pos["surface_grass"]]
    cl = c_clean[:, c_pos["surface_clay"]]
    ind = c_clean[:, c_pos["p4a_indoor_filled"]]
    off = c_clean[:, c_pos["is_offseason"]]
    vsum = c_clean[:, c_pos["p2b_k2_var_sum"]]
    mu_eff = c_clean[:, c_pos["p2b_k2_mu_eff"]]

    i_anc = s_pos[anchor_name]
    i_elo = s_pos[elo_name]
    i_ds = s_pos[ds_name]
    i_pt = s_pos[pt_name]
    i_mov = s_pos[mov_name]

    specs: list[tuple[str, np.ndarray, int]] = [
        ("k25_x_bo5", anc * bo5, i_anc),
        ("k25_x_grass", anc * gr, i_anc),
        ("k25_x_clay", anc * cl, i_anc),
        ("k25_x_indoor", anc * ind, i_anc),
        ("k25_x_varsum", anc * vsum, i_anc),
        ("elo5s_x_grass", elo_s * gr, i_elo),
        ("elo5s_x_clay", elo_s * cl, i_elo),
        ("elo5s_x_indoor", elo_s * ind, i_elo),
        ("ds_x_offseason", ds_te * off, i_ds),
        ("ds_x_grass", ds_te * gr, i_ds),
        ("pt_x_mueff", pt_d * mu_eff, i_pt),
        ("mov_x_bo5", mov * bo5, i_mov),
        ("mov_x_grass", mov * gr, i_mov),
    ]
    inter_mat = np.column_stack([vals for _, vals, _ in specs])
    inter_names = [nm for nm, _, _ in specs]
    parent_idx = [pidx for _, _, pidx in specs]
    return s_raw, inter_mat, kept_names, inter_names, parent_idx, anc.copy(), bo_arr


# ------------------------------------------------------------------ serialized learners


@dataclass(frozen=True)
class TourLRv2Model:
    """Exact-antisymmetric offset-LR model serialized as plain JSON floats."""

    kept_names: tuple[str, ...]
    inter_names: tuple[str, ...]
    parent_idx: tuple[int, ...]
    rms_s: tuple[float, ...]
    rms_i: tuple[float, ...]
    coef: tuple[float, ...]
    s_bo3: float
    s_bo5: float
    lam: float
    clip_z: float = 8.0
    cal_slope: float = 1.0
    window_seasons: int = 8

    @classmethod
    def fit(
        cls,
        s_tr: np.ndarray,
        inter_tr: np.ndarray,
        kept_names: Sequence[str],
        inter_names: Sequence[str],
        parent_idx: Sequence[int],
        anchor_tr: np.ndarray,
        bo_tr: np.ndarray,
        y_tr: np.ndarray,
        *,
        lam: float = DEFAULT_LR_LAMBDA,
        weights_tr: np.ndarray | None = None,
        clip_z: float = 8.0,
        cal_slope: float = 1.0,
        window_seasons: int = 8,
    ) -> TourLRv2Model:
        wt = (
            np.ones(len(y_tr), dtype=np.float64)
            if weights_tr is None
            else np.asarray(weights_tr, dtype=np.float64)
        )
        valid = np.isfinite(anchor_tr) & np.isfinite(y_tr) & ((y_tr == 0) | (y_tr == 1))
        if not np.all(valid):
            s_tr = s_tr[valid]
            inter_tr = inter_tr[valid]
            anchor_tr = anchor_tr[valid]
            bo_tr = bo_tr[valid]
            y_tr = y_tr[valid]
            wt = wt[valid]
        if len(y_tr) < 10 or len(np.unique(y_tr)) < 2:
            d = s_tr.shape[1] + inter_tr.shape[1]
            return cls(
                kept_names=tuple(kept_names),
                inter_names=tuple(inter_names),
                parent_idx=tuple(int(i) for i in parent_idx),
                rms_s=(1.0,) * s_tr.shape[1],
                rms_i=(1.0,) * inter_tr.shape[1],
                coef=(0.0,) * d,
                s_bo3=1.0,
                s_bo5=1.0,
                lam=float(lam),
                clip_z=float(clip_z),
                cal_slope=float(cal_slope),
                window_seasons=int(window_seasons),
            )
        rms_s = np.sqrt(np.average(s_tr * s_tr, axis=0, weights=wt))
        rms_s = np.where(rms_s > 1e-8, rms_s, 1.0)
        rms_i = np.array([rms_s[idx] for idx in parent_idx], dtype=np.float64)
        x_tr = np.hstack(
            [np.clip(s_tr / rms_s, -clip_z, clip_z), np.clip(inter_tr / rms_i, -clip_z, clip_z)]
        )
        s3, s5 = ensemble_v4.fit_bo_margin_slopes(anchor_tr, bo_tr, y_tr, wt)
        m_tr = np.where(bo_tr == 5.0, s5, s3) * anchor_tr
        coef = ensemble_v4.fit_offset_l2_lr_newton(x_tr, m_tr, y_tr, wt, float(lam))
        return cls(
            kept_names=tuple(kept_names),
            inter_names=tuple(inter_names),
            parent_idx=tuple(int(i) for i in parent_idx),
            rms_s=tuple(float(v) for v in rms_s),
            rms_i=tuple(float(v) for v in rms_i),
            coef=tuple(float(v) for v in coef),
            s_bo3=float(s3),
            s_bo5=float(s5),
            lam=float(lam),
            clip_z=float(clip_z),
            cal_slope=float(cal_slope),
            window_seasons=int(window_seasons),
        )

    def predict_proba(
        self, s_te: np.ndarray, inter_te: np.ndarray, anchor_te: np.ndarray, bo_te: np.ndarray
    ) -> np.ndarray:
        rms_s = np.asarray(self.rms_s, dtype=np.float64)
        rms_i = np.asarray(self.rms_i, dtype=np.float64)
        coef = np.asarray(self.coef, dtype=np.float64)
        x = np.hstack(
            [
                np.clip(s_te / rms_s, -self.clip_z, self.clip_z),
                np.clip(inter_te / rms_i, -self.clip_z, self.clip_z),
            ]
        )
        m = np.where(bo_te == 5.0, self.s_bo5, self.s_bo3) * anchor_te
        return pipeline.sigmoid(m + x @ coef)

    def logit_contributions(
        self, s_row: np.ndarray, inter_row: np.ndarray, anchor: float, best_of: int
    ) -> tuple[float, dict[str, float]]:
        rms_s = np.asarray(self.rms_s, dtype=np.float64)
        rms_i = np.asarray(self.rms_i, dtype=np.float64)
        coef = np.asarray(self.coef, dtype=np.float64)
        xs = np.clip(s_row / rms_s, -self.clip_z, self.clip_z)
        xi = np.clip(inter_row / rms_i, -self.clip_z, self.clip_z)
        x = np.concatenate([xs, xi])
        names = (*self.kept_names, *self.inter_names)
        contribs = {nm: float(x[i] * coef[i] * self.cal_slope) for i, nm in enumerate(names)}
        margin = float((self.s_bo5 if best_of == 5 else self.s_bo3) * anchor * self.cal_slope)
        return margin, contribs

    def to_dict(self) -> dict[str, Any]:
        return {
            "kept_names": list(self.kept_names),
            "inter_names": list(self.inter_names),
            "parent_idx": list(self.parent_idx),
            "rms_s": list(self.rms_s),
            "rms_i": list(self.rms_i),
            "coef": list(self.coef),
            "s_bo3": self.s_bo3,
            "s_bo5": self.s_bo5,
            "lam": self.lam,
            "clip_z": self.clip_z,
            "cal_slope": self.cal_slope,
            "window_seasons": self.window_seasons,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TourLRv2Model:
        if not isinstance(data, Mapping):
            raise ChainError("TourLRv2Model entry must be an object")
        kept = tuple(str(x) for x in data["kept_names"])
        inter = tuple(str(x) for x in data["inter_names"])
        pidx = tuple(int(x) for x in data["parent_idx"])
        rms_s = tuple(float(x) for x in data["rms_s"])
        rms_i = tuple(float(x) for x in data["rms_i"])
        coef = tuple(float(x) for x in data["coef"])
        s_bo3 = float(data["s_bo3"])
        s_bo5 = float(data["s_bo5"])
        lam = float(data["lam"])
        clip_z = float(data.get("clip_z", 8.0))
        cal_slope = float(data.get("cal_slope", 1.0))
        window_seasons = int(data.get("window_seasons", 8))
        if (
            len(rms_s) != len(kept)
            or len(rms_i) != len(inter)
            or len(pidx) != len(inter)
            or len(coef) != len(kept) + len(inter)
        ):
            raise ChainError("TourLRv2Model feature/coefficient length mismatch")
        if any(not math.isfinite(v) or v <= 0.0 for v in (*rms_s, *rms_i)):
            raise ChainError("TourLRv2Model rms_s/rms_i must be finite and strictly positive")
        if any(not math.isfinite(v) for v in (*coef, s_bo3, s_bo5, lam, clip_z, cal_slope)):
            raise ChainError("TourLRv2Model parameters must be finite")
        if clip_z <= 0.0 or lam < 0.0:
            raise ChainError("TourLRv2Model clip_z must be positive and lam nonnegative")
        if any(i < 0 or i >= len(kept) for i in pidx):
            raise ChainError("TourLRv2Model parent_idx out of bounds")
        return cls(
            kept_names=kept,
            inter_names=inter,
            parent_idx=pidx,
            rms_s=rms_s,
            rms_i=rms_i,
            coef=coef,
            s_bo3=s_bo3,
            s_bo5=s_bo5,
            lam=lam,
            clip_z=clip_z,
            cal_slope=cal_slope,
            window_seasons=window_seasons,
        )


@dataclass
class CatBoostOffsetModel:
    """Swap-augmented CatBoost-offset member saved natively as ``.cbm``."""

    estimator: CatBoostClassifier
    s_bo3: float
    s_bo5: float
    cal_slope: float = 1.0
    window_seasons: int = 8
    candidate: str = DEFAULT_CB_CANDIDATE

    @classmethod
    def fit(
        cls,
        sig_tr: np.ndarray,
        ctx_tr: np.ndarray,
        y_tr: np.ndarray,
        anchor_tr: np.ndarray,
        bo_tr: np.ndarray,
        *,
        weights_tr: np.ndarray | None = None,
        params: Mapping[str, Any] | None = None,
        cal_slope: float = 1.0,
        window_seasons: int = 8,
        candidate: str = DEFAULT_CB_CANDIDATE,
    ) -> CatBoostOffsetModel:
        wt_raw = (
            np.ones(len(y_tr), dtype=np.float64)
            if weights_tr is None
            else np.asarray(weights_tr, dtype=np.float64)
        )
        s3, s5 = ensemble_v4.fit_bo_margin_slopes(anchor_tr, bo_tr, y_tr, wt_raw)
        m_tr = np.where(bo_tr == 5.0, s5, s3) * anchor_tr
        x_tr = np.vstack((np.hstack((sig_tr, ctx_tr)), np.hstack((-sig_tr, ctx_tr))))
        y_aug = np.concatenate((y_tr, 1 - y_tr)).astype(int)
        m_aug = np.concatenate((m_tr, -m_tr))
        wt_aug = np.concatenate((0.5 * wt_raw, 0.5 * wt_raw)).astype(np.float32)
        cfg = dict(params or ensemble_v4.CATBOOST_V4_MENU[candidate])
        est = CatBoostClassifier(**cfg)
        est.fit(Pool(x_tr, label=y_aug, weight=wt_aug, baseline=m_aug))
        return cls(
            estimator=est,
            s_bo3=float(s3),
            s_bo5=float(s5),
            cal_slope=float(cal_slope),
            window_seasons=int(window_seasons),
            candidate=candidate,
        )

    def predict_proba(
        self, sig_te: np.ndarray, ctx_te: np.ndarray, anchor_te: np.ndarray, bo_te: np.ndarray
    ) -> np.ndarray:
        m_te = np.where(bo_te == 5.0, self.s_bo5, self.s_bo3) * anchor_te
        p1 = self.estimator.predict_proba(Pool(np.hstack((sig_te, ctx_te)), baseline=m_te))[:, 1]
        p2 = self.estimator.predict_proba(Pool(np.hstack((-sig_te, ctx_te)), baseline=-m_te))[:, 1]
        return 0.5 * (p1 + 1.0 - p2)


class PureJSONHGB:
    """Pickle-free, version-independent evaluator for binary log-loss HistGradientBoosting."""

    __slots__ = ("baseline", "n_features", "_trees")

    def __init__(
        self,
        baseline: float,
        n_features: int,
        trees: Sequence[
            tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]
        ],
    ) -> None:
        self.baseline = float(baseline)
        self.n_features = int(n_features)
        self._trees = tuple(trees)

    @classmethod
    def from_sklearn(cls, est: HistGradientBoostingClassifier) -> PureJSONHGB:
        if getattr(est, "is_categorical_", None) is not None and any(est.is_categorical_):
            raise ValueError("PureJSONHGB does not support categorical HGB features")
        if list(est.classes_) != [0, 1] or len(est._predictors[0]) != 1:
            raise ValueError("PureJSONHGB supports binary [0, 1] classifiers only")
        trees = []
        for row_t in est._predictors:
            nd = row_t[0].nodes
            il = nd["is_leaf"].astype(bool)
            if nd["is_categorical"].any():
                raise ValueError("PureJSONHGB does not support categorical HGB splits")
            fi = np.where(il, -1, nd["feature_idx"].astype(np.int32))
            th_raw = nd["num_threshold"].astype(np.float64)
            # Zero out unused leaf thresholds; sklearn uses +inf/-inf on missing-only splits
            # (bin_threshold == n_bins_non_missing - 1), encoded as "inf"/"-inf" in JSON.
            th = np.where(il, 0.0, th_raw)
            if np.isnan(th[~il]).any():
                raise ValueError("PureJSONHGB encountered NaN internal split threshold")
            mg = nd["missing_go_to_left"].astype(bool)
            lf = nd["left"].astype(np.int32)
            rt = nd["right"].astype(np.int32)
            vl = nd["value"].astype(np.float64)
            if not np.isfinite(vl[il]).all():
                raise ValueError("PureJSONHGB encountered non-finite leaf value")
            # Zero out unused internal node values so JSON stays strictly finite.
            vl = np.where(il, vl, 0.0)
            trees.append((fi, th, mg, lf, rt, vl))
        return cls(float(est._baseline_prediction[0, 0]), int(est.n_features_in_), trees)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "hgb-json-1",
            "baseline": self.baseline,
            "n_features": self.n_features,
            "trees": [
                [
                    fi.tolist(),
                    [
                        "inf" if math.isinf(v) and v > 0 else ("-inf" if math.isinf(v) else v)
                        for v in th.tolist()
                    ],
                    mg.astype(int).tolist(),
                    lf.tolist(),
                    rt.tolist(),
                    vl.tolist(),
                ]
                for fi, th, mg, lf, rt, vl in self._trees
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PureJSONHGB:
        if not isinstance(data, Mapping) or data.get("format") != "hgb-json-1":
            fmt = data.get("format") if isinstance(data, Mapping) else type(data).__name__
            raise ChainError(f"Unsupported HGB JSON format: {fmt!r}")
        raw_base = data["baseline"]
        raw_nf = data["n_features"]
        if isinstance(raw_base, bool) or not isinstance(raw_base, (int, float)):
            raise ChainError("PureJSONHGB baseline must be numeric")
        if isinstance(raw_nf, bool) or not isinstance(raw_nf, int) or raw_nf < 0:
            raise ChainError("PureJSONHGB n_features must be a nonnegative integer")
        baseline = float(raw_base)
        if not math.isfinite(baseline):
            raise ChainError("PureJSONHGB baseline must be finite")
        n_features = int(raw_nf)
        raw_trees = data["trees"]
        if not isinstance(raw_trees, list):
            raise ChainError("PureJSONHGB trees must be a list")

        def _parse_thresh(val: Any) -> float:
            if val == "inf":
                return math.inf
            if val == "-inf":
                return -math.inf
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ChainError(f"PureJSONHGB invalid threshold literal: {val!r}")
            fv = float(val)
            if math.isnan(fv):
                raise ChainError("PureJSONHGB threshold cannot be NaN")
            return fv

        trees = []
        for t in raw_trees:
            if (
                not isinstance(t, list)
                or len(t) != 6
                or not all(isinstance(col, list) for col in t)
            ):
                raise ChainError("PureJSONHGB tree must contain 6 equal-length lists")
            m = len(t[0])
            if m < 1 or any(len(col) != m for col in t):
                raise ChainError("PureJSONHGB tree node arrays must be nonempty and equal length")
            if any(isinstance(v, bool) or not isinstance(v, int) for v in (*t[0], *t[3], *t[4])):
                raise ChainError("PureJSONHGB feature/child indices must be integers")
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in t[5]):
                raise ChainError("PureJSONHGB node values must be numeric")
            fi = np.asarray(t[0], dtype=np.int32)
            th = np.asarray([_parse_thresh(v) for v in t[1]], dtype=np.float64)
            mg = np.asarray(t[2], dtype=bool)
            lf = np.asarray(t[3], dtype=np.int32)
            rt = np.asarray(t[4], dtype=np.int32)
            vl = np.asarray(t[5], dtype=np.float64)
            if not np.isfinite(vl).all():
                raise ChainError("PureJSONHGB node values must be finite")
            internal = fi >= 0
            if internal.any():
                if int(fi[internal].max()) >= n_features:
                    raise ChainError("PureJSONHGB feature index out of range")
                if (
                    int(lf[internal].min()) < 0
                    or int(lf[internal].max()) >= m
                    or int(rt[internal].min()) < 0
                    or int(rt[internal].max()) >= m
                ):
                    raise ChainError("PureJSONHGB child node index out of range")
                if np.isnan(th[internal]).any():
                    raise ChainError("PureJSONHGB internal threshold cannot be NaN")
            # Iterative 3-color DFS from root 0 to guarantee acyclicity (prevents hang on predict).
            color = bytearray(m)
            stack: list[tuple[int, bool]] = [(0, False)]
            while stack:
                node, expanded = stack.pop()
                if expanded:
                    color[node] = 2
                    continue
                c = color[node]
                if c == 1:
                    raise ChainError("PureJSONHGB tree contains a cycle")
                if c == 2:
                    continue
                color[node] = 1
                stack.append((node, True))
                if int(fi[node]) >= 0:
                    stack.append((int(lf[node]), False))
                    stack.append((int(rt[node]), False))
            trees.append((fi, th, mg, lf, rt, vl))
        return cls(baseline, n_features, trees)

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        arr = np.asarray(x, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[1] != self.n_features:
            raise ValueError(
                f"PureJSONHGB expected shape (n, {self.n_features}), got {arr.shape!r}"
            )
        n = arr.shape[0]
        raw = np.full(n, self.baseline, dtype=np.float64)
        if n == 1:
            row = arr[0]
            s = 0.0
            for fi, th, mg, lf, rt, vl in self._trees:
                cur = 0
                f = int(fi[0])
                while f >= 0:
                    v = float(row[f])
                    if math.isnan(v):
                        cur = int(lf[cur]) if mg[cur] else int(rt[cur])
                    elif v <= float(th[cur]):
                        cur = int(lf[cur])
                    else:
                        cur = int(rt[cur])
                    f = int(fi[cur])
                s += float(vl[cur])
            raw[0] += s
        else:
            for fi, th, mg, lf, rt, vl in self._trees:
                cur = np.zeros(n, dtype=np.int32)
                while True:
                    f = fi[cur]
                    active = f >= 0
                    if not active.any():
                        break
                    idx = np.flatnonzero(active)
                    c_act = cur[idx]
                    vals = arr[idx, f[idx]]
                    go_left = np.where(np.isnan(vals), mg[c_act], vals <= th[c_act])
                    cur[idx] = np.where(go_left, lf[c_act], rt[c_act])
                raw += vl[cur]
        p1 = np.where(
            raw >= 0.0,
            1.0 / (1.0 + np.exp(-np.clip(raw, -700.0, 700.0))),
            np.exp(np.clip(raw, -700.0, 700.0)) / (1.0 + np.exp(np.clip(raw, -700.0, 700.0))),
        )
        return np.column_stack((1.0 - p1, p1))


@dataclass
class QualFreeHGBModel:
    """Swap-augmented qualifying-free HGB member on the non-P4 V3-equivalent block."""

    estimator: HistGradientBoostingClassifier | PureJSONHGB
    cal_slope: float = 1.0
    window_seasons: int = 8
    candidate: str = DEFAULT_HGB_CANDIDATE

    @classmethod
    def fit(
        cls,
        sig_tr: np.ndarray,
        ctx_tr: np.ndarray,
        y_tr: np.ndarray,
        *,
        weights_tr: np.ndarray | None = None,
        params: Mapping[str, Any] | None = None,
        cal_slope: float = 1.0,
        window_seasons: int = 8,
        candidate: str = DEFAULT_HGB_CANDIDATE,
    ) -> QualFreeHGBModel:
        wt_raw = (
            np.ones(len(y_tr), dtype=np.float64)
            if weights_tr is None
            else np.asarray(weights_tr, dtype=np.float64)
        )
        x_tr = np.vstack((np.hstack((sig_tr, ctx_tr)), np.hstack((-sig_tr, ctx_tr))))
        y_aug = np.concatenate((y_tr, 1 - y_tr)).astype(int)
        wt_aug = np.concatenate((0.5 * wt_raw, 0.5 * wt_raw))
        cfg = dict(params or ensemble_v3.HGB_V3_MENU[candidate])
        est = HistGradientBoostingClassifier(**cfg).fit(x_tr, y_aug, sample_weight=wt_aug)
        return cls(
            estimator=est,
            cal_slope=float(cal_slope),
            window_seasons=int(window_seasons),
            candidate=candidate,
        )

    def predict_proba(self, sig_te: np.ndarray, ctx_te: np.ndarray) -> np.ndarray:
        p1 = self.estimator.predict_proba(np.hstack((sig_te, ctx_te)))[:, 1]
        p2 = self.estimator.predict_proba(np.hstack((-sig_te, ctx_te)))[:, 1]
        return 0.5 * (p1 + 1.0 - p2)


# ------------------------------------------------------------------ bundle & prediction


def _sigmoid_scalar(x: float) -> float:
    return (
        float(1.0 / (1.0 + math.exp(-x))) if x >= 0.0 else float(math.exp(x) / (1.0 + math.exp(x)))
    )


def _pool_family_members(probs_and_slopes: Sequence[tuple[float, float]]) -> float:
    logits = [
        slope * float(pool.logit(np.clip(p, LOGIT_CLIP, 1.0 - LOGIT_CLIP)))
        for p, slope in probs_and_slopes
    ]
    return _sigmoid_scalar(float(np.mean(logits)))


def _summarize_drivers(
    lr_models: Sequence[TourLRv2Model],
    s_row: np.ndarray,
    inter_row: np.ndarray,
    anchor: float,
    best_of: int,
    signed_full: np.ndarray,
    *,
    name_a: str,
    name_b: str,
    flipped: bool,
) -> list[dict[str, Any]]:
    """Group antisymmetric log-odds contributions into concise human-readable buckets."""
    buckets: dict[str, float] = {
        "Serve / return (Kalman V2.5)": 0.0,
        "Surface & indoor fit": 0.0,
        "All-tier Elo & margin": 0.0,
        "Serve / return anatomy": 0.0,
        "Recent form & workload": 0.0,
        "Ranking, age & H2H": 0.0,
        "Home court & match context": 0.0,
    }
    n_m = max(1, len(lr_models))
    for model in lr_models:
        margin, contribs = model.logit_contributions(s_row, inter_row, anchor, best_of)
        buckets["Serve / return (Kalman V2.5)"] += margin / n_m
        for nm, val in contribs.items():
            v = val / n_m
            if nm.startswith(
                (
                    "p4b_k25_ind_",
                    "p4b_k25_surf_",
                    "p4b_elo_5surf",
                    "p4b_elo_hi_",
                    "p4b_clay_",
                    "p2b_k2_surf_",
                    "p2c_surf_",
                    "w02_surf20",
                    "surf_matches",
                    "days_since_surf",
                    "elo5s_x_",
                )
            ) or nm in ("k25_x_grass", "k25_x_clay", "k25_x_indoor", "ds_x_grass", "mov_x_grass"):
                buckets["Surface & indoor fit"] += v
            elif nm.startswith(
                ("p4b_k25_", "p2b_k2_", "oa_", "serve_skill", "return_skill", "k25_x_", "pt_x_")
            ):
                buckets["Serve / return (Kalman V2.5)"] += v
            elif nm.startswith(
                (
                    "elo_",
                    "rd_",
                    "p2a_te_elo",
                    "p2a_rd_elo",
                    "p2a_shrunk_surf",
                    "p2a_elo_mom",
                    "p4b_elo_",
                    "mov_x_",
                )
            ):
                buckets["All-tier Elo & margin"] += v
            elif nm.startswith(
                (
                    "serve_rate",
                    "return_rate",
                    "serve_pts",
                    "p2c_first",
                    "p2c_second",
                    "p2c_ace",
                    "p2c_df",
                    "p2c_bp",
                    "p2c_ret_",
                    "p2c_serve_dom",
                    "p2c_tb_",
                )
            ):
                buckets["Serve / return anatomy"] += v
            elif nm.startswith(
                (
                    "form_",
                    "opp_elo",
                    "act_",
                    "w02_",
                    "cb_",
                    "p2a_perf_",
                    "p2a_te_days",
                    "p2a_te_n14",
                    "p2a_te_mid",
                    "p2a_te_cb",
                    "p2c_mins",
                    "p2c_last_mins",
                    "p4b_surf_played",
                    "p4b_ytd_",
                    "ds_x_",
                )
            ):
                buckets["Recent form & workload"] += v
            elif nm.startswith(("p4a_", "entry_", "seeded_", "log_seed_")):
                buckets["Home court & match context"] += v
            else:
                buckets["Ranking, age & H2H"] += v

    sign = -1.0 if flipped else 1.0
    si = {name: i for i, name in enumerate(state_v5.SIGNED_COLS_V5)}
    elo_diff = sign * float(signed_full[si["p4b_elo_5surf_logit"]]) / (math.log(10.0) / 400.0)
    pt_diff = sign * float(signed_full[si["p4b_k25_point_logit_diff"]])
    details = {
        "Serve / return (Kalman V2.5)": f"pt logit {pt_diff:+.3f}",
        "Surface & indoor fit": f"5-surf Elo {elo_diff:+.0f}",
        "All-tier Elo & margin": "MOV & tier Elo",
        "Serve / return anatomy": "180d 1st/2nd/BP",
        "Recent form & workload": "form & layoff",
        "Ranking, age & H2H": "rank, age, H2H",
        "Home court & match context": "host/entry/seed",
    }

    ranked = sorted(buckets.items(), key=lambda kv: abs(kv[1]), reverse=True)
    out: list[dict[str, Any]] = []
    for label, raw_val in ranked:
        val = sign * raw_val
        if not math.isfinite(val) or abs(val) < 1e-4:
            continue
        fav_sign = 1.0 if val >= 0.0 else -1.0
        favors = name_a if val >= 0.0 else name_b
        if label == "Serve / return (Kalman V2.5)":
            detail = f"pt logit {fav_sign * pt_diff:+.3f}"
        elif label == "Surface & indoor fit":
            detail = f"5-surf Elo {fav_sign * elo_diff:+.0f}"
        else:
            detail = details.get(label, "")
        out.append(
            {
                "label": label,
                "favors": favors,
                "delta_logit": round(abs(val), 4),
                "signed_delta_logit_a": round(val, 4),
                "detail": detail,
            }
        )
        if len(out) >= 4:
            break
    return out


@dataclass(frozen=True)
class MatchPrediction:
    """Structured Alcaraz 5.0 prediction (strictly aggregate-only completion risk)."""

    model_version: str
    is_demo: bool
    data_cutoff: str
    match_date: str
    surface: str
    indoor: bool
    best_of: int
    tournament: str | None
    tier: str
    round_name: str
    player_a: dict[str, Any]
    player_b: dict[str, Any]
    moneyline: dict[str, Any]
    props_bo3: dict[str, Any] | None
    props_note: str | None
    completion_risk: hazard_v5.MatchCompletionRisk
    top_drivers: tuple[dict[str, Any], ...]
    precedence_applied: int
    components: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_version": self.model_version,
            "is_demo": self.is_demo,
            "data_cutoff": self.data_cutoff,
            "match_date": self.match_date,
            "surface": self.surface,
            "indoor": self.indoor,
            "best_of": self.best_of,
            "tournament": self.tournament,
            "tier": self.tier,
            "round_name": self.round_name,
            "player_a": dict(self.player_a),
            "player_b": dict(self.player_b),
            "moneyline": dict(self.moneyline),
            "props_bo3": dict(self.props_bo3) if self.props_bo3 is not None else None,
            "props_note": self.props_note,
            "completion_risk": self.completion_risk.to_dict(),
            "top_drivers": [dict(d) for d in self.top_drivers],
            "precedence_applied": self.precedence_applied,
            "components": dict(self.components),
        }


class V5Bundle:
    """Complete trained Alcaraz 5.0 bundle (ensemble + props + hazard + state + directory)."""

    def __init__(
        self,
        *,
        manifest: dict[str, Any],
        streams: state_v5.V5StreamBundle,
        hazard_stream: hazard_v5.HazardStreamV5,
        directory: state_v5.PlayerDirectory,
        lr_models: Sequence[TourLRv2Model],
        cb_models: Sequence[CatBoostOffsetModel] = (),
        hgb_models: Sequence[QualFreeHGBModel] = (),
        props_head: props_v5.PropsHeadV5 | None = None,
        hazard_head: hazard_v5.HazardHeadV5 | None = None,
        pool_weights: Mapping[str, float] | None = None,
    ) -> None:
        self.manifest = dict(manifest)
        self.streams = streams
        self.hazard_stream = hazard_stream
        self.directory = directory
        self.lr_models = list(lr_models)
        self.cb_models = list(cb_models)
        self.hgb_models = list(hgb_models)
        self.props_head = props_head or props_v5.PropsHeadV5.default_uncalibrated()
        self.hazard_head = hazard_head or hazard_v5.HazardHeadV5.default_prior()
        self.pool_weights = dict(pool_weights or DEFAULT_POOL_WEIGHTS)
        self._cb_keep_idx = np.array(
            [
                i
                for i, c in enumerate(state_v5.SIGNED_COLS_V5)
                if c not in ensemble_v4.PRUNE_SIGNED_V4
            ],
            dtype=np.int64,
        )

    @property
    def is_demo(self) -> bool:
        return bool(self.manifest.get("is_demo", False))

    @property
    def data_cutoff(self) -> str:
        return str(self.manifest.get("data_cutoff", day_iso(self.streams.cutoff_day)))

    def save(self, output_dir: str | Path, *, compress_state: bool = True) -> Path:
        root = Path(output_dir)
        if root.is_symlink():
            raise ChainError(f"Refusing to write bundle into symbolic link: {root}")
        models_dir = root / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        if models_dir.is_symlink():
            raise ChainError(f"Refusing to write models into symbolic link: {models_dir}")

        cb_meta: list[dict[str, Any]] = []
        for idx, m in enumerate(self.cb_models):
            fname = f"cb_w{m.window_seasons}_{idx}.cbm"
            cb_dst = models_dir / fname
            if cb_dst.is_symlink():
                raise ChainError(f"Refusing to overwrite symbolic link: {cb_dst}")
            fd, tmp_name = tempfile.mkstemp(prefix=f".{fname}.tmp.", dir=models_dir)
            os.close(fd)
            tmp_cb = Path(tmp_name)
            try:
                m.estimator.save_model(str(tmp_cb))
                os.replace(tmp_cb, cb_dst)
            except BaseException:
                tmp_cb.unlink(missing_ok=True)
                raise
            cb_meta.append(
                {
                    "file": f"models/{fname}",
                    "s_bo3": m.s_bo3,
                    "s_bo5": m.s_bo5,
                    "cal_slope": m.cal_slope,
                    "window_seasons": m.window_seasons,
                    "candidate": m.candidate,
                }
            )

        hgb_meta: list[dict[str, Any]] = []
        for idx, m in enumerate(self.hgb_models):
            pure = (
                m.estimator
                if isinstance(m.estimator, PureJSONHGB)
                else PureJSONHGB.from_sklearn(m.estimator)
            )
            raw_hgb = json.dumps(pure.to_dict(), separators=(",", ":"), allow_nan=False).encode(
                "utf-8"
            )
            if compress_state:
                fname = f"hgb_w{m.window_seasons}_{idx}.json.gz"
                _atomic_write_bytes(models_dir / fname, gzip.compress(raw_hgb, mtime=0))
            else:
                fname = f"hgb_w{m.window_seasons}_{idx}.json"
                _atomic_write_bytes(models_dir / fname, raw_hgb)
            hgb_meta.append(
                {
                    "file": f"models/{fname}",
                    "format": "hgb-json-1",
                    "cal_slope": m.cal_slope,
                    "window_seasons": m.window_seasons,
                    "candidate": m.candidate,
                }
            )

        _atomic_write_bytes(
            models_dir / "tour_lr_v2.json",
            (
                json.dumps([m.to_dict() for m in self.lr_models], indent=2, allow_nan=False) + "\n"
            ).encode("utf-8"),
        )
        _atomic_write_bytes(
            root / "props.json",
            (json.dumps(self.props_head.to_dict(), indent=2, allow_nan=False) + "\n").encode(
                "utf-8"
            ),
        )
        _atomic_write_bytes(
            root / "hazard_head.json",
            (json.dumps(self.hazard_head.to_dict(), indent=2, allow_nan=False) + "\n").encode(
                "utf-8"
            ),
        )

        state_files = self.save_state_only(
            root,
            self.streams,
            self.hazard_stream,
            self.directory,
            compress_state=compress_state,
        )

        manifest = {
            **self.manifest,
            "schema": BUNDLE_SCHEMA,
            "model_version": self.manifest.get("model_version", MODEL_VERSION),
            "pool_weights": self.pool_weights,
            "catboost_members": cb_meta,
            "hgb_members": hgb_meta,
            "lr_file": "models/tour_lr_v2.json",
            "props_file": "props.json",
            "hazard_head_file": "hazard_head.json",
            "files": state_files,
            "n_players": len(self.directory.by_id),
        }
        _atomic_write_bytes(
            root / "manifest.json",
            (json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n").encode(
                "utf-8"
            ),
        )
        return root

    @staticmethod
    def save_state_only(
        output_dir: str | Path,
        streams: state_v5.V5StreamBundle,
        hazard_stream: hazard_v5.HazardStreamV5,
        directory: state_v5.PlayerDirectory,
        *,
        compress_state: bool = True,
        extra_files: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Atomically write only the three mutable state files (keeping ``models/`` untouched)."""
        root = Path(output_dir)
        keep_pids = set(directory.by_id.keys())
        state_obj = streams.to_dict(keep_pids=keep_pids)
        hstate_obj = hazard_stream.to_dict(
            prune_before_day=streams.cutoff_day - 400, keep_player_ids=keep_pids
        )
        dir_obj = directory.to_dict()
        suffix = ".json.gz" if compress_state else ".json"
        for base, payload in (
            ("state", state_obj),
            ("hazard_state", hstate_obj),
            ("directory", dir_obj),
        ):
            raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if compress_state:
                _atomic_write_bytes(root / f"{base}{suffix}", gzip.compress(raw, mtime=0))
            else:
                _atomic_write_bytes(root / f"{base}{suffix}", raw + b"\n")
        state_files = {
            "state": f"state{suffix}",
            "hazard_state": f"hazard_state{suffix}",
            "directory": f"directory{suffix}",
        }
        if extra_files:
            state_files.update(extra_files)
        return state_files

    @staticmethod
    def load_state_only(
        model_dir: str | Path,
    ) -> tuple[
        dict[str, Any],
        state_v5.V5StreamBundle,
        hazard_v5.HazardStreamV5,
        state_v5.PlayerDirectory,
    ]:
        """Load only manifest, stream state, hazard state, and directory (skips model weights)."""
        root = Path(model_dir)
        if not root.is_dir():
            raise FileNotFoundError(f"V5 bundle directory not found: {root}")
        root_real = root.resolve(strict=True)
        manifest_path = _safe_bundle_path(
            root_real, "manifest.json", suffixes=(".json",), field="manifest.json"
        )
        try:
            manifest = _read_bounded_json(manifest_path, max_bytes=_MAX_MEMBER_JSON_BYTES)
            if not isinstance(manifest, dict):
                raise ChainError("V5 bundle manifest.json must be a JSON object")
            if manifest.get("schema") != BUNDLE_SCHEMA:
                raise ChainError(f"Unsupported V5 bundle schema: {manifest.get('schema')!r}")
            files = manifest["files"]
            if not isinstance(files, Mapping):
                raise ChainError("V5 bundle manifest.files must be an object")
            state_p = _safe_bundle_path(
                root_real, files["state"], suffixes=(".json", ".json.gz"), field="files.state"
            )
            hstate_p = _safe_bundle_path(
                root_real,
                files["hazard_state"],
                suffixes=(".json", ".json.gz"),
                field="files.hazard_state",
            )
            dir_p = _safe_bundle_path(
                root_real,
                files["directory"],
                suffixes=(".json", ".json.gz"),
                field="files.directory",
            )
            streams = state_v5.V5StreamBundle.from_dict(
                _read_bounded_json(state_p, max_bytes=_MAX_STATE_JSON_BYTES)
            )
            hstream = hazard_v5.HazardStreamV5.from_dict(
                _read_bounded_json(hstate_p, max_bytes=_MAX_STATE_JSON_BYTES)
            )
            directory = state_v5.PlayerDirectory.from_dict(
                _read_bounded_json(dir_p, max_bytes=_MAX_MEMBER_JSON_BYTES)
            )
        except (ChainError, FileNotFoundError):
            raise
        except (
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
            ValueError,
            EOFError,
            zlib.error,
            UnicodeDecodeError,
        ) as error:
            raise ChainError(f"Malformed V5 bundle state in {model_dir}: {error}") from error
        return manifest, streams, hstream, directory

    @classmethod
    def load(cls, model_dir: str | Path, *, allow_legacy_joblib: bool = False) -> V5Bundle:
        """Load a V5 bundle. Legacy ``.joblib`` HGB files are refused unless opted in."""
        manifest, streams, hstream, directory = cls.load_state_only(model_dir)
        root_real = Path(model_dir).resolve(strict=True)
        try:
            lr_raw = _read_bounded_json(
                _safe_bundle_path(
                    root_real, manifest["lr_file"], suffixes=(".json", ".json.gz"), field="lr_file"
                ),
                max_bytes=_MAX_MEMBER_JSON_BYTES,
            )
            if not isinstance(lr_raw, list):
                raise ChainError("V5 bundle lr_file must be a JSON list")
            lr_models = [TourLRv2Model.from_dict(x) for x in lr_raw]
            props_head = props_v5.PropsHeadV5.from_dict(
                _read_bounded_json(
                    _safe_bundle_path(
                        root_real,
                        manifest["props_file"],
                        suffixes=(".json", ".json.gz"),
                        field="props_file",
                    ),
                    max_bytes=_MAX_MEMBER_JSON_BYTES,
                )
            )
            hazard_head = hazard_v5.HazardHeadV5.from_dict(
                _read_bounded_json(
                    _safe_bundle_path(
                        root_real,
                        manifest["hazard_head_file"],
                        suffixes=(".json", ".json.gz"),
                        field="hazard_head_file",
                    ),
                    max_bytes=_MAX_MEMBER_JSON_BYTES,
                )
            )

            cb_models: list[CatBoostOffsetModel] = []
            for item in manifest.get("catboost_members", ()):
                cb_path = _safe_bundle_path(
                    root_real, item["file"], suffixes=(".cbm",), field="catboost_members.file"
                )
                est = CatBoostClassifier()
                est.load_model(str(cb_path))
                s_bo3 = float(item["s_bo3"])
                s_bo5 = float(item["s_bo5"])
                cb_slope = float(item.get("cal_slope", 1.0))
                if not (math.isfinite(s_bo3) and math.isfinite(s_bo5) and math.isfinite(cb_slope)):
                    raise ChainError(
                        f"Non-finite CatBoost calibration parameter in {item.get('file')!r}"
                    )
                cb_models.append(
                    CatBoostOffsetModel(
                        estimator=est,
                        s_bo3=s_bo3,
                        s_bo5=s_bo5,
                        cal_slope=cb_slope,
                        window_seasons=int(item.get("window_seasons", 8)),
                        candidate=str(item.get("candidate", DEFAULT_CB_CANDIDATE)),
                    )
                )

            hgb_models: list[QualFreeHGBModel] = []
            for item in manifest.get("hgb_members", ()):
                rel = item["file"]
                if isinstance(rel, str) and rel.endswith((".json", ".json.gz")):
                    hgb_path = _safe_bundle_path(
                        root_real, rel, suffixes=(".json", ".json.gz"), field="hgb_members.file"
                    )
                    est_h: HistGradientBoostingClassifier | PureJSONHGB = PureJSONHGB.from_dict(
                        _read_bounded_json(hgb_path, max_bytes=_MAX_MEMBER_JSON_BYTES)
                    )
                else:
                    if not allow_legacy_joblib:
                        raise ChainError(
                            f"Refusing non-JSON HGB member {rel!r}: legacy pickle/joblib loading "
                            "is disabled by default (re-export with hgb-json-1 or pass "
                            "allow_legacy_joblib=True for a trusted local checkpoint)"
                        )
                    import joblib

                    jb_path = _safe_bundle_path(
                        root_real, rel, suffixes=(".joblib",), field="hgb_members.file"
                    )
                    loaded_est = joblib.load(jb_path)
                    if not isinstance(loaded_est, HistGradientBoostingClassifier):
                        raise ChainError(f"Unexpected legacy HGB type: {type(loaded_est)!r}")
                    est_h = loaded_est
                hgb_slope = float(item.get("cal_slope", 1.0))
                if not math.isfinite(hgb_slope):
                    raise ChainError(f"Non-finite HGB cal_slope in {rel!r}")
                hgb_models.append(
                    QualFreeHGBModel(
                        estimator=est_h,
                        cal_slope=hgb_slope,
                        window_seasons=int(item.get("window_seasons", 8)),
                        candidate=str(item.get("candidate", DEFAULT_HGB_CANDIDATE)),
                    )
                )
        except (ChainError, FileNotFoundError):
            raise
        except (
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
            ValueError,
            EOFError,
            zlib.error,
            UnicodeDecodeError,
            CatBoostError,
        ) as error:
            raise ChainError(f"Malformed V5 bundle in {model_dir}: {error}") from error

        pool_w = manifest.get("pool_weights", DEFAULT_POOL_WEIGHTS)
        if not isinstance(pool_w, Mapping):
            raise ChainError("V5 bundle pool_weights must be a JSON object")
        for k, v in pool_w.items():
            try:
                fv = float(v)
            except (TypeError, ValueError) as error:
                raise ChainError(f"V5 bundle pool_weights[{k!r}] must be numeric") from error
            if not math.isfinite(fv) or fv < 0.0:
                raise ChainError(
                    f"V5 bundle pool_weights[{k!r}] must be finite and nonnegative, got {v!r}"
                )

        return cls(
            manifest=manifest,
            streams=streams,
            hazard_stream=hstream,
            directory=directory,
            lr_models=lr_models,
            cb_models=cb_models,
            hgb_models=hgb_models,
            props_head=props_head,
            hazard_head=hazard_head,
            pool_weights=pool_w,
        )

    def predict_pair_ids(
        self,
        entry_a: state_v5.PlayerEntry,
        entry_b: state_v5.PlayerEntry,
        *,
        surface: str | None = None,
        best_of: int | None = None,
        indoor: bool | None = None,
        tournament: str | None = None,
        match_date: str | None = None,
        tier: str = "tour",
        round_name: str = "R32",
        precedence_matches: Sequence[state_v5.MatchRecord] = (),
        tourney_id: str | None = None,
    ) -> MatchPrediction:
        if entry_a.player_id == entry_b.player_id:
            raise ValueError(f"Cannot predict a player against themselves: {entry_a.name}")
        if best_of is None:
            slam = tier.strip().lower() == "tour" and tournaments_v5.is_slam(tournament)
            best_of = 5 if slam else 3
        if best_of not in (3, 5):
            raise ValueError(f"best_of must be 3 or 5, got {best_of}")
        if surface is None:
            surface = tournaments_v5.surface_for(tournament, tier)
        surf_norm = surface.strip().capitalize()
        if surf_norm not in state_v5.SURFACES:
            raise ValueError(f"surface must be one of {state_v5.SURFACES}, got {surface!r}")
        tier_norm = tier.strip().lower()
        if tier_norm not in ("tour", "challenger", "qualifying"):
            raise ValueError(f"tier must be tour, challenger, or qualifying; got {tier!r}")
        if match_date is None:
            q_day = self.streams.cutoff_day + 1
            match_date_s = day_iso(q_day)
        else:
            q_day = iso_day(match_date)
            match_date_s = day_iso(q_day)
            if self.streams.cutoff_day > 0 and q_day <= self.streams.cutoff_day:
                raise ValueError(
                    f"match_date {match_date_s} is on or before bundle cutoff "
                    f"{day_iso(self.streams.cutoff_day)}; state would include later results"
                )

        tourn_clean = (tournament or "").strip() or None
        yr, mo, doy = state_v5._date_parts(q_day)
        vc, host_ioc, lvl, draw_size, static_ind = state_v5.infer_tournament_defaults(
            tourn_clean,
            surface=surf_norm,
            best_of=best_of,
            year=yr,
            venue_by_name=self.streams.venue_by_name,
        )
        if tier_norm == "challenger":
            lvl = "C"
            draw_size = 32.0
            vc = None
        elif tier_norm == "qualifying":
            draw_size = 32.0
            vc = None
        ind_flag = static_ind if indoor is None else (1 if indoor else 0)

        # Canonicalize player ordering for guaranteed exact P(A, B) + P(B, A) == 1.0 symmetry.
        if entry_a.player_id < entry_b.player_id:
            ca, cb = entry_a, entry_b
            flipped = False
        else:
            ca, cb = entry_b, entry_a
            flipped = True

        rn_clean = round_name.strip().upper()
        if rn_clean not in state_v5.ROUND_SORT:
            valid = ", ".join(sorted(state_v5.ROUND_SORT, key=lambda k: state_v5.ROUND_SORT[k]))
            raise ValueError(f"Unknown round {round_name!r}; expected one of: {valid}")
        rs = state_v5.ROUND_SORT[rn_clean]
        q_spec = state_v5.QuerySpec(
            player_a=ca.player_id,
            player_b=cb.player_id,
            day=q_day,
            year=yr,
            month=mo,
            doy=doy,
            surface=surf_norm,
            indoor=ind_flag,
            best_of=best_of,
            draw_size=draw_size,
            tier=tier_norm,
            tourney_level=lvl,
            round_name=rn_clean,
            venue_code=vc,
            host_ioc=host_ioc,
            tourney_id=tourney_id,
            round_sort=rs if precedence_matches else None,
            rank_a=ca.last_rank,
            rank_b=cb.last_rank,
            rank_pts_a=ca.last_rank_pts,
            rank_pts_b=cb.last_rank_pts,
            age_a=ca.age_at(q_day),
            age_b=cb.age_at(q_day),
            ht_a=ca.height,
            ht_b=cb.height,
            hand_a=ca.hand,
            hand_b=cb.hand,
            ioc_a=ca.ioc,
            ioc_b=cb.ioc,
        )

        s_vec, c_vec, l_in = state_v5.apply_precedence_and_extract(
            self.streams,
            precedence_matches,
            q_spec,
            cut_loc=self.streams.cutoff_day if self.streams.cutoff_day > 0 else None,
            compute_logits=True,
        )
        s_mat = s_vec[None, :]
        c_mat = c_vec[None, :]
        s_lr, i_lr, kept_names, inter_names, _, anc_arr, bo_arr = build_tour_lr_v2_matrix(
            s_mat, state_v5.SIGNED_COLS_V5, c_mat, state_v5.CONTEXT_COLS_V5
        )
        anchor = float(anc_arr[0])

        family_probs: dict[str, float] = {}
        if self.lr_models:
            for m in self.lr_models:
                if tuple(kept_names) != m.kept_names or tuple(inter_names) != m.inter_names:
                    raise ChainError("TourLRv2Model feature schema does not match runtime matrix")
            lr_ps = [
                (float(m.predict_proba(s_lr, i_lr, anc_arr, bo_arr)[0]), m.cal_slope)
                for m in self.lr_models
            ]
            family_probs["tour_lr_v2"] = _pool_family_members(lr_ps)
        if self.cb_models:
            sig_cb = s_mat[:, self._cb_keep_idx]
            cb_ps = [
                (float(m.predict_proba(sig_cb, c_mat, anc_arr, bo_arr)[0]), m.cal_slope)
                for m in self.cb_models
            ]
            family_probs["catboost_offset"] = _pool_family_members(cb_ps)
        if self.hgb_models:
            sig_h = s_mat[:, : state_v5.NON_P4_SIGNED_COUNT]
            ctx_h = c_mat[:, : state_v5.NON_P4_CONTEXT_COUNT]
            hgb_ps = [
                (float(m.predict_proba(sig_h, ctx_h)[0]), m.cal_slope) for m in self.hgb_models
            ]
            family_probs["hgb"] = _pool_family_members(hgb_ps)

        if not family_probs:
            p_canon = _sigmoid_scalar(float(anchor))
        elif set(family_probs) == {"catboost_offset", "tour_lr_v2", "hgb"}:
            p_canon = float(
                ensemble_v4.pool_v4_logits(
                    np.array([family_probs["catboost_offset"]]),
                    np.array([family_probs["tour_lr_v2"]]),
                    np.array([family_probs["hgb"]]),
                    self.pool_weights,
                )[0]
            )
        else:
            w_avail = {k: float(self.pool_weights.get(k, 1.0)) for k in family_probs}
            if any(not math.isfinite(v) or v < 0.0 for v in w_avail.values()):
                raise ChainError(f"pool_weights must be finite and nonnegative, got {w_avail}")
            w_sum = sum(w_avail.values())
            if w_sum <= 0.0:
                raise ChainError(f"active family pool_weights must sum to > 0, got {w_avail}")
            z_mix = sum(
                (w_avail[k] / w_sum)
                * float(pool.logit(np.clip(family_probs[k], LOGIT_CLIP, 1.0 - LOGIT_CLIP)))
                for k in family_probs
            )
            p_canon = _sigmoid_scalar(float(z_mix))

        p_a = (1.0 - p_canon) if flipped else p_canon
        p_b = 1.0 - p_a
        k25_prior_canon = _sigmoid_scalar(float(anchor))
        k25_prior_a = (1.0 - k25_prior_canon) if flipped else k25_prior_canon

        components_a = {
            k: round((1.0 - v) if flipped else v, 6) for k, v in sorted(family_probs.items())
        }

        # Separate BO3 props head (strictly omitted for BO5; no I11; no FIT in moneyline).
        if best_of == 3:
            props_raw = self.props_head.predict_bo3(l_in[6], l_in[7], l_in[8], l_in[9])
            props_bo3: dict[str, Any] | None = {
                **{k: round(float(v), 5) for k, v in props_raw.items()},
                "fair_decimal_any_tb": round(fair_decimal_odds(props_raw["p_any_tb"]), 3),
                "fair_decimal_over_21_5": round(fair_decimal_odds(props_raw["p_over_21_5"]), 3),
                "fair_decimal_over_22_5": round(fair_decimal_odds(props_raw["p_over_22_5"]), 3),
                "fair_decimal_over_23_5": round(fair_decimal_odds(props_raw["p_over_23_5"]), 3),
                "method": self.props_head.method,
                "note": "BO3 calibrated head (separate from moneyline core; omits I11).",
            }
            props_note = None
        else:
            props_bo3 = None
            props_note = "BO3-only head; omitted for best-of-5."

        # Separate aggregate-only match completion-risk head (I20).
        # Replay validated Option C precedence matches on scratch-cloned hazard states and restore.
        hz_saved = None
        try:
            if precedence_matches:
                dedup_hz: dict[tuple[Any, ...], state_v5.MatchRecord] = {}
                for pm in precedence_matches:
                    k_hz = (
                        pm.round_sort,
                        state_v5.TIER_CODE[pm.tier],
                        pm.match_num,
                        pm.winner_id,
                        pm.loser_id,
                    )
                    dedup_hz[k_hz] = pm
                ordered_hz = [dedup_hz[k] for k in sorted(dedup_hz)]
                touched_hz = {ca.player_id, cb.player_id}
                for pm in ordered_hz:
                    touched_hz.add(pm.winner_id)
                    touched_hz.add(pm.loser_id)
                hz_saved = self.hazard_stream.clone_players(sorted(touched_hz))
                for pm in ordered_hz:
                    self.hazard_stream.observe_match(
                        day=min(int(pm.query_day), q_day - 1),
                        tourney_id=str(pm.tourney_id),
                        round_sort=int(pm.round_sort),
                        tier=str(pm.tier),
                        status=int(pm.status),
                        winner_id=int(pm.winner_id),
                        loser_id=int(pm.loser_id),
                        best_of=int(pm.best_of),
                        completed_sets=int(pm.sw) + int(pm.sl),
                        total_games=int(pm.gw) + int(pm.gl),
                        minutes=pm.minutes,
                        est_mins=pm.est_mins,
                        is_team=bool(pm.is_team),
                        is_united_cup=bool(pm.is_united_cup),
                    )
            xa_h, xb_h = self.hazard_stream.extract_pair_features(
                pa=ca.player_id,
                pb=cb.player_id,
                day=q_day,
                month=mo,
                tourney_id=tourney_id or "",
                round_name=rn_clean,
                round_sort=rs,
                tier=tier_norm,
                tourney_level=lvl,
                surface=surf_norm,
                indoor=ind_flag,
                best_of=best_of,
                age_a=ca.age_at(q_day),
                age_b=cb.age_at(q_day),
                height_a=ca.height,
                height_b=cb.height,
                rank_a=ca.last_rank,
                rank_b=cb.last_rank,
            )
        finally:
            if hz_saved is not None:
                self.hazard_stream.restore_players(hz_saved)
        completion_risk = self.hazard_head.predict_match_risk(
            xa_h, xb_h, tier=tier_norm, best_of=best_of
        )

        drivers = _summarize_drivers(
            self.lr_models,
            s_lr[0],
            i_lr[0],
            anchor,
            best_of,
            s_vec,
            name_a=entry_a.name,
            name_b=entry_b.name,
            flipped=flipped,
        )

        def _fmt_player(e: state_v5.PlayerEntry) -> dict[str, Any]:
            rnk = (
                int(round(e.last_rank)) if math.isfinite(e.last_rank) and e.last_rank > 0 else None
            )
            return {"id": int(e.player_id), "name": e.name, "rank": rnk}

        return MatchPrediction(
            model_version=str(self.manifest.get("model_version", MODEL_VERSION)),
            is_demo=self.is_demo,
            data_cutoff=self.data_cutoff,
            match_date=match_date_s,
            surface=surf_norm,
            indoor=bool(ind_flag == 1),
            best_of=best_of,
            tournament=tourn_clean,
            tier=tier_norm,
            round_name=rn_clean,
            player_a=_fmt_player(entry_a),
            player_b=_fmt_player(entry_b),
            moneyline={
                "p_a": p_a,
                "p_b": p_b,
                "fair_decimal_a": round(fair_decimal_odds(p_a), 3),
                "fair_decimal_b": round(fair_decimal_odds(p_b), 3),
                "fair_american_a": fair_american_odds(p_a),
                "fair_american_b": fair_american_odds(p_b),
                "k25_prior_p_a": k25_prior_a,
            },
            props_bo3=props_bo3,
            props_note=props_note,
            completion_risk=completion_risk,
            top_drivers=tuple(drivers),
            precedence_applied=len(
                {
                    (
                        pm.round_sort,
                        state_v5.TIER_CODE[pm.tier],
                        pm.match_num,
                        pm.winner_id,
                        pm.loser_id,
                    )
                    for pm in precedence_matches
                }
            ),
            components=components_a,
        )

    def predict(self, player_a: str, player_b: str, **kwargs: Any) -> MatchPrediction:
        entry_a = self.directory.resolve(player_a)
        entry_b = self.directory.resolve(player_b)
        return self.predict_pair_ids(entry_a, entry_b, **kwargs)


def resolve_bundle_dir(model_dir: str | Path | None = None, *, demo: bool = False) -> Path:
    """Resolve the model directory (``--model-dir``, ``--demo``, env var, or default)."""
    if demo and model_dir is not None:
        raise ValueError("Cannot combine demo=True with an explicit model_dir")
    if demo:
        # Prefer packaged wheel asset, then enclosing repo tree, before CWD (avoids CWD hijack).
        here = Path(__file__).resolve()
        packaged = here.parent.parent / "_sample_v5"
        if (packaged / "manifest.json").is_file():
            return packaged
        for base in (*here.parents, Path.cwd()):
            cand = base / DEFAULT_DEMO_DIR
            if (cand / "manifest.json").is_file():
                return cand
        return DEFAULT_DEMO_DIR
    if model_dir is not None:
        return Path(model_dir)
    env_dir = os.environ.get("TENNISLAB_MODEL_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.cwd() / DEFAULT_MODEL_DIR


def predict_match(
    player_a: str,
    player_b: str,
    *,
    surface: str | None = None,
    best_of: int | None = None,
    indoor: bool | None = None,
    tournament: str | None = None,
    date: str | None = None,
    model_dir: str | Path | None = None,
    demo: bool = False,
    bundle: V5Bundle | None = None,
    tier: str = "tour",
    round_name: str = "R32",
    precedence_matches: Sequence[state_v5.MatchRecord] = (),
    tourney_id: str | None = None,
) -> MatchPrediction:
    """Predict a single tennis match with Alcaraz 5.0 (or the MIT synthetic demo bundle).

    With ``surface`` or ``best_of`` left out, they follow ``tournament`` (hard court and best of
    three when no tournament is named). An unknown tournament without a surface raises an error.
    """
    loaded = (
        bundle if bundle is not None else V5Bundle.load(resolve_bundle_dir(model_dir, demo=demo))
    )
    return loaded.predict(
        player_a,
        player_b,
        surface=surface,
        best_of=best_of,
        indoor=indoor,
        tournament=tournament,
        match_date=date,
        tier=tier,
        round_name=round_name,
        precedence_matches=precedence_matches,
        tourney_id=tourney_id,
    )


# ------------------------------------------------------------------ bundle training


def fit_v5_family_slopes(
    ds: Mapping[str, Any],
    *,
    target_year: int,
    windows: Sequence[int],
    cal_years: int = 3,
    threads: int = 4,
    include_catboost: bool = True,
    include_hgb: bool = True,
    cb_params_override: Mapping[str, Any] | None = None,
    hgb_params_override: Mapping[str, Any] | None = None,
    lr_lam: float = DEFAULT_LR_LAMBDA,
) -> tuple[dict[int, float], dict[int, float], dict[int, float]]:
    """Fit trailing calibration slopes strictly on ``[target_year - cal_years, target_year - 1]``."""
    signed = ds["signed"]
    context = ds["context"]
    targets = ds["targets"]
    tier = ds["tier"]
    dates = ds["date"]
    years = ds["year"]

    y_all = targets[:, 0]
    trainable = (targets[:, 1] == 1.0) | (targets[:, 2] == 1.0)
    is_tour = tier == "tour"
    is_tree = np.isin(tier, TRAIN_TIERS_TREE)
    cb_keep = [
        i for i, c in enumerate(state_v5.SIGNED_COLS_V5) if c not in ensemble_v4.PRUNE_SIGNED_V4
    ]
    s_lr, i_lr, kept_names, inter_names, parent_idx, anc_all, bo_all = build_tour_lr_v2_matrix(
        signed, state_v5.SIGNED_COLS_V5, context, state_v5.CONTEXT_COLS_V5
    )

    sl_lr: dict[int, float] = {int(w): 1.0 for w in windows}
    sl_cb: dict[int, float] = {int(w): 1.0 for w in windows}
    sl_hgb: dict[int, float] = {int(w): 1.0 for w in windows}

    cb_cfg = dict(ensemble_v4.CATBOOST_V4_MENU[DEFAULT_CB_CANDIDATE])
    cb_cfg["thread_count"] = int(threads)
    if cb_params_override:
        cb_cfg.update(cb_params_override)
    hgb_cfg = dict(ensemble_v3.HGB_V3_MENU[DEFAULT_HGB_CANDIDATE])
    if hgb_params_override:
        hgb_cfg.update(hgb_params_override)

    cal_range = range(target_year - cal_years, target_year)
    for w in windows:
        z_lr_l, y_lr_l, w_lr_l = [], [], []
        z_cb_l, z_h_l = [], []
        for s_yr in cal_range:
            start = np.datetime64(dt.date(s_yr - w, 1, 1), "D")
            end = np.datetime64(dt.date(s_yr - 1, 12, 30), "D")
            te = np.flatnonzero(
                trainable
                & is_tour
                & (years == s_yr)
                & (dates <= np.datetime64(dt.date(s_yr, 12, 30), "D"))
            )
            tr_lr = np.flatnonzero(trainable & is_tour & (dates >= start) & (dates <= end))
            tr_tree = np.flatnonzero(trainable & is_tree & (dates >= start) & (dates <= end))
            if len(te) < 20 or len(tr_lr) < 50:
                continue
            lr_m = TourLRv2Model.fit(
                s_lr[tr_lr],
                i_lr[tr_lr],
                kept_names,
                inter_names,
                parent_idx,
                anc_all[tr_lr],
                bo_all[tr_lr],
                y_all[tr_lr],
                lam=lr_lam,
                window_seasons=w,
            )
            p_lr = lr_m.predict_proba(s_lr[te], i_lr[te], anc_all[te], bo_all[te])
            z_lr_l.append(pool.logit(np.clip(p_lr, LOGIT_CLIP, 1.0 - LOGIT_CLIP)))
            y_lr_l.append(y_all[te])
            w_lr_l.append(np.full(len(te), 1.0 / len(te)))

            if include_catboost and len(tr_tree) >= 50:
                wt_cb = np.where(tier[tr_tree] == "tour", 1.0, CHALLENGER_WEIGHT_CB)
                cb_m = CatBoostOffsetModel.fit(
                    signed[tr_tree][:, cb_keep],
                    context[tr_tree],
                    y_all[tr_tree],
                    anc_all[tr_tree],
                    bo_all[tr_tree],
                    weights_tr=wt_cb,
                    params=cb_cfg,
                    window_seasons=w,
                )
                p_cb = cb_m.predict_proba(
                    signed[te][:, cb_keep], context[te], anc_all[te], bo_all[te]
                )
                z_cb_l.append(pool.logit(np.clip(p_cb, LOGIT_CLIP, 1.0 - LOGIT_CLIP)))
            if include_hgb and len(tr_tree) >= 50:
                h_m = QualFreeHGBModel.fit(
                    signed[tr_tree][:, : state_v5.NON_P4_SIGNED_COUNT],
                    context[tr_tree][:, : state_v5.NON_P4_CONTEXT_COUNT],
                    y_all[tr_tree],
                    params=hgb_cfg,
                    window_seasons=w,
                )
                p_h = h_m.predict_proba(
                    signed[te][:, : state_v5.NON_P4_SIGNED_COUNT],
                    context[te][:, : state_v5.NON_P4_CONTEXT_COUNT],
                )
                z_h_l.append(pool.logit(np.clip(p_h, LOGIT_CLIP, 1.0 - LOGIT_CLIP)))

        def _fit_w_slope(
            zs: list[np.ndarray],
            ys: list[np.ndarray],
            ws: list[np.ndarray],
        ) -> float:
            if not zs or not ys:
                return 1.0
            z_c = np.concatenate(zs)
            y_c = np.concatenate(ys)
            w_c = np.concatenate(ws)
            s_bo3, _ = ensemble_v4.fit_bo_margin_slopes(z_c, np.full(len(z_c), 3.0), y_c, w_c)
            return float(np.clip(s_bo3, 0.25, 2.5))

        sl_lr[int(w)] = _fit_w_slope(z_lr_l, y_lr_l, w_lr_l)
        if include_catboost and z_cb_l:
            sl_cb[int(w)] = _fit_w_slope(z_cb_l, y_lr_l, w_lr_l)
        if include_hgb and z_h_l:
            sl_hgb[int(w)] = _fit_w_slope(z_h_l, y_lr_l, w_lr_l)

    return sl_cb, sl_lr, sl_hgb


def train_v5_bundle(
    archive_path: str | Path,
    output_dir: str | Path,
    *,
    min_year: int = 1991,
    max_year: int = state_v5.MAX_SEALED_YEAR,
    cutoff_date: str | None = None,
    panel_path: str | Path | None = None,
    tier_results_path: str | Path | None = None,
    format_panel_path: str | Path | None = None,
    windows: Sequence[int] = DEFAULT_WINDOWS,
    threads: int = 4,
    include_rankings: bool = True,
    include_catboost: bool = True,
    include_hgb: bool = True,
    fit_calibration_slopes: bool = True,
    cal_slopes_override: Mapping[str, Mapping[int, float]] | None = None,
    cb_params_override: Mapping[str, Any] | None = None,
    hgb_params_override: Mapping[str, Any] | None = None,
    props_min_year: int = 2017,
    hazard_min_year: int = 2015,
    is_demo: bool = False,
    compress_state: bool = True,
    keep_recent_years: int | None = None,
    allow_post_2025: bool = False,
    clear_stale_rank_pts: bool = False,
    allow_partial_df: bool = False,
) -> V5Bundle:
    """Train and save a complete live-ready Alcaraz 5.0 bundle strictly through ``cutoff_date``."""
    win_tuple = tuple(int(w) for w in windows)
    if not win_tuple or any(w < 1 for w in win_tuple):
        raise ValueError(
            f"windows must be a nonempty sequence of positive integers, got {windows!r}"
        )
    if isinstance(threads, bool) or int(threads) < 1:
        raise ValueError(f"threads must be a positive integer, got {threads!r}")
    threads_int = int(threads)
    if int(min_year) > int(max_year):
        raise ValueError(f"min_year ({min_year}) must be <= max_year ({max_year})")
    state_v5._assert_year_allowed(
        max_year, max_year=max_year, allow_post_2025=allow_post_2025, label="train_v5_bundle"
    )
    cutoff_obj = (
        dt.date.fromisoformat(cutoff_date) if cutoff_date is not None else dt.date(max_year, 12, 30)
    )
    cutoff_s = cutoff_obj.isoformat()
    cutoff_day = iso_day(cutoff_s)
    state_v5._assert_year_allowed(
        cutoff_obj.year,
        max_year=max_year,
        allow_post_2025=allow_post_2025,
        label="train_v5_bundle cutoff_date",
    )

    records, directory_map, load_meta = state_v5.load_archive_records_v5(
        archive_path,
        min_year=min_year,
        max_year=max_year,
        panel_path=panel_path,
        tier_results_path=tier_results_path,
        format_panel_path=format_panel_path,
        clock_mode="match_date",
        include_rankings=include_rankings,
        cutoff_date=cutoff_s,
        allow_post_2025=allow_post_2025,
        clear_stale_rank_pts=clear_stale_rank_pts,
        allow_partial_df=allow_partial_df,
    )
    if not records:
        raise ChainError(
            f"No match rows loaded from {archive_path} for years {min_year}..{max_year}. "
            "Check that the archive contains atp_matches_<year>.csv files."
        )

    target_year = max_year + 1
    max_w = max(win_tuple)
    emit_min_yr = max(min_year, target_year - max_w - (3 if fit_calibration_slopes else 0))
    ds, snapshot = state_v5.build_v5_feature_dataset(
        records,
        enable_precedence=True,
        min_emit_year=emit_min_yr,
        max_emit_year=max_year,
        emit_tiers=state_v5.MODEL_TIERS,
        capture_snapshot_at_day=cutoff_day,
    )
    assert snapshot is not None

    if cal_slopes_override is not None:
        sl_cb = {
            int(k): float(v) for k, v in cal_slopes_override.get("catboost_offset", {}).items()
        }
        sl_lr = {int(k): float(v) for k, v in cal_slopes_override.get("tour_lr_v2", {}).items()}
        sl_hgb = {int(k): float(v) for k, v in cal_slopes_override.get("hgb", {}).items()}
    elif fit_calibration_slopes:
        sl_cb, sl_lr, sl_hgb = fit_v5_family_slopes(
            ds,
            target_year=target_year,
            windows=win_tuple,
            threads=threads_int,
            include_catboost=include_catboost,
            include_hgb=include_hgb,
            cb_params_override=cb_params_override,
            hgb_params_override=hgb_params_override,
        )
    else:
        sl_cb = {w: 1.0 for w in win_tuple}
        sl_lr = {w: 1.0 for w in win_tuple}
        sl_hgb = {w: 1.0 for w in win_tuple}

    signed = ds["signed"]
    context = ds["context"]
    targets = ds["targets"]
    tier = ds["tier"]
    dates = ds["date"]
    years = ds["year"]
    y_all = targets[:, 0]
    trainable = (targets[:, 1] == 1.0) | (targets[:, 2] == 1.0)
    is_tour = tier == "tour"
    is_tree = np.isin(tier, TRAIN_TIERS_TREE)
    end_dt = np.datetime64(dt.date.fromisoformat(cutoff_s), "D")
    cb_keep = [
        i for i, c in enumerate(state_v5.SIGNED_COLS_V5) if c not in ensemble_v4.PRUNE_SIGNED_V4
    ]
    s_lr, i_lr, kept_names, inter_names, parent_idx, anc_all, bo_all = build_tour_lr_v2_matrix(
        signed, state_v5.SIGNED_COLS_V5, context, state_v5.CONTEXT_COLS_V5
    )

    cb_cfg = dict(ensemble_v4.CATBOOST_V4_MENU[DEFAULT_CB_CANDIDATE])
    cb_cfg["thread_count"] = threads_int
    if cb_params_override:
        cb_cfg.update(cb_params_override)
    hgb_cfg = dict(ensemble_v3.HGB_V3_MENU[DEFAULT_HGB_CANDIDATE])
    if hgb_params_override:
        hgb_cfg.update(hgb_params_override)

    lr_models: list[TourLRv2Model] = []
    cb_models: list[CatBoostOffsetModel] = []
    hgb_models: list[QualFreeHGBModel] = []
    for w_int in win_tuple:
        start_dt = np.datetime64(dt.date(target_year - w_int, 1, 1), "D")
        tr_lr = np.flatnonzero(trainable & is_tour & (dates >= start_dt) & (dates <= end_dt))
        tr_tree = np.flatnonzero(trainable & is_tree & (dates >= start_dt) & (dates <= end_dt))
        lr_models.append(
            TourLRv2Model.fit(
                s_lr[tr_lr],
                i_lr[tr_lr],
                kept_names,
                inter_names,
                parent_idx,
                anc_all[tr_lr],
                bo_all[tr_lr],
                y_all[tr_lr],
                lam=DEFAULT_LR_LAMBDA,
                cal_slope=sl_lr.get(w_int, 1.0),
                window_seasons=w_int,
            )
        )
        if include_catboost and len(tr_tree) >= 20 and len(np.unique(y_all[tr_tree])) >= 2:
            wt_cb = np.where(tier[tr_tree] == "tour", 1.0, CHALLENGER_WEIGHT_CB)
            cb_models.append(
                CatBoostOffsetModel.fit(
                    signed[tr_tree][:, cb_keep],
                    context[tr_tree],
                    y_all[tr_tree],
                    anc_all[tr_tree],
                    bo_all[tr_tree],
                    weights_tr=wt_cb,
                    params=cb_cfg,
                    cal_slope=sl_cb.get(w_int, 1.0),
                    window_seasons=w_int,
                )
            )
        if include_hgb and len(tr_tree) >= 20 and len(np.unique(y_all[tr_tree])) >= 2:
            hgb_models.append(
                QualFreeHGBModel.fit(
                    signed[tr_tree][:, : state_v5.NON_P4_SIGNED_COUNT],
                    context[tr_tree][:, : state_v5.NON_P4_CONTEXT_COUNT],
                    y_all[tr_tree],
                    params=hgb_cfg,
                    cal_slope=sl_hgb.get(w_int, 1.0),
                    window_seasons=w_int,
                )
            )

    # Fit separate BO3 props head (completed ATP BO3 in [props_min_year, max_year]).
    m_bo3 = (
        is_tour
        & (targets[:, 1] == 1.0)
        & (ds["best_of"] == 3.0)
        & (years >= props_min_year)
        & (dates <= end_dt)
        & (targets[:, 7] >= 12.0)
        & (targets[:, 7] <= 39.0)
    )
    if int(m_bo3.sum()) >= 50:
        props_head = props_v5.PropsHeadV5.fit(
            ds["k25_eta_a"][m_bo3],
            ds["k25_eta_b"][m_bo3],
            ds["k25_var_ea"][m_bo3],
            ds["k25_var_eb"][m_bo3],
            targets[m_bo3, 8],
            targets[m_bo3, 7],
            sigma_m2=snapshot.k25_settings.sigma_m2,
        )
    else:
        props_head = props_v5.PropsHeadV5.default_uncalibrated(
            sigma_m2=snapshot.k25_settings.sigma_m2
        )

    # Fit separate aggregate-only completion-risk head (I20, excluding Futures & PLAYED_UNSPLIT).
    hz_records = [r for r in records if r.avail_day <= cutoff_day]
    hazard_head, hazard_stream = hazard_v5.HazardHeadV5.fit_from_records(
        hz_records, train_min_year=hazard_min_year, train_max_year=max_year
    )

    # Filter directory to players who have played at least once (and optionally recently).
    kept_entries: list[state_v5.PlayerEntry] = []
    min_day_keep = (
        cutoff_day - int(keep_recent_years) * 365 if keep_recent_years is not None else -(10**9)
    )
    for entry in directory_map.values():
        if not entry.name or entry.n_total_matches <= 0:
            continue
        if entry.last_match_day < min_day_keep:
            continue
        kept_entries.append(entry)
    directory = state_v5.PlayerDirectory(kept_entries, cutoff_day=cutoff_day)

    manifest = {
        "model_version": MODEL_VERSION,
        "engine": "3fam_OptionC_K25",
        "is_demo": bool(is_demo),
        "data_cutoff": cutoff_s,
        "min_year": int(min_year),
        "max_year": int(max_year),
        "allow_post_2025": bool(allow_post_2025),
        "windows": [int(w) for w in windows],
        "archive_sha256": load_meta.get("archive_sha256"),
        "rows_loaded": load_meta.get("rows_loaded"),
        "rankings_rows_applied": load_meta.get("rankings_rows_applied"),
        "props_train_n": int(m_bo3.sum()),
        "props_method": props_head.method,
        "hazard_method": hazard_head.method,
        "clock_mode": "match_date_option_c",
        "omits_i11_and_fit_from_moneyline": True,
        "completion_risk_display": "aggregate_match_level_only",
    }
    bundle = V5Bundle(
        manifest=manifest,
        streams=snapshot,
        hazard_stream=hazard_stream,
        directory=directory,
        lr_models=lr_models,
        cb_models=cb_models,
        hgb_models=hgb_models,
        props_head=props_head,
        hazard_head=hazard_head,
        pool_weights=DEFAULT_POOL_WEIGHTS,
    )
    bundle.save(output_dir, compress_state=compress_state)
    return bundle
