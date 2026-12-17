"""Kalman V2.5 serve/return filter with indoor offsets and correlated Grass prior (Alcaraz 4.0).

Extends :mod:`tennislab.alltier.kalman_v2` with three zero-leakage domain refinements tuned
strictly on 2000-2010 serve points (5,790,165 serve points across 37,513 matches; zero 2011+
match data):

1. **Static indoor venue completion** (:func:`fill_indoor_static`): fills missing pre-2005 and
   qualifying ``indoor == -1`` flags on Hard/Carpet from static public venue identity (explicitly
   keeping the 2003-2004 Houston Masters Cup outdoor).
2. **Additive player-level Indoor Hard deviation** (``V_ind = 0.001``): tracks player serve and
   return specialization on indoor Hard on top of overall and Hard-court states, decaying with the
   same Ornstein-Uhlenbeck rate.
3. **Correlated Clay-to-Grass prior** (``grass_clay_beta = -0.50``): shrinks uncertain Grass
   deviations toward ``-0.50 * clay_deviation``, weighted by each player's posterior Grass
   uncertainty fraction ``vu / V_surf`` (so well-observed Grass histories rely on their own data).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from tennislab.alltier import kalman, kalman_v2

SURFACES = kalman.SURFACES
LAG_DAYS = kalman.LAG_DAYS
DEFAULT_SERVE_SHARE = kalman.DEFAULT_SERVE_SHARE

STATE_V25_COLUMNS = (
    *kalman_v2.STATE_V2_COLUMNS,
    "z_serve_diff",
    "z_return_diff",
)

# Strictly static public indoor Hard/Carpet venues (used only when indoor == -1).
KNOWN_INDOOR_NAMES: frozenset[str] = frozenset(
    {
        "Paris Masters",
        "Rotterdam",
        "Marseille",
        "Montpellier",
        "Basel",
        "Vienna",
        "Stockholm",
        "Antwerp",
        "Brussels",
        "Metz",
        "Sofia",
        "Moscow",
        "St. Petersburg",
        "St Petersburg",
        "Memphis",
        "Dallas",
        "New York",
        "San Jose",
        "Zagreb",
        "Tour Finals",
        "Masters Cup",
        "NextGen Finals",
        "Next Gen Finals",
        "Stuttgart Indoor",
        "Sydney Indoor",
        "Tokyo Indoor",
        "Milan",
        "Lyon",
        "Copenhagen",
        "Toulouse",
        "Ostrava",
        "Philadelphia",
        "Essen Masters",
        "Stuttgart Masters",
        "Stockholm Masters",
        "Valencia",
        "Kuala Lumpur",
        "Cologne",
        "Cologne 1",
        "Cologne 2",
        "Astana",
        "Nur-Sultan",
        "Almaty",
        "Gijon",
        "Florence",
        "Tel Aviv",
        "Grand Slam Cup",
        "Singapore",
        "Bologna",
    }
)


def fill_indoor_static(
    indoor: Sequence[int] | np.ndarray,
    tourney_names: Sequence[str],
    surfaces: Sequence[str],
    seasons: Sequence[int] | None = None,
) -> np.ndarray:
    """Fill unknown ``indoor == -1`` flags on Hard/Carpet from static pre-match venue identity."""
    out = np.asarray(indoor, dtype=np.int8).copy()
    n = len(out)
    yrs = seasons if seasons is not None else [0] * n
    for i in range(n):
        if out[i] == -1 and surfaces[i] in ("Hard", "Carpet"):
            nm = str(tourney_names[i]).strip()
            base = nm[:-2].strip() if nm.endswith(" Q") else nm
            if base in ("Masters Cup", "Tour Finals") and int(yrs[i]) in (2003, 2004):
                out[i] = 0
                continue
            if base in KNOWN_INDOOR_NAMES or "Indoor" in base:
                out[i] = 1
    return out


@dataclass(frozen=True)
class KalmanV25Settings:
    """Parameters of the Kalman V2.5 serve/return filter."""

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
    indoor_split: bool = True
    q_r: float | None = None
    V_ind: float = 0.0
    V_ind_r: float | None = None
    grass_clay_beta: float = 0.0

    @classmethod
    def locked_2000_2010(cls) -> KalmanV25Settings:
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
            V_ind=0.001,
            grass_clay_beta=-0.50,
        )

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> KalmanV25Settings:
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
            indoor_split=bool(mapping.get("indoor_split", True)),
            q_r=None if mapping.get("q_r") is None else float(mapping["q_r"]),
            V_ind=float(mapping.get("V_ind", 0.0)),
            V_ind_r=None if mapping.get("V_ind_r") is None else float(mapping["V_ind_r"]),
            grass_clay_beta=float(mapping.get("grass_clay_beta", 0.0)),
        )

    def replace(self, **changes: Any) -> KalmanV25Settings:
        return KalmanV25Settings(**{**asdict(self), **changes})


def run_filter_v25(
    *,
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
    settings: KalmanV25Settings,
    score_window: tuple[int, int] | None = None,
    emit_features: bool = True,
) -> tuple[np.ndarray | None, dict[str, float]]:
    """Replay Kalman V2.5 strictly under the D-2 release barrier.

    Returns ``(state_array, metrics)`` where ``state_array`` has shape ``(n, 18)`` matching
    :data:`STATE_V25_COLUMNS` (zero-filled on team-event rows, which update state only).
    """
    n = len(day)
    v0 = settings.V0
    v0_r = settings.V0_r
    q = settings.q
    q_r = settings.q_r if settings.q_r is not None else (q * (v0_r / v0) if v0 > 0.0 else 0.0)
    vs = settings.V_surf
    vs_r = settings.V_surf_r
    qs = q * (vs / v0) if v0 > 0.0 else 0.0
    qs_r = q_r * (vs_r / v0_r) if v0_r > 0.0 else 0.0
    v_ind = settings.V_ind
    v_ind_r = (
        settings.V_ind_r
        if settings.V_ind_r is not None
        else (v_ind * (vs_r / vs) if vs > 0.0 else 0.0)
    )
    q_ind = q * (v_ind / v0) if v0 > 0.0 else 0.0
    q_ind_r = q_r * (v_ind_r / v0_r) if v0_r > 0.0 else 0.0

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
    grass_clay_beta = settings.grass_clay_beta

    use_surf = vs > 0.0 or vs_r > 0.0
    use_ind = v_ind > 0.0 or v_ind_r > 0.0
    use_ven = v_ven > 0.0
    use_ou = alpha_ou > 0.0
    use_ou_surf = alpha_surf > 0.0

    players: dict[int, list[float]] = {}
    surf_dev: dict[tuple[int, str], list[float]] = {}
    ind_dev: dict[int, list[float]] = {}
    venues: dict[str, list[float]] = {}
    last_played: dict[int, int] = {}
    comeback: dict[int, list[float]] = {}
    mu: dict[tuple[str, str], float] = {}

    exp_ = math.exp
    log_ = math.log
    log1p_ = math.log1p

    out = np.zeros((n, len(STATE_V25_COLUMNS)), dtype=np.float64) if emit_features else None
    lo_w, hi_w = score_window if score_window is not None else (1, 0)
    ll_bin = 0.0
    ll_marg = 0.0
    pts = 0.0
    rows = 0

    def mu_get(tier: str, sf: str, ind_f: int) -> tuple[tuple[str, str], float]:
        grp = "tour" if tier == "tour" else "lower"
        sk = (
            "other"
            if sf not in SURFACES
            else ("Hard_In" if (indoor_split and sf == "Hard" and ind_f == 1) else sf)
        )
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
        lp = last_played.get(pid)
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
        e = players.get(pid)
        if e is None:
            return 0.0, 0.0, v0, v0_r
        dt_days = dd - e[4]
        if use_ou:
            a = exp_(-alpha_ou * dt_days)
            a2 = a * a
            var_s = min(v0, a2 * e[2] + (q * dt_days if q > 0.0 else v0 * (1.0 - a2)))
            var_r = min(v0_r, a2 * e[3] + (q_r * dt_days if q_r > 0.0 else v0_r * (1.0 - a2)))
            return a * e[0], a * e[1], var_s, var_r
        return e[0], e[1], min(v0, e[2] + q * dt_days), min(v0_r, e[3] + q_r * dt_days)

    def sstate_raw(pid: int, sf: str, dd: int) -> tuple[float, float, float, float]:
        if not use_surf or sf not in SURFACES:
            return 0.0, 0.0, 0.0, 0.0
        e = surf_dev.get((pid, sf))
        if e is None:
            return 0.0, 0.0, vs, vs_r
        dt_days = dd - e[4]
        if use_ou_surf:
            a = exp_(-alpha_surf * dt_days)
            a2 = a * a
            vu = min(vs, a2 * e[2] + (qs * dt_days if qs > 0.0 else vs * (1.0 - a2)))
            vw = min(vs_r, a2 * e[3] + (qs_r * dt_days if qs_r > 0.0 else vs_r * (1.0 - a2)))
            return a * e[0], a * e[1], vu, vw
        return e[0], e[1], min(vs, e[2] + qs * dt_days), min(vs_r, e[3] + qs_r * dt_days)

    def sstate(pid: int, sf: str, dd: int) -> tuple[float, float, float, float]:
        u, w, vu, vw = sstate_raw(pid, sf, dd)
        if grass_clay_beta != 0.0 and sf == "Grass":
            uc, wc, _, _ = sstate_raw(pid, "Clay", dd)
            frac_s = (vu / vs) if vs > 0.0 else 0.0
            frac_r = (vw / vs_r) if vs_r > 0.0 else 0.0
            u = u + frac_s * grass_clay_beta * uc
            w = w + frac_r * grass_clay_beta * wc
        return u, w, vu, vw

    def istate(pid: int, sf: str, ind_f: int, dd: int) -> tuple[float, float, float, float]:
        if not use_ind or sf != "Hard" or ind_f != 1:
            return 0.0, 0.0, 0.0, 0.0
        e = ind_dev.get(pid)
        if e is None:
            return 0.0, 0.0, v_ind, v_ind_r
        dt_days = dd - e[4]
        if use_ou_surf:
            a = exp_(-alpha_surf * dt_days)
            a2 = a * a
            vz = min(v_ind, a2 * e[2] + (q_ind * dt_days if q_ind > 0.0 else v_ind * (1.0 - a2)))
            vzr = min(
                v_ind_r,
                a2 * e[3] + (q_ind_r * dt_days if q_ind_r > 0.0 else v_ind_r * (1.0 - a2)),
            )
            return a * e[0], a * e[1], vz, vzr
        return (
            e[0],
            e[1],
            min(v_ind, e[2] + q_ind * dt_days),
            min(v_ind_r, e[3] + q_ind_r * dt_days),
        )

    def vstate(vc: str | None, dd: int) -> tuple[float, float]:
        if not use_ven or vc is None:
            return 0.0, 0.0
        e = venues.get(vc)
        if e is None:
            return 0.0, v_ven
        return e[0], min(v_ven, e[1] + q_ven * (dd - e[2]))

    i = 0
    rel = 0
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
                ind_f = int(indoor[rk])
                vc = venue_code[rk]
                tw = tau if tiers[rk] != "tour" else 1.0
                sw, rw, vsw, vrw = pstate(winner[rk], ms)
                sl_, rl, vsl, vrl = pstate(loser[rk], ms)
                uw_r, ww_r, vuw, vww = sstate_raw(winner[rk], sf, ms)
                ul_r, wl_r, vul, vwl = sstate_raw(loser[rk], sf, ms)
                uw, ww, _, _ = sstate(winner[rk], sf, ms)
                ul, wl, _, _ = sstate(loser[rk], sf, ms)
                zsw, zrw, vzsw, vzrw = istate(winner[rk], sf, ind_f, ms)
                zsl, zrl, vzsl, vzrl = istate(loser[rk], sf, ind_f, ms)
                vv_m, v_vv = vstate(vc, ms)
                key, m_val = mu_get(tiers[rk], sf, ind_f)

                lm_w, cb_w = rust_val(winner[rk], ms, mo)
                lm_l, cb_l = rust_val(loser[rk], ms, mo)
                sh_sw = rust_s * lm_w + cb_rust * cb_w
                sh_rw = rust_r * lm_w + cb_rust * cb_w
                sh_sl = rust_s * lm_l + cb_rust * cb_l
                sh_rl = rust_r * lm_l + cb_rust * cb_l

                eta1 = m_val + vv_m + (sw + sh_sw) + uw + zsw - (rl + sh_rl) - wl - zrl
                eta2 = m_val + vv_m + (sl_ + sh_sl) + ul + zsl - (rw + sh_rw) - ww - zrw
                p1 = 1.0 / (1.0 + exp_(-eta1)) if eta1 >= -700.0 else 0.0
                p2 = 1.0 / (1.0 + exp_(-eta2)) if eta2 >= -700.0 else 0.0
                n1 = winner_serve_points[rk]
                k1 = winner_serve_won[rk]
                n2 = loser_serve_points[rk]
                k2 = loser_serve_won[rk]
                g1, i1 = k1 - n1 * p1, n1 * p1 * (1.0 - p1)
                g2, i2 = k2 - n2 * p2, n2 * p2 * (1.0 - p2)
                if i1 > 0.0 and i2 > 0.0:
                    mu[key] = m_val + lam * (g1 / i1 + g2 / i2)
                g1, i1, g2, i2 = tw * g1, tw * i1, tw * g2, tw * i2
                den1 = 1.0 + i1 * (sigma_m2 + v_vv + vsw + vuw + vzsw + vrl + vwl + vzrl)
                den2 = 1.0 + i2 * (sigma_m2 + v_vv + vsl + vul + vzsl + vrw + vww + vzrw)
                c1, h1 = g1 / den1, i1 / den1
                c2, h2 = g2 / den2, i2 / den2

                players[winner[rk]] = [
                    sw + vsw * c1,
                    rw - vrw * c2,
                    vsw - vsw * vsw * h1,
                    vrw - vrw * vrw * h2,
                    float(ms),
                ]
                players[loser[rk]] = [
                    sl_ + vsl * c2,
                    rl - vrl * c1,
                    vsl - vsl * vsl * h2,
                    vrl - vrl * vrl * h1,
                    float(ms),
                ]
                if use_surf and sf in SURFACES:
                    surf_dev[(winner[rk], sf)] = [
                        uw_r + vuw * c1,
                        ww_r - vww * c2,
                        vuw - vuw * vuw * h1,
                        vww - vww * vww * h2,
                        float(ms),
                    ]
                    surf_dev[(loser[rk], sf)] = [
                        ul_r + vul * c2,
                        wl_r - vwl * c1,
                        vul - vul * vul * h2,
                        vwl - vwl * vwl * h1,
                        float(ms),
                    ]
                if use_ind and sf == "Hard" and ind_f == 1:
                    ind_dev[winner[rk]] = [
                        zsw + vzsw * c1,
                        zrw - vzrw * c2,
                        vzsw - vzsw * vzsw * h1,
                        vzrw - vzrw * vzrw * h2,
                        float(ms),
                    ]
                    ind_dev[loser[rk]] = [
                        zsl + vzsl * c2,
                        zrl - vzrl * c1,
                        vzsl - vzsl * vzsl * h2,
                        vzrl - vzrl * vzrl * h1,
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
                    lp = last_played.get(pid)
                    if lp is not None:
                        gap = ms - lp
                        if (gap >= 90) or (gap >= 60 and mo != 1):
                            comeback[pid] = [1.0, float(gap)]
                        elif pid in comeback and comeback[pid][0] <= 10.0:
                            comeback[pid][0] += 1.0
                    last_played[pid] = ms

        j = i
        while j < n and day[j] == dd:
            j += 1
        for k in range(i, j):
            if is_team[k]:
                continue
            if not emit_features and not (stats_ok[k] and lo_w <= dd <= hi_w):
                continue
            sf = surfaces[k]
            mo = month[k]
            ind_f = int(indoor[k])
            vc = venue_code[k]
            _, m_val = mu_get(tiers[k], sf, ind_f)
            sa, ra, vsa, vra = pstate(player_a[k], dd)
            sb, rb, vsb, vrb = pstate(player_b[k], dd)
            ua, wa, vua, vwa = sstate(player_a[k], sf, dd)
            ub, wb, vub, vwb = sstate(player_b[k], sf, dd)
            zsa, zra, vzsa, vzra = istate(player_a[k], sf, ind_f, dd)
            zsb, zrb, vzsb, vzrb = istate(player_b[k], sf, ind_f, dd)
            vv_m, v_vv = vstate(vc, dd)

            lm_a, cb_a = rust_val(player_a[k], dd, mo)
            lm_b, cb_b = rust_val(player_b[k], dd, mo)
            sa_e = sa + rust_s * lm_a + cb_rust * cb_a
            ra_e = ra + rust_r * lm_a + cb_rust * cb_a
            sb_e = sb + rust_s * lm_b + cb_rust * cb_b
            rb_e = rb + rust_r * lm_b + cb_rust * cb_b

            eta_a = m_val + vv_m + sa_e + ua + zsa - rb_e - wb - zrb
            eta_b = m_val + vv_m + sb_e + ub + zsb - ra_e - wa - zra
            var_ea = v_vv + vsa + vua + vzsa + vrb + vwb + vzrb
            var_eb = v_vv + vsb + vub + vzsb + vra + vwa + vzra

            if out is not None:
                out[k, 0] = sa_e
                out[k, 1] = ra_e
                out[k, 2] = sb_e
                out[k, 3] = rb_e
                out[k, 4] = ua
                out[k, 5] = wa
                out[k, 6] = ub
                out[k, 7] = wb
                out[k, 8] = vsa + vra + vua + vwa + vzsa + vzra
                out[k, 9] = vsb + vrb + vub + vwb + vzsb + vzrb
                out[k, 10] = eta_a
                out[k, 11] = eta_b
                out[k, 12] = var_ea
                out[k, 13] = var_eb
                out[k, 14] = m_val + vv_m
                out[k, 15] = vv_m
                out[k, 16] = zsa - zsb
                out[k, 17] = zra - zrb

            if stats_ok[k] and lo_w <= dd <= hi_w:
                if player_a[k] == winner[k]:
                    n1, k1, n2, k2 = (
                        winner_serve_points[k],
                        winner_serve_won[k],
                        loser_serve_points[k],
                        loser_serve_won[k],
                    )
                else:
                    n1, k1, n2, k2 = (
                        loser_serve_points[k],
                        loser_serve_won[k],
                        winner_serve_points[k],
                        winner_serve_won[k],
                    )
                for ev, nv, kv in ((eta_a, n1, k1), (eta_b, n2, k2)):
                    if -700.0 <= ev <= 36.0:
                        pv = 1.0 / (1.0 + exp_(-ev))
                        ll_bin -= kv * log_(pv) + (nv - kv) * log_(1.0 - pv)
                    else:
                        sp = (
                            ev + log1p_(exp_(-ev))
                            if ev > 0.0
                            else (log1p_(exp_(ev)) if ev >= -745.0 else 0.0)
                        )
                        ll_bin -= kv * ev - nv * sp
                ll_marg -= kalman_v2.logistic_normal_point_loglik(
                    eta_a, var_ea + sigma_m2, n1, k1
                ) + kalman_v2.logistic_normal_point_loglik(eta_b, var_eb + sigma_m2, n2, k2)
                pts += n1 + n2
                rows += 1
        i = j

    metrics = {
        "bin_ll": (ll_bin / pts) if pts > 0.0 else float("nan"),
        "marg_ll": (ll_marg / pts) if pts > 0.0 else float("nan"),
        "pts": pts,
        "rows": float(rows),
    }
    return out, metrics
