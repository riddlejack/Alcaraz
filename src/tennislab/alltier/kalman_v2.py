"""Kalman V2 serve/return filter and 5x5 Gauss-Hermite match-logit integration (Alcaraz 3.0).

Extends :mod:`tennislab.alltier.kalman` with six domain mechanisms tuned strictly on
2000-2010 serve points (zero 2011+ match data):

1. Separate serve vs return prior variances and surface deviations (``V0``, ``V0_r``,
   ``V_surf``, ``V_surf_r``).
2. Match-level overdispersion ``sigma_m2`` in both the extended-Kalman update denominator
   and the Logistic-Normal marginal serve-point likelihood.
3. Ornstein-Uhlenbeck mean reversion ``alpha_ou`` across idle days.
4. Mid-season layoff rust (``rust_s``, ``rust_r`` for non-January gaps > 30 days) plus
   decaying comeback-window rust (``cb_rust`` across the first 5 matches back after a
   >= 90-day layoff or >= 60-day mid-season layoff).
5. Persistent tournament-venue court speed ``(V_ven, q_ven)`` and Hard indoor/outdoor
   intercept splitting (``indoor_split``).
6. Strictly D-2 team-event state replay (Davis Cup, ATP Cup, Laver Cup) when ``use_team``
   is enabled: team rows update player states under the same two-day release barrier and
   are omitted from target emission and serve-point scoring.

Match-win probabilities integrate over the posterior Gaussian uncertainty in both sides'
serve-point logits via exact 5x5 Gauss-Hermite quadrature (:func:`gh5_match_win_prob`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from tennislab.alltier import kalman, pointmodel

SURFACES = kalman.SURFACES
LAG_DAYS = kalman.LAG_DAYS
DEFAULT_SERVE_SHARE = kalman.DEFAULT_SERVE_SHARE

# 5-point Gauss-Hermite nodes/weights for 5x5 bivariate match-probability integration.
_GH5_X, _GH5_W = np.polynomial.hermite.hermgauss(5)
GH5_Z: np.ndarray = _GH5_X * math.sqrt(2.0)
GH5_W: np.ndarray = _GH5_W / math.sqrt(math.pi)

# 11-point Gauss-Hermite nodes/weights for marginal Logistic-Normal serve-point scoring.
_GH11_X, _GH11_W = np.polynomial.hermite.hermgauss(11)
_GH11_Z: tuple[float, ...] = tuple(float(v * math.sqrt(2.0)) for v in _GH11_X)
_GH11_LOG_W: tuple[float, ...] = tuple(float(math.log(w / math.sqrt(math.pi))) for w in _GH11_W)

STATE_V2_COLUMNS = (
    "s_a",
    "r_a",
    "s_b",
    "r_b",
    "u_a",
    "w_a",
    "u_b",
    "w_b",
    "var_a",
    "var_b",
    "eta_a",
    "eta_b",
    "var_eta_a",
    "var_eta_b",
    "mu_eff",
    "venue_speed",
)


@dataclass(frozen=True)
class KalmanV2Settings:
    """Parameters of the Kalman V2 serve/return filter."""

    V0: float
    V0_r: float
    q: float
    V_surf: float
    V_surf_r: float
    sigma_m2: float
    temper_lower: float
    mu_rate: float
    mu0: float
    use_team: bool = True
    alpha_ou: float = 0.0
    alpha_surf: float | None = None
    rust_s: float = 0.0
    rust_r: float = 0.0
    cb_rust: float = 0.0
    V_ven: float = 0.0
    q_ven: float = 1e-5
    indoor_split: bool = False
    q_r: float | None = None

    @classmethod
    def locked_2000_2010(cls) -> KalmanV2Settings:
        """Settings locked on 2000-2010 serve points (5,790,165 points across 37,513 matches)."""
        return cls(
            V0=0.02,
            V0_r=0.009,
            q=1e-5,
            V_surf=0.004,
            V_surf_r=0.0027,
            sigma_m2=0.025,
            temper_lower=1.0,
            mu_rate=0.002,
            mu0=math.log(DEFAULT_SERVE_SHARE / (1.0 - DEFAULT_SERVE_SHARE)),
            use_team=True,
            alpha_ou=0.0001,
            rust_s=-0.03,
            rust_r=-0.015,
            cb_rust=-0.025,
            V_ven=0.002,
            q_ven=2e-6,
            indoor_split=True,
        )

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> KalmanV2Settings:
        share = float(mapping.get("mu0_serve_share", DEFAULT_SERVE_SHARE))
        mu0 = float(mapping["mu0"]) if "mu0" in mapping else math.log(share / (1.0 - share))
        return cls(
            V0=float(mapping["V0"]),
            V0_r=float(mapping["V0_r"]),
            q=float(mapping["q"]),
            V_surf=float(mapping["V_surf"]),
            V_surf_r=float(mapping["V_surf_r"]),
            sigma_m2=float(mapping["sigma_m2"]),
            temper_lower=float(mapping.get("temper_lower", 1.0)),
            mu_rate=float(mapping.get("mu_rate", 0.002)),
            mu0=mu0,
            use_team=bool(mapping.get("use_team", True)),
            alpha_ou=float(mapping.get("alpha_ou", 0.0)),
            alpha_surf=(
                None if mapping.get("alpha_surf") is None else float(mapping["alpha_surf"])
            ),
            rust_s=float(mapping.get("rust_s", 0.0)),
            rust_r=float(mapping.get("rust_r", 0.0)),
            cb_rust=float(mapping.get("cb_rust", 0.0)),
            V_ven=float(mapping.get("V_ven", 0.0)),
            q_ven=float(mapping.get("q_ven", 1e-5)),
            indoor_split=bool(mapping.get("indoor_split", False)),
            q_r=None if mapping.get("q_r") is None else float(mapping["q_r"]),
        )

    def replace(self, **changes: Any) -> KalmanV2Settings:
        return KalmanV2Settings(**{**asdict(self), **changes})


def logistic_normal_point_loglik(eta: float, total_var: float, n: float, k: float) -> float:
    """Marginal Binomial log-likelihood under ``logit(p) ~ N(eta, total_var)`` via 11-pt GH."""
    if total_var <= 1e-12:
        softplus = (
            eta + math.log1p(math.exp(-eta))
            if eta > 0.0
            else (math.log1p(math.exp(eta)) if eta >= -745.0 else 0.0)
        )
        return k * eta - n * softplus
    sd = math.sqrt(total_var)
    terms: list[float] = []
    mx = -1e300
    for z, lw in zip(_GH11_Z, _GH11_LOG_W, strict=True):
        x = eta + sd * z
        # Stable k * log(sigmoid(x)) + (n - k) * log(1 - sigmoid(x)) = k * x - n * log1p(exp(x))
        softplus = x + math.log1p(math.exp(-x)) if x > 0.0 else math.log1p(math.exp(x))
        val = lw + k * x - n * softplus
        terms.append(val)
        if val > mx:
            mx = val
    return mx + math.log(sum(math.exp(v - mx) for v in terms))


def gh5_match_win_prob(
    eta_a: np.ndarray,
    eta_b: np.ndarray,
    var_eta_a: np.ndarray,
    var_eta_b: np.ndarray,
    sigma_m2: float,
    best_of: np.ndarray,
) -> np.ndarray:
    """Vectorized 5x5 Gauss-Hermite integration of :func:`pointmodel.match_win_prob`.

    Integrates over independent Gaussian match-day serve-point logit perturbations
    ``N(eta_a, var_eta_a + sigma_m2)`` and ``N(eta_b, var_eta_b + sigma_m2)``. Because
    the 5x5 product grid is symmetric in ``(i, j)``, swapping ``a`` and ``b`` yields exact
    ``1 - p`` symmetry up to floating-point rounding.
    """
    ea = np.asarray(eta_a, dtype=np.float64)
    eb = np.asarray(eta_b, dtype=np.float64)
    sda = np.sqrt(np.maximum(0.0, np.asarray(var_eta_a, dtype=np.float64) + sigma_m2))
    sdb = np.sqrt(np.maximum(0.0, np.asarray(var_eta_b, dtype=np.float64) + sigma_m2))
    bo = np.asarray(best_of)
    ea, eb, sda, sdb, bo = np.broadcast_arrays(ea, eb, sda, sdb, bo)
    acc = np.zeros_like(ea, dtype=np.float64)
    for zi, wi in zip(GH5_Z, GH5_W, strict=True):
        pa = 1.0 / (1.0 + np.exp(-np.clip(ea + sda * zi, -700.0, 700.0)))
        for zj, wj in zip(GH5_Z, GH5_W, strict=True):
            pb = 1.0 / (1.0 + np.exp(-np.clip(eb + sdb * zj, -700.0, 700.0)))
            acc += (wi * wj) * pointmodel.match_win_prob(pa, pb, bo)
    return np.clip(acc, 1e-12, 1.0 - 1e-12)


def gh5_match_logit(
    eta_a: np.ndarray,
    eta_b: np.ndarray,
    var_eta_a: np.ndarray,
    var_eta_b: np.ndarray,
    sigma_m2: float,
    best_of: np.ndarray,
) -> np.ndarray:
    """Logit of :func:`gh5_match_win_prob`, clipped to ``[1e-12, 1 - 1e-12]``."""
    pm = gh5_match_win_prob(eta_a, eta_b, var_eta_a, var_eta_b, sigma_m2, best_of)
    return np.log(pm) - np.log1p(-pm)


def run_filter_v2(
    day: Sequence[int],
    month: Sequence[int],
    player_a: Sequence[int],
    player_b: Sequence[int],
    winner: Sequence[int],
    loser: Sequence[int],
    tiers: Sequence[str],
    surfaces: Sequence[str],
    indoor: Sequence[int],
    venue_code: Sequence[str | None],
    is_team: Sequence[bool],
    played: Sequence[bool],
    stats_ok: Sequence[bool],
    winner_serve_points: Sequence[float],
    winner_serve_won: Sequence[float],
    loser_serve_points: Sequence[float],
    loser_serve_won: Sequence[float],
    settings: KalmanV2Settings,
    *,
    score_window: tuple[int, int] | None = None,
    emit_features: bool = True,
) -> tuple[np.ndarray | None, dict[str, Any]]:
    """Replay Kalman V2 in ascending ``day`` order under the strict D-2 release barrier.

    Before any row dated ``d`` is read or scored, every earlier row dated ``<= d - 2``
    is released. Team-event rows (``is_team[k] == True``) update player state when
    ``settings.use_team`` is true, and are never scored or emitted as target rows.
    """
    n = len(day)
    v0 = settings.V0
    v0_r = settings.V0_r
    q = settings.q
    q_r = settings.q_r if settings.q_r is not None else (q * (v0_r / v0) if v0 > 0 else 0.0)
    vs = settings.V_surf
    vs_r = settings.V_surf_r
    qs = q * (vs / v0) if v0 > 0 else 0.0
    qs_r = q_r * (vs_r / v0_r) if v0_r > 0 else 0.0
    sigma_m2 = settings.sigma_m2
    tau = settings.temper_lower
    lam = settings.mu_rate
    mu0 = settings.mu0
    alpha_ou = settings.alpha_ou
    alpha_surf = settings.alpha_surf if settings.alpha_surf is not None else alpha_ou
    rust_s = settings.rust_s
    rust_r = settings.rust_r
    cb_rust = settings.cb_rust
    v_ven = settings.V_ven
    q_ven = settings.q_ven
    indoor_split = settings.indoor_split
    use_team = settings.use_team

    use_surf = vs > 0.0 or vs_r > 0.0
    use_ven = v_ven > 0.0
    use_ou = alpha_ou > 0.0
    use_ou_surf = alpha_surf > 0.0

    players: dict[int, list[float]] = {}  # pid -> [s, r, var_s, var_r, last_stat_day]
    surf_dev: dict[tuple[int, str], list[float]] = {}  # (pid, sf) -> [u, w, var_u, var_w, day]
    venues: dict[str, list[float]] = {}  # venue_code -> [speed, var_speed, last_stat_day]
    last_play: dict[int, int] = {}
    comeback: dict[int, list[float]] = {}  # pid -> [matches_since_return, layoff_days]
    mu: dict[tuple[str, str], float] = {}

    exp_, log_, log1p_ = math.exp, math.log, math.log1p
    state = np.zeros((n, len(STATE_V2_COLUMNS)), dtype=np.float64) if emit_features else None
    lo_w, hi_w = score_window if score_window is not None else (1, 0)

    ll_bin = ll_marg = 0.0
    pts = 0.0
    rows = 0

    def mu_get(tier: str, sf: str, ind_flag: int) -> tuple[tuple[str, str], float]:
        grp = "tour" if tier == "tour" else "lower"
        if sf not in SURFACES:
            sk = "other"
        elif indoor_split and sf == "Hard" and ind_flag == 1:
            sk = "Hard_In"
        else:
            sk = sf
        key = (grp, sk)
        val = mu.get(key)
        if val is None:
            val = mu.get(("tour", sk))
            if val is None and sk == "Hard_In":
                val = mu.get((grp, "Hard"), mu.get(("tour", "Hard"), mu0))
            if val is None:
                val = mu0
        return key, val

    def rust_val(pid: int, dd: int, mo: int) -> tuple[float, float]:
        lp = last_play.get(pid)
        if lp is None:
            return 0.0, 0.0
        gap = dd - lp
        lm = log1p_(gap - 30.0) if (mo != 1 and gap > 30) else 0.0
        cb_term = 0.0
        if cb_rust != 0.0 and lm == 0.0:
            c = comeback.get(pid)
            if c is not None and c[0] <= 5:
                cb_term = log1p_(c[1]) / (1.0 + 0.5 * c[0])
        return lm, cb_term

    def pstate(pid: int, dd: int) -> tuple[float, float, float, float]:
        entry = players.get(pid)
        if entry is None:
            return 0.0, 0.0, v0, v0_r
        dt = dd - entry[4]
        if use_ou:
            a = exp_(-alpha_ou * dt)
            a2 = a * a
            var_s = min(v0, a2 * entry[2] + (q * dt if q > 0.0 else v0 * (1.0 - a2)))
            var_r = min(v0_r, a2 * entry[3] + (q_r * dt if q_r > 0.0 else v0_r * (1.0 - a2)))
            return a * entry[0], a * entry[1], var_s, var_r
        return entry[0], entry[1], min(v0, entry[2] + q * dt), min(v0_r, entry[3] + q_r * dt)

    def sstate(pid: int, sf: str, dd: int) -> tuple[float, float, float, float]:
        if not use_surf or sf not in SURFACES:
            return 0.0, 0.0, 0.0, 0.0
        entry = surf_dev.get((pid, sf))
        if entry is None:
            return 0.0, 0.0, vs, vs_r
        dt = dd - entry[4]
        if use_ou_surf:
            a = exp_(-alpha_surf * dt)
            a2 = a * a
            var_u = min(vs, a2 * entry[2] + (qs * dt if qs > 0.0 else vs * (1.0 - a2)))
            var_w = min(vs_r, a2 * entry[3] + (qs_r * dt if qs_r > 0.0 else vs_r * (1.0 - a2)))
            return a * entry[0], a * entry[1], var_u, var_w
        return entry[0], entry[1], min(vs, entry[2] + qs * dt), min(vs_r, entry[3] + qs_r * dt)

    def vstate(vc: str | None, dd: int) -> tuple[float, float]:
        if not use_ven or vc is None:
            return 0.0, 0.0
        entry = venues.get(vc)
        if entry is None:
            return 0.0, v_ven
        return entry[0], min(v_ven, entry[1] + q_ven * (dd - entry[2]))

    i = rel = 0
    while i < n:
        dd = day[i]
        while rel < i and day[rel] <= dd - LAG_DAYS:
            rk = rel
            rel += 1
            if is_team[rk] and not use_team:
                continue
            ms = day[rk]
            mo = month[rk]
            if stats_ok[rk]:
                sf = surfaces[rk]
                ind_f = indoor[rk]
                vc = venue_code[rk]
                tw = tau if tiers[rk] != "tour" else 1.0
                w_id, l_id = winner[rk], loser[rk]
                sw, rw, vsw, vrw = pstate(w_id, ms)
                sl, rl, vsl, vrl = pstate(l_id, ms)
                uw, ww, vuw, vww = sstate(w_id, sf, ms)
                ul, wl, vul, vwl = sstate(l_id, sf, ms)
                vv_m, v_vv = vstate(vc, ms)
                key, m = mu_get(tiers[rk], sf, ind_f)

                lm_w, cb_w = rust_val(w_id, ms, mo)
                lm_l, cb_l = rust_val(l_id, ms, mo)
                sh_sw = rust_s * lm_w + cb_rust * cb_w
                sh_rw = rust_r * lm_w + cb_rust * cb_w
                sh_sl = rust_s * lm_l + cb_rust * cb_l
                sh_rl = rust_r * lm_l + cb_rust * cb_l

                eta1 = m + vv_m + (sw + sh_sw) + uw - (rl + sh_rl) - wl
                eta2 = m + vv_m + (sl + sh_sl) + ul - (rw + sh_rw) - ww
                p1 = 1.0 / (1.0 + exp_(-eta1)) if eta1 >= -700.0 else 0.0
                p2 = 1.0 / (1.0 + exp_(-eta2)) if eta2 >= -700.0 else 0.0
                n1, k1 = winner_serve_points[rk], winner_serve_won[rk]
                n2, k2 = loser_serve_points[rk], loser_serve_won[rk]
                g1, i1 = k1 - n1 * p1, n1 * p1 * (1.0 - p1)
                g2, i2 = k2 - n2 * p2, n2 * p2 * (1.0 - p2)
                if i1 > 0.0 and i2 > 0.0:
                    mu[key] = m + lam * (g1 / i1 + g2 / i2)
                g1, i1, g2, i2 = tw * g1, tw * i1, tw * g2, tw * i2
                den1 = 1.0 + i1 * (sigma_m2 + v_vv + vsw + vuw + vrl + vwl)
                den2 = 1.0 + i2 * (sigma_m2 + v_vv + vsl + vul + vrw + vww)
                c1, h1, c2, h2 = g1 / den1, i1 / den1, g2 / den2, i2 / den2

                players[w_id] = [
                    sw + vsw * c1,
                    rw - vrw * c2,
                    vsw - vsw * vsw * h1,
                    vrw - vrw * vrw * h2,
                    float(ms),
                ]
                players[l_id] = [
                    sl + vsl * c2,
                    rl - vrl * c1,
                    vsl - vsl * vsl * h2,
                    vrl - vrl * vrl * h1,
                    float(ms),
                ]
                if use_surf and sf in SURFACES:
                    surf_dev[(w_id, sf)] = [
                        uw + vuw * c1,
                        ww - vww * c2,
                        vuw - vuw * vuw * h1,
                        vww - vww * vww * h2,
                        float(ms),
                    ]
                    surf_dev[(l_id, sf)] = [
                        ul + vul * c2,
                        wl - vwl * c1,
                        vul - vul * vul * h2,
                        vwl - vwl * vwl * h1,
                        float(ms),
                    ]
                if use_ven and vc is not None:
                    venues[vc] = [
                        vv_m + v_vv * (c1 + c2),
                        v_vv / (1.0 + v_vv * (h1 + h2)),
                        float(ms),
                    ]
            if played[rk]:
                for pid in (winner[rk], loser[rk]):
                    lp = last_play.get(pid)
                    if lp is not None:
                        gap = ms - lp
                        if (gap >= 90) or (gap >= 60 and mo != 1):
                            comeback[pid] = [1.0, float(gap)]
                        elif pid in comeback and comeback[pid][0] <= 10.0:
                            comeback[pid][0] += 1.0
                    last_play[pid] = ms

        j = i
        while j < n and day[j] == dd:
            j += 1
        for k in range(i, j):
            if is_team[k]:
                continue
            in_score = stats_ok[k] and lo_w <= dd <= hi_w
            if not emit_features and not in_score:
                continue
            sf = surfaces[k]
            mo = month[k]
            ind_f = indoor[k]
            vc = venue_code[k]
            _, m = mu_get(tiers[k], sf, ind_f)
            sa, ra, vsa, vra = pstate(player_a[k], dd)
            sb, rb, vsb, vrb = pstate(player_b[k], dd)
            ua, wa, vua, vwa = sstate(player_a[k], sf, dd)
            ub, wb, vub, vwb = sstate(player_b[k], sf, dd)
            vv_m, v_vv = vstate(vc, dd)
            lm_a, cb_a = rust_val(player_a[k], dd, mo)
            lm_b, cb_b = rust_val(player_b[k], dd, mo)
            sh_sa = rust_s * lm_a + cb_rust * cb_a
            sh_ra = rust_r * lm_a + cb_rust * cb_a
            sh_sb = rust_s * lm_b + cb_rust * cb_b
            sh_rb = rust_r * lm_b + cb_rust * cb_b

            ea = m + vv_m + (sa + sh_sa) + ua - (rb + sh_rb) - wb
            eb = m + vv_m + (sb + sh_sb) + ub - (ra + sh_ra) - wa
            var_ea = v_vv + vsa + vua + vrb + vwb
            var_eb = v_vv + vsb + vub + vra + vwa

            if state is not None:
                state[k] = (
                    sa + sh_sa,
                    ra + sh_ra,
                    sb + sh_sb,
                    rb + sh_rb,
                    ua,
                    wa,
                    ub,
                    wb,
                    vsa + vra + vua + vwa,
                    vsb + vrb + vub + vwb,
                    ea,
                    eb,
                    var_ea,
                    var_eb,
                    m + vv_m,
                    vv_m,
                )

            if in_score:
                ew, el = (ea, eb) if winner[k] == player_a[k] else (eb, ea)
                vew, vel = (var_ea, var_eb) if winner[k] == player_a[k] else (var_eb, var_ea)
                for e, ve, nn, kk in (
                    (ew, vew, winner_serve_points[k], winner_serve_won[k]),
                    (el, vel, loser_serve_points[k], loser_serve_won[k]),
                ):
                    if -700.0 <= e <= 36.0:
                        p = 1.0 / (1.0 + exp_(-e))
                        ll_bin += kk * log_(p) + (nn - kk) * log_(1.0 - p)
                    else:
                        sp = (
                            e + log1p_(exp_(-e))
                            if e > 0.0
                            else (log1p_(exp_(e)) if e >= -745.0 else 0.0)
                        )
                        ll_bin += kk * e - nn * sp
                    ll_marg += logistic_normal_point_loglik(e, ve + sigma_m2, nn, kk)
                pts += winner_serve_points[k] + loser_serve_points[k]
                rows += 1
        i = j

    metrics = {
        "bin_ll": (-ll_bin / pts) if pts > 0.0 else float("nan"),
        "marg_ll": (-ll_marg / pts) if pts > 0.0 else float("nan"),
        "pts": int(pts),
        "rows": int(rows),
    }
    return state, metrics
