"""Strictly D-2 feature additions for Alcaraz 3.0 (Phase 1B + Phase 2 Blocks A, B, C).

Every feature in this module obeys the same two-day release barrier (``M_r - 2``) and
exact ``a <-> b`` orientation antisymmetry as :mod:`tennislab.alltier.table`:

- **Phase 1B** (15 signed + 9 symmetric context):
  - Patched ``W02`` event/season/tour/Slam/BO5/streak/surface-20 form features (explicit
    row indexing; fixes an earlier index-shadowing bug).
  - Mid-season layoff (non-January gap > 30d), decaying comeback window (first 5 matches
    back after >= 90d or >= 60d mid-season layoff), prior-match retirement flag, and
    surface experience/recency.
- **Phase 2 Block A** (12 signed + 5 context):
  - Coupled additive surface-offset Elo ``R_eff = elo + surf_delta[sf]`` (prevents the
    cold-start surface-Elo decoupling on sparse surfaces such as Grass).
  - Glicko RD-adaptive Elo, 30-day Elo momentum, recent performance vs Elo expectation
    (last 10 and 25 matches), and team-event-aware activity/comeback counts.
- **Phase 2 Block B** (11 signed + 4 context):
  - :mod:`tennislab.alltier.kalman_v2` serve/return states, 5x5 Gauss-Hermite
    variance-attenuated match logit, raw vs attenuated match logits, variance summaries,
    effective court intercept, and persistent venue speed.
- **Phase 2 Block C** (17 signed + 3 context):
  - Full 180-day exponentially decayed serve/return anatomy (1st-in, 1st-won, 2nd-won,
    ace, double-fault, break-point save/conversion, dominance ratio), surface-specific
    serve/return rates shrunk toward each player's own overall rate, consistent court-time
    workload (``est_minutes`` 7d/14d/last), and 2-year decayed tiebreak win rate.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from tennislab.alltier import kalman_v2, pointmodel, table

LAG_DAYS = table.LAG_DAYS
SURFACES = table.SURFACES
TIER_WEIGHT = table.TIER_WEIGHT
NEWCOMER_ELO = table.NEWCOMER_ELO
K_ELO = table.K_FACTOR
K_SURF_DELTA = 14.0
SURF_DELTA_HL = 1095.0
LN10_400 = table.LN10_400
RD_MAX = table.RD_MAX
RD_C2 = table.RD_C2
Q_GLICKO = table.Q_GLICKO
HALF_LIFE = table.HALF_LIFE_DAYS
PRIOR_PTS = table.PRIOR_POINTS
PRIOR_SURF_PTS = 100.0
PRIOR_BP = 15.0

TB_SET_RE = re.compile(r"^(\d+)-(\d+)\((\d+)\)\??$")

# Exact collinear duplicates & superseded columns pruned for XGB-offset and Tour-LR.
PRUNE_SIGNED: frozenset[str] = frozenset(
    {
        "elo_blend_logit",
        "elo_surface_logit",
        "p2a_surf_blend_logit",
        "p2a_surf_spec_logit",
        "p2b_k2_tot_serve_diff",
        "p2b_k2_tot_return_diff",
        "p2b_k2_vs_elo_diff",
    }
)

P1B_SIGNED_NAMES: tuple[str, ...] = (
    "w02_ev_rate_diff",
    "w02_ev_n_diff",
    "w02_season_rate_diff",
    "w02_season_n_diff",
    "w02_tour_rate_diff",
    "w02_slam_rate_diff",
    "w02_bo5_rate_diff",
    "w02_streak_diff",
    "w02_surf20_rate_diff",
    "cb_ret_last_diff",
    "cb_midseason_log_ex30_diff",
    "cb_matches_since_layoff_diff",
    "cb_last_layoff_log_diff",
    "surf_matches_log_diff",
    "days_since_surf_diff",
)

P1B_CONTEXT_NAMES: tuple[str, ...] = (
    "is_offseason",
    "month_sin",
    "month_cos",
    "cb_midseason_log_ex30_sum",
    "cb_matches_since_layoff_sum",
    "act_days_since_max",
    "act_days_since_min",
    "surf_matches_log_min",
    "days_since_surf_max",
)

P2A_SIGNED_NAMES: tuple[str, ...] = (
    "p2a_te_elo_logit",
    "p2a_rd_elo_logit",
    "p2a_shrunk_surf_elo_logit",
    "p2a_surf_blend_logit",
    "p2a_surf_spec_logit",
    "p2a_elo_mom30_diff",
    "p2a_perf_exp10_diff",
    "p2a_perf_exp25_diff",
    "p2a_te_days_since_diff",
    "p2a_te_n14_diff",
    "p2a_te_mid_ex30_diff",
    "p2a_te_cb_layoff_log_diff",
)

P2A_CONTEXT_NAMES: tuple[str, ...] = (
    "p2a_te_days_since_max",
    "p2a_te_days_since_min",
    "p2a_te_mid_ex30_sum",
    "p2a_te_cb_decay_sum",
    "p2a_elo_rd_mean",
)

P2B_SIGNED_NAMES: tuple[str, ...] = (
    "p2b_k2_serve_diff",
    "p2b_k2_return_diff",
    "p2b_k2_surf_serve_diff",
    "p2b_k2_surf_return_diff",
    "p2b_k2_tot_serve_diff",
    "p2b_k2_tot_return_diff",
    "p2b_k2_point_logit_diff",
    "p2b_k2_match_logit_raw",
    "p2b_k2_match_logit_att",
    "p2b_k2_var_diff",
    "p2b_k2_vs_elo_diff",
)

P2B_CONTEXT_NAMES: tuple[str, ...] = (
    "p2b_k2_var_sum",
    "p2b_k2_var_max",
    "p2b_k2_mu_eff",
    "p2b_k2_venue_speed",
)

P2C_SIGNED_NAMES: tuple[str, ...] = (
    "p2c_first_in_diff",
    "p2c_first_won_diff",
    "p2c_second_won_diff",
    "p2c_ace_rate_diff",
    "p2c_df_rate_diff",
    "p2c_bp_save_diff",
    "p2c_ret_1st_won_diff",
    "p2c_ret_2nd_won_diff",
    "p2c_ret_ace_against_diff",
    "p2c_bp_conv_diff",
    "p2c_serve_dom_ratio_diff",
    "p2c_surf_serve_rate_diff",
    "p2c_surf_return_rate_diff",
    "p2c_mins_7d_diff",
    "p2c_mins_14d_diff",
    "p2c_last_mins_diff",
    "p2c_tb_rate_diff",
)

P2C_CONTEXT_NAMES: tuple[str, ...] = (
    "p2c_mins_7d_max",
    "p2c_mins_14d_max",
    "p2c_ace_rate_sum",
)


def parse_tiebreaks(score_str: str) -> tuple[int, int, int, int, int]:
    """Return ``(status, games_w, games_l, tb_w, tb_l)`` from a winner-perspective score."""
    st, gw, gl, _, _ = table.parse_score(score_str)
    tb_w = tb_l = 0
    if st in (table.COMPLETED, table.RETIRED):
        for tok in score_str.replace("&nbsp;", " ").split():
            m = TB_SET_RE.match(tok)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if a == 7 and b == 6:
                    tb_w += 1
                elif a == 6 and b == 7:
                    tb_l += 1
    return st, gw, gl, tb_w, tb_l


def estimate_match_minutes(
    minutes_raw: np.ndarray,
    status: np.ndarray,
    stats_ok: np.ndarray,
    total_serve_points: np.ndarray,
    total_games: np.ndarray,
) -> np.ndarray:
    """Consistent court-time proxy across eras when raw minutes are missing or outliers."""
    with np.errstate(invalid="ignore"):
        valid = (minutes_raw >= 10.0) & (minutes_raw <= 360.0)
        est = np.where(
            valid,
            minutes_raw,
            np.where(
                stats_ok,
                np.clip(0.68 * total_serve_points, 15.0, 360.0),
                np.clip(4.1 * total_games, 15.0, 360.0),
            ),
        )
        return np.where(np.isin(status, [table.WALKOVER, table.UNKNOWN]), 0.0, est)


class _P1State:
    __slots__ = (
        "ev",
        "season",
        "tw",
        "tn",
        "gw",
        "gn",
        "b5w",
        "b5n",
        "streak",
        "surf20",
        "surf_n",
        "surf_last",
        "last_play",
        "ret_last",
        "cb_count",
        "cb_layoff_days",
    )

    def __init__(self) -> None:
        self.ev: dict[str, list[int]] = {}
        self.season: dict[int, list[float]] = {}
        self.tw = self.tn = self.gw = self.gn = self.b5w = self.b5n = 0
        self.streak = 0
        self.surf20: dict[str, deque[tuple[int, float]]] = {}
        self.surf_n: dict[str, int] = {}
        self.surf_last: dict[str, int] = {}
        self.last_play: int | None = None
        self.ret_last = 0.0
        self.cb_count = 999
        self.cb_layoff_days = 0.0


def compute_p1b_additions(
    meta: Mapping[str, Sequence[Any]],
) -> tuple[np.ndarray, np.ndarray, tuple[str, ...], tuple[str, ...]]:
    """Strictly D-2 replay of Phase 1B additions (patched W02 + comeback/layoff features).

    ``meta`` must provide table-ordered sequences ``M`` (epoch day), ``YR``, ``MO``,
    ``DOY``, ``EVK``, ``tier``, ``level``, ``bo``, ``surf``, ``pa``, ``pb``, ``a_won``,
    ``is_comp``, ``is_ret``, and ``is_wo``.
    """
    days = meta["M"]
    years = meta["YR"]
    months = meta["MO"]
    doys = meta["DOY"]
    evks = meta["EVK"]
    tiers = meta["tier"]
    levels = meta["level"]
    best_of = meta["bo"]
    surfaces = meta["surf"]
    pa = meta["pa"]
    pb = meta["pb"]
    a_won = meta["a_won"]
    is_comp = meta["is_comp"]
    is_ret = meta["is_ret"]
    is_wo = meta["is_wo"]

    n = len(days)
    players: dict[int, _P1State] = {}
    log1p = math.log1p

    def get(pid: int) -> _P1State:
        st = players.get(pid)
        if st is None:
            st = _P1State()
            players[pid] = st
        return st

    def side_feats(p: _P1State, dd: int, row_idx: int) -> tuple[float, ...]:
        evk = evks[row_idx]
        yr = years[row_idx]
        mo = months[row_idx]
        sf = surfaces[row_idx]

        ev = p.ev.get(evk) if evk is not None else None
        ev_rate = (ev[0] + 1.0) / (ev[1] + 2.0) - 0.5 if ev else 0.0
        ev_n = log1p(ev[1]) if ev else 0.0
        se = p.season.get(yr)
        season_rate = (se[0] + 1.0) / (se[1] + 2.0) - 0.5 if se else 0.0
        season_n = se[1] if se else 0.0
        tour_rate = (p.tw + 1.0) / (p.tn + 2.0) - 0.5
        slam_rate = (p.gw + 1.0) / (p.gn + 2.0) - 0.5
        bo5_rate = (p.b5w + 1.0) / (p.b5n + 2.0) - 0.5
        sq = p.surf20.get(sf)
        if sq:
            sww = sum(x[0] * x[1] for x in sq)
            sws = sum(x[1] for x in sq)
            surf20 = (sww + 1.0) / (sws + 2.0) - 0.5
        else:
            surf20 = 0.0

        if p.last_play is not None:
            ds = dd - p.last_play
            ds_cap = min(365.0, float(ds))
            mid_ex30 = log1p(max(0.0, ds - 30.0)) if mo != 1 else 0.0
            if (ds >= 90) or (ds >= 60 and mo != 1):
                cb_dec = 1.0
                cb_llog = log1p(float(ds))
            elif p.cb_count <= 5:
                cb_dec = 1.0 / (1.0 + 0.5 * p.cb_count)
                cb_llog = log1p(p.cb_layoff_days) * cb_dec
            else:
                cb_dec = 0.0
                cb_llog = 0.0
        else:
            ds_cap = 365.0
            mid_ex30 = 0.0
            cb_dec = 0.0
            cb_llog = 0.0

        sn = p.surf_n.get(sf, 0) if sf else 0
        s_last = p.surf_last.get(sf) if sf else None
        ds_surf = min(365.0, float(dd - s_last)) if s_last is not None else 365.0

        return (
            ev_rate,
            ev_n,
            season_rate,
            season_n,
            tour_rate,
            slam_rate,
            bo5_rate,
            float(p.streak),
            surf20,
            p.ret_last,
            mid_ex30,
            cb_dec,
            cb_llog,
            ds_cap,
            log1p(float(sn)),
            ds_surf,
        )

    def release(ridx: int) -> None:
        ms = days[ridx]
        mo = months[ridx]
        a_, b_ = pa[ridx], pb[ridx]
        w_id, l_id = (a_, b_) if a_won[ridx] else (b_, a_)
        pw, pl = get(w_id), get(l_id)
        wo = is_wo[ridx]
        comp = is_comp[ridx]
        ret = is_ret[ridx]
        tr = tiers[ridx]
        tour = tr == "tour"
        sf = surfaces[ridx]

        if not wo:
            for p_ in (pw, pl):
                if p_.last_play is not None:
                    gap_d = ms - p_.last_play
                    if (gap_d >= 90) or (gap_d >= 60 and mo != 1):
                        p_.cb_count = 1
                        p_.cb_layoff_days = float(gap_d)
                    elif p_.cb_count <= 10:
                        p_.cb_count += 1
                p_.last_play = ms
                if sf:
                    p_.surf_n[sf] = p_.surf_n.get(sf, 0) + 1
                    p_.surf_last[sf] = ms
            pw.ret_last = 0.0
            pl.ret_last = 1.0 if ret else 0.0

        if comp or ret:
            tw = TIER_WEIGHT[tr]
            evk = evks[ridx]
            yr = years[ridx]
            if evk is not None:
                for p_, won in ((pw, 1), (pl, 0)):
                    ev = p_.ev.get(evk)
                    if ev is None:
                        p_.ev[evk] = [won, 1]
                    else:
                        ev[0] += won
                        ev[1] += 1
            for p_, won in ((pw, 1), (pl, 0)):
                se = p_.season.get(yr)
                if se is None:
                    p_.season[yr] = [won * tw, tw]
                else:
                    se[0] += won * tw
                    se[1] += tw
                if tour:
                    p_.tw += won
                    p_.tn += 1
                    if levels[ridx] == "G":
                        p_.gw += won
                        p_.gn += 1
                if best_of[ridx] == 5:
                    p_.b5w += won
                    p_.b5n += 1
                if sf:
                    sq = p_.surf20.get(sf)
                    if sq is None:
                        sq = deque(maxlen=20)
                        p_.surf20[sf] = sq
                    sq.append((won, tw))
            pw.streak = pw.streak + 1 if pw.streak > 0 else 1
            pl.streak = pl.streak - 1 if pl.streak < 0 else -1

    fa = np.empty((n, 16), dtype=np.float64)
    fb = np.empty((n, 16), dtype=np.float64)
    i = rel = 0
    while i < n:
        dd = days[i]
        while rel < i and days[rel] <= dd - LAG_DAYS:
            release(rel)
            rel += 1
        j = i
        while j < n and days[j] == dd:
            j += 1
        for ridx in range(i, j):
            fa[ridx] = side_feats(get(pa[ridx]), dd, ridx)
            fb[ridx] = side_feats(get(pb[ridx]), dd, ridx)
        i = j

    sig_idx = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 15]
    signed = fa[:, sig_idx] - fb[:, sig_idx]

    mo_arr = np.asarray(months, dtype=np.float64)
    doy_arr = np.asarray(doys, dtype=np.float64)
    context = np.column_stack(
        [
            (mo_arr == 1).astype(np.float64),
            np.sin(2.0 * math.pi * doy_arr / 365.25),
            np.cos(2.0 * math.pi * doy_arr / 365.25),
            fa[:, 10] + fb[:, 10],
            fa[:, 11] + fb[:, 11],
            np.maximum(fa[:, 13], fb[:, 13]),
            np.minimum(fa[:, 13], fb[:, 13]),
            np.minimum(fa[:, 14], fb[:, 14]),
            np.maximum(fa[:, 15], fb[:, 15]),
        ]
    )
    return signed, context, P1B_SIGNED_NAMES, P1B_CONTEXT_NAMES


class _P2ACState:
    __slots__ = (
        "elo",
        "elo_rd",
        "rd",
        "rd_t",
        "surf_delta",
        "surf_delta_t",
        "elo_d",
        "elo_v",
        "perf25",
        "play_d",
        "play_m",
        "cb_count",
        "cb_layoff",
        "st_t",
        "sv_pt",
        "sv_1in",
        "sv_1w",
        "sv_2pt",
        "sv_2w",
        "sv_ace",
        "sv_df",
        "sv_w",
        "rt_pt",
        "rt_1in",
        "rt_1w",
        "rt_2pt",
        "rt_2w",
        "rt_ace",
        "rt_w",
        "bp_t",
        "bp_s",
        "bp_f",
        "bpc_w",
        "bpc_f",
        "s_sv",
        "tb_w",
        "tb_n",
        "tb_t",
    )

    def __init__(self, tier: str, day: int) -> None:
        init = NEWCOMER_ELO[tier]
        self.elo = init
        self.elo_rd = init
        self.rd = RD_MAX
        self.rd_t = day
        self.surf_delta: dict[str, float] = {}
        self.surf_delta_t: dict[str, int] = {}
        self.elo_d: list[int] = []
        self.elo_v: list[float] = []
        self.perf25: deque[float] = deque(maxlen=25)
        self.play_d: list[int] = []
        self.play_m: list[float] = []
        self.cb_count = 999
        self.cb_layoff = 0.0
        self.st_t = day
        self.sv_pt = self.sv_1in = self.sv_1w = self.sv_2pt = 0.0
        self.sv_2w = self.sv_ace = self.sv_df = self.sv_w = 0.0
        self.rt_pt = self.rt_1in = self.rt_1w = self.rt_2pt = 0.0
        self.rt_2w = self.rt_ace = self.rt_w = 0.0
        self.bp_t = day
        self.bp_s = self.bp_f = self.bpc_w = self.bpc_f = 0.0
        self.s_sv: dict[str, list[float]] = {}
        self.tb_w = self.tb_n = 0.0
        self.tb_t = day


def compute_p2_blocks(
    arr: Mapping[str, Any],
    k2_settings: kalman_v2.KalmanV2Settings | None = None,
) -> tuple[np.ndarray, np.ndarray, tuple[str, ...], tuple[str, ...]]:
    """Compute Phase 2 Blocks A, B, and C strictly under the D-2 release barrier.

    Team-event rows (``arr["is_team"][k] == True``) update player state strictly under
    ``M_r - 2`` and are omitted from emitted feature matrices.
    """
    settings = k2_settings or kalman_v2.KalmanV2Settings.locked_2000_2010()
    days = arr["M"]
    months = arr["MO"]
    pa = arr["A"]
    pb = arr["B"]
    winners = arr["W"]
    losers = arr["L"]
    tiers = arr["tiers"]
    surfaces = arr["surf"]
    is_team = arr["is_team"]
    played = arr["played"]
    comp_or_ret = arr["comp_or_ret"]
    anat_ok = arr["anat_ok"]
    bp_ok = arr["bp_ok"]
    stats_ok = arr["stats_ok"]
    wsv, wsp, lsv, lsp = arr["wsv"], arr["wsp"], arr["lsv"], arr["lsp"]
    w_1in, w_1w, w_2w = arr["w_1in"], arr["w_1w"], arr["w_2w"]
    l_1in, l_1w, l_2w = arr["l_1in"], arr["l_1w"], arr["l_2w"]
    w_ace, w_df, l_ace, l_df = arr["w_ace"], arr["w_df"], arr["l_ace"], arr["l_df"]
    w_bps, w_bpf, l_bps, l_bpf = arr["w_bps"], arr["w_bpf"], arr["l_bps"], arr["l_bpf"]
    est_mins = arr["est_mins"]
    tbw, tbl = arr["tbw"], arr["tbl"]

    n = len(days)
    keep = np.array([not tm for tm in is_team], dtype=bool)
    n_keep = int(keep.sum())

    players: dict[int, _P2ACState] = {}
    g_svpt = g_1in = g_1w = g_2pt = g_2w = g_ace = g_df = g_svw = 0.0
    g_bps = g_bpf = 0.0
    bl, br = bisect.bisect_left, bisect.bisect_right
    log1p_ = math.log1p
    log_ = math.log
    sqrt_ = math.sqrt

    def get(pid: int, idx: int) -> _P2ACState:
        st = players.get(pid)
        if st is None:
            st = _P2ACState(tiers[idx], days[idx])
            players[pid] = st
        return st

    def rd_update(
        p: _P2ACState, opp: _P2ACState, ms: int, rself: float, ropp: float
    ) -> tuple[float, float]:
        rd_pre = min(RD_MAX, sqrt_(p.rd * p.rd + RD_C2 * (ms - p.rd_t)))
        ro = min(RD_MAX, sqrt_(opp.rd * opp.rd + RD_C2 * (ms - opp.rd_t)))
        gg = 1.0 / sqrt_(1.0 + 3.0 * Q_GLICKO * Q_GLICKO * ro * ro / (math.pi * math.pi))
        exp_val = 1.0 / (1.0 + 10.0 ** (-gg * (rself - ropp) / 400.0))
        inv_d2 = Q_GLICKO * Q_GLICKO * gg * gg * exp_val * (1.0 - exp_val)
        return rd_pre, 1.0 / sqrt_(1.0 / (rd_pre * rd_pre) + inv_d2)

    fa_a = np.empty((n_keep, 12), dtype=np.float64)
    fb_a = np.empty((n_keep, 12), dtype=np.float64)
    fa_c = np.empty((n_keep, 17), dtype=np.float64)
    fb_c = np.empty((n_keep, 17), dtype=np.float64)

    def side_ac(
        p: _P2ACState, dd: int, mo: int, sf: str, g_avgs: tuple[float, ...]
    ) -> tuple[tuple[float, ...], tuple[float, ...], float]:
        elo = p.elo
        elo_rd = p.elo_rd
        if sf in SURFACES and sf in p.surf_delta:
            surf_spec = p.surf_delta[sf] * (2.0 ** (-(dd - p.surf_delta_t[sf]) / SURF_DELTA_HL))
        else:
            surf_spec = 0.0
        shrunk_s = elo + surf_spec

        j30 = br(p.elo_d, dd - 30) - 1
        elo_mom30 = (elo_rd - p.elo_v[j30]) if j30 >= 0 else 0.0

        pf = p.perf25
        npf = len(pf)
        if npf:
            c10 = min(10, npf)
            s10 = s25 = 0.0
            for idx_r, val in enumerate(reversed(pf)):
                s25 += val
                if idx_r < c10:
                    s10 += val
            p10 = s10 / c10
            p25 = s25 / npf
        else:
            p10 = p25 = 0.0

        pd_ = p.play_d
        npd = len(pd_)
        if npd:
            ds = dd - pd_[-1]
            ds_cap = min(365.0, float(ds))
            i14 = bl(pd_, dd - 14)
            i7 = bl(pd_, dd - 7)
            n14 = float(npd - i14)
            m14 = float(sum(p.play_m[i14:]))
            m7 = float(sum(p.play_m[i7:]))
            last_m = float(p.play_m[-1]) if ds <= 7 else 0.0
            mid_ex30 = log1p_(max(0.0, ds - 30.0)) if mo != 1 else 0.0
            if (ds >= 90) or (ds >= 60 and mo != 1):
                cb_dec = 1.0
                cb_llog = log1p_(float(ds))
            elif p.cb_count <= 5:
                cb_dec = 1.0 / (1.0 + 0.5 * p.cb_count)
                cb_llog = log1p_(p.cb_layoff) * cb_dec
            else:
                cb_dec = 0.0
                cb_llog = 0.0
        else:
            ds_cap = 365.0
            n14 = m14 = m7 = last_m = mid_ex30 = cb_dec = cb_llog = 0.0

        a_vec = (
            elo * LN10_400,
            elo_rd * LN10_400,
            shrunk_s * LN10_400,
            0.5 * (elo + shrunk_s) * LN10_400,
            surf_spec * LN10_400,
            elo_mom30 * LN10_400,
            p10,
            p25,
            ds_cap,
            n14,
            mid_ex30,
            cb_llog,
        )

        a_1in, a_1w, a_2w, a_ace, a_df, a_sv, a_bp = g_avgs
        f = 2.0 ** (-(dd - p.st_t) / HALF_LIFE)
        svp = p.sv_pt * f
        rtp = p.rt_pt * f
        s_1in = (p.sv_1in * f + PRIOR_PTS * a_1in) / (svp + PRIOR_PTS)
        s_1w = (p.sv_1w * f + 30.0 * a_1w) / (p.sv_1in * f + 30.0)
        s_2w = (p.sv_2w * f + 20.0 * a_2w) / (p.sv_2pt * f + 20.0)
        s_ace = (p.sv_ace * f + PRIOR_PTS * a_ace) / (svp + PRIOR_PTS)
        s_df = (p.sv_df * f + PRIOR_PTS * a_df) / (svp + PRIOR_PTS)
        s_ov = (p.sv_w * f + PRIOR_PTS * a_sv) / (svp + PRIOR_PTS)

        r_1w = (p.rt_1w * f + 30.0 * (1.0 - a_1w)) / (p.rt_1in * f + 30.0)
        r_2w = (p.rt_2w * f + 20.0 * (1.0 - a_2w)) / (p.rt_2pt * f + 20.0)
        r_ace = (p.rt_ace * f + PRIOR_PTS * a_ace) / (rtp + PRIOR_PTS)
        r_ov = (p.rt_w * f + PRIOR_PTS * (1.0 - a_sv)) / (rtp + PRIOR_PTS)

        fbp = 2.0 ** (-(dd - p.bp_t) / HALF_LIFE)
        bp_sv = (p.bp_s * fbp + PRIOR_BP * a_bp) / (p.bp_f * fbp + PRIOR_BP)
        bp_cv = (p.bpc_w * fbp + PRIOR_BP * (1.0 - a_bp)) / (p.bpc_f * fbp + PRIOR_BP)

        dom = log_(max(1e-4, r_ov) / max(1e-4, 1.0 - s_ov))

        ss = p.s_sv.get(sf) if sf in SURFACES else None
        if ss is not None:
            fs = 2.0 ** (-(dd - ss[4]) / HALF_LIFE)
            surf_sv = (ss[0] * fs + PRIOR_SURF_PTS * s_ov) / (ss[1] * fs + PRIOR_SURF_PTS)
            surf_rt = (ss[2] * fs + PRIOR_SURF_PTS * r_ov) / (ss[3] * fs + PRIOR_SURF_PTS)
        else:
            surf_sv = s_ov
            surf_rt = r_ov

        ftb = 2.0 ** (-(dd - p.tb_t) / (2.0 * 365.25))
        tb_r = (p.tb_w * ftb + 5.0 * 0.5) / (p.tb_n * ftb + 5.0)

        c_vec = (
            s_1in,
            s_1w,
            s_2w,
            s_ace,
            s_df,
            bp_sv,
            r_1w,
            r_2w,
            r_ace,
            bp_cv,
            dom,
            surf_sv,
            surf_rt,
            m7,
            m14,
            last_m,
            tb_r,
        )
        return a_vec, c_vec, cb_dec

    def release_ac(k: int) -> None:
        nonlocal g_svpt, g_1in, g_1w, g_2pt, g_2w, g_ace, g_df, g_svw, g_bps, g_bpf
        ms = days[k]
        mo = months[k]
        sf = surfaces[k]
        pw, pl = get(winners[k], k), get(losers[k], k)

        if played[k]:
            em = est_mins[k]
            for p_ in (pw, pl):
                if p_.play_d:
                    gap = ms - p_.play_d[-1]
                    if (gap >= 90) or (gap >= 60 and mo != 1):
                        p_.cb_count = 1
                        p_.cb_layoff = float(gap)
                    elif p_.cb_count <= 10:
                        p_.cb_count += 1
                p_.play_d.append(ms)
                p_.play_m.append(em)

        if comp_or_ret[k]:
            tw = TIER_WEIGHT[tiers[k]]
            rw, rl = pw.elo, pl.elo
            ew = 1.0 / (1.0 + 10.0 ** ((rl - rw) / 400.0))
            pw.perf25.append(1.0 - ew)
            pl.perf25.append(0.0 - (1.0 - ew))

            rdw_pre, rdw_post = rd_update(pw, pl, ms, rw, rl)
            rdl_pre, rdl_post = rd_update(pl, pw, ms, rl, rw)
            pw.rd, pw.rd_t, pl.rd, pl.rd_t = rdw_post, ms, rdl_post, ms

            dlt = K_ELO * tw * (1.0 - ew)
            pw.elo = rw + dlt
            pl.elo = rl - dlt

            ew_rd = 1.0 / (1.0 + 10.0 ** ((pl.elo_rd - pw.elo_rd) / 400.0))
            kw_rd = K_ELO * tw * min(2.25, max(0.70, rdw_pre / 80.0))
            kl_rd = K_ELO * tw * min(2.25, max(0.70, rdl_pre / 80.0))
            pw.elo_rd += kw_rd * (1.0 - ew_rd)
            pl.elo_rd -= kl_rd * (1.0 - ew_rd)
            pw.elo_d.append(ms)
            pw.elo_v.append(pw.elo_rd)
            pl.elo_d.append(ms)
            pl.elo_v.append(pl.elo_rd)

            if sf in SURFACES:
                dw_s = (
                    pw.surf_delta[sf] * (2.0 ** (-(ms - pw.surf_delta_t[sf]) / SURF_DELTA_HL))
                    if sf in pw.surf_delta
                    else 0.0
                )
                dl_s = (
                    pl.surf_delta[sf] * (2.0 ** (-(ms - pl.surf_delta_t[sf]) / SURF_DELTA_HL))
                    if sf in pl.surf_delta
                    else 0.0
                )
                es_w = 1.0 / (1.0 + 10.0 ** (((rl + dl_s) - (rw + dw_s)) / 400.0))
                ds_ = K_SURF_DELTA * tw * (1.0 - es_w)
                pw.surf_delta[sf] = dw_s + ds_
                pl.surf_delta[sf] = dl_s - ds_
                pw.surf_delta_t[sf] = ms
                pl.surf_delta_t[sf] = ms

            tw_tb, tl_tb = tbw[k], tbl[k]
            tot_tb = tw_tb + tl_tb
            if tot_tb > 0:
                for p_, w_c in ((pw, tw_tb), (pl, tl_tb)):
                    f_tb = 2.0 ** (-(ms - p_.tb_t) / (2.0 * 365.25))
                    p_.tb_w = p_.tb_w * f_tb + w_c
                    p_.tb_n = p_.tb_n * f_tb + tot_tb
                    p_.tb_t = ms

        if anat_ok[k]:
            a_sv, a_1i, a_1w, a_2w = wsv[k], w_1in[k], w_1w[k], w_2w[k]
            a_ac, a_df, a_sp = w_ace[k], w_df[k], wsp[k]
            b_sv, b_1i, b_1w, b_2w = lsv[k], l_1in[k], l_1w[k], l_2w[k]
            b_ac, b_df, b_sp = l_ace[k], l_df[k], lsp[k]
            a_2p, b_2p = a_sv - a_1i, b_sv - b_1i
            sides = (
                (
                    pw,
                    a_sv,
                    a_1i,
                    a_1w,
                    a_2p,
                    a_2w,
                    a_ac,
                    a_df,
                    a_sp,
                    b_sv,
                    b_1i,
                    b_1i - b_1w,
                    b_2p,
                    b_2p - b_2w,
                    b_ac,
                    b_sv - b_sp,
                ),
                (
                    pl,
                    b_sv,
                    b_1i,
                    b_1w,
                    b_2p,
                    b_2w,
                    b_ac,
                    b_df,
                    b_sp,
                    a_sv,
                    a_1i,
                    a_1i - a_1w,
                    a_2p,
                    a_2p - a_2w,
                    a_ac,
                    a_sv - a_sp,
                ),
            )
            for (
                p_,
                svp_,
                s1i,
                s1w,
                s2p,
                s2w,
                sac,
                sdf,
                ssp,
                rtp_,
                r1i,
                r1w,
                r2p,
                r2w,
                rac,
                rsp,
            ) in sides:
                f = 2.0 ** (-(ms - p_.st_t) / HALF_LIFE)
                p_.sv_pt = p_.sv_pt * f + svp_
                p_.sv_1in = p_.sv_1in * f + s1i
                p_.sv_1w = p_.sv_1w * f + s1w
                p_.sv_2pt = p_.sv_2pt * f + s2p
                p_.sv_2w = p_.sv_2w * f + s2w
                p_.sv_ace = p_.sv_ace * f + sac
                p_.sv_df = p_.sv_df * f + sdf
                p_.sv_w = p_.sv_w * f + ssp
                p_.rt_pt = p_.rt_pt * f + rtp_
                p_.rt_1in = p_.rt_1in * f + r1i
                p_.rt_1w = p_.rt_1w * f + r1w
                p_.rt_2pt = p_.rt_2pt * f + r2p
                p_.rt_2w = p_.rt_2w * f + r2w
                p_.rt_ace = p_.rt_ace * f + rac
                p_.rt_w = p_.rt_w * f + rsp
                p_.st_t = ms
                if sf in SURFACES:
                    ss = p_.s_sv.get(sf)
                    if ss is None:
                        p_.s_sv[sf] = [ssp, svp_, rsp, rtp_, float(ms)]
                    else:
                        fs = 2.0 ** (-(ms - ss[4]) / HALF_LIFE)
                        ss[0] = ss[0] * fs + ssp
                        ss[1] = ss[1] * fs + svp_
                        ss[2] = ss[2] * fs + rsp
                        ss[3] = ss[3] * fs + rtp_
                        ss[4] = float(ms)
            g_svpt += a_sv + b_sv
            g_1in += a_1i + b_1i
            g_1w += a_1w + b_1w
            g_2pt += a_2p + b_2p
            g_2w += a_2w + b_2w
            g_ace += a_ac + b_ac
            g_df += a_df + b_df
            g_svw += a_sp + b_sp
        elif stats_ok[k] and sf in SURFACES:
            a_sv, a_sp, b_sv, b_sp = wsv[k], wsp[k], lsv[k], lsp[k]
            for p_, svp_, ssp, rtp_, rsp in (
                (pw, a_sv, a_sp, b_sv, b_sv - b_sp),
                (pl, b_sv, b_sp, a_sv, a_sv - a_sp),
            ):
                ss = p_.s_sv.get(sf)
                if ss is None:
                    p_.s_sv[sf] = [ssp, svp_, rsp, rtp_, float(ms)]
                else:
                    fs = 2.0 ** (-(ms - ss[4]) / HALF_LIFE)
                    ss[0] = ss[0] * fs + ssp
                    ss[1] = ss[1] * fs + svp_
                    ss[2] = ss[2] * fs + rsp
                    ss[3] = ss[3] * fs + rtp_
                    ss[4] = float(ms)

        if bp_ok[k]:
            a_bs, a_bf, b_bs, b_bf = w_bps[k], w_bpf[k], l_bps[k], l_bpf[k]
            for p_, bs, bf, bcw, bcf in (
                (pw, a_bs, a_bf, b_bf - b_bs, b_bf),
                (pl, b_bs, b_bf, a_bf - a_bs, a_bf),
            ):
                fbp = 2.0 ** (-(ms - p_.bp_t) / HALF_LIFE)
                p_.bp_s = p_.bp_s * fbp + bs
                p_.bp_f = p_.bp_f * fbp + bf
                p_.bpc_w = p_.bpc_w * fbp + bcw
                p_.bpc_f = p_.bpc_f * fbp + bcf
                p_.bp_t = ms
            g_bps += a_bs + b_bs
            g_bpf += a_bf + b_bf

    cb_sum_out = np.empty(n_keep, dtype=np.float64)
    i = rel = out_i = 0
    while i < n:
        dd = days[i]
        while rel < i and days[rel] <= dd - LAG_DAYS:
            release_ac(rel)
            rel += 1
        g_avgs = (
            g_1in / g_svpt if g_svpt > 0.0 else 0.61,
            g_1w / g_1in if g_1in > 0.0 else 0.72,
            g_2w / g_2pt if g_2pt > 0.0 else 0.50,
            g_ace / g_svpt if g_svpt > 0.0 else 0.08,
            g_df / g_svpt if g_svpt > 0.0 else 0.04,
            g_svw / g_svpt if g_svpt > 0.0 else 0.62,
            g_bps / g_bpf if g_bpf > 0.0 else 0.60,
        )
        j = i
        while j < n and days[j] == dd:
            j += 1
        for k in range(i, j):
            if is_team[k]:
                continue
            va, vc_a, cba = side_ac(get(pa[k], k), dd, months[k], surfaces[k], g_avgs)
            vb, vc_b, cbb = side_ac(get(pb[k], k), dd, months[k], surfaces[k], g_avgs)
            fa_a[out_i] = va
            fb_a[out_i] = vb
            fa_c[out_i] = vc_a
            fb_c[out_i] = vc_b
            cb_sum_out[out_i] = cba + cbb
            out_i += 1
        i = j

    s_a = fa_a - fb_a
    c_a = np.column_stack(
        [
            np.maximum(fa_a[:, 8], fb_a[:, 8]),
            np.minimum(fa_a[:, 8], fb_a[:, 8]),
            fa_a[:, 10] + fb_a[:, 10],
            cb_sum_out,
            0.5 * (fa_a[:, 1] + fb_a[:, 1]),
        ]
    )

    s_c = fa_c - fb_c
    c_c = np.column_stack(
        [
            np.maximum(fa_c[:, 13], fb_c[:, 13]),
            np.maximum(fa_c[:, 14], fb_c[:, 14]),
            fa_c[:, 3] + fb_c[:, 3],
        ]
    )

    fk_all, _ = kalman_v2.run_filter_v2(
        day=days,
        month=months,
        player_a=pa,
        player_b=pb,
        winner=winners,
        loser=losers,
        tiers=tiers,
        surfaces=surfaces,
        indoor=arr["indoor"],
        venue_code=arr["vcode"],
        is_team=is_team,
        played=played,
        stats_ok=stats_ok,
        winner_serve_points=wsv,
        winner_serve_won=wsp,
        loser_serve_points=lsv,
        loser_serve_won=lsp,
        settings=settings,
        score_window=None,
        emit_features=True,
    )
    assert fk_all is not None
    fk = fk_all[keep]
    bo_keep = np.asarray(arr["bo"], dtype=np.float64)[keep]
    pa_pt = 1.0 / (1.0 + np.exp(-fk[:, 10]))
    pb_pt = 1.0 / (1.0 + np.exp(-fk[:, 11]))
    logit_raw = pointmodel.match_logit(pa_pt, pb_pt, bo_keep)
    logit_att = kalman_v2.gh5_match_logit(
        fk[:, 10], fk[:, 11], fk[:, 12], fk[:, 13], settings.sigma_m2, bo_keep
    )

    s_b = np.column_stack(
        [
            fk[:, 0] - fk[:, 2],
            fk[:, 1] - fk[:, 3],
            fk[:, 4] - fk[:, 6],
            fk[:, 5] - fk[:, 7],
            (fk[:, 0] + fk[:, 4]) - (fk[:, 2] + fk[:, 6]),
            (fk[:, 1] + fk[:, 5]) - (fk[:, 3] + fk[:, 7]),
            fk[:, 10] - fk[:, 11],
            logit_raw,
            logit_att,
            fk[:, 8] - fk[:, 9],
            logit_att - s_a[:, 0],
        ]
    )
    c_b = np.column_stack(
        [
            fk[:, 8] + fk[:, 9],
            np.maximum(fk[:, 8], fk[:, 9]),
            fk[:, 14],
            fk[:, 15],
        ]
    )

    signed = np.hstack([s_a, s_b, s_c])
    context = np.hstack([c_a, c_b, c_c])
    signed_names = P2A_SIGNED_NAMES + P2B_SIGNED_NAMES + P2C_SIGNED_NAMES
    context_names = P2A_CONTEXT_NAMES + P2B_CONTEXT_NAMES + P2C_CONTEXT_NAMES
    return signed, context, signed_names, context_names


def build_tour_lr_matrix(
    signed: np.ndarray,
    signed_cols: Sequence[str],
    context: np.ndarray,
    context_cols: Sequence[str],
) -> np.ndarray:
    """Build the collinear-pruned, exact-antisymmetric feature matrix for Tour-LR.

    Drops :data:`PRUNE_SIGNED` and appends 8 signed-times-context interaction terms
    (every term negates identically under an ``a <-> b`` swap).
    """
    keep_s = [i for i, col in enumerate(signed_cols) if col not in PRUNE_SIGNED]
    kept_names = [signed_cols[i] for i in keep_s]
    sig = np.nan_to_num(np.asarray(signed[:, keep_s], dtype=np.float64), nan=0.0)
    ctx = np.nan_to_num(np.asarray(context, dtype=np.float64), nan=0.0)
    s_pos = {name: idx for idx, name in enumerate(kept_names)}
    c_pos = {name: idx for idx, name in enumerate(context_cols)}

    k2_att = sig[:, s_pos["p2b_k2_match_logit_att"]]
    elo_s = sig[:, s_pos["p2a_shrunk_surf_elo_logit"]]
    ds_te = sig[:, s_pos["p2a_te_days_since_diff"]]
    k2_pt = sig[:, s_pos["p2b_k2_point_logit_diff"]]

    interactions = np.column_stack(
        [
            k2_att * (ctx[:, c_pos["best_of"]] == 5.0),
            k2_att * ctx[:, c_pos["surface_grass"]],
            k2_att * ctx[:, c_pos["surface_clay"]],
            k2_att * ctx[:, c_pos["p2b_k2_var_sum"]],
            elo_s * ctx[:, c_pos["surface_grass"]],
            elo_s * ctx[:, c_pos["surface_clay"]],
            ds_te * ctx[:, c_pos["is_offseason"]],
            k2_pt * ctx[:, c_pos["p2b_k2_mu_eff"]],
        ]
    )
    return np.hstack([sig, interactions])
