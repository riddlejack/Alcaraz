"""Alcaraz 4.0 strictly D-2 feature blocks (Home IOC, MOV Elo, 5-Surf Indoor Elo, Kalman V2.5).

Emits 18 orientation-antisymmetric signed features and 3 orientation-invariant context features
on top of the unified V3 all-tier feature table:

- **Block P4-A (Static pre-match home advantage):** 100%-audited tournament host IOC lookup
  (handling year-specific Tour Finals and NextGen Finals hosts), producing ``p4a_is_home_diff``,
  ``p4a_home_wc_diff``, ``p4a_home_q_diff``, and ``p4a_any_home``.
- **Block P4-B (Continuous MOV Elo, 5-surface coupled Elo, workload, and Kalman V2.5):**
  - Points-share and games-share margin-of-victory Elos updated strictly on completed matches
    (so retirements never distort margin estimates).
  - 5-surface coupled Elo (``elo + surf_delta + indoor_hard_delta``) with a correlated
    Clay-to-Grass prior (``-0.35 * clay_delta / (1 + n_grass / 8)``).
  - 14-day same-surface match count and year-to-date match/minute workload.
  - Kalman V2.5 5x5 Gauss-Hermite attenuated match logit, point logit, player indoor serve/return
    offsets, correlated surface serve/return diffs, and ``k25 - k2`` delta.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from tennislab.alltier import kalman_v2, kalman_v25, table

LAG_DAYS = table.LAG_DAYS
SURFACES = table.SURFACES
TIER_WEIGHT = table.TIER_WEIGHT
NEWCOMER = table.NEWCOMER_ELO
LN10_400 = math.log(10.0) / 400.0
K_SURF_DELTA = 14.0
K_IND_DELTA = 10.0
SURF_DELTA_HL = 1095.0

P4_SIGNED_NAMES: tuple[str, ...] = (
    "p4a_is_home_diff",
    "p4a_home_wc_diff",
    "p4a_home_q_diff",
    "p4b_elo_pts_mov_logit",
    "p4b_elo_gms_mov_logit",
    "p4b_elo_5surf_logit",
    "p4b_elo_hi_spec_logit",
    "p4b_clay_spec_on_grass_diff",
    "p4b_surf_played_14d_diff",
    "p4b_ytd_matches_diff",
    "p4b_ytd_mins_diff",
    "p4b_k25_match_logit_att",
    "p4b_k25_point_logit_diff",
    "p4b_k25_ind_serve_diff",
    "p4b_k25_ind_return_diff",
    "p4b_k25_surf_serve_diff",
    "p4b_k25_surf_return_diff",
    "p4b_k25_vs_k2_diff",
)

P4_CONTEXT_NAMES: tuple[str, ...] = (
    "p4a_any_home",
    "p4a_indoor_filled",
    "p4b_ytd_mins_max",
)

# Audited static pre-match city/event -> 3-letter Sackmann IOC code map.
TOURNEY_HOST_IOC: dict[str, str] = {
    "Australian Open": "AUS",
    "Roland Garros": "FRA",
    "Wimbledon": "GBR",
    "US Open": "USA",
    "Us Open": "USA",
    "Indian Wells Masters": "USA",
    "Miami Masters": "USA",
    "Monte Carlo Masters": "MON",
    "Madrid Masters": "ESP",
    "Rome Masters": "ITA",
    "Canada Masters": "CAN",
    "Cincinnati Masters": "USA",
    "Shanghai Masters": "CHN",
    "Paris Masters": "FRA",
    "Hamburg Masters": "GER",
    "Stuttgart Masters": "GER",
    "Stockholm Masters": "SWE",
    "Essen Masters": "GER",
    "Barcelona": "ESP",
    "Madrid": "ESP",
    "Valencia": "ESP",
    "Mallorca": "ESP",
    "Marbella": "ESP",
    "Gijon": "ESP",
    "Zaragoza": "ESP",
    "Queen's Club": "GBR",
    "Eastbourne": "GBR",
    "Nottingham": "GBR",
    "London": "GBR",
    "Manchester": "GBR",
    "Bournemouth": "GBR",
    "Birmingham": "GBR",
    "Brighton": "GBR",
    "Washington": "USA",
    "Winston-Salem": "USA",
    "Delray Beach": "USA",
    "Atlanta": "USA",
    "Houston": "USA",
    "Newport": "USA",
    "Memphis": "USA",
    "Dallas": "USA",
    "New York": "USA",
    "San Jose": "USA",
    "Los Angeles": "USA",
    "Indianapolis": "USA",
    "New Haven": "USA",
    "Long Island": "USA",
    "Scottsdale": "USA",
    "Las Vegas": "USA",
    "San Diego": "USA",
    "Philadelphia": "USA",
    "Coral Springs": "USA",
    "Orlando": "USA",
    "Schenectady": "USA",
    "San Francisco": "USA",
    "Tampa": "USA",
    "Charlotte": "USA",
    "Pinehurst": "USA",
    "Boston": "USA",
    "Chicago": "USA",
    "Oahu": "USA",
    "Marseille": "FRA",
    "Montpellier": "FRA",
    "Lyon": "FRA",
    "Metz": "FRA",
    "Nice": "FRA",
    "Toulouse": "FRA",
    "Bordeaux": "FRA",
    "Hamburg": "GER",
    "Halle": "GER",
    "Munich": "GER",
    "Stuttgart": "GER",
    "Stuttgart Outdoor": "GER",
    "Stuttgart Indoor": "GER",
    "Dusseldorf": "GER",
    "Cologne": "GER",
    "Cologne 1": "GER",
    "Cologne 2": "GER",
    "Berlin": "GER",
    "Grand Slam Cup": "GER",
    "Kitzbuhel": "AUT",
    "Vienna": "AUT",
    "St. Poelten": "AUT",
    "Poertschach": "AUT",
    "Rotterdam": "NED",
    "s Hertogenbosch": "NED",
    "Rosmalen": "NED",
    "Amsterdam": "NED",
    "Amersfoort": "NED",
    "Hilversum": "NED",
    "Basel": "SUI",
    "Gstaad": "SUI",
    "Geneva": "SUI",
    "Dubai": "UAE",
    "Doha": "QAT",
    "Tokyo": "JPN",
    "Tokyo Outdoor": "JPN",
    "Tokyo Indoor": "JPN",
    "Osaka": "JPN",
    "Beijing": "CHN",
    "Shanghai": "CHN",
    "Chengdu": "CHN",
    "Shenzhen": "CHN",
    "Zhuhai": "CHN",
    "Hangzhou": "CHN",
    "Hong Kong": "HKG",
    "Taipei": "TPE",
    "Stockholm": "SWE",
    "Bastad": "SWE",
    "Buenos Aires": "ARG",
    "Cordoba": "ARG",
    "Rio de Janeiro": "BRA",
    "Rio De Janeiro": "BRA",
    "ATP Rio de Janeiro": "BRA",
    "Sao Paulo": "BRA",
    "Costa Do Sauipe": "BRA",
    "Guaruja": "BRA",
    "Buzios": "BRA",
    "Brasilia": "BRA",
    "Maceio": "BRA",
    "Santiago": "CHI",
    "Vina del Mar": "CHI",
    "Acapulco": "MEX",
    "Los Cabos": "MEX",
    "Mexico City": "MEX",
    "Bogota": "COL",
    "Quito": "ECU",
    "Montevideo": "URU",
    "Bermuda": "BER",
    "Auckland": "NZL",
    "Wellington": "NZL",
    "Brisbane": "AUS",
    "Adelaide": "AUS",
    "Adelaide 1": "AUS",
    "Adelaide 2": "AUS",
    "Sydney": "AUS",
    "Sydney Outdoor": "AUS",
    "Sydney Indoor": "AUS",
    "Melbourne": "AUS",
    "Great Ocean Road Open": "AUS",
    "Murray River Open": "AUS",
    "United Cup": "AUS",
    "Umag": "CRO",
    "Zagreb": "CRO",
    "Split": "CRO",
    "Belgrade": "SRB",
    "Belgrade 2": "SRB",
    "Banja Luka": "BIH",
    "Bucharest": "ROU",
    "Sofia": "BUL",
    "Budapest": "HUN",
    "Moscow": "RUS",
    "St. Petersburg": "RUS",
    "St Petersburg": "RUS",
    "Astana": "KAZ",
    "Nur-Sultan": "KAZ",
    "Almaty": "KAZ",
    "Tashkent": "UZB",
    "Estoril": "POR",
    "Oporto": "POR",
    "Antwerp": "BEL",
    "Brussels": "BEL",
    "Casablanca": "MAR",
    "Marrakech": "MAR",
    "Chennai": "IND",
    "Pune": "IND",
    "Mumbai": "IND",
    "New Delhi": "IND",
    "Milan": "ITA",
    "Palermo": "ITA",
    "Florence": "ITA",
    "Bologna": "ITA",
    "Genova": "ITA",
    "Bolzano": "ITA",
    "Merano": "ITA",
    "Sardinia": "ITA",
    "Cagliari": "ITA",
    "Parma": "ITA",
    "Naples": "ITA",
    "San Marino": "SMR",
    "Copenhagen": "DEN",
    "Prague": "CZE",
    "Ostrava": "CZE",
    "Sopot": "POL",
    "Warsaw": "POL",
    "Athens": "GRE",
    "Istanbul": "TUR",
    "Antalya": "TUR",
    "Tel Aviv": "ISR",
    "Bangkok": "THA",
    "Kuala Lumpur": "MAS",
    "Kuala Lumpur-1": "MAS",
    "Kuala Lumpur-2": "MAS",
    "Singapore": "SGP",
    "Seoul": "KOR",
    "Jakarta": "INA",
    "Ho Chi Minh City": "VIE",
    "Johannesburg": "RSA",
    "Durban": "RSA",
    "Sun City": "RSA",
    "Barcelona Olympics": "ESP",
    "Atlanta Olympics": "USA",
    "Sydney Olympics": "AUS",
    "Athens Olympics": "GRE",
    "Beijing Olympics": "CHN",
    "London Olympics": "GBR",
    "Rio Olympics": "BRA",
    "Tokyo Olympics": "JPN",
    "Paris Olympics": "FRA",
}


def resolve_host_ioc(tourney_name: str, season: int) -> str | None:
    """Strictly static pre-match tournament host IOC lookup (handling relocated year-end finals)."""
    nm = tourney_name.strip()
    if nm.endswith(" Q"):
        nm = nm[:-2].strip()
    if nm in ("Tour Finals", "Masters Cup"):
        if season <= 1999:
            return "GER"
        if season == 2000:
            return "POR"
        if season == 2001:
            return "AUS"
        if season == 2002:
            return "CHN"
        if season <= 2004:
            return "USA"
        if season <= 2008:
            return "CHN"
        if season <= 2020:
            return "GBR"
        return "ITA"
    if nm in ("NextGen Finals", "Next Gen Finals"):
        return "ITA" if season <= 2022 else "KSA"
    return TOURNEY_HOST_IOC.get(nm)


class _P4State:
    __slots__ = (
        "elo_5s",
        "surf_d",
        "surf_dt",
        "ind_d",
        "ind_dt",
        "elo_pts",
        "elo_gms",
        "surf_d_hist",
        "ytd_yr",
        "ytd_m",
        "ytd_mins",
    )

    def __init__(self, tier: str) -> None:
        init = NEWCOMER[tier]
        self.elo_5s = init
        self.surf_d: dict[str, float] = {}
        self.surf_dt: dict[str, int] = {}
        self.ind_d = 0.0
        self.ind_dt: int | None = None
        self.elo_pts = init
        self.elo_gms = init
        self.surf_d_hist: dict[str, list[int]] = {}
        self.ytd_yr = -1
        self.ytd_m = 0.0
        self.ytd_mins = 0.0


def compute_p4_blocks(
    arr: Mapping[str, Any],
    settings: kalman_v25.KalmanV25Settings | None = None,
    k2_att_ref: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, tuple[str, ...], tuple[str, ...]]:
    """Compute Alcaraz 4.0 signed (18) and context (3) features strictly under the D-2 barrier.

    Team-event rows (``is_team == True``) update player states under the exact same D-2 barrier
    and are omitted from the emitted arrays.
    """
    cfg = settings if settings is not None else kalman_v25.KalmanV25Settings.locked_2000_2010()
    days = arr["M"]
    months = arr["MO"]
    player_a = arr["A"]
    player_b = arr["B"]
    winner = arr["W"]
    loser = arr["L"]
    tiers = arr["tiers"]
    surf = arr["surf"]
    indoor = arr["indoor"]
    vcode = arr["vcode"]
    is_team = arr["is_team"]
    played = arr["played"]
    comp_or_ret = arr["comp_or_ret"]
    is_comp = arr["is_comp"]
    stats_ok = arr["stats_ok"]
    wsv, wsp, lsv, lsp = arr["wsv"], arr["wsp"], arr["lsv"], arr["lsp"]
    gw, gl, est_mins = arr["gw"], arr["gl"], arr["est_mins"]
    seasons = arr["season"]
    host_ioc = arr["host_ioc"]
    a_ioc, b_ioc = arr["a_ioc"], arr["b_ioc"]
    a_ent, b_ent = arr["a_ent"], arr["b_ent"]

    n = len(days)
    keep = np.array([not tm for tm in is_team], dtype=bool)
    n_keep = int(keep.sum())

    players: dict[int, _P4State] = {}
    bl = bisect.bisect_left
    exp_ = math.exp

    def get(pid: int, idx: int) -> _P4State:
        st = players.get(pid)
        if st is None:
            st = _P4State(tiers[idx])
            players[pid] = st
        return st

    def surf_delta_decayed(st: _P4State, sf: str, dd: int) -> float:
        if sf in st.surf_d:
            return st.surf_d[sf] * (2.0 ** (-(dd - st.surf_dt[sf]) / SURF_DELTA_HL))
        return 0.0

    def ind_delta_decayed(st: _P4State, dd: int) -> float:
        if st.ind_dt is not None:
            return st.ind_d * (2.0 ** (-(dd - st.ind_dt) / SURF_DELTA_HL))
        return 0.0

    def grass_prior_delta(st: _P4State, dd: int) -> float:
        gd = surf_delta_decayed(st, "Grass", dd)
        cd = surf_delta_decayed(st, "Clay", dd)
        ng = len(st.surf_d_hist.get("Grass", ()))
        w_prior = 1.0 / (1.0 + ng / 8.0)
        return gd - 0.35 * w_prior * cd

    fa = np.empty((n_keep, 11), dtype=np.float64)
    fb = np.empty((n_keep, 11), dtype=np.float64)
    ctx = np.empty((n_keep, 3), dtype=np.float64)

    def side_vals(
        st: _P4State, dd: int, yr: int, sf: str, ind_f: int, is_home: bool, ent: str
    ) -> tuple[float, ...]:
        e5 = st.elo_5s
        if sf == "Grass":
            sd = grass_prior_delta(st, dd)
        elif sf in SURFACES:
            sd = surf_delta_decayed(st, sf, dd)
        else:
            sd = 0.0
        id_ = ind_delta_decayed(st, dd) if (sf == "Hard" and ind_f == 1) else 0.0
        elo_5s_eff = (e5 + sd + id_) * LN10_400
        hi_spec = id_ * LN10_400
        clay_on_grass = (surf_delta_decayed(st, "Clay", dd) * LN10_400) if sf == "Grass" else 0.0

        sh = st.surf_d_hist.get(sf)
        sf14 = float(len(sh) - bl(sh, dd - 14)) if sh else 0.0
        ytd_m = st.ytd_m if st.ytd_yr == yr else 0.0
        ytd_min = st.ytd_mins if st.ytd_yr == yr else 0.0

        h_f = 1.0 if is_home else 0.0
        h_wc = h_f if ent == "WC" else 0.0
        h_q = h_f if ent in ("Q", "LL") else 0.0
        return (
            h_f,
            h_wc,
            h_q,
            st.elo_pts * LN10_400,
            st.elo_gms * LN10_400,
            elo_5s_eff,
            hi_spec,
            clay_on_grass,
            sf14,
            ytd_m,
            ytd_min,
        )

    def release(k: int) -> None:
        ms = days[k]
        yr = seasons[k]
        sf = surf[k]
        ind_f = int(indoor[k])
        pw = get(winner[k], k)
        pl = get(loser[k], k)

        if played[k]:
            em = est_mins[k]
            for st in (pw, pl):
                if sf in SURFACES:
                    st.surf_d_hist.setdefault(sf, []).append(ms)
                if st.ytd_yr != yr:
                    st.ytd_yr = yr
                    st.ytd_m = 0.0
                    st.ytd_mins = 0.0
                st.ytd_m += 1.0
                st.ytd_mins += em

        if comp_or_ret[k]:
            tw = TIER_WEIGHT[tiers[k]]
            rw, rl = pw.elo_5s, pl.elo_5s
            ew = 1.0 / (1.0 + 10.0 ** ((rl - rw) / 400.0))
            dlt = 32.0 * tw * (1.0 - ew)
            pw.elo_5s = rw + dlt
            pl.elo_5s = rl - dlt

            if sf in SURFACES:
                dw_s = surf_delta_decayed(pw, sf, ms)
                dl_s = surf_delta_decayed(pl, sf, ms)
                dw_i = ind_delta_decayed(pw, ms) if (sf == "Hard" and ind_f == 1) else 0.0
                dl_i = ind_delta_decayed(pl, ms) if (sf == "Hard" and ind_f == 1) else 0.0
                es_w = 1.0 / (1.0 + 10.0 ** (((rl + dl_s + dl_i) - (rw + dw_s + dw_i)) / 400.0))
                ds_ = K_SURF_DELTA * tw * (1.0 - es_w)
                pw.surf_d[sf] = dw_s + ds_
                pw.surf_dt[sf] = ms
                pl.surf_d[sf] = dl_s - ds_
                pl.surf_dt[sf] = ms
                if sf == "Hard" and ind_f == 1:
                    di_ = K_IND_DELTA * tw * (1.0 - es_w)
                    pw.ind_d = dw_i + di_
                    pw.ind_dt = ms
                    pl.ind_d = dl_i - di_
                    pl.ind_dt = ms

        if is_comp[k]:
            tw = TIER_WEIGHT[tiers[k]]
            tot_g = gw[k] + gl[k]
            if tot_g >= 4.0:
                y_g = gw[k] / tot_g
                eg = 1.0 / (1.0 + exp_(-0.50 * (pw.elo_gms - pl.elo_gms) * LN10_400))
                dg = 48.0 * tw * (y_g - eg)
                pw.elo_gms += dg
                pl.elo_gms -= dg
            if stats_ok[k]:
                tot_p = wsv[k] + lsv[k]
                if tot_p >= 20.0:
                    w_pts_won = wsp[k] + (lsv[k] - lsp[k])
                    y_p = w_pts_won / tot_p
                    ep = 1.0 / (1.0 + exp_(-0.25 * (pw.elo_pts - pl.elo_pts) * LN10_400))
                    dp = 96.0 * tw * (y_p - ep)
                    pw.elo_pts += dp
                    pl.elo_pts -= dp
            elif tot_g >= 4.0:
                y_g = gw[k] / tot_g
                ep = 1.0 / (1.0 + exp_(-0.50 * (pw.elo_pts - pl.elo_pts) * LN10_400))
                dp = 36.0 * tw * (y_g - ep)
                pw.elo_pts += dp
                pl.elo_pts -= dp

    i = 0
    rel = 0
    out_i = 0
    while i < n:
        dd = days[i]
        while rel < i and days[rel] <= dd - LAG_DAYS:
            release(rel)
            rel += 1
        j = i
        while j < n and days[j] == dd:
            j += 1
        for k in range(i, j):
            if is_team[k]:
                continue
            hioc = host_ioc[k]
            ha = hioc is not None and a_ioc[k] == hioc
            hb = hioc is not None and b_ioc[k] == hioc
            va = side_vals(
                get(player_a[k], k), dd, seasons[k], surf[k], int(indoor[k]), ha, a_ent[k]
            )
            vb = side_vals(
                get(player_b[k], k), dd, seasons[k], surf[k], int(indoor[k]), hb, b_ent[k]
            )
            fa[out_i] = va
            fb[out_i] = vb
            ctx[out_i] = (
                1.0 if (ha or hb) else 0.0,
                1.0 if int(indoor[k]) == 1 else 0.0,
                max(va[10], vb[10]),
            )
            out_i += 1
        i = j

    fk_all, _ = kalman_v25.run_filter_v25(
        day=days,
        month=months,
        player_a=player_a,
        player_b=player_b,
        winner=winner,
        loser=loser,
        tiers=tiers,
        surfaces=surf,
        indoor=indoor,
        venue_code=vcode,
        is_team=is_team,
        played=played,
        stats_ok=stats_ok,
        winner_serve_points=wsv,
        winner_serve_won=wsp,
        loser_serve_points=lsv,
        loser_serve_won=lsp,
        settings=cfg,
        score_window=None,
        emit_features=True,
    )
    assert fk_all is not None
    fk = fk_all[keep]
    bo_keep = np.asarray(arr["bo"], dtype=np.float64)[keep]
    logit_att = kalman_v2.gh5_match_logit(
        fk[:, 10], fk[:, 11], fk[:, 12], fk[:, 13], cfg.sigma_m2, bo_keep
    )
    k2_diff = (logit_att - k2_att_ref) if k2_att_ref is not None else np.zeros(n_keep)

    signed = np.hstack(
        [
            fa - fb,
            np.column_stack(
                [
                    logit_att,
                    fk[:, 10] - fk[:, 11],
                    fk[:, 16],
                    fk[:, 17],
                    fk[:, 4] - fk[:, 6],
                    fk[:, 5] - fk[:, 7],
                    k2_diff,
                ]
            ),
        ]
    )
    return signed, ctx, P4_SIGNED_NAMES, P4_CONTEXT_NAMES
