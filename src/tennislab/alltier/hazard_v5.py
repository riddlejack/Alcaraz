"""Strictly causal walk-forward retirement-hazard head (``I20``) for Alcaraz 5.0.

Public output is **strictly aggregate match-level only** (:class:`MatchCompletionRisk`):
internal per-side probabilities are combined immediately into the symmetric incomplete-match
probability ``1 - (1 - r_a) * (1 - r_b)`` and discarded without exposing player names, IDs,
or per-player retirement estimates.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import optimize
from scipy.special import expit, logit

from tennislab.alltier import public_state, table
from tennislab.alltier.source import EPOCH_ORDINAL

PLAYED_UNSPLIT: int = 6
HAZARD_TIERS: frozenset[str] = frozenset({"tour", "challenger", "qualifying"})

HAZARD_FEATURE_NAMES: tuple[str, ...] = (
    "m_3d",
    "m_7d",
    "m_14d",
    "m_30d",
    "sets_3d",
    "sets_7d",
    "sets_14d",
    "gms_3d",
    "gms_7d",
    "gms_14d",
    "mins_3d",
    "mins_7d",
    "mins_14d",
    "event_m",
    "event_gms",
    "event_mins",
    "prev_deciding",
    "prev_gt150m",
    "prev_gt30g",
    "prev_gms",
    "prev_mins",
    "days_since_last_log",
    "tight_le1d",
    "tight_le2d",
    "ret_30d",
    "ret_90d",
    "ret_180d",
    "ret_365d",
    "career_ret_rate_eb",
    "prev_was_ret",
    "prev_was_wo",
    "wo_30d",
    "days_since_ret_log",
    "has_recent_ret_14d",
    "layoff_gt30d",
    "layoff_gt60d",
    "layoff_gt90d",
    "comeback_first3",
    "age",
    "age_gt32",
    "age_gt35",
    "ht",
    "is_clay",
    "is_grass",
    "is_hard_in",
    "is_bo5",
    "is_slam",
    "is_masters",
    "is_chall",
    "is_qual",
    "is_summer_hot",
    "month_sin",
    "month_cos",
    "log_rank_self",
    "log_rank_diff",
    "is_qualifier_entry",
    "is_ll_entry",
    "is_wc_entry",
    "opp_career_ret_rate_eb",
)

DEFAULT_FRAC_LT1SET: dict[str, float] = {
    "tour_bo3": 0.1843,
    "tour_bo5": 0.0765,
    "challenger_bo3": 0.1673,
    "qualifying_bo3": 0.1944,
    "default": 0.1738,
}

_SKIP_STATUSES: frozenset[int] = frozenset({PLAYED_UNSPLIT, table.UNKNOWN, table.ABANDONED})
_STARTED_STATUSES: frozenset[int] = frozenset({table.COMPLETED, table.RETIRED, table.DEFAULTED})
_PRUNE_WINDOW_DAYS: int = 400
_PRUNE_TRIGGER_LEN: int = 64
_MIN_RET_PER_BUCKET: int = 15
_PROB_EPS: float = 1e-6

# (day, tourney_id, round_sort, status, is_self_ret, is_self_wo,
#  mins_est, comp_sets, tot_games, was_dec)
_HazardRec = tuple[int, str, int, int, int, int, float, int, int, int]


def build_settlement_note(p_incomplete: float, p_before_set1: float, p_after_set1: float) -> str:
    """Build a neutral aggregate-only settlement exposure note for 1-ball vs 1-set rules."""
    return (
        f"1-ball rules settle on retirement (~{p_incomplete * 100:.1f}%); "
        f"1-set rules void before Set 1 ends (~{p_before_set1 * 100:.1f}%) "
        f"and settle after (~{p_after_set1 * 100:.1f}%)."
    )


@dataclass(frozen=True)
class MatchCompletionRisk:
    """Aggregate match-level completion risk (never exposes per-player quantities)."""

    p_incomplete: float
    p_before_set1: float
    p_after_set1: float
    frac_before_set1: float
    best_of: int
    tier: str
    settlement_note: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize strictly to the 7 aggregate match-level keys."""
        return {
            "p_incomplete": float(self.p_incomplete),
            "p_before_set1": float(self.p_before_set1),
            "p_after_set1": float(self.p_after_set1),
            "frac_before_set1": float(self.frac_before_set1),
            "best_of": int(self.best_of),
            "tier": str(self.tier),
            "settlement_note": str(self.settlement_note),
        }


class _PlayerHazardState:
    """Compact per-player running state for strictly causal hazard extraction."""

    __slots__ = (
        "recent",
        "last_played_rec",
        "last_any_rec",
        "last_ret_day",
        "career_started",
        "career_ret",
        "career_wo",
        "cb_count",
        "cb_layoff",
    )

    def __init__(self) -> None:
        self.recent: list[_HazardRec] = []
        self.last_played_rec: _HazardRec | None = None
        self.last_any_rec: _HazardRec | None = None
        self.last_ret_day: int | None = None
        self.career_started: int = 0
        self.career_ret: int = 0
        self.career_wo: int = 0
        self.cb_count: int = 999
        self.cb_layoff: int = 0

    def clone(self) -> _PlayerHazardState:
        copy = _PlayerHazardState()
        copy.recent = list(self.recent)
        copy.last_played_rec = self.last_played_rec
        copy.last_any_rec = self.last_any_rec
        copy.last_ret_day = self.last_ret_day
        copy.career_started = self.career_started
        copy.career_ret = self.career_ret
        copy.career_wo = self.career_wo
        copy.cb_count = self.cb_count
        copy.cb_layoff = self.cb_layoff
        return copy


def _rec_is_causal(
    rec: _HazardRec,
    *,
    day: int,
    tourney_id: str,
    round_name: str,
    round_sort: int,
) -> bool:
    rd = rec[0]
    rtid = rec[1]
    rrs = rec[2]
    if rd > day:
        return False
    if rtid == tourney_id and round_name != "RR" and rrs >= round_sort:
        return False
    if rtid == tourney_id and round_name == "RR" and rd >= day - 1:
        return False
    return not (rtid != tourney_id and rd == day)


def _decode_rec(raw: Sequence[Any]) -> _HazardRec:
    return (
        int(raw[0]),
        str(raw[1]),
        int(raw[2]),
        int(raw[3]),
        int(raw[4]),
        int(raw[5]),
        float(raw[6]),
        int(raw[7]),
        int(raw[8]),
        int(raw[9]),
    )


def _encode_rec(rec: _HazardRec) -> list[Any]:
    return [
        int(rec[0]),
        str(rec[1]),
        int(rec[2]),
        int(rec[3]),
        int(rec[4]),
        int(rec[5]),
        float(rec[6]),
        int(rec[7]),
        int(rec[8]),
        int(rec[9]),
    ]


class HazardStreamV5:
    """Streaming per-player history state for the 59-feature ``I20`` hazard model."""

    def __init__(self) -> None:
        self._states: dict[int, _PlayerHazardState] = {}

    def _get_or_create(self, pid: int) -> _PlayerHazardState:
        st = self._states.get(pid)
        if st is None:
            st = _PlayerHazardState()
            self._states[pid] = st
        return st

    def clone_players(self, pids: Sequence[int]) -> dict[int, _PlayerHazardState | None]:
        """Save shallow snapshots for ``pids`` and swap in mutable clones for scratch replay."""
        saved: dict[int, _PlayerHazardState | None] = {}
        for raw_pid in pids:
            pid = int(raw_pid)
            if pid in saved:
                continue
            prev = self._states.get(pid)
            saved[pid] = prev
            if prev is not None:
                self._states[pid] = prev.clone()
        return saved

    def restore_players(self, saved: Mapping[int, _PlayerHazardState | None]) -> None:
        """Restore player snapshots captured by :meth:`clone_players`."""
        for pid, prev in saved.items():
            if prev is None:
                self._states.pop(pid, None)
            else:
                self._states[pid] = prev

    def _causal_career_rate(
        self,
        pid: int,
        *,
        day: int,
        tourney_id: str,
        round_name: str,
        round_sort: int,
    ) -> float:
        st = self._states.get(pid)
        if st is None:
            return 0.45 / 30.0
        nc_started = 0
        nc_ret = 0
        for rec in reversed(st.recent):
            if not _rec_is_causal(
                rec, day=day, tourney_id=tourney_id, round_name=round_name, round_sort=round_sort
            ):
                if rec[3] != table.WALKOVER:
                    nc_started += 1
                    nc_ret += rec[4]
        eff_started = max(0, st.career_started - nc_started)
        eff_ret = max(0, st.career_ret - nc_ret)
        return (eff_ret + 0.45) / (eff_started + 30.0)

    def observe_match(
        self,
        *,
        day: int,
        tourney_id: str,
        round_sort: int,
        tier: str,
        status: int,
        winner_id: int,
        loser_id: int,
        best_of: int,
        completed_sets: int,
        total_games: int,
        minutes: float,
        est_mins: float | None = None,
        is_team: bool = False,
        is_united_cup: bool = False,
    ) -> None:
        """Update per-player hazard histories after a completed/retired/defaulted/WO match."""
        st_code = int(status)
        if is_team or is_united_cup or tier not in HAZARD_TIERS or st_code in _SKIP_STATUSES:
            return

        d_int = int(day)
        tid_str = str(tourney_id)
        rs_int = int(round_sort)
        cs_int = int(completed_sets)
        gm_int = int(total_games)
        bo_int = int(best_of)

        mn_val = float(minutes) if minutes is not None else math.nan
        if math.isfinite(mn_val) and mn_val > 0.0:
            mn_est = mn_val
        elif est_mins is not None and math.isfinite(float(est_mins)) and float(est_mins) >= 0.0:
            mn_est = float(est_mins)
        else:
            mn_est = float(gm_int * 4.1)

        was_dec = (
            1
            if (
                st_code == table.COMPLETED
                and ((bo_int == 3 and cs_int == 3) or (bo_int == 5 and cs_int == 5))
            )
            else 0
        )
        is_wo = st_code == table.WALKOVER
        is_ret = st_code == table.RETIRED

        rec_w: _HazardRec = (d_int, tid_str, rs_int, st_code, 0, 0, mn_est, cs_int, gm_int, was_dec)
        rec_l: _HazardRec = (
            d_int,
            tid_str,
            rs_int,
            st_code,
            1 if is_ret else 0,
            1 if is_wo else 0,
            mn_est,
            cs_int,
            gm_int,
            was_dec,
        )

        for pid, rec, is_loser in (
            (int(winner_id), rec_w, False),
            (int(loser_id), rec_l, True),
        ):
            st = self._get_or_create(pid)
            prev_played = st.last_played_rec
            st.recent.append(rec)
            if st.last_any_rec is None or (d_int, rs_int) >= (
                st.last_any_rec[0],
                st.last_any_rec[2],
            ):
                st.last_any_rec = rec

            if not is_wo:
                st.career_started += 1
                if is_loser and is_ret:
                    st.career_ret += 1
                    if st.last_ret_day is None or d_int >= st.last_ret_day:
                        st.last_ret_day = d_int
                if prev_played is not None:
                    gp = d_int - prev_played[0]
                    if gp >= 60:
                        st.cb_count = 1
                        st.cb_layoff = gp
                    elif gp >= 0 and st.cb_count <= 10:
                        st.cb_count += 1
                if prev_played is None or (d_int, rs_int) >= (prev_played[0], prev_played[2]):
                    st.last_played_rec = rec
            elif is_loser:
                st.career_wo += 1

            if len(st.recent) > _PRUNE_TRIGGER_LEN:
                latest_day = st.last_any_rec[0] if st.last_any_rec is not None else d_int
                cutoff = latest_day - _PRUNE_WINDOW_DAYS
                st.recent = [r for r in st.recent if r[0] >= cutoff]

    def extract_side_features(
        self,
        *,
        pid: int,
        opp_id: int,
        day: int,
        month: int,
        tourney_id: str,
        round_name: str,
        round_sort: int,
        tier: str,
        tourney_level: str,
        surface: str,
        indoor: int,
        best_of: int,
        age: float = math.nan,
        height: float = math.nan,
        rank: float = math.nan,
        opp_rank: float = math.nan,
        entry: str = "",
    ) -> np.ndarray:
        """Extract the 59 strictly causal ``I20`` features for one player side."""
        d_int = int(day)
        mo_int = int(month)
        tid_str = str(tourney_id)
        rnd_str = str(round_name)
        rs_int = int(round_sort)

        st = self._states.get(int(pid))
        m3 = m7 = m14 = m30 = 0
        s3 = s7 = s14 = 0
        g3 = g7 = g14 = 0
        mn3 = mn7 = mn14 = 0.0
        evm = evg = 0
        evmn = 0.0
        r30 = r90 = r180 = r365 = 0
        wo30 = 0
        last_played_rec: _HazardRec | None = None
        last_any_rec: _HazardRec | None = None
        last_ret_day: int | None = None
        nc_started = 0
        nc_ret = 0
        skipped_ret_days: set[int] = set()

        if st is not None:
            for rec in reversed(st.recent):
                if not _rec_is_causal(
                    rec, day=d_int, tourney_id=tid_str, round_name=rnd_str, round_sort=rs_int
                ):
                    if rec[3] != table.WALKOVER:
                        nc_started += 1
                        nc_ret += rec[4]
                        if rec[4]:
                            skipped_ret_days.add(rec[0])
                    continue

                rd, rtid, rrs, rst, rret, rwo, rmne, rset, rgm, _rdec = rec
                if last_any_rec is None or (rd, rrs) > (last_any_rec[0], last_any_rec[2]):
                    last_any_rec = rec
                gap = d_int - rd
                if rwo and gap <= 30:
                    wo30 += 1
                if rst != table.WALKOVER:
                    if last_played_rec is None or (rd, rrs) > (
                        last_played_rec[0],
                        last_played_rec[2],
                    ):
                        last_played_rec = rec
                    if gap <= 3:
                        m3 += 1
                        s3 += rset
                        g3 += rgm
                        mn3 += rmne
                    if gap <= 7:
                        m7 += 1
                        s7 += rset
                        g7 += rgm
                        mn7 += rmne
                    if gap <= 14:
                        m14 += 1
                        s14 += rset
                        g14 += rgm
                        mn14 += rmne
                    if gap <= 30:
                        m30 += 1
                        if rret:
                            r30 += 1
                    if gap <= 90 and rret:
                        r90 += 1
                    if gap <= 180 and rret:
                        r180 += 1
                    if gap <= 365 and rret:
                        r365 += 1
                    if rret and (last_ret_day is None or rd > last_ret_day):
                        last_ret_day = rd
                    if rtid == tid_str:
                        evm += 1
                        evg += rgm
                        evmn += rmne

            # Fall back to summary pointers when ``recent`` was pruned (strictly causal).
            if (
                last_played_rec is None
                and st.last_played_rec is not None
                and st.last_played_rec[0] < d_int
                and _rec_is_causal(
                    st.last_played_rec,
                    day=d_int,
                    tourney_id=tid_str,
                    round_name=rnd_str,
                    round_sort=rs_int,
                )
            ):
                last_played_rec = st.last_played_rec
            if (
                last_any_rec is None
                and st.last_any_rec is not None
                and st.last_any_rec[0] < d_int
                and _rec_is_causal(
                    st.last_any_rec,
                    day=d_int,
                    tourney_id=tid_str,
                    round_name=rnd_str,
                    round_sort=rs_int,
                )
            ):
                last_any_rec = st.last_any_rec
            if (
                last_ret_day is None
                and st.last_ret_day is not None
                and st.last_ret_day < d_int
                and st.last_ret_day not in skipped_ret_days
            ):
                last_ret_day = st.last_ret_day

            eff_started = max(0, st.career_started - nc_started)
            eff_ret = max(0, st.career_ret - nc_ret)
            career_rate = (eff_ret + 0.45) / (eff_started + 30.0)
            eff_cb = st.cb_count - nc_started if st.cb_count <= 10 else st.cb_count
            cb_f3 = 1.0 if 1 <= eff_cb <= 3 else 0.0
        else:
            career_rate = 0.45 / 30.0
            cb_f3 = 0.0

        opp_rate = self._causal_career_rate(
            int(opp_id), day=d_int, tourney_id=tid_str, round_name=rnd_str, round_sort=rs_int
        )

        if last_played_rec is not None:
            gap_last = max(0, d_int - last_played_rec[0])
            prev_dec = float(last_played_rec[9])
            prev_gms = float(last_played_rec[8])
            prev_mns = float(last_played_rec[6])
            prev_gt150 = 1.0 if prev_mns >= 150.0 else 0.0
            prev_gt30g = 1.0 if prev_gms >= 30.0 else 0.0
            prev_ret = float(last_played_rec[4])
            lay30 = 1.0 if (gap_last >= 30 and mo_int != 1) else 0.0
            lay60 = 1.0 if gap_last >= 60 else 0.0
            lay90 = 1.0 if gap_last >= 90 else 0.0
        else:
            gap_last = 30
            prev_dec = prev_gt150 = prev_gt30g = prev_ret = 0.0
            prev_gms = 22.0
            prev_mns = 90.0
            lay30 = lay60 = lay90 = 0.0

        prev_wo = float(last_any_rec[5]) if last_any_rec is not None else 0.0
        d_ret = max(0, d_int - last_ret_day) if last_ret_day is not None else 1000

        rnk_f = float(rank) if rank is not None else math.nan
        ornk_f = float(opp_rank) if opp_rank is not None else math.nan
        rnk_v = rnk_f if (math.isfinite(rnk_f) and rnk_f > 0.0) else 500.0
        ornk_v = ornk_f if (math.isfinite(ornk_f) and ornk_f > 0.0) else 500.0
        lr_self = math.log(rnk_v)
        lr_diff = lr_self - math.log(ornk_v)

        age_f = float(age) if age is not None else math.nan
        ht_f = float(height) if height is not None else math.nan
        age_v = age_f if (math.isfinite(age_f) and 14.0 <= age_f <= 55.0) else 25.0
        ht_v = ht_f if (math.isfinite(ht_f) and 155.0 <= ht_f <= 220.0) else 185.0

        is_hot = (
            1.0
            if (
                int(indoor) == 0
                and (
                    (surface == "Hard" and mo_int in (1, 7, 8, 9))
                    or (surface == "Clay" and mo_int in (7, 8))
                )
            )
            else 0.0
        )
        msin = math.sin(2.0 * math.pi * mo_int / 12.0)
        mcos = math.cos(2.0 * math.pi * mo_int / 12.0)
        ent = (entry or "").strip()

        return np.array(
            [
                float(m3),
                float(m7),
                float(m14),
                float(m30),
                float(s3),
                float(s7),
                float(s14),
                float(g3),
                float(g7),
                float(g14),
                mn3,
                mn7,
                mn14,
                float(evm),
                float(evg),
                evmn,
                prev_dec,
                prev_gt150,
                prev_gt30g,
                prev_gms,
                prev_mns,
                math.log1p(gap_last),
                1.0 if gap_last <= 1 else 0.0,
                1.0 if gap_last <= 2 else 0.0,
                float(r30),
                float(r90),
                float(r180),
                float(r365),
                career_rate,
                prev_ret,
                prev_wo,
                float(wo30),
                math.log1p(min(d_ret, 1000)),
                1.0 if d_ret <= 14 else 0.0,
                lay30,
                lay60,
                lay90,
                cb_f3,
                age_v,
                1.0 if age_v >= 32.0 else 0.0,
                1.0 if age_v >= 35.0 else 0.0,
                ht_v,
                1.0 if surface == "Clay" else 0.0,
                1.0 if surface == "Grass" else 0.0,
                1.0 if (surface == "Hard" and int(indoor) == 1) else 0.0,
                1.0 if int(best_of) == 5 else 0.0,
                1.0 if tourney_level == "G" else 0.0,
                1.0 if tourney_level == "M" else 0.0,
                1.0 if tier == "challenger" else 0.0,
                1.0 if tier == "qualifying" else 0.0,
                is_hot,
                msin,
                mcos,
                lr_self,
                lr_diff,
                1.0 if ent == "Q" else 0.0,
                1.0 if ent == "LL" else 0.0,
                1.0 if ent == "WC" else 0.0,
                opp_rate,
            ],
            dtype=np.float64,
        )

    def extract_pair_features(
        self,
        *,
        pa: int,
        pb: int,
        day: int,
        month: int,
        tourney_id: str,
        round_name: str,
        round_sort: int,
        tier: str,
        tourney_level: str,
        surface: str,
        indoor: int,
        best_of: int,
        age_a: float = math.nan,
        age_b: float = math.nan,
        height_a: float = math.nan,
        height_b: float = math.nan,
        rank_a: float = math.nan,
        rank_b: float = math.nan,
        entry_a: str = "",
        entry_b: str = "",
    ) -> tuple[np.ndarray, np.ndarray]:
        """Extract paired ``(x_a, x_b)`` 59-feature vectors for a scheduled match."""
        x_a = self.extract_side_features(
            pid=pa,
            opp_id=pb,
            day=day,
            month=month,
            tourney_id=tourney_id,
            round_name=round_name,
            round_sort=round_sort,
            tier=tier,
            tourney_level=tourney_level,
            surface=surface,
            indoor=indoor,
            best_of=best_of,
            age=age_a,
            height=height_a,
            rank=rank_a,
            opp_rank=rank_b,
            entry=entry_a,
        )
        x_b = self.extract_side_features(
            pid=pb,
            opp_id=pa,
            day=day,
            month=month,
            tourney_id=tourney_id,
            round_name=round_name,
            round_sort=round_sort,
            tier=tier,
            tourney_level=tourney_level,
            surface=surface,
            indoor=indoor,
            best_of=best_of,
            age=age_b,
            height=height_b,
            rank=rank_b,
            opp_rank=rank_a,
            entry=entry_b,
        )
        return x_a, x_b

    def to_dict(
        self,
        *,
        prune_before_day: int | None = None,
        keep_player_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        """Serialize streaming state to a pure JSON-compatible dictionary."""
        players: dict[str, dict[str, Any]] = {}
        for pid, st in sorted(self._states.items()):
            if keep_player_ids is not None and pid not in keep_player_ids:
                continue
            recent = (
                [r for r in st.recent if r[0] >= prune_before_day]
                if prune_before_day is not None
                else st.recent
            )
            players[str(pid)] = {
                "recent": [_encode_rec(r) for r in recent],
                "last_played_rec": (
                    _encode_rec(st.last_played_rec) if st.last_played_rec is not None else None
                ),
                "last_any_rec": (
                    _encode_rec(st.last_any_rec) if st.last_any_rec is not None else None
                ),
                "last_ret_day": int(st.last_ret_day) if st.last_ret_day is not None else None,
                "career_started": int(st.career_started),
                "career_ret": int(st.career_ret),
                "career_wo": int(st.career_wo),
                "cb_count": int(st.cb_count),
                "cb_layoff": int(st.cb_layoff),
            }
        return {"version": 1, "players": players}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HazardStreamV5:
        """Restore streaming state from :meth:`to_dict` or a public summary."""
        if data.get("schema") == public_state.HAZARD_SCHEMA:
            data = public_state.expand_hazard(data)
        stream = cls()
        players = data.get("players", {})
        for pid_str, entry in players.items():
            st = _PlayerHazardState()
            st.recent = [_decode_rec(r) for r in entry.get("recent", ())]
            lpr = entry.get("last_played_rec")
            st.last_played_rec = _decode_rec(lpr) if lpr is not None else None
            lar = entry.get("last_any_rec")
            st.last_any_rec = _decode_rec(lar) if lar is not None else None
            lrd = entry.get("last_ret_day")
            st.last_ret_day = int(lrd) if lrd is not None else None
            st.career_started = int(entry.get("career_started", 0))
            st.career_ret = int(entry.get("career_ret", 0))
            st.career_wo = int(entry.get("career_wo", 0))
            st.cb_count = int(entry.get("cb_count", 999))
            st.cb_layoff = int(entry.get("cb_layoff", 0))
            stream._states[int(pid_str)] = st
        return stream


@dataclass(frozen=True)
class StandardizedL2LogReg:
    """Standardized L2-regularized logistic regression fitted via ``scipy`` L-BFGS-B."""

    mean: tuple[float, ...]
    std: tuple[float, ...]
    coef: tuple[float, ...]
    l2: float = 0.001

    @classmethod
    def fit(cls, x: np.ndarray, y: np.ndarray, *, l2: float = 0.001) -> StandardizedL2LogReg:
        """Impute NaNs with column means, standardize, and minimize mean BCE + L2 penalty."""
        x_arr = np.asarray(x, dtype=np.float64)
        if x_arr.ndim != 2:
            raise ValueError(f"Expected 2D design matrix, got shape {x_arr.shape}")
        y_arr = np.asarray(y, dtype=np.float64).ravel()
        if x_arr.shape[0] != y_arr.shape[0]:
            raise ValueError(f"Row mismatch: x={x_arr.shape[0]}, y={y_arr.shape[0]}")

        valid_y = np.isfinite(y_arr)
        x_arr = x_arr[valid_y]
        y_arr = y_arr[valid_y]
        n, d = x_arr.shape

        if n > 0:
            finite = np.isfinite(x_arr)
            counts = finite.sum(axis=0)
            sums = np.where(finite, x_arr, 0.0).sum(axis=0)
            mu = np.where(counts > 0, sums / np.maximum(counts, 1), 0.0)
            xc = np.where(finite, x_arr, mu)
            sd = xc.std(axis=0)
            sd = np.where(sd > 1e-8, sd, 1.0)
        else:
            mu = np.zeros(d, dtype=np.float64)
            sd = np.ones(d, dtype=np.float64)
            xc = x_arr

        reg_l2 = float(l2)
        if n == 0 or np.unique(y_arr).size < 2:
            rate = float(np.clip(np.mean(y_arr), 1e-4, 1.0 - 1e-4)) if n > 0 else 0.014
            b0 = float(logit(rate))
            return cls(
                mean=tuple(float(v) for v in mu),
                std=tuple(float(v) for v in sd),
                coef=(b0, *([0.0] * d)),
                l2=reg_l2,
            )

        xs = np.column_stack([np.ones(n, dtype=np.float64), (xc - mu) / sd])

        def _obj_grad(w: np.ndarray) -> tuple[float, np.ndarray]:
            s = xs @ w
            ll = float(np.mean(np.logaddexp(0.0, s) - y_arr * s))
            reg = 0.5 * reg_l2 * float(np.sum(w[1:] ** 2))
            p = expit(s)
            grad = (xs.T @ (p - y_arr)) / float(n)
            grad[1:] += reg_l2 * w[1:]
            return ll + reg, grad

        w0 = np.zeros(d + 1, dtype=np.float64)
        w0[0] = float(logit(np.clip(np.mean(y_arr), 1e-4, 1.0 - 1e-4)))
        res = optimize.minimize(_obj_grad, w0, jac=True, method="L-BFGS-B")
        w_hat = res.x if np.all(np.isfinite(res.x)) else w0
        return cls(
            mean=tuple(float(v) for v in mu),
            std=tuple(float(v) for v in sd),
            coef=tuple(float(v) for v in w_hat),
            l2=reg_l2,
        )

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        """Predict probabilities clipped to ``[1e-6, 1 - 1e-6]``."""
        x_arr = np.asarray(x, dtype=np.float64)
        if x_arr.ndim == 1:
            x_arr = x_arr[None, :]
        mu = np.asarray(self.mean, dtype=np.float64)
        sd = np.asarray(self.std, dtype=np.float64)
        w = np.asarray(self.coef, dtype=np.float64)
        xc = np.where(np.isfinite(x_arr), x_arr, mu)
        s = w[0] + ((xc - mu) / sd) @ w[1:]
        return np.asarray(np.clip(expit(s), _PROB_EPS, 1.0 - _PROB_EPS), dtype=np.float64)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mean": list(self.mean),
            "std": list(self.std),
            "coef": list(self.coef),
            "l2": float(self.l2),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StandardizedL2LogReg:
        mean = tuple(float(v) for v in data["mean"])
        std = tuple(float(v) for v in data["std"])
        coef = tuple(float(v) for v in data["coef"])
        l2 = float(data.get("l2", 0.001))
        if len(mean) != len(std) or len(coef) != len(mean) + 1:
            raise ValueError(
                f"StandardizedL2LogReg shape mismatch: mean={len(mean)}, std={len(std)}, "
                f"coef={len(coef)}"
            )
        if not (all(math.isfinite(v) for v in mean) and all(math.isfinite(v) for v in coef)):
            raise ValueError("StandardizedL2LogReg mean/coef must be finite")
        if any(not math.isfinite(v) or v <= 0.0 for v in std):
            raise ValueError("StandardizedL2LogReg std must be finite and strictly positive")
        if not math.isfinite(l2) or l2 < 0.0:
            raise ValueError("StandardizedL2LogReg l2 must be finite and nonnegative")
        return cls(mean=mean, std=std, coef=coef, l2=l2)


def build_hazard_dataset(
    records: Sequence[Any],
    *,
    min_year: int = 2015,
    max_year: int = 2025,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, np.ndarray], HazardStreamV5]:
    """Build the strictly causal player-side hazard dataset from duck-typed match records.

    Processes eligible records in ``(query_day, round_sort)`` batches: extracts features
    for both sides of started matches in ``[min_year, max_year]`` first, then updates
    :class:`HazardStreamV5` with every match in the batch (including walkovers).
    """
    eligible = [
        r
        for r in records
        if not r.is_team
        and not r.is_united_cup
        and r.tier in HAZARD_TIERS
        and int(r.status) not in _SKIP_STATUSES
    ]
    eligible.sort(key=lambda r: (int(r.query_day), int(r.round_sort), str(r.tourney_id), r.row_id))

    stream = HazardStreamV5()
    x_rows: list[np.ndarray] = []
    y_ret_list: list[int] = []
    y_lt1_list: list[int] = []
    meta_row_id: list[Any] = []
    meta_tid: list[str] = []
    meta_season: list[int] = []
    meta_week: list[str] = []
    meta_tier: list[str] = []
    meta_bo: list[int] = []
    meta_any_ret: list[int] = []

    n = len(eligible)
    i = 0
    while i < n:
        d_cur = int(eligible[i].query_day)
        rs_cur = int(eligible[i].round_sort)
        j = i
        while (
            j < n and int(eligible[j].query_day) == d_cur and int(eligible[j].round_sort) == rs_cur
        ):
            j += 1

        iso = dt.date.fromordinal(d_cur + EPOCH_ORDINAL).isocalendar()
        iso_week = f"{iso.year}-W{iso.week:02d}"

        for k in range(i, j):
            r = eligible[k]
            st_code = int(r.status)
            season = int(r.season)
            if st_code not in _STARTED_STATUSES or not (min_year <= season <= max_year):
                continue

            x_w, x_l = stream.extract_pair_features(
                pa=int(r.winner_id),
                pb=int(r.loser_id),
                day=d_cur,
                month=int(r.month),
                tourney_id=str(r.tourney_id),
                round_name=str(r.round_name),
                round_sort=rs_cur,
                tier=str(r.tier),
                tourney_level=str(r.tourney_level),
                surface=str(r.surface),
                indoor=int(r.indoor),
                best_of=int(r.best_of),
                age_a=r.w_age,
                age_b=r.l_age,
                height_a=r.w_ht,
                height_b=r.l_ht,
                rank_a=r.w_rank,
                rank_b=r.l_rank,
                entry_a=r.w_entry,
                entry_b=r.l_entry,
            )
            is_ret = 1 if st_code == table.RETIRED else 0
            comp_sets = int(r.sw) + int(r.sl)
            loser_lt1 = 1 if (is_ret == 1 and comp_sets == 0) else 0

            x_rows.append(x_w)
            y_ret_list.append(0)
            y_lt1_list.append(0)
            x_rows.append(x_l)
            y_ret_list.append(is_ret)
            y_lt1_list.append(loser_lt1)

            for _ in range(2):
                meta_row_id.append(r.row_id)
                meta_tid.append(str(r.tourney_id))
                meta_season.append(season)
                meta_week.append(iso_week)
                meta_tier.append(str(r.tier))
                meta_bo.append(int(r.best_of))
                meta_any_ret.append(is_ret)

        for k in range(i, j):
            r = eligible[k]
            stream.observe_match(
                day=d_cur,
                tourney_id=str(r.tourney_id),
                round_sort=rs_cur,
                tier=str(r.tier),
                status=int(r.status),
                winner_id=int(r.winner_id),
                loser_id=int(r.loser_id),
                best_of=int(r.best_of),
                completed_sets=int(r.sw) + int(r.sl),
                total_games=int(r.gw) + int(r.gl),
                minutes=r.minutes,
                est_mins=r.est_mins,
                is_team=False,
                is_united_cup=bool(r.is_united_cup),
            )

        i = j

    if x_rows:
        x_mat = np.vstack(x_rows).astype(np.float64, copy=False)
    else:
        x_mat = np.empty((0, len(HAZARD_FEATURE_NAMES)), dtype=np.float64)

    y_ret = np.asarray(y_ret_list, dtype=np.int64)
    y_lt1 = np.asarray(y_lt1_list, dtype=np.int64)
    meta: dict[str, np.ndarray] = {
        "row_id": np.asarray(meta_row_id),
        "tourney_id": np.asarray(meta_tid, dtype=str),
        "season": np.asarray(meta_season, dtype=np.int64),
        "iso_week": np.asarray(meta_week, dtype=str),
        "tier": np.asarray(meta_tier, dtype=str),
        "best_of": np.asarray(meta_bo, dtype=np.int64),
        "match_any_ret": np.asarray(meta_any_ret, dtype=np.int64),
    }
    return x_mat, y_ret, y_lt1, meta, stream


@dataclass(frozen=True)
class HazardHeadV5:
    """Aggregate-only ``I20`` match completion-risk head (JSON-serializable, no pickle)."""

    model: StandardizedL2LogReg
    frac_lt1set: dict[str, float]
    l2: float = 0.001
    method: str = "I20_LR_WALKFWD"

    def _predict_side_internal(self, x: np.ndarray) -> np.ndarray:
        """Private per-side prediction helper for internal training/benchmarking only."""
        return self.model.predict_proba(x)

    def frac_for(self, tier: str, best_of: int) -> float:
        """Look up the before-Set-1 retirement share for ``(tier, best_of)``."""
        key = f"{tier}_bo{int(best_of)}"
        if key in self.frac_lt1set:
            return float(self.frac_lt1set[key])
        fallback = f"{tier}_bo3"
        if fallback in self.frac_lt1set:
            return float(self.frac_lt1set[fallback])
        return float(self.frac_lt1set.get("default", DEFAULT_FRAC_LT1SET["default"]))

    def predict_match_risk(
        self,
        x_a: np.ndarray,
        x_b: np.ndarray,
        *,
        tier: str = "tour",
        best_of: int = 3,
    ) -> MatchCompletionRisk:
        """Combine both sides' internal hazards into symmetric aggregate match risk."""
        xa = np.asarray(x_a, dtype=np.float64).ravel()
        xb = np.asarray(x_b, dtype=np.float64).ravel()
        _ra = float(self._predict_side_internal(xa[None, :])[0])
        _rb = float(self._predict_side_internal(xb[None, :])[0])
        p_inc = float(np.clip(1.0 - (1.0 - _ra) * (1.0 - _rb), _PROB_EPS, 0.99))
        del _ra, _rb

        bo_int = int(best_of)
        tier_str = str(tier)
        frac = float(np.clip(self.frac_for(tier_str, bo_int), 0.0, 1.0))
        p_b1 = p_inc * frac
        p_a1 = p_inc - p_b1
        return MatchCompletionRisk(
            p_incomplete=p_inc,
            p_before_set1=p_b1,
            p_after_set1=p_a1,
            frac_before_set1=frac,
            best_of=bo_int,
            tier=tier_str,
            settlement_note=build_settlement_note(p_inc, p_b1, p_a1),
        )

    def predict_match_risk_from_stream(
        self,
        stream: HazardStreamV5,
        **kwargs: Any,
    ) -> MatchCompletionRisk:
        """Extract paired features from ``stream`` and return aggregate completion risk."""
        x_a, x_b = stream.extract_pair_features(**kwargs)
        return self.predict_match_risk(
            x_a,
            x_b,
            tier=str(kwargs.get("tier", "tour")),
            best_of=int(kwargs.get("best_of", 3)),
        )

    @classmethod
    def fit_from_records(
        cls,
        records: Sequence[Any],
        *,
        train_min_year: int = 2015,
        train_max_year: int = 2025,
        l2: float = 0.001,
    ) -> tuple[HazardHeadV5, HazardStreamV5]:
        """Fit ``HazardHeadV5`` and return ``(head, stream)`` from duck-typed records."""
        x_mat, y_ret, y_lt1, meta, stream = build_hazard_dataset(
            records, min_year=train_min_year, max_year=train_max_year
        )
        reg_l2 = float(l2)
        model = StandardizedL2LogReg.fit(x_mat, y_ret.astype(np.float64), l2=reg_l2)

        frac_lt1set = dict(DEFAULT_FRAC_LT1SET)
        ret_mask = y_ret == 1
        tiers_arr = meta["tier"]
        bo_arr = meta["best_of"]
        for tr_name in sorted(HAZARD_TIERS):
            for bo_val in (3, 5):
                bucket = ret_mask & (tiers_arr == tr_name) & (bo_arr == bo_val)
                n_ret = int(bucket.sum())
                if n_ret >= _MIN_RET_PER_BUCKET:
                    frac_lt1set[f"{tr_name}_bo{bo_val}"] = float(y_lt1[bucket].sum() / n_ret)
        total_ret = int(ret_mask.sum())
        if total_ret >= _MIN_RET_PER_BUCKET:
            frac_lt1set["default"] = float(y_lt1[ret_mask].sum() / total_ret)

        return cls(model=model, frac_lt1set=frac_lt1set, l2=reg_l2), stream

    @classmethod
    def default_prior(cls) -> HazardHeadV5:
        """Return a zero-slope prior (~1.4% side / ~2.8% aggregate match risk)."""
        d = len(HAZARD_FEATURE_NAMES)
        b0 = float(logit(0.014))
        model = StandardizedL2LogReg(
            mean=(0.0,) * d,
            std=(1.0,) * d,
            coef=(b0, *([0.0] * d)),
            l2=0.001,
        )
        return cls(model=model, frac_lt1set=dict(DEFAULT_FRAC_LT1SET), l2=0.001)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": str(self.method),
            "l2": float(self.l2),
            "model": self.model.to_dict(),
            "frac_lt1set": {str(k): float(v) for k, v in self.frac_lt1set.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HazardHeadV5:
        raw_frac = data.get("frac_lt1set", DEFAULT_FRAC_LT1SET)
        return cls(
            model=StandardizedL2LogReg.from_dict(data["model"]),
            frac_lt1set={str(k): float(v) for k, v in raw_frac.items()},
            l2=float(data.get("l2", 0.001)),
            method=str(data.get("method", "I20_LR_WALKFWD")),
        )
