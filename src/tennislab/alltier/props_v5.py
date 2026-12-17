"""Calibrated BO3 props head (``PLATT(GH_FULL)`` + Option C inputs) for Alcaraz 5.0.

Strictly separate from the moneyline core. Computes exact best-of-3 match distributions
over a 2D serve-point probability grid using :func:`tennislab.alltier.pointmodel.game`
and :func:`tennislab.alltier.pointmodel.tiebreak` with exact server-parity tracking
across sets, integrates over bivariate Gaussian logit uncertainty via 5x5 Gauss-Hermite
quadrature (:data:`tennislab.alltier.kalman_v2.GH5_Z`, ``GH5_W``), and applies 1D Platt
calibration (plus optional 1D OLS calibration for expected total games).

Explicit exclusions (locked after Sprint 5 Stone A):
- ``I11`` same-event court pace is omitted (null-to-negative OOS incremental value).
- ``FIT(1.25, -0.60)`` is omitted from both the core moneyline and this head.
"""

from __future__ import annotations

import functools
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import optimize
from scipy.special import expit, logit

from tennislab.alltier import kalman_v2, pointmodel

BO3_GRID_MIN: float = 0.25
BO3_GRID_MAX: float = 0.95
BO3_GRID_STEP: float = 0.005
PROP_TARGETS: tuple[str, ...] = ("any_tb", "o21_5", "o22_5", "o23_5")
DEFAULT_SIGMA_M2: float = 0.025

_PROB_EPS: float = 1e-6
_SYMMETRIC_GRID_KEYS: tuple[str, ...] = (
    "p_any_tb",
    "p_3sets",
    "e_games",
    "p_o21_5",
    "p_o22_5",
    "p_o23_5",
)


def bo3_exact_props_grid(
    p_min: float = BO3_GRID_MIN,
    p_max: float = BO3_GRID_MAX,
    step: float = BO3_GRID_STEP,
) -> tuple[dict[str, np.ndarray], float, float, int]:
    """Build exact BO3 Markov prop lookup tables on a regular square ``(pa, pb)`` grid.

    Tracks exact server parity across sets (``s_next = s_cur ^ (g & 1)``), including
    tiebreak sets (13 games, which flip the next set's initial server), and averages
    50/50 over player A vs player B serving first.
    """
    if step <= 0.0 or p_max < p_min:
        raise ValueError(f"Invalid grid bounds: p_min={p_min}, p_max={p_max}, step={step}")
    n_g = round((p_max - p_min) / step) + 1
    if n_g < 2:
        raise ValueError(f"BO3 grid requires at least 2 points (got n_g={n_g})")

    axis = p_min + np.arange(n_g, dtype=np.float64) * step
    pa, pb = np.meshgrid(axis, axis, indexing="ij")
    ha = np.asarray(pointmodel.game(pa), dtype=np.float64)
    hb = np.asarray(pointmodel.game(pb), dtype=np.float64)
    tb_a = np.asarray(pointmodel.tiebreak(pa, pb), dtype=np.float64)
    tb_b = 1.0 - np.asarray(pointmodel.tiebreak(pb, pa), dtype=np.float64)

    def _set_dist(a_serves_first: bool) -> tuple[np.ndarray, np.ndarray]:
        states: dict[tuple[int, int], np.ndarray] = {(0, 0): np.ones_like(pa)}
        win_a = np.zeros((8, n_g, n_g), dtype=np.float64)
        win_b = np.zeros((8, n_g, n_g), dtype=np.float64)
        for total in range(12):
            for i in range(total + 1):
                j = total - i
                reach = states.pop((i, j), None)
                if reach is None:
                    continue
                a_srv = (total % 2 == 0) if a_serves_first else (total % 2 == 1)
                step_a = ha if a_srv else (1.0 - hb)
                for ni, nj, prob in ((i + 1, j, step_a), (i, j + 1, 1.0 - step_a)):
                    if (ni == 6 and nj <= 4) or (ni == 7 and nj == 5):
                        win_a[ni + nj - 6] += reach * prob
                    elif (nj == 6 and ni <= 4) or (nj == 7 and ni == 5):
                        win_b[ni + nj - 6] += reach * prob
                    else:
                        prev = states.get((ni, nj))
                        states[(ni, nj)] = reach * prob if prev is None else prev + reach * prob
        p66 = states[(6, 6)]
        p_tb_a = tb_a if a_serves_first else tb_b
        win_a[7] = p66 * p_tb_a
        win_b[7] = p66 * (1.0 - p_tb_a)
        return win_a, win_b

    a_arr = (_set_dist(True), _set_dist(False))
    wa = (a_arr[0][0], a_arr[1][0])
    wb = (a_arr[0][1], a_arr[1][1])

    # Match total games lie in 12..39 (28 bins, offset 12).
    dist_tb0 = np.zeros((28, n_g, n_g), dtype=np.float64)
    dist_tb1 = np.zeros((28, n_g, n_g), dtype=np.float64)
    p_win_a = np.zeros((n_g, n_g), dtype=np.float64)
    p_3sets = np.zeros((n_g, n_g), dtype=np.float64)

    # Accumulate 1-1 split mass by (s3_srv, tb2, g12 - 12) before folding set 3.
    split_mass = np.zeros((2, 2, 15, n_g, n_g), dtype=np.float64)

    for s1_srv in (0, 1):
        for g1 in range(6, 14):
            tb1 = 1 if g1 == 13 else 0
            s2_srv = s1_srv ^ (g1 & 1)
            pa1 = 0.5 * wa[s1_srv][g1 - 6]
            pb1 = 0.5 * wb[s1_srv][g1 - 6]
            for g2 in range(6, 14):
                tb2 = tb1 | (1 if g2 == 13 else 0)
                s3_srv = s2_srv ^ (g2 & 1)
                p_20 = pa1 * wa[s2_srv][g2 - 6]
                p_02 = pb1 * wb[s2_srv][g2 - 6]
                p_win_a += p_20
                idx2 = (g1 + g2) - 12
                if tb2:
                    dist_tb1[idx2] += p_20 + p_02
                else:
                    dist_tb0[idx2] += p_20 + p_02
                p_split = pa1 * wb[s2_srv][g2 - 6] + pb1 * wa[s2_srv][g2 - 6]
                p_3sets += p_split
                split_mass[s3_srv, tb2, idx2] += p_split

    for s3_srv in (0, 1):
        for tb2 in (0, 1):
            for idx2 in range(15):
                p_split = split_mass[s3_srv, tb2, idx2]
                for g3 in range(6, 14):
                    tb3 = tb2 | (1 if g3 == 13 else 0)
                    p_a3 = p_split * wa[s3_srv][g3 - 6]
                    p_b3 = p_split * wb[s3_srv][g3 - 6]
                    p_win_a += p_a3
                    idx3 = idx2 + g3
                    if tb3:
                        dist_tb1[idx3] += p_a3 + p_b3
                    else:
                        dist_tb0[idx3] += p_a3 + p_b3

    dist_all = dist_tb0 + dist_tb1
    max_sum_err = float(np.max(np.abs(dist_all.sum(axis=0) - 1.0)))
    if max_sum_err >= 1e-13:
        raise RuntimeError(f"BO3 Markov distribution normalization error {max_sum_err:.3e}")

    games_vals = np.arange(12, 40, dtype=np.float64)[:, None, None]
    grids: dict[str, np.ndarray] = {
        "p_win_a": p_win_a,
        "p_any_tb": dist_tb1.sum(axis=0),
        "p_3sets": p_3sets,
        "e_games": (dist_all * games_vals).sum(axis=0),
        "p_o21_5": dist_all[22 - 12 :].sum(axis=0),
        "p_o22_5": dist_all[23 - 12 :].sum(axis=0),
        "p_o23_5": dist_all[24 - 12 :].sum(axis=0),
    }
    # Remove sub-ULP summation-order asymmetry so symmetric grids satisfy g == g.T exactly.
    for key in _SYMMETRIC_GRID_KEYS:
        g = grids[key]
        grids[key] = 0.5 * (g + g.T)

    return grids, float(p_min), float(step), int(n_g)


@functools.lru_cache(maxsize=1)
def get_default_bo3_grid() -> tuple[dict[str, np.ndarray], float, float, int]:
    """Return the cached default ``141 x 141`` BO3 exact prop lookup grid."""
    return bo3_exact_props_grid()


def interp2d_bilinear(
    grid: np.ndarray,
    pa: np.ndarray | float,
    pb: np.ndarray | float,
    p_min: float,
    step: float,
    n_g: int,
) -> np.ndarray:
    """Vectorized bilinear interpolation on a regular square ``(n_g, n_g)`` grid.

    Safely clips indices to ``[0, n_g - 1 - 1e-12]`` with exact upper-boundary weights
    and symmetric summation ``(t00 + t11) + (t10 + t01)`` so swapping ``pa`` and ``pb``
    on a symmetric grid produces bit-identical ``float64`` results.
    """
    pa_arr = np.asarray(pa, dtype=np.float64)
    pb_arr = np.asarray(pb, dtype=np.float64)
    upper = float(n_g - 1)
    upper_clip = upper - 1e-12

    u_raw = (pa_arr - p_min) / step
    v_raw = (pb_arr - p_min) / step
    u = np.clip(u_raw, 0.0, upper_clip)
    v = np.clip(v_raw, 0.0, upper_clip)

    # Guard NaN -> int64 cast (yields INT64_MIN on x86_64 vs 0 on ARM64); NaN propagates via du/dv.
    u_idx = np.where(np.isfinite(u), u, 0.0)
    v_idx = np.where(np.isfinite(v), v, 0.0)
    i0 = np.clip(u_idx.astype(np.int64), 0, n_g - 2)
    j0 = np.clip(v_idx.astype(np.int64), 0, n_g - 2)

    du = np.where(u_raw >= upper, 1.0, u - i0)
    dv = np.where(v_raw >= upper, 1.0, v - j0)
    om_u = 1.0 - du
    om_v = 1.0 - dv

    t00 = (om_u * om_v) * grid[i0, j0]
    t10 = (du * om_v) * grid[i0 + 1, j0]
    t01 = (om_u * dv) * grid[i0, j0 + 1]
    t11 = (du * dv) * grid[i0 + 1, j0 + 1]
    return np.asarray((t00 + t11) + (t10 + t01), dtype=np.float64)


def gh5_integrate_props(
    eta_a: Any,
    eta_b: Any,
    var_a: Any,
    var_b: Any,
    *,
    sigma_m2: float = DEFAULT_SIGMA_M2,
    k_noise: float = 1.0,
    rho: float = 0.0,
) -> dict[str, np.ndarray]:
    """5x5 Gauss-Hermite integration over bivariate normal ``(eta_a, eta_b)``.

    Accepts scalars or 1D array-like inputs and returns 1D ``float64`` arrays.
    Pass ``k_noise < 0`` for plug-in (zero-variance) evaluation. When ``rho == 0.0``,
    uses an independent symmetric summation loop so swapping ``(eta_a, var_a)`` and
    ``(eta_b, var_b)`` yields symmetric outputs to ``< 1e-14``.
    """
    ea0, eb0, va0, vb0 = np.broadcast_arrays(
        np.atleast_1d(np.asarray(eta_a, dtype=np.float64)),
        np.atleast_1d(np.asarray(eta_b, dtype=np.float64)),
        np.atleast_1d(np.asarray(var_a, dtype=np.float64)),
        np.atleast_1d(np.asarray(var_b, dtype=np.float64)),
    )
    if ea0.ndim != 1:
        raise ValueError(f"Expected scalar or 1D inputs, got shape {ea0.shape}")

    grids, p_min, step, n_g = get_default_bo3_grid()
    if k_noise < 0.0:
        pa = np.asarray(expit(ea0), dtype=np.float64)
        pb = np.asarray(expit(eb0), dtype=np.float64)
        return {k: interp2d_bilinear(g, pa, pb, p_min, step, n_g) for k, g in grids.items()}

    z = kalman_v2.GH5_Z
    w = kalman_v2.GH5_W
    n = ea0.shape[0]
    va = va0 + k_noise * sigma_m2
    vb = vb0 + k_noise * sigma_m2
    sa = np.sqrt(np.maximum(va, 1e-12))
    sb = np.sqrt(np.maximum(vb, 1e-12))
    out = {k: np.zeros(n, dtype=np.float64) for k in grids}

    if rho == 0.0:
        pa_nodes = [np.asarray(expit(ea0 + sa * float(z[i])), dtype=np.float64) for i in range(5)]
        pb_nodes = [np.asarray(expit(eb0 + sb * float(z[j])), dtype=np.float64) for j in range(5)]
        for i in range(5):
            w_ii = float(w[i] * w[i])
            pa_i = pa_nodes[i]
            pb_i = pb_nodes[i]
            for k, g in grids.items():
                out[k] += w_ii * interp2d_bilinear(g, pa_i, pb_i, p_min, step, n_g)
            for j in range(i + 1, 5):
                w_ij = float(w[i] * w[j])
                pa_j = pa_nodes[j]
                pb_j = pb_nodes[j]
                for k, g in grids.items():
                    v_ij = interp2d_bilinear(g, pa_i, pb_j, p_min, step, n_g)
                    v_ji = interp2d_bilinear(g, pa_j, pb_i, p_min, step, n_g)
                    out[k] += w_ij * (v_ij + v_ji)
        return out

    cov = rho * k_noise * sigma_m2
    r_eff = np.clip(cov / (sa * sb), -0.999, 0.999)
    s_orth = np.sqrt(np.maximum(1.0 - r_eff * r_eff, 1e-12))
    for i in range(5):
        zi = float(z[i])
        wi = float(w[i])
        pa = np.asarray(expit(ea0 + sa * zi), dtype=np.float64)
        for j in range(5):
            wt = wi * float(w[j])
            eb = eb0 + sb * (r_eff * zi + s_orth * float(z[j]))
            pb = np.asarray(expit(eb), dtype=np.float64)
            for k, g in grids.items():
                out[k] += wt * interp2d_bilinear(g, pa, pb, p_min, step, n_g)
    return out


@dataclass(frozen=True)
class PlattCalibrator:
    """1D Platt scaling in logit space: ``sigmoid(intercept + slope * logit(p))``."""

    intercept: float = 0.0
    slope: float = 1.0

    @classmethod
    def fit(cls, p_raw: Any, y: Any, *, l2: float = 0.0) -> PlattCalibrator:
        """Fit via BFGS with analytical gradient; falls back to ``(0.0, 1.0)`` if degenerate."""
        p = np.asarray(p_raw, dtype=np.float64).ravel()
        yt = np.asarray(y, dtype=np.float64).ravel()
        if p.shape != yt.shape:
            raise ValueError(f"Shape mismatch: p_raw={p.shape}, y={yt.shape}")
        mask = np.isfinite(p) & np.isfinite(yt)
        p = p[mask]
        yt = yt[mask]
        if yt.size == 0 or float(np.min(yt)) >= float(np.max(yt)):
            return cls(intercept=0.0, slope=1.0)

        z = np.asarray(logit(np.clip(p, _PROB_EPS, 1.0 - _PROB_EPS)), dtype=np.float64)
        reg_l2 = float(l2)

        def _obj_grad(w: np.ndarray) -> tuple[float, np.ndarray]:
            s = w[0] + w[1] * z
            ll = float(np.mean(np.logaddexp(0.0, s) - yt * s))
            reg = 0.5 * reg_l2 * float(w[1] * w[1])
            diff = expit(s) - yt
            grad = np.array(
                [float(np.mean(diff)), float(np.mean(diff * z)) + reg_l2 * float(w[1])],
                dtype=np.float64,
            )
            return ll + reg, grad

        res = optimize.minimize(
            _obj_grad,
            np.array([0.0, 1.0], dtype=np.float64),
            jac=True,
            method="BFGS",
        )
        if not np.all(np.isfinite(res.x)):
            return cls(intercept=0.0, slope=1.0)
        return cls(intercept=float(res.x[0]), slope=float(res.x[1]))

    def predict(self, p_raw: Any) -> np.ndarray:
        """Apply calibration and return ``float64`` probabilities clipped to ``[1e-6, 1-1e-6]``."""
        p = np.asarray(p_raw, dtype=np.float64)
        z = logit(np.clip(p, _PROB_EPS, 1.0 - _PROB_EPS))
        return np.asarray(
            np.clip(expit(self.intercept + self.slope * z), _PROB_EPS, 1.0 - _PROB_EPS),
            dtype=np.float64,
        )

    def to_dict(self) -> dict[str, float]:
        return {"intercept": float(self.intercept), "slope": float(self.slope)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PlattCalibrator:
        return cls(
            intercept=float(data.get("intercept", 0.0)),
            slope=float(data.get("slope", 1.0)),
        )


@dataclass(frozen=True)
class LinearCalibrator:
    """1D affine OLS calibrator for expected total games."""

    intercept: float = 0.0
    slope: float = 1.0

    @classmethod
    def fit(cls, x_raw: Any, y: Any) -> LinearCalibrator:
        """Fit 1D OLS, falling back to ``slope=1.0`` when variance ``< 1e-12`` or ``n < 20``."""
        x = np.asarray(x_raw, dtype=np.float64).ravel()
        yt = np.asarray(y, dtype=np.float64).ravel()
        if x.shape != yt.shape:
            raise ValueError(f"Shape mismatch: x_raw={x.shape}, y={yt.shape}")
        mask = np.isfinite(x) & np.isfinite(yt)
        x = x[mask]
        yt = yt[mask]
        if x.size == 0:
            return cls(intercept=0.0, slope=1.0)

        mx = float(np.mean(x))
        my = float(np.mean(yt))
        vx = float(np.var(x))
        if x.size < 20 or vx < 1e-12:
            return cls(intercept=my - mx, slope=1.0)
        cov = float(np.mean((x - mx) * (yt - my)))
        slope = cov / vx
        return cls(intercept=my - slope * mx, slope=slope)

    def predict(self, x_raw: Any) -> np.ndarray:
        x = np.asarray(x_raw, dtype=np.float64)
        return np.asarray(self.intercept + self.slope * x, dtype=np.float64)

    def to_dict(self) -> dict[str, float]:
        return {"intercept": float(self.intercept), "slope": float(self.slope)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LinearCalibrator:
        return cls(
            intercept=float(data.get("intercept", 0.0)),
            slope=float(data.get("slope", 1.0)),
        )


@dataclass(frozen=True)
class PropsHeadV5:
    """Calibrated BO3 props head (``PLATT(GH_FULL)``), JSON-serializable with no pickle."""

    calibrators: dict[str, PlattCalibrator]
    e_games_cal: LinearCalibrator = field(default_factory=lambda: LinearCalibrator(0.0, 1.0))
    sigma_m2: float = DEFAULT_SIGMA_M2
    method: str = "PLATT(GH_FULL)"

    @classmethod
    def default_uncalibrated(cls, sigma_m2: float = DEFAULT_SIGMA_M2) -> PropsHeadV5:
        """Return an identity-calibrated BO3 props head."""
        return cls(
            calibrators={target: PlattCalibrator(0.0, 1.0) for target in PROP_TARGETS},
            e_games_cal=LinearCalibrator(0.0, 1.0),
            sigma_m2=float(sigma_m2),
        )

    @classmethod
    def fit(
        cls,
        eta_a: Any,
        eta_b: Any,
        var_a: Any,
        var_b: Any,
        y_any_tb: Any,
        y_total_games: Any,
        *,
        sigma_m2: float = DEFAULT_SIGMA_M2,
        calibrate_e_games: bool = True,
    ) -> PropsHeadV5:
        """Fit Platt calibrators on raw ``GH_FULL`` (``k_noise=1.0, rho=0.0``) probabilities."""
        raw = gh5_integrate_props(
            eta_a, eta_b, var_a, var_b, sigma_m2=sigma_m2, k_noise=1.0, rho=0.0
        )
        ytb = np.asarray(y_any_tb, dtype=np.float64).ravel()
        yg = np.asarray(y_total_games, dtype=np.float64).ravel()
        yg_fin = np.isfinite(yg)
        calibrators = {
            "any_tb": PlattCalibrator.fit(raw["p_any_tb"], ytb),
            "o21_5": PlattCalibrator.fit(
                raw["p_o21_5"], np.where(yg_fin, (yg > 21.5).astype(np.float64), np.nan)
            ),
            "o22_5": PlattCalibrator.fit(
                raw["p_o22_5"], np.where(yg_fin, (yg > 22.5).astype(np.float64), np.nan)
            ),
            "o23_5": PlattCalibrator.fit(
                raw["p_o23_5"], np.where(yg_fin, (yg > 23.5).astype(np.float64), np.nan)
            ),
        }
        e_games_cal = (
            LinearCalibrator.fit(raw["e_games"], yg)
            if calibrate_e_games
            else LinearCalibrator(0.0, 1.0)
        )
        return cls(
            calibrators=calibrators,
            e_games_cal=e_games_cal,
            sigma_m2=float(sigma_m2),
        )

    def predict_batch(
        self,
        eta_a: Any,
        eta_b: Any,
        var_a: Any,
        var_b: Any,
    ) -> dict[str, np.ndarray]:
        """Predict calibrated BO3 props with non-increasing over-line monotonicity."""
        raw = gh5_integrate_props(
            eta_a, eta_b, var_a, var_b, sigma_m2=self.sigma_m2, k_noise=1.0, rho=0.0
        )
        p_any_tb = self.calibrators["any_tb"].predict(raw["p_any_tb"])
        p_o21_5 = self.calibrators["o21_5"].predict(raw["p_o21_5"])
        p_o22_5 = np.minimum(self.calibrators["o22_5"].predict(raw["p_o22_5"]), p_o21_5)
        p_o23_5 = np.minimum(self.calibrators["o23_5"].predict(raw["p_o23_5"]), p_o22_5)
        e_games = np.asarray(np.clip(self.e_games_cal.predict(raw["e_games"]), 12.0, 39.0))
        p_3sets = np.asarray(np.clip(raw["p_3sets"], _PROB_EPS, 1.0 - _PROB_EPS), dtype=np.float64)
        return {
            "p_any_tb": p_any_tb,
            "e_games": e_games.astype(np.float64, copy=False),
            "p_3sets": p_3sets,
            "p_o21_5": p_o21_5,
            "p_o22_5": p_o22_5,
            "p_o23_5": p_o23_5,
        }

    def predict_bo3(
        self,
        eta_a: float,
        eta_b: float,
        var_a: float,
        var_b: float,
    ) -> dict[str, float]:
        """Predict calibrated BO3 props for a single match."""
        batch = self.predict_batch(eta_a, eta_b, var_a, var_b)
        return {
            "p_any_tb": float(batch["p_any_tb"][0]),
            "e_games": float(batch["e_games"][0]),
            "p_3sets": float(batch["p_3sets"][0]),
            "p_over_21_5": float(batch["p_o21_5"][0]),
            "p_over_22_5": float(batch["p_o22_5"][0]),
            "p_over_23_5": float(batch["p_o23_5"][0]),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": str(self.method),
            "sigma_m2": float(self.sigma_m2),
            "calibrators": {k: self.calibrators[k].to_dict() for k in PROP_TARGETS},
            "e_games_cal": self.e_games_cal.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PropsHeadV5:
        raw_cals = data["calibrators"]
        calibrators = {k: PlattCalibrator.from_dict(raw_cals[k]) for k in PROP_TARGETS}
        e_games_cal = (
            LinearCalibrator.from_dict(data["e_games_cal"])
            if "e_games_cal" in data
            else LinearCalibrator(0.0, 1.0)
        )
        return cls(
            calibrators=calibrators,
            e_games_cal=e_games_cal,
            sigma_m2=float(data.get("sigma_m2", DEFAULT_SIGMA_M2)),
            method=str(data.get("method", "PLATT(GH_FULL)")),
        )
