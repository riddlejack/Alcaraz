"""Player summaries for the public V5 bundle: no match rows, no head-to-head, no match dates.

The running state that ``train-v5`` and ``update-v5`` write keeps short per-match lists (last 25
results, match days, minutes, ratings after each match) and a head-to-head table. Those are match
records, so they are never published. This module writes flat tables of totals, averages, ratings
and counts instead, and turns such a file back into the in-memory layout when a bundle is loaded.

Rules every published number follows:

* performance numbers (results, ratings, serve and return totals) appear only when at least
  ``min_matches`` matches of that player (on that surface, indoors, at that event) stand behind them;
* all running values are carried forward to the bundle cutoff, so no match date is stored; the last
  match is given only as whole weeks before the cutoff;
* counts and weeks idle say how much a player has played, never against whom or how it went.
  Columns ending in ``_any`` also count team events such as the Davis Cup;
* totals that overlap (all surfaces against each surface, last 25 against last 10, tour against
  Grand Slam) are made to differ by no match at all or by at least ``min_matches``, so taking one
  from another never leaves a single match. See ``_close_gaps``;
* a surface with one to four matches behind it says only that (``n`` is ``FEW``, no week);
* a player with fewer than ``SHORT_CAREER`` matches has one win rate, used for every split;
* numbers are rounded;
* no key names two players. The model gets "never met" for every pairing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from tennislab.alltier import table

STATE_SCHEMA = "v5-player-summary-1"
HAZARD_SCHEMA = "v5-completion-summary-1"
MIN_MATCHES = 5
FORM_WINDOW = 25
SHORT_CAREER = FORM_WINDOW + MIN_MATCHES
# Old matches fade from the serve totals. A total this small right after its newest match can be that
# one match, however many old ones it is said to rest on.
MIN_POINTS = 250
MIN_TIEBREAKS = 2.0
FEW = 3  # published in place of 1 to 4 matches on a surface
SLAM_CODES = ("520", "540", "560", "580")

_SERVE = "sv_pt sv_1in sv_1w sv_2pt sv_2w sv_ace sv_df sv_w rt_pt rt_1in rt_1w rt_2pt rt_2w rt_ace rt_w sv_df_pt"
PLAYER_COLS = tuple(
    (
        "weeks_idle comeback_matches comeback_layoff_weeks "
        "weeks_idle_any comeback_matches_any comeback_layoff_weeks_any n7_any n14_any n90_any "
        "n_tour n_challenger n_qualifying n_futures titles finals n_slam n_masters wins_top50 "
        "ytd_matches ytd_minutes_avg ytd_win_weight ytd_weight "
        "tour_w tour_n slam_w slam_n bo5_w bo5_n streak "
        "elo_start elo elo_tour elo_all elo_rd elo_points elo_games elo_core rd rd_all elo_rd_30d_ago "
        "n7 n14 n30 n90 minutes_avg "
        "win5 win10 win25 weight5 weight10 weight25 games10 games25 sets10 sets25 opp_elo10 n_form "
        "perf10 perf25 pts_91d pts_28d pts_last ret_90 ret_365 wo_90 wo_365 "
        "base_sv_w base_sv_n base_rt_w base_rt_n skill_s skill_r "
        f"{_SERVE} bp_s bp_f bpc_w bpc_f tb_w tb_n "
        "k25_s k25_r k25_vs k25_vr k2_s k2_r k2_vs k2_vr"
    ).split()
)
SURFACE_COLS = tuple(
    (
        "n n14 weeks_idle elo delta_core delta_all sv_w sv_n rt_w rt_n win20 weight20 "
        "k25_s k25_r k25_vs k25_vr k2_s k2_r k2_vs k2_vr"
    ).split()
)
INDOOR_COLS = ("delta_core", "k25_s", "k25_r", "k25_vs", "k25_vr")
EVENT_COLS = ("won", "played")
VENUE_COLS = ("k25_mean", "k25_var", "k2_mean", "k2_var")
HAZARD_COLS = tuple(
    (
        "weeks_idle comeback_matches n3 n7 n14 n30 sets_avg games_avg minutes_avg "
        "ret_30 ret_90 ret_180 ret_365 wo_30 started retired walkovers"
    ).split()
)
_SYNTHETIC_EVENT = "-"  # marks expanded summary entries; never a real tournament id


def _r(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return float(f"{value:.{digits}g}")


def _weeks(day: int | None, cutoff: int) -> int | None:
    return None if day is None else max(0, cutoff - int(day)) // 7


def _avg(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if len(values) >= MIN_MATCHES else None


def _minutes(value: float | None) -> float | None:
    """Round to five minutes: two averages over nearly the same matches must not give one match."""
    return None if value is None else 5.0 * round(value / 5.0)


# ------------------------------------------------------------------ writing


def summarise_state(
    streams: Any, counts: Mapping[str, Mapping[Any, int]], *, min_matches: int = MIN_MATCHES
) -> dict[str, Any]:
    """Return the public summary of ``streams`` as of its cutoff day.

    ``counts`` holds, per player (and player/surface, player/event), how many matches fed each
    group of numbers; the running state itself does not record that for every group.
    """
    c = int(streams.cutoff_day)
    k = int(min_matches)

    def n_of(group: str, key: Any) -> int:
        return int(counts[group].get(key, 0))

    players: dict[str, list[Any]] = {}
    surfaces: dict[str, list[Any]] = {}
    indoor: dict[str, list[Any]] = {}
    events: dict[str, list[Any]] = {}
    for pid, b in streams.base.players.items():
        p2, p1, p4 = streams.p2ac.players.get(pid), streams.p1b.players.get(pid), None
        p4 = streams.p4.players.get(pid)
        if n_of("cr", pid) < k or p2 is None or p1 is None or p4 is None:
            continue
        row: dict[str, Any] = dict.fromkeys(PLAYER_COLS)
        days = b.dates
        row["weeks_idle"] = _weeks(days[-1] if days else None, c)
        row["weeks_idle_any"] = _weeks(p2.play_d[-1] if p2.play_d else None, c)
        for w in (7, 14, 90):
            row[f"n{w}_any"] = sum(1 for d in p2.play_d if d >= c + 1 - w)
        for tag, count, layoff in (
            ("", p1.cb_count, p1.cb_layoff_days),
            ("_any", p2.cb_count, p2.cb_layoff),
        ):
            if count <= 10:
                row[f"comeback_matches{tag}"] = int(count)
                row[f"comeback_layoff_weeks{tag}"] = round(layoff / 7.0)
        row["n_tour"], row["n_challenger"], row["n_qualifying"], row["n_futures"] = b.cnt
        row.update(
            titles=b.titles, finals=b.finals, n_slam=b.slam, n_masters=b.masters, wins_top50=b.top50
        )
        year = _year(c)
        n_ytd = n_of("ytd", pid)
        if p4.ytd_yr == year:
            row["ytd_matches"] = int(p4.ytd_m)
            if p4.ytd_m >= k:
                row["ytd_minutes_avg"] = _minutes(p4.ytd_mins / p4.ytd_m)
        if n_ytd >= k and year in p1.season:
            row["ytd_win_weight"], row["ytd_weight"] = (_r(v) for v in p1.season[year])
        if p1.tn >= k:
            row["tour_w"], row["tour_n"] = p1.tw, p1.tn
        if p1.gn >= k:
            row["slam_w"], row["slam_n"] = p1.gw, p1.gn
        if p1.b5n >= k:
            row["bo5_w"], row["bo5_n"] = p1.b5w, p1.b5n
        if abs(p1.streak) >= k:
            row["streak"] = int(p1.streak)
        row["elo_start"] = _r(b.init, 5)
        row["elo"] = _r(b.elo, 5)
        if n_of("tour", pid) >= k:
            row["elo_tour"] = _r(b.elo_t, 5)
        row["elo_all"], row["elo_rd"] = _r(p2.elo, 5), _r(p2.elo_rd, 5)
        row["elo_points"], row["elo_games"] = _r(p4.elo_pts, 5), _r(p4.elo_gms, 5)
        row["elo_core"] = _r(p4.elo_5s, 5)
        for name, st in (("rd", b), ("rd_all", p2)):
            grown = math.sqrt(st.rd * st.rd + table.RD_C2 * max(0, c - st.rd_t))
            row[name] = _r(min(table.RD_MAX, grown), 3)
        for w in (7, 14, 30, 90):
            row[f"n{w}"] = sum(1 for d in days if d >= c + 1 - w)
        if row["n30"] >= k:
            older = [v for d, v in zip(p2.elo_d, p2.elo_v, strict=True) if d <= c - 29]
            row["elo_rd_30d_ago"] = _r(older[-1], 5) if older else None
        row["minutes_avg"] = _minutes(
            _avg([m for d, m in zip(p2.play_d, p2.play_m, strict=True) if d >= c - 89])
        )
        _summarise_form(row, list(b.recent), list(p2.perf25), k)
        for name, back in (("pts_91d", 90), ("pts_28d", 27), ("pts_last", -1)):
            vals = [v for d, v in zip(b.pd, b.pv, strict=True) if d <= c - back]
            row[name] = _r(vals[-1]) if vals else None
        for name, src in (("ret", b.ret), ("wo", b.wo)):
            for w in (90, 365):
                row[f"{name}_{w}"] = sum(1 for d in src if d >= c + 1 - w)
        if n_of("st", pid) >= k and min(b.svp, b.rtp) >= MIN_POINTS:
            f = 2.0 ** (-max(0, c - b.sv_t) / table.HALF_LIFE_DAYS)
            for name, v in (("sv_w", b.svw), ("sv_n", b.svp), ("rt_w", b.rtw), ("rt_n", b.rtp)):
                row[f"base_{name}"] = _r(v * f)
        if n_of("st", pid) >= k:
            row["skill_s"], row["skill_r"] = _r(b.s), _r(b.r)
            for tag, ks in (("k25", streams.k25), ("k2", streams.k2)):
                if pid in ks.players:
                    for name, v in zip(("s", "r", "vs", "vr"), ks._pstate(pid, c), strict=True):
                        row[f"{tag}_{name}"] = _r(v)
        hl = _half_life()
        if n_of("an", pid) >= k and row["base_sv_n"] and min(p2.sv_pt, p2.rt_pt) >= MIN_POINTS:
            f = 2.0 ** (-max(0, c - p2.st_t) / hl)
            for name in _SERVE.split():
                row[name] = _r(getattr(p2, name) * f)
        if n_of("bp", pid) >= k and row["base_sv_n"]:
            f = 2.0 ** (-max(0, c - p2.bp_t) / hl)
            for name in ("bp_s", "bp_f", "bpc_w", "bpc_f"):
                row[name] = _r(getattr(p2, name) * f)
        if n_of("tb", pid) >= k and p2.tb_n >= MIN_TIEBREAKS:
            f = 2.0 ** (-max(0, c - p2.tb_t) / (2.0 * 365.25))
            row["tb_w"], row["tb_n"] = _r(p2.tb_w * f), _r(p2.tb_n * f)
        srows = {}
        for sf in ("Hard", "Clay", "Grass", "Carpet"):
            srow = _summarise_surface(streams, pid, sf, c, n_of, k)
            if srow is not None:
                srows[sf] = srow
        evs = {code: [int(w), int(n)] for code, (w, n) in p1.ev.items() if n >= k}
        _close_gaps(row, srows, evs, n_of("cr", pid), n_ytd, k)
        players[str(pid)] = [row[name] for name in PLAYER_COLS]
        surfaces.update({f"{pid}|{sf}": [s[n] for n in SURFACE_COLS] for sf, s in srows.items()})
        events.update({f"{pid}|{code}": v for code, v in evs.items()})
        if n_of("cr_ind", pid) >= k:
            irow = [_r(streams.p4._id(p4, c)), None, None, None, None]
            if n_of("st_ind", pid) >= k and pid in streams.k25.ind_dev:
                irow[1:] = [_r(v) for v in streams.k25._istate(pid, "Hard", 1, c)]
            indoor[str(pid)] = irow

    venues = {
        code: [_r(v) for v in (*streams.k25._vstate(code, c), *streams.k2._vstate(code, c))]
        for code in streams.k25.venues
        if n_of("st_ven", code) >= k
    }
    p2s, bs = streams.p2ac, streams.base
    return {
        "schema": STATE_SCHEMA,
        "cutoff_day": c,
        "min_matches": k,
        "note": "One row per player (or player and surface, player and event). No match rows.",
        "columns": {
            "players": list(PLAYER_COLS),
            "surfaces": list(SURFACE_COLS),
            "indoor": list(INDOOR_COLS),
            "events": list(EVENT_COLS),
            "venues": list(VENUE_COLS),
        },
        "players": players,
        "surfaces": surfaces,
        "indoor": indoor,
        "events": events,
        "venues": venues,
        "tour_averages": {
            "k25_mu": {f"{g}|{s}": _r(v, 6) for (g, s), v in streams.k25.mu.items()},
            "k2_mu": {f"{g}|{s}": _r(v, 6) for (g, s), v in streams.k2.mu.items()},
            "serve_shares": [
                _r(v, 6)
                for v in (
                    p2s.g_1in / p2s.g_svpt,
                    p2s.g_1w / p2s.g_svpt,
                    p2s.g_2pt / p2s.g_svpt,
                    p2s.g_2w / p2s.g_svpt,
                    p2s.g_ace / p2s.g_svpt,
                    p2s.g_df / p2s.g_df_pt,
                    p2s.g_svw / p2s.g_svpt,
                    p2s.g_bps / p2s.g_bpf,
                )
            ]
            if p2s.g_svpt > 0 and p2s.g_df_pt > 0 and p2s.g_bpf > 0
            else None,
            "serve_won_share": _r(bs.pool_svw / bs.pool_svp, 6) if bs.pool_svp > 0 else None,
            "serve_mu": _r(bs.pool_mu, 6),
        },
        "venue_by_name": {key: list(v) for key, v in streams.venue_by_name.items()},
    }


def _close_gaps(
    row: dict[str, Any],
    surfaces: Mapping[str, dict[str, Any]],
    events: Mapping[str, list[int]],
    n_matches: int,
    n_year: int,
    k: int,
) -> None:
    """Make overlapping totals of one player differ by no match or by at least ``k`` matches.

    Without this, "all surfaces" less the published surfaces is often one match: its serve line,
    its week (``weeks_idle`` of that surface) and its result could be read off.
    """
    # Serve and return points: one total, the sum of the published surfaces.
    shown = [s for s in surfaces.values() if s["sv_n"] is not None]
    if row["base_sv_n"]:
        for side in ("sv", "rt"):
            won, n = (
                sum(s[f"{side}_{x}"] for s in shown) if shown else row[f"base_{side}_{x}"]
                for x in ("w", "n")
            )
            row[f"base_{side}_w"], row[f"base_{side}_n"] = _r(won, 6), _r(n, 6)
            if not row[f"{side}_pt"] or not row[f"{side}_w"]:
                continue
            f, fw = n / row[f"{side}_pt"], won / row[f"{side}_w"]
            for name, scale in (("1in", f), ("2pt", f), ("ace", f), ("1w", fw), ("2w", fw)):
                row[f"{side}_{name}"] = _r(row[f"{side}_{name}"] * scale)
            row[f"{side}_pt"], row[f"{side}_w"] = _r(n, 6), _r(won, 6)
            if side == "sv" and row["sv_df_pt"]:
                row["sv_df"], row["sv_df_pt"] = _r(row["sv_df"] / row["sv_df_pt"] * n), _r(n, 6)
    # Win counts: Grand Slam events inside Grand Slams inside best of five inside tour.
    slam_ev = [v for code, v in events.items() if code in SLAM_CODES]
    other_ev = [v for code, v in events.items() if code not in SLAM_CODES]

    def total(parts: Sequence[Sequence[int]]) -> list[int]:
        return [sum(p[0] for p in parts), sum(p[1] for p in parts)]

    def fit(whole: list[int], *parts: list[int]) -> list[int]:
        for part in sorted((p for p in parts if p[1] >= k), key=lambda p: -p[1]):
            if abs(whole[1] - part[1]) < k:
                return part
        return whole

    tour, slam, bo5 = (
        [int(_num(row[f"{n}_w"])), int(_num(row[f"{n}_n"]))] for n in ("tour", "slam", "bo5")
    )
    if slam[1]:
        slam = fit(slam, total(slam_ev))
    if bo5[1]:
        bo5 = fit(bo5, slam)
    if tour[1]:
        inner = total([slam, *other_ev]) if slam[1] else total([*slam_ev, *other_ev])
        tour = fit(tour, inner, slam)
        if bo5[1] and 0 < abs(tour[1] - bo5[1]) < k:
            bo5 = slam if slam[1] else tour
    for name, v in (("tour", tour), ("slam", slam), ("bo5", bo5)):
        if v[1]:
            row[f"{name}_w"], row[f"{name}_n"] = v
    # This season: below 30 matches, the win rate of the closest form window stands in.
    n = int(_num(row["n_form"]))
    if row["ytd_weight"] is not None and n:
        if n_year < SHORT_CAREER:
            w = min((5, 10, 25), key=lambda size: abs(size - n_year))
            row["ytd_win_weight"] = _r(row["ytd_weight"] * row[f"win{w}"])
    if n_matches < SHORT_CAREER and n:
        rate = row["win25"]
        for name in ("tour", "slam", "bo5"):
            if row[f"{name}_n"]:
                row[f"{name}_w"] = round(rate * row[f"{name}_n"])
        if row["ytd_weight"] is not None:
            row["ytd_win_weight"] = _r(row["ytd_weight"] * rate)
        for s in surfaces.values():
            if s["win20"] is not None:
                s["win20"] = rate
        for v in events.values():
            v[0] = round(rate * v[1])


def _summarise_form(row: dict[str, Any], recent: list[Any], perf: list[float], k: int) -> None:
    # The windows of 5, 10 and 25 matches must differ by at least five matches.
    if 10 < len(recent) < 15:
        recent = recent[-10:]
    if 10 < len(perf) < 15:
        perf = perf[-10:]
    n = len(recent)
    if n >= k:
        row["n_form"] = n
        for w in (5, 10, 25):
            part = recent if n < 10 else recent[-w:]
            weight = sum(e[1] for e in part)
            row[f"weight{w}"] = _r(weight / len(part))
            row[f"win{w}"] = _r(sum(e[0] * e[1] for e in part) / weight)
            if w > 5:
                games, sets = sum(e[3] for e in part), sum(e[5] for e in part)
                row[f"games{w}"] = _r(sum(e[2] for e in part) / games) if games else None
                row[f"sets{w}"] = _r(sum(e[4] for e in part) / sets) if sets else None
        row["opp_elo10"] = _r(sum(e[6] for e in recent[-10:]) / len(recent[-10:]))
    if len(perf) >= k:
        row["perf10"] = _r(sum(perf[-10:]) / len(perf[-10:]))
        row["perf25"] = _r(sum(perf) / len(perf))


def _summarise_surface(
    streams: Any, pid: int, sf: str, c: int, n_of: Any, k: int
) -> dict[str, Any] | None:
    b, p2 = streams.base.players[pid], streams.p2ac.players[pid]
    p1, p4 = streams.p1b.players[pid], streams.p4.players[pid]
    row: dict[str, Any] = dict.fromkeys(SURFACE_COLS)
    row["n"] = int(p1.surf_n.get(sf, 0))
    if not row["n"]:
        return None
    if min(row["n"], n_of("cr_sf", (pid, sf))) < k:
        # One match on a surface plus its week would be a match row: say only "a few matches".
        row["n"], row["n14"] = FEW, 0
        return row
    row["n14"] = sum(1 for d in p4.surf_d_hist.get(sf, ()) if d >= c - 13)
    row["weeks_idle"] = _weeks(p1.surf_last.get(sf), c)
    row["elo"] = _r(b.elo_s.get(sf), 5)
    row["delta_core"] = _r(streams.p4._sd(p4, sf, c))
    if sf in p2.surf_delta:
        from tennislab.alltier import features_v3

        decay = 2.0 ** (-max(0, c - p2.surf_delta_t[sf]) / features_v3.SURF_DELTA_HL)
        row["delta_all"] = _r(p2.surf_delta[sf] * decay)
    form = p1.surf20.get(sf)
    if form and len(form) >= k:
        weight = sum(x[1] for x in form)
        row["win20"] = _r(sum(x[0] * x[1] for x in form) / weight)
        row["weight20"] = _r(weight)
    if n_of("st_sf", (pid, sf)) >= k:
        ss = p2.s_sv.get(sf)
        if ss is not None and min(ss[1], ss[3]) >= MIN_POINTS:
            f = 2.0 ** (-max(0.0, float(c) - ss[4]) / _half_life())
            for name, v in zip(("sv_w", "sv_n", "rt_w", "rt_n"), ss[:4], strict=True):
                row[name] = _r(v * f)
        for tag, ks in (("k25", streams.k25), ("k2", streams.k2)):
            if (pid, sf) in ks.surf_dev:
                vals = ks._sstate_raw(pid, sf, c)
                for name, v in zip(("s", "r", "vs", "vr"), vals, strict=True):
                    row[f"{tag}_{name}"] = _r(v)
    return row


def summarise_hazard(hazard: Any, cutoff_day: int, *, min_matches: int = MIN_MATCHES) -> dict:
    """Return the public summary of the completion-risk state."""
    c, k = int(cutoff_day), int(min_matches)
    players: dict[str, list[Any]] = {}
    for pid, st in sorted(hazard._states.items()):
        if st.career_started < k or st.last_played_rec is None:
            continue
        played = [r for r in st.recent if r[3] != table.WALKOVER]
        base = [r for r in played if r[0] >= c - 89]
        row = {
            "weeks_idle": _weeks(st.last_played_rec[0], c),
            "comeback_matches": int(st.cb_count) if st.cb_count <= 10 else None,
            "sets_avg": _r(_avg([r[7] for r in base]), 3),
            "games_avg": _r(_avg([r[8] for r in base]), 3),
            "minutes_avg": _minutes(_avg([r[6] for r in base])),
            "wo_30": sum(1 for r in st.recent if r[5] and r[0] >= c - 29),
            "started": st.career_started,
            "retired": st.career_ret,
            "walkovers": st.career_wo,
        }
        for w in (3, 7, 14, 30):
            row[f"n{w}"] = sum(1 for r in played if r[0] >= c + 1 - w)
        for w in (30, 90, 180, 365):
            row[f"ret_{w}"] = sum(1 for r in played if r[4] and r[0] >= c + 1 - w)
        players[str(pid)] = [row[name] for name in HAZARD_COLS]
    return {
        "schema": HAZARD_SCHEMA,
        "cutoff_day": c,
        "min_matches": k,
        "note": "One row per player. No match rows.",
        "columns": {"players": list(HAZARD_COLS)},
        "players": players,
    }


def check_no_match_rows(data: Mapping[str, Any]) -> None:
    """Raise if a public summary holds anything but flat rows keyed by one player."""
    cutoff, columns = int(data["cutoff_day"]), data["columns"]
    for name, cols in columns.items():
        for key, row in data[name].items():
            pid, _, rest = key.partition("|")
            if name != "venues" and not pid.isdigit():
                raise ValueError(f"{name}: key {key!r} does not start with a player id")
            if name == "surfaces" and rest not in ("Hard", "Clay", "Grass", "Carpet"):
                raise ValueError(f"{name}: key {key!r} is not a player and a surface")
            if name in ("players", "indoor") and rest:
                raise ValueError(f"{name}: key {key!r} names more than a player")
            if len(row) != len(cols):
                raise ValueError(f"{name}: row {key!r} has {len(row)} values, not {len(cols)}")
            for col, value in zip(cols, row, strict=True):
                if value is not None and (
                    isinstance(value, bool) or not isinstance(value, int | float)
                ):
                    raise ValueError(f"{name}: {col} of {key!r} is not a plain number")
                if value is not None and abs(value - cutoff) < 3000 and value > 10_000:
                    raise ValueError(f"{name}: {col} of {key!r} looks like a date")
            if (
                name == "surfaces"
                and row[0] < data["min_matches"]
                and (row[0] != FEW or any(row[1:]))
            ):
                raise ValueError(f"{name}: {key!r} describes a few matches")
            if name == "events" and row[1] < data["min_matches"]:
                raise ValueError(f"{name}: {key!r} rests on {row[1]} matches")
    if data["schema"] == STATE_SCHEMA:
        _check_gaps(data)


def _check_gaps(data: Mapping[str, Any]) -> None:
    """Raise if one published total less another leaves fewer than ``min_matches`` matches."""
    k = int(data["min_matches"])
    surfaces: dict[str, list[dict[str, Any]]] = {}
    for key, vals in data["surfaces"].items():
        cols = data["columns"]["surfaces"]
        surfaces.setdefault(key.split("|")[0], []).append(dict(zip(cols, vals, strict=True)))
    events: dict[str, dict[bool, int]] = {}
    for key, (_, played) in data["events"].items():
        pid, code = key.split("|", 1)
        by_kind = events.setdefault(pid, {True: 0, False: 0})
        by_kind[code in SLAM_CODES] += played
    for pid, vals in data["players"].items():
        r = dict(zip(data["columns"]["players"], vals, strict=True))
        shown = [s for s in surfaces.get(pid, []) if s["sv_n"] is not None]
        for side in ("sv", "rt"):
            for x, y in (("w", "w"), ("n", "pt")):
                whole = r[f"base_{side}_{x}"]
                parts = [sum(s[f"{side}_{x}"] for s in shown)] if shown else []
                parts += [r[f"{side}_{y}"]] if r[f"{side}_{y}"] is not None else []
                if whole and any(abs(p - whole) > 1e-4 * whole for p in parts):
                    raise ValueError(f"players: {side} totals of {pid!r} do not match its surfaces")
        ev = events.get(pid, {True: 0, False: 0})
        tour, slam, bo5 = (int(_num(r[f"{n}_n"])) for n in ("tour", "slam", "bo5"))
        pairs = [(slam, ev[True]), (bo5, slam), (tour, slam), (tour, bo5)]
        pairs.append((tour, (slam or ev[True]) + ev[False]))
        if any(a and b and 0 < abs(a - b) < k for a, b in pairs):
            raise ValueError(f"players: career totals of {pid!r} leave a few matches")
        n = r["n_form"]
        if n and ((10 < n < 15) or (n < 10 and r["win5"] != r["win25"])):
            raise ValueError(f"players: form windows of {pid!r} leave a few matches")


# ------------------------------------------------------------------ reading


def _half_life() -> float:
    from tennislab.alltier import features_v3

    return float(features_v3.HALF_LIFE)


def _year(day: int) -> int:
    from tennislab.alltier.state_v5 import _date_parts

    return _date_parts(day)[0]


def _spread(
    cutoff: int, bins: Sequence[tuple[int, int, int]], weeks_idle: int | None = 0
) -> list[int]:
    """Evenly spaced stand-in days, oldest first; each bin is (nearest age, farthest age, count).

    After an idle week or more, nothing is placed after the week of the last match, so a layoff
    keeps its length.
    """
    newest = 7 * weeks_idle + 3 if weeks_idle else 0
    out: list[int] = []
    for near, far, n in bins:
        start = min(max(near, newest), far)
        width = far - start + 1
        shift = 0.0 if start == newest and newest else 0.5
        out += [cutoff - (start + int((i + shift) * width / n)) for i in range(n)]
    return sorted(out)


def _last_day(weeks: int | None, cutoff: int) -> int | None:
    return None if weeks is None else cutoff - (7 * int(weeks) + 3)


def _num(value: Any, default: float = 0.0) -> float:
    return default if value is None else float(value)


def expand_state(data: Mapping[str, Any]) -> dict[str, Any]:
    """Turn a public summary into the ``v5-stream-snapshot-1`` layout the streams load.

    The per-match lists this fills are stand-ins built from the averages; they hold no real match.
    """
    c = int(data["cutoff_day"])
    cols = data["columns"]
    year = _year(c)
    by_surface: dict[str, dict[str, dict[str, Any]]] = {}
    for key, vals in data["surfaces"].items():
        pid, sf = key.split("|", 1)
        by_surface.setdefault(pid, {})[sf] = dict(zip(cols["surfaces"], vals, strict=True))
    by_event: dict[str, dict[str, list[int]]] = {}
    for key, vals in data["events"].items():
        pid, code = key.split("|", 1)
        by_event.setdefault(pid, {})[code] = [int(vals[0]), int(vals[1])]
    k25: dict[str, Any] = {n: {} for n in ("players", "surf_dev", "ind_dev", "venues")}
    k2: dict[str, Any] = {n: {} for n in ("players", "surf_dev", "ind_dev", "venues")}
    last_played: dict[str, int] = {}
    comeback: dict[str, list[float]] = {}
    base_p: dict[str, Any] = {}
    p2_p: dict[str, Any] = {}
    p1_p: dict[str, Any] = {}
    p4_p: dict[str, Any] = {}
    for pid, vals in data["players"].items():
        r = dict(zip(cols["players"], vals, strict=True))
        sfs = by_surface.get(pid, {})
        ind = data["indoor"].get(pid)
        ind_r = dict(zip(cols["indoor"], ind, strict=True)) if ind is not None else {}
        last = _last_day(r["weeks_idle"], c)
        n7, n14, n30, n90 = (int(r[f"n{w}"]) for w in (7, 14, 30, 90))
        days = _spread(
            c,
            ((0, 6, n7), (7, 13, n14 - n7), (14, 29, n30 - n14), (30, 89, n90 - n30)),
            r["weeks_idle"],
        )
        if not days and last is not None:
            days = [last]
        m7, m14, m90 = (int(r[f"n{w}_any"]) for w in (7, 14, 90))
        days_any = _spread(
            c, ((0, 6, m7), (7, 13, m14 - m7), (14, 89, m90 - m14)), r["weeks_idle_any"]
        )
        if not days_any and r["weeks_idle_any"] is not None:
            days_any = [_last_day(r["weeks_idle_any"], c)]
        if days_any:
            last_played[pid] = days_any[-1]
        cb = r["comeback_matches"]
        cb_days = 7.0 * _num(r["comeback_layoff_weeks"])
        cb_any = r["comeback_matches_any"]
        cb_any_days = 7.0 * _num(r["comeback_layoff_weeks_any"])
        if cb_any is not None:
            comeback[pid] = [float(cb_any), cb_any_days]
        for tag, ks in (("k25", k25), ("k2", k2)):
            if r[f"{tag}_s"] is not None:
                ks["players"][pid] = [r[f"{tag}_{n}"] for n in ("s", "r", "vs", "vr")] + [float(c)]
            for sf, s in sfs.items():
                if s[f"{tag}_s"] is not None:
                    ks["surf_dev"][f"{pid}|{sf}"] = [
                        s[f"{tag}_{n}"] for n in ("s", "r", "vs", "vr")
                    ] + [float(c)]
        if ind_r.get("k25_s") is not None:
            k25["ind_dev"][pid] = [ind_r[f"k25_{n}"] for n in ("s", "r", "vs", "vr")] + [float(c)]

        elo_start = float(r["elo_start"])
        minutes = _num(r["minutes_avg"], 95.0)
        old_elo = r["elo_rd_30d_ago"]
        elo_d = ([c - 30] if old_elo is not None else []) + [days[-1] if days else c]
        elo_v = ([old_elo] if old_elo is not None else []) + [r["elo_rd"]]
        if old_elo is None:
            elo_d, elo_v = [c - 400, *elo_d], [r["elo_rd"], *elo_v]
        n_form = int(_num(r["n_form"]))
        perf = (
            _blocks(n_form, (10, 25), (r["perf10"], r["perf25"])) if r["perf10"] is not None else []
        )
        serve = [_num(r[name]) for name in _SERVE.split()]
        p2_p[pid] = [
            r["elo_all"],
            r["elo_rd"],
            r["rd_all"],
            c,
            {sf: s["delta_all"] for sf, s in sfs.items() if s["delta_all"] is not None},
            {sf: c for sf, s in sfs.items() if s["delta_all"] is not None},
            elo_d,
            elo_v,
            perf,
            days_any,
            [minutes] * len(days_any),
            999 if cb_any is None else int(cb_any),
            cb_any_days,
            c,
            serve,
            c,
            [_num(r[n]) for n in ("bp_s", "bp_f", "bpc_w", "bpc_f")],
            {
                sf: [s["sv_w"], s["sv_n"], s["rt_w"], s["rt_n"], float(c)]
                for sf, s in sfs.items()
                if s["sv_n"] is not None
            },
            [_num(r["tb_w"]), _num(r["tb_n"]), c],
        ]
        surf20 = {}
        for sf, s in sfs.items():
            if s["win20"] is not None:
                won = s["win20"] * s["weight20"]
                surf20[sf] = [[0, s["weight20"] - won], [1, won]]
        p1_p[pid] = [
            by_event.get(pid, {}),
            {str(year): [r["ytd_win_weight"], r["ytd_weight"]]}
            if r["ytd_weight"] is not None
            else {},
            [
                int(_num(r[n]))
                for n in ("tour_w", "tour_n", "slam_w", "slam_n", "bo5_w", "bo5_n", "streak")
            ],
            surf20,
            {sf: int(s["n"]) for sf, s in sfs.items()},
            {
                sf: _last_day(s["weeks_idle"], c)
                for sf, s in sfs.items()
                if s["weeks_idle"] is not None
            },
            days[-1] if days else None,
            0.0,
            999 if cb is None else int(cb),
            cb_days,
        ]
        ytd = int(_num(r["ytd_matches"]))
        p4_p[pid] = [
            r["elo_core"],
            {sf: s["delta_core"] for sf, s in sfs.items() if s["delta_core"] is not None},
            {sf: c for sf, s in sfs.items() if s["delta_core"] is not None},
            _num(ind_r.get("delta_core")),
            c if ind_r else None,
            r["elo_points"],
            r["elo_games"],
            {sf: _spread(c, ((0, 13, int(s["n14"])),)) for sf, s in sfs.items() if s["n14"]},
            {sf: int(s["n"]) for sf, s in sfs.items()},
            year if ytd else -1,
            float(ytd),
            ytd * _num(r["ytd_minutes_avg"], minutes),
        ]
        pts = [
            (d, r[n])
            for d, n in ((c - 90, "pts_91d"), (c - 27, "pts_28d"), (c, "pts_last"))
            if r[n] is not None
        ]
        ret = [c - 227] * (r["ret_365"] - r["ret_90"]) + [c - 45] * r["ret_90"]
        wo = [c - 227] * (r["wo_365"] - r["wo_90"]) + [c - 45] * r["wo_90"]
        base_p[pid] = [
            elo_start,
            r["elo"],
            _num(r["elo_tour"], table.TOUR_ELO_START),
            {sf: s["elo"] for sf, s in sfs.items() if s["elo"] is not None},
            r["rd"],
            c,
            [_num(r[f"base_{n}"]) for n in ("sv_w", "sv_n", "rt_w", "rt_n")]
            + [c, _num(r["skill_s"]), _num(r["skill_r"])],
            _expand_form(r, n_form),
            days,
            ret,
            wo,
            [r["n_tour"], r["n_challenger"], r["n_qualifying"], r["n_futures"]],
            [r["titles"], r["finals"], r["n_slam"], r["n_masters"], r["wins_top50"]],
            [d for d, _ in pts],
            [v for _, v in pts],
            ret[-1] if ret else None,
        ]
    for code, (m25, v25, m2, v2) in data["venues"].items():
        k25["venues"][code] = [m25, v25, float(c)]
        k2["venues"][code] = [m2, v2, float(c)]
    avg = data["tour_averages"]
    for ks, mu in ((k25, avg["k25_mu"]), (k2, avg["k2_mu"])):
        ks.update(last_played=last_played, comeback=comeback, mu=mu)
    # Stand-in totals: only their ratios are used. One million points keeps later local updates tame.
    n_pts = 1e6
    sh = avg["serve_shares"]
    g = [0.0] * 10
    if sh is not None:
        g = [n_pts, *(n_pts * v for v in sh[:7]), 1e5 * sh[7], 1e5]
    won = avg["serve_won_share"]
    return {
        "schema": "v5-stream-snapshot-1",
        "cutoff_day": c,
        "k25": k25,
        "k2": k2,
        "p4": p4_p,
        "p2ac": {"g": g, "players": p2_p},
        "p1b": p1_p,
        "base": {
            "pool": [0.0 if won is None else won * n_pts, 0.0 if won is None else n_pts]
            + [avg["serve_mu"]],
            "players": base_p,
            "h2h": {},
        },
        "venue_by_name": data["venue_by_name"],
    }


def _blocks(n: int, widths: Sequence[int], means: Sequence[float | None]) -> list[float]:
    """Newest-last values whose trailing means over each width equal ``means``."""
    newest: list[float] = []
    total = 0.0
    for width, mean in zip(widths, means, strict=True):
        size = min(width, n)
        extra = size - len(newest)
        if extra > 0:
            newest += [(size * _num(mean) - total) / extra] * extra
            total = size * _num(mean)
    return newest[::-1]


def _expand_form(r: Mapping[str, Any], n: int) -> list[list[float]]:
    if n == 0:
        return []
    weights = _blocks(n, (5, 10, 25), (r["weight5"], r["weight10"], r["weight25"]))
    won = _blocks(n, (5, 10, 25), [_num(r[f"win{w}"]) * _num(r[f"weight{w}"]) for w in (5, 10, 25)])
    games = _blocks(n, (10, 25), (_num(r["games10"], 0.5), _num(r["games25"], 0.5)))
    sets = _blocks(n, (10, 25), (_num(r["sets10"], 0.5), _num(r["sets25"], 0.5)))
    return [
        [won[i] / weights[i], weights[i], 22.0 * games[i], 22.0, 2.5 * sets[i], 2.5, r["opp_elo10"]]
        for i in range(n)
    ]


def expand_hazard(data: Mapping[str, Any]) -> dict[str, Any]:
    """Turn a public completion-risk summary into the running-state layout."""
    c = int(data["cutoff_day"])
    out: dict[str, Any] = {}
    for pid, vals in data["players"].items():
        r = dict(zip(data["columns"]["players"], vals, strict=True))
        sets, games = _num(r["sets_avg"], 2.4), _num(r["games_avg"], 22.0)
        minutes = _num(r["minutes_avg"], 95.0)

        def rec(day: int, i: int = 0, ret: int = 0, *, s=sets, g=games, m=minutes) -> list[Any]:
            n_sets = int((i + 1) * s + 0.5) - int(i * s + 0.5)
            status = table.RETIRED if ret else table.COMPLETED
            return [day, _SYNTHETIC_EVENT, 0, status, ret, 0, m, n_sets, round(g), 0]

        n3, n7, n14, n30 = (int(r[f"n{w}"]) for w in (3, 7, 14, 30))
        days = _spread(
            c,
            ((0, 2, n3), (3, 6, n7 - n3), (7, 13, n14 - n7), (14, 29, n30 - n14)),
            r["weeks_idle"],
        )
        recent = [rec(d, i, 1 if i < r["ret_30"] else 0) for i, d in enumerate(days)]
        older = [(-60, r["ret_90"] - r["ret_30"]), (-135, r["ret_180"] - r["ret_90"])]
        older.append((-270, r["ret_365"] - r["ret_180"]))
        recent = [rec(c + back, 0, 1) for back, n in older[::-1] for _ in range(n)] + recent
        walkovers = [[c - 15, _SYNTHETIC_EVENT, 0, table.WALKOVER, 0, 1, 0.0, 0, 0, 0]] * r["wo_30"]
        last = days[-1] if days else _last_day(r["weeks_idle"], c)
        cb = r["comeback_matches"]
        out[pid] = {
            "recent": sorted(recent + walkovers, key=lambda x: x[0]),
            "last_played_rec": rec(last) if last is not None else None,
            "last_any_rec": rec(last) if last is not None else None,
            "last_ret_day": max((x[0] for x in recent if x[4]), default=None),
            "career_started": r["started"],
            "career_ret": r["retired"],
            "career_wo": r["walkovers"],
            "cb_count": 999 if cb is None else int(cb),
            "cb_layoff": 0,
        }
    return {"version": 1, "players": out}
