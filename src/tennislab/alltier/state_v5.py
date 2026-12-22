"""Alcaraz 5.0 strictly causal all-tier streaming state and Option C precedence engine.

Builds directly on the frozen Alcaraz V3/V4 domain filters (:mod:`tennislab.alltier.table`,
:mod:`tennislab.alltier.kalman_v2`, :mod:`tennislab.alltier.kalman_v25`,
:mod:`tennislab.alltier.features_v3`, :mod:`tennislab.alltier.features_v4`) without mutating
any frozen V1--V4 module, adding:

1. **V5-only data-hygiene fixes (frozen V4 functions untouched):**
   - :func:`fill_indoor_static_v5` and :func:`resolve_host_ioc_v5` strip trailing ``" CH"``
     and ``" Q"`` suffixes, recognize ``Carpet`` as indoor, include unambiguous static indoor
     Challenger venues, and keep the 2003--2004 Houston Masters Cup outdoor.
   - :data:`PLAYED_UNSPLIT` sentinel (code ``6``) prevents unsplit Futures rows from being
     silently stamped ``COMPLETED`` (``is_retired = 0``) or overwriting ``ret_last`` with ``0``.
   - :func:`is_qualifying_round` matches strictly against ``Q1``--``Q4`` (never ``QF``).
2. **Option C strictly causal same-event player-precedence release:**
   - For any non-round-robin, non-team target match ``(pa, pb)`` in tournament ``tourney_id`` at
     ``round_sort``, keeps all global/shared accumulators (``k25.mu/venues``, ``k2.mu/venues``,
     ``p2ac.g_*``, ``base.pool_*``) strictly frozen at ``cut_loc = query_day - lag_days``.
   - Releases only strictly earlier same-event matches (``pm.tourney_id == tourney_id``,
     ``pm.round_name != "RR"``, ``pm.round_sort < round_sort``, ``pm.avail_day > cut_loc``,
     ``pm.tier in {"qualifying", "tour", "challenger"}``) involving ``pa`` or ``pb``, stamped
     at ``ms_eff = query_day - 1``, on shallow-cloned scratch player states and restored after
     every step and in ``finally:`` so persistent stream state stays bit-exact untouched.
   - Deduplicates and sorts precedence rows canonically, invariant to swapping ``pa`` and ``pb``.
3. **Fail-closed custody guard:**
   - :func:`load_archive_records_v5` refuses ``max_year > 2025`` unless ``allow_post_2025=True``
     is passed explicitly, never opens 2026 archive members or ``atp_rankings_current.csv`` under
     the default seal, and drops any row whose ``tourney_date`` year exceeds ``max_year``.
4. **Compact pickle-free snapshot persistence and fuzzy player-name resolution** for
   :func:`tennislab.predict_match`.
"""

from __future__ import annotations

import bisect
import csv
import datetime as dt
import difflib
import hashlib
import io
import math
import re
import tarfile
import unicodedata
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from tennislab.alltier import (
    features_v3,
    features_v4,
    kalman_v2,
    kalman_v25,
    pointmodel,
    public_state,
    table,
    tournaments_v5,
)
from tennislab.alltier.source import (
    EPOCH_ORDINAL,
    FAMILIES,
    HANDS,
    PLAYERS_MEMBER,
    QUALIFYING_ROUNDS,
    UNKNOWN_EDITION_OFFSET,
    compact_date,
    day_iso,
    iso_day,
    number,
    tier_of_lower,
    tour_offset,
)
from tennislab.chain.common import ChainError

# ------------------------------------------------------------------ constants & guards

MAX_SEALED_YEAR: int = 2025
PLAYED_UNSPLIT: int = 6
STATUS_V5: tuple[str, ...] = (*table.STATUS, "played_unsplit")
PRECEDENCE_TIERS: frozenset[str] = frozenset({"qualifying", "tour", "challenger"})
MODEL_TIERS: tuple[str, ...] = ("tour", "qualifying", "challenger")
SURFACES: tuple[str, ...] = table.SURFACES
TIER_CODE: dict[str, int] = dict(table.TIER_CODE)
TIER_WEIGHT: dict[str, float] = dict(table.TIER_WEIGHT)
NEWCOMER_ELO: dict[str, float] = dict(table.NEWCOMER_ELO)
ROUND_SORT: dict[str, int] = dict(table.ROUND_SORT)
ROUND_CODE: dict[str, int] = dict(table.ROUND_CODE)
LEVELS: tuple[str, ...] = table.LEVELS
ENTRY_CODES: tuple[str, ...] = table.ENTRY_CODES
LAG_DAYS: int = table.LAG_DAYS

_MISSING = object()
_SPACE_PUNCT_RE = re.compile(r"[^a-z0-9]+")

TEAM_OFFSET_ATPCUP: dict[str, int] = {"RR": 3, "QF": 4, "SF": 5, "F": 6}
TEAM_OFFSET_WTC: dict[str, int] = {"RR": 5, "F": 6}
UNITED_CUP_CODE: str = "9900"

# Unambiguous static indoor Hard Challenger venues (added strictly on the V5 path).
CHALLENGER_INDOOR_NAMES_V5: frozenset[str] = frozenset(
    {
        "Bergamo",
        "Brest",
        "Champaign",
        "Charlottesville",
        "Cherbourg",
        "Cleveland",
        "Columbus",
        "Drummondville",
        "Eckental",
        "Helsinki",
        "Ismaning",
        "Knoxville",
        "Mouilleron",
        "Orleans",
        "Ortisei",
        "Pau",
        "Quimper",
        "Rennes",
        "Roanne",
        "Saint-Brieuc",
        "Vendee",
    }
)
KNOWN_INDOOR_NAMES_V5: frozenset[str] = kalman_v25.KNOWN_INDOOR_NAMES | CHALLENGER_INDOOR_NAMES_V5

# Base feature columns matching table.py (without legacy Kalman V1 k_* columns).
BASE_SIGNED_COLS: tuple[str, ...] = (
    "elo_all_logit",
    "elo_tour_logit",
    "elo_surface_logit",
    "elo_blend_logit",
    "rd_diff",
    "serve_rate_diff",
    "return_rate_diff",
    "serve_pts_eff_log_diff",
    "serve_skill_diff",
    "return_skill_diff",
    "oa_serve_logit_diff",
    "oa_match_logit",
    "form_win5_diff",
    "form_win10_diff",
    "form_win25_diff",
    "form_games10_diff",
    "form_games25_diff",
    "form_sets10_diff",
    "form_sets25_diff",
    "opp_elo10_logit",
    "act_n7_diff",
    "act_n14_diff",
    "act_n30_diff",
    "act_n90_diff",
    "act_days_since_diff",
    "act_unseen_diff",
    "act_ret90_diff",
    "act_ret365_diff",
    "act_wo90_diff",
    "act_wo365_diff",
    "act_days_since_ret_diff",
    "exp_c_tour_log_diff",
    "exp_c_qual_log_diff",
    "exp_c_chall_log_diff",
    "exp_c_fut_log_diff",
    "exp_titles_log_diff",
    "exp_finals_log_diff",
    "exp_slam_m_log_diff",
    "exp_masters_m_log_diff",
    "exp_top50_wins_log_diff",
    "log_rank_diff",
    "log_points_diff",
    "rank_missing_diff",
    "points_missing_diff",
    "mom28_diff",
    "mom91_diff",
    "age_diff",
    "age_sq_diff",
    "height_diff",
    "lefty_diff",
    "age_missing_diff",
    "height_missing_diff",
    "hand_missing_diff",
    "h2h_share_c",
    "h2h_surface_share_c",
    "entry_q_diff",
    "entry_ll_diff",
    "entry_wc_diff",
    "entry_pr_diff",
    "entry_se_diff",
    "entry_alt_diff",
    "seeded_diff",
    "log_seed_diff",
)

BASE_CONTEXT_COLS: tuple[str, ...] = (
    "tier_code",
    "round_code",
    "surface_hard",
    "surface_clay",
    "surface_grass",
    "surface_carpet",
    "best_of",
    "draw_size",
    "any_qualifier",
    "any_seeded",
    "h2h_n",
    "h2h_surface_n",
    "elo_all_mean",
    "rd_mean",
    *(f"level_{v}" for v in LEVELS),
)

SIGNED_COLS_V5: tuple[str, ...] = (
    *BASE_SIGNED_COLS,
    *features_v3.P1B_SIGNED_NAMES,
    *features_v3.P2A_SIGNED_NAMES,
    *features_v3.P2B_SIGNED_NAMES,
    *features_v3.P2C_SIGNED_NAMES,
    *features_v4.P4_SIGNED_NAMES,
)

CONTEXT_COLS_V5: tuple[str, ...] = (
    *BASE_CONTEXT_COLS,
    *features_v3.P1B_CONTEXT_NAMES,
    *features_v3.P2A_CONTEXT_NAMES,
    *features_v3.P2B_CONTEXT_NAMES,
    *features_v3.P2C_CONTEXT_NAMES,
    *features_v4.P4_CONTEXT_NAMES,
)

# Non-P4 V3-equivalent block used by QualFreeHGB (118 signed, 44 context).
NON_P4_SIGNED_COUNT: int = len(SIGNED_COLS_V5) - len(features_v4.P4_SIGNED_NAMES)
NON_P4_CONTEXT_COUNT: int = len(CONTEXT_COLS_V5) - len(features_v4.P4_CONTEXT_NAMES)

_SI_V5: dict[str, int] = {name: idx for idx, name in enumerate(SIGNED_COLS_V5)}
_CI_V5: dict[str, int] = {name: idx for idx, name in enumerate(CONTEXT_COLS_V5)}

TARGET_COLS_V5: tuple[str, ...] = (
    "a_won",
    "is_completed",
    "is_retired",
    "is_walkover",
    "is_played_unsplit",
    "ret_status_known",
    "has_serve_stats",
    "total_games",
    "any_tb",
)

# Reduced quote-clock columns omitted in Sprint 3 parity twin mode.
QUOTE_CLOCK_DROP_SIGNED: frozenset[str] = frozenset(
    {
        "entry_q_diff",
        "entry_ll_diff",
        "entry_wc_diff",
        "entry_pr_diff",
        "entry_se_diff",
        "entry_alt_diff",
        "seeded_diff",
        "log_seed_diff",
        "p4a_home_wc_diff",
        "p4a_home_q_diff",
    }
)
QUOTE_CLOCK_DROP_CONTEXT: frozenset[str] = frozenset({"round_code", "any_qualifier", "any_seeded"})

_ARCHIVE_CORE_FIELDS: tuple[str, ...] = (
    "tourney_id",
    "tourney_name",
    "surface",
    "draw_size",
    "tourney_level",
    "tourney_date",
    "match_num",
    "winner_id",
    "loser_id",
    "score",
    "best_of",
    "round",
)


class V5CustodyError(ChainError):
    """Raised when a V5 loader or engine request violates the post-2025 custody seal."""


class V5PrecedenceError(ChainError):
    """Raised when an invalid or leaky precedence match is supplied to Option C."""


class PlayerResolutionError(ValueError):
    """Raised when a player name cannot be uniquely resolved against the bundle directory."""

    def __init__(self, query: str, suggestions: Sequence[str] = (), *, ambiguous: bool = False):
        self.query = query
        self.suggestions = tuple(suggestions)
        self.ambiguous = ambiguous
        kind = "Ambiguous player name" if ambiguous else "Unknown player"
        hint = f" Did you mean: {', '.join(self.suggestions)}?" if self.suggestions else ""
        super().__init__(f"{kind}: {query!r}.{hint}")


# ------------------------------------------------------------------ V5 hygiene helpers


def strip_tourney_suffix(name: str) -> str:
    """Strip trailing ``' Q'`` and ``' CH'`` suffixes repeatedly."""
    out = str(name).strip()
    while True:
        if out.endswith(" CH"):
            out = out[:-3].strip()
        elif out.endswith(" Q"):
            out = out[:-2].strip()
        else:
            return out


def is_qualifying_round(round_name: str) -> bool:
    """True strictly for qualifying rounds ``Q1``--``Q4`` (never ``QF``)."""
    return str(round_name).strip().upper() in QUALIFYING_ROUNDS


def fill_indoor_static_v5(
    indoor: Sequence[int] | np.ndarray,
    tourney_names: Sequence[str],
    surfaces: Sequence[str],
    seasons: Sequence[int] | None = None,
) -> np.ndarray:
    """V5 static indoor classification (strips ``' CH'``/``' Q'`` and treats Carpet as indoor).

    Preserves explicit ``0``/``1`` flags and keeps the 2003--2004 Houston Masters Cup outdoor.
    Does not mutate or replace :func:`tennislab.alltier.kalman_v25.fill_indoor_static`.
    """
    out = np.asarray(indoor, dtype=np.int8).copy()
    n = len(out)
    yrs = seasons if seasons is not None else [0] * n
    for i in range(n):
        if out[i] != -1:
            continue
        sf = str(surfaces[i]).strip()
        if sf not in ("Hard", "Carpet"):
            continue
        base = strip_tourney_suffix(tourney_names[i])
        if base in ("Masters Cup", "Tour Finals") and int(yrs[i]) in (2003, 2004):
            out[i] = 0
            continue
        if sf == "Carpet":
            out[i] = 1
            continue
        if base in KNOWN_INDOOR_NAMES_V5 or "Indoor" in base:
            out[i] = 1
    return out


def resolve_host_ioc_v5(tourney_name: str, season: int) -> str | None:
    """Static pre-match host IOC lookup stripping ``' CH'`` and ``' Q'`` suffixes."""
    return features_v4.resolve_host_ioc(strip_tourney_suffix(tourney_name), int(season))


def parse_score_v5(
    score: str, *, unsplit_played: bool = False, tier: str = ""
) -> tuple[int, int, int, int, int, int, int]:
    """Return ``(status, gw, gl, sw, sl, tb_w, tb_l)`` with explicit ``PLAYED_UNSPLIT`` support."""
    text = (score or "").strip()
    if text.upper() == "PLAYED_UNSPLIT":
        return PLAYED_UNSPLIT, 0, 0, 0, 0, 0, 0
    st, gw, gl, sw, sl = table.parse_score(text)
    upper = {tok.upper().rstrip(".") for tok in text.replace("&nbsp;", " ").split()}
    if unsplit_played and st in (table.UNKNOWN, table.ABANDONED):
        return PLAYED_UNSPLIT, 0, 0, 0, 0, 0, 0
    if tier == "futures" and gw == 0 and gl == 0:
        if st == table.ABANDONED and "PLAYED" in upper:
            return PLAYED_UNSPLIT, 0, 0, 0, 0, 0, 0
        if st == table.UNKNOWN and not text:
            return PLAYED_UNSPLIT, 0, 0, 0, 0, 0, 0
    tb_w = tb_l = 0
    if st in (table.COMPLETED, table.RETIRED):
        for tok in text.replace("&nbsp;", " ").split():
            match = features_v3.TB_SET_RE.match(tok)
            if match:
                g1, g2 = int(match.group(1)), int(match.group(2))
                if g1 == 7 and g2 == 6:
                    tb_w += 1
                elif g1 == 6 and g2 == 7:
                    tb_l += 1
    return st, gw, gl, sw, sl, tb_w, tb_l


def _estimate_minutes_scalar(
    minutes_raw: float, status: int, stats_ok: bool, tot_svpt: float, tot_games: float
) -> float:
    if status in (table.WALKOVER, table.UNKNOWN):
        return 0.0
    if status == PLAYED_UNSPLIT and tot_games <= 0.0 and not stats_ok:
        return 0.0
    if math.isfinite(minutes_raw) and 10.0 <= minutes_raw <= 360.0:
        return minutes_raw
    if stats_ok:
        return float(min(360.0, max(15.0, 0.68 * tot_svpt)))
    if tot_games > 0.0:
        return float(min(360.0, max(15.0, 4.1 * tot_games)))
    return 0.0


def _venue_code(tourney_id: str, tier: str, is_team: bool) -> str | None:
    if tier == "tour" and not is_team and "-" in tourney_id:
        return tourney_id.split("-", 1)[1]
    return None


def _date_parts(day: int) -> tuple[int, int, int]:
    """Return ``(year, month, doy_zero_based)`` for an epoch day."""
    d = dt.date.fromordinal(day + EPOCH_ORDINAL)
    return d.year, d.month, d.timetuple().tm_yday - 1


def _assert_year_allowed(year: int, *, max_year: int, allow_post_2025: bool, label: str) -> None:
    if year > max_year:
        raise V5CustodyError(f"{label} requests year {year} beyond configured max_year={max_year}.")
    if not allow_post_2025 and (year > MAX_SEALED_YEAR or max_year > MAX_SEALED_YEAR):
        raise V5CustodyError(
            f"2026+ custody seal active: {label} requests year {year} (max_year={max_year}). "
            "Pass allow_post_2025=True only for an explicit, post-freeze evaluation."
        )


def _normalize_name(text: str) -> str:
    folded = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return _SPACE_PUNCT_RE.sub(" ", folded.lower()).strip()


def _safe_float(text: str | None) -> float:
    if text is None:
        return math.nan
    return number(str(text).strip())


def _safe_int(text: str | None, default: int = -1) -> int:
    val = _safe_float(text)
    if not math.isfinite(val):
        return default
    return int(val)


def _sanitize_json_float(val: float) -> float | None:
    return float(val) if math.isfinite(val) else None


def _restore_json_float(val: Any) -> float:
    return math.nan if val is None else float(val)


# ------------------------------------------------------------------ data records


@dataclass(slots=True)
class MatchRecord:
    """One match row used by the V5 streaming state, Option C engine, and heads."""

    row_id: str
    family: str
    season: int
    tier: str
    tourney_id: str
    tourney_name: str
    tourney_level: str
    match_num: int
    surface: str
    indoor: int
    best_of: int
    draw_size: float
    round_name: str
    round_sort: int
    tourney_day: int
    query_day: int
    avail_day: int
    year: int
    month: int
    doy: int
    avail_year: int
    avail_month: int
    is_team: bool
    is_united_cup: bool
    venue_code: str | None
    host_ioc: str | None
    lab_match_id: str
    player_a: int
    player_b: int
    winner_id: int
    loser_id: int
    status: int
    unsplit_played: bool
    played: bool
    comp_or_ret: bool
    is_comp: bool
    is_ret: bool
    is_wo: bool
    ret_status_known: bool
    gw: float
    gl: float
    sw: int
    sl: int
    tb_w: int
    tb_l: int
    any_tb: int
    minutes: float
    est_mins: float
    stats_ok: bool
    anat_ok: bool
    bp_ok: bool
    w_svpt: float
    w_svwon: float
    w_1stin: float
    w_1stwon: float
    w_2ndwon: float
    w_ace: float
    w_df: float
    w_bps: float
    w_bpf: float
    l_svpt: float
    l_svwon: float
    l_1stin: float
    l_1stwon: float
    l_2ndwon: float
    l_ace: float
    l_df: float
    l_bps: float
    l_bpf: float
    w_rank: float
    l_rank: float
    w_rank_pts: float
    l_rank_pts: float
    w_age: float
    l_age: float
    w_ht: float
    l_ht: float
    w_hand: str
    l_hand: str
    w_ioc: str
    l_ioc: str
    w_entry: str
    l_entry: str
    w_seed: float
    l_seed: float


@dataclass(slots=True)
class PlayerEntry:
    """Compact player metadata stored in a V5 bundle for inference and name lookup."""

    player_id: int
    name: str
    hand: str = ""
    height: float = math.nan
    dob_day: float = math.nan
    ioc: str = ""
    age_ref: float = math.nan
    age_ref_day: int = 0
    last_rank: float = math.nan
    last_rank_pts: float = math.nan
    last_rank_day: int = 0
    last_match_day: int = -100_000
    n_tour_matches: int = 0
    n_total_matches: int = 0

    def age_at(self, day: int) -> float:
        if math.isfinite(self.dob_day):
            age = (day - self.dob_day) / 365.25
            return age if 13.0 <= age <= 60.0 else math.nan
        if math.isfinite(self.age_ref):
            age = self.age_ref + (day - self.age_ref_day) / 365.25
            return age if 13.0 <= age <= 60.0 else math.nan
        return math.nan

    def to_list(self) -> list[Any]:
        return [
            int(self.player_id),
            self.name,
            self.hand,
            _sanitize_json_float(self.height),
            _sanitize_json_float(self.dob_day),
            self.ioc,
            _sanitize_json_float(self.age_ref),
            int(self.age_ref_day),
            _sanitize_json_float(self.last_rank),
            _sanitize_json_float(self.last_rank_pts),
            int(self.last_rank_day),
            int(self.last_match_day),
            int(self.n_tour_matches),
            int(self.n_total_matches),
        ]

    @classmethod
    def from_list(cls, row: Sequence[Any]) -> PlayerEntry:
        return cls(
            player_id=int(row[0]),
            name=str(row[1]),
            hand=str(row[2] or ""),
            height=_restore_json_float(row[3]),
            dob_day=_restore_json_float(row[4]),
            ioc=str(row[5] or ""),
            age_ref=_restore_json_float(row[6]),
            age_ref_day=int(row[7]),
            last_rank=_restore_json_float(row[8]),
            last_rank_pts=_restore_json_float(row[9]),
            last_rank_day=int(row[10]),
            last_match_day=int(row[11]),
            n_tour_matches=int(row[12]),
            n_total_matches=int(row[13]),
        )


class PlayerDirectory:
    """Fuzzy player-name resolver backed by the snapshot's known player metadata."""

    def __init__(self, entries: Iterable[PlayerEntry], *, cutoff_day: int = 0) -> None:
        self.cutoff_day = int(cutoff_day)
        self.by_id: dict[int, PlayerEntry] = {e.player_id: e for e in entries}
        self._by_full: dict[str, list[int]] = defaultdict(list)
        self._by_surname: dict[str, list[int]] = defaultdict(list)
        self._norm_names: dict[int, str] = {}
        for pid, entry in self.by_id.items():
            norm = _normalize_name(entry.name)
            if not norm:
                continue
            self._norm_names[pid] = norm
            self._by_full[norm].append(pid)
            parts = norm.split()
            if parts:
                self._by_surname[parts[-1]].append(pid)
                if len(parts) >= 3:
                    self._by_surname[" ".join(parts[-2:])].append(pid)
        self._all_norm_keys: tuple[str, ...] = tuple(self._by_full.keys())

    def _sort_key(self, pid: int) -> tuple[int, float, int, int, str]:
        e = self.by_id[pid]
        active = 0 if (self.cutoff_day - e.last_match_day) <= 3 * 365 else 1
        rnk = e.last_rank if (math.isfinite(e.last_rank) and e.last_rank > 0) else 10_000.0
        return (active, rnk, -e.n_tour_matches, -e.n_total_matches, e.name)

    def _top_names(self, pids: Iterable[int], limit: int = 5) -> list[str]:
        ordered = sorted(set(pids), key=self._sort_key)
        return [self.by_id[p].name for p in ordered[:limit]]

    def resolve(self, query: str, *, strict_surname: bool = False) -> PlayerEntry:
        raw = str(query).strip()
        if not raw:
            raise PlayerResolutionError(query, ())
        if raw.isascii() and raw.isdigit() and int(raw) in self.by_id:
            return self.by_id[int(raw)]
        norm = _normalize_name(raw)
        if not norm:
            raise PlayerResolutionError(query, ())

        # 1. Exact normalized full name.
        full_hits = self._by_full.get(norm, [])
        if len(full_hits) == 1:
            return self.by_id[full_hits[0]]
        if len(full_hits) > 1:
            ordered = sorted(set(full_hits), key=self._sort_key)[:5]
            labels = [f"{self.by_id[p].name} ({self.by_id[p].ioc or '?'}, id {p})" for p in ordered]
            raise PlayerResolutionError(raw, labels, ambiguous=True)

        # 2. Exact surname match (auto-disambiguate only if exactly 1 is recently active on tour).
        sur_hits = self._by_surname.get(norm, [])
        if len(sur_hits) == 1:
            return self.by_id[sur_hits[0]]
        if len(sur_hits) > 1:
            if not strict_surname and self.cutoff_day > 0:
                active = [
                    p
                    for p in sur_hits
                    if (self.cutoff_day - self.by_id[p].last_match_day) <= 3 * 365
                    and self.by_id[p].n_tour_matches > 0
                ]
                if len(active) == 1:
                    return self.by_id[active[0]]
            raise PlayerResolutionError(raw, self._top_names(sur_hits), ambiguous=True)

        # 3. Prefix match on normalized full name (e.g. "Carlos Alc").
        if len(norm) >= 3:
            pref_hits = [pid for pid, nm in self._norm_names.items() if nm.startswith(norm)]
            if len(pref_hits) == 1:
                return self.by_id[pref_hits[0]]
            if 1 < len(pref_hits) <= 8:
                raise PlayerResolutionError(raw, self._top_names(pref_hits), ambiguous=True)

        # 4. Fuzzy suggestions (full name + surname).
        cand_pids: set[int] = set()
        for match_key in difflib.get_close_matches(norm, self._all_norm_keys, n=8, cutoff=0.58):
            cand_pids.update(self._by_full[match_key])
        tokens = norm.split()
        if tokens:
            for match_key in difflib.get_close_matches(
                tokens[-1], list(self._by_surname.keys()), n=8, cutoff=0.72
            ):
                cand_pids.update(self._by_surname[match_key])
        if len(norm) >= 4:
            for pid, nm in self._norm_names.items():
                if norm in nm:
                    cand_pids.add(pid)
        raise PlayerResolutionError(raw, self._top_names(cand_pids, limit=5), ambiguous=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cutoff_day": self.cutoff_day,
            "players": [
                e.to_list() for e in sorted(self.by_id.values(), key=lambda x: x.player_id)
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PlayerDirectory:
        entries = [PlayerEntry.from_list(row) for row in data.get("players", ())]
        return cls(entries, cutoff_day=int(data.get("cutoff_day", 0)))


# ------------------------------------------------------------------ archive loader


def _read_format_indoor(path: Path, max_year: int) -> dict[str, int]:
    out: dict[str, int] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        hdr = next(reader, None)
        if not hdr:
            return out
        si, ki, ci = hdr.index("season"), hdr.index("source_key"), hdr.index("court_recorded")
        for row in reader:
            if not row or int(row[si]) > max_year:
                continue
            val = row[ci].strip()
            if val == "Indoor":
                out[row[ki]] = 1
            elif val == "Outdoor":
                out[row[ki]] = 0
    return out


def _read_panel_dates(path: Path, max_year: int) -> dict[str, tuple[str, int, int, int]]:
    out: dict[str, tuple[str, int, int, int]] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        hdr = next(reader, None)
        if not hdr:
            return out
        idx = {name: i for i, name in enumerate(hdr)}
        si = idx["season"]
        for row in reader:
            if not row or int(row[si]) > max_year:
                continue
            out[row[idx["source_key"]]] = (
                row[idx["match_id"]],
                iso_day(row[idx["match_date"]]),
                int(row[idx["player_a"]]),
                int(row[idx["player_b"]]),
            )
    return out


def _read_tier_results_dates(path: Path, max_year: int) -> dict[tuple[str, str], tuple[int, str]]:
    import gzip

    opener = gzip.open if path.suffix == ".gz" else open
    out: dict[tuple[str, str], tuple[int, str]] = {}
    with opener(path, "rt", newline="", encoding="utf-8") as handle:  # type: ignore[call-overload]
        reader = csv.reader(handle)
        hdr = next(reader, None)
        if not hdr:
            return out
        idx = {name: i for i, name in enumerate(hdr)}
        si, mi, di, ti = idx["season"], idx["match_id"], idx["date"], idx["tier"]
        for row in reader:
            if not row or int(row[si]) > max_year:
                continue
            parts = row[mi].split(":", 2)
            if len(parts) != 3:
                continue
            out[(parts[1], parts[2])] = (iso_day(row[di]), row[ti])
    return out


def _open_archive_members(
    archive_path: Path,
    wanted: Sequence[tuple[str, int, str]],
    *,
    max_year: int,
    allow_post_2025: bool,
    include_rankings: bool,
) -> tuple[dict[str, bytes], bytes | None, dict[str, bytes], str | None]:
    """Read strictly permitted CSV bytes from a Sackmann tarball or unpacked directory."""
    wanted_set = {rel for _, _, rel in wanted}
    ranking_decades = (
        "atp/atp_rankings_70s.csv",
        "atp/atp_rankings_80s.csv",
        "atp/atp_rankings_90s.csv",
        "atp/atp_rankings_00s.csv",
        "atp/atp_rankings_10s.csv",
        "atp/atp_rankings_20s.csv",
    )
    if include_rankings and allow_post_2025:
        ranking_decades = (*ranking_decades, "atp/atp_rankings_current.csv")
    ranking_set = set(ranking_decades) if include_rankings else set()

    for _, yr, rel in wanted:
        _assert_year_allowed(yr, max_year=max_year, allow_post_2025=allow_post_2025, label=rel)
        if not allow_post_2025 and "2026" in rel:
            raise V5CustodyError(f"Refusing to open 2026 archive member: {rel}")

    payloads: dict[str, bytes] = {}
    players_bytes: bytes | None = None
    rankings_bytes: dict[str, bytes] = {}
    archive_sha: str | None = None

    if archive_path.is_file():
        digest = hashlib.sha256()
        with archive_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        archive_sha = digest.hexdigest()

        with tarfile.open(archive_path, "r:gz") as tf:
            members = [m for m in tf.getmembers() if m.isfile()]
            wanted_by_base = {Path(rel).name: rel for rel in wanted_set}
            ranking_by_base = {Path(rel).name: rel for rel in ranking_set}
            players_base = Path(PLAYERS_MEMBER).name
            prefix = ""
            flat_prefix: str | None = None
            for m in members:
                if "/atp/atp_matches_" in m.name:
                    prefix = m.name.split("atp/atp_matches_", 1)[0]
                    break
                if m.name.startswith("atp/atp_matches_"):
                    prefix = ""
                    break
            else:
                for m in members:
                    base = Path(m.name).name
                    if base.startswith("atp_matches_") and base.endswith(".csv"):
                        flat_prefix = m.name[: len(m.name) - len(base)]
                        break
            for m in members:
                if flat_prefix is not None:
                    if not m.name.startswith(flat_prefix):
                        continue
                    rel_raw = m.name[len(flat_prefix) :]
                    if "/" in rel_raw:
                        continue
                    if rel_raw == players_base:
                        rel = PLAYERS_MEMBER
                    elif rel_raw in ranking_by_base:
                        rel = ranking_by_base[rel_raw]
                    elif rel_raw in wanted_by_base:
                        rel = wanted_by_base[rel_raw]
                    else:
                        continue
                else:
                    rel = m.name[len(prefix) :] if prefix and m.name.startswith(prefix) else m.name
                    if rel not in wanted_set and rel != PLAYERS_MEMBER and rel not in ranking_set:
                        continue
                if not allow_post_2025 and ("2026" in rel or rel.endswith("_current.csv")):
                    raise V5CustodyError(f"Refusing to extract sealed member: {rel}")
                fh = tf.extractfile(m)
                if fh is None:
                    continue
                data = fh.read()
                if rel == PLAYERS_MEMBER:
                    players_bytes = data
                elif rel in ranking_set:
                    rankings_bytes[rel] = data
                else:
                    payloads[rel] = data
        return payloads, players_bytes, rankings_bytes, archive_sha

    if not archive_path.is_dir():
        raise FileNotFoundError(f"Archive path not found: {archive_path}")

    for rel in sorted(wanted_set):
        cand = archive_path / rel
        if not cand.is_file():
            cand = archive_path / Path(rel).name
        if cand.is_file():
            if not allow_post_2025 and "2026" in cand.name:
                raise V5CustodyError(f"Refusing to read sealed file: {cand.name}")
            payloads[rel] = cand.read_bytes()
    for cand in (archive_path / PLAYERS_MEMBER, archive_path / "atp_players.csv"):
        if cand.is_file():
            players_bytes = cand.read_bytes()
            break
    for rel in sorted(ranking_set):
        for cand in (archive_path / rel, archive_path / Path(rel).name):
            if cand.is_file():
                if not allow_post_2025 and cand.name.endswith("_current.csv"):
                    raise V5CustodyError(f"Refusing to read sealed rankings file: {cand.name}")
                rankings_bytes[rel] = cand.read_bytes()
                break
    return payloads, players_bytes, rankings_bytes, archive_sha


def _parse_players_csv(payload: bytes | None) -> dict[int, PlayerEntry]:
    if not payload:
        return {}
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig", errors="replace"), newline=""))
    out: dict[int, PlayerEntry] = {}
    for row in reader:
        pid = _safe_int(row.get("player_id"), -1)
        if pid < 0 or pid in out:
            continue
        first = (row.get("name_first") or "").strip()
        last = (row.get("name_last") or "").strip()
        full = f"{first} {last}".strip() or (row.get("name") or "").strip()
        ht = _safe_float(row.get("height"))
        if not (155.0 <= ht <= 215.0):
            ht = math.nan
        hand = (row.get("hand") or "").strip().upper()
        if hand not in HANDS:
            hand = ""
        dob = compact_date((row.get("dob") or "").strip())
        ioc = (row.get("ioc") or "").strip().upper()
        out[pid] = PlayerEntry(
            player_id=pid,
            name=full,
            hand=hand,
            height=ht,
            dob_day=dob,
            ioc=ioc,
        )
    return out


def _apply_latest_rankings(
    rankings_bytes: Mapping[str, bytes],
    directory: dict[int, PlayerEntry],
    *,
    max_date_int: int,
    clear_stale_rank_pts: bool = False,
) -> int:
    """Update each player's latest ranking strictly at ``ranking_date <= max_date_int``."""
    count = 0
    for rel in sorted(rankings_bytes):
        reader = csv.DictReader(
            io.StringIO(rankings_bytes[rel].decode("utf-8-sig", errors="replace"), newline="")
        )
        for row in reader:
            rd_s = (row.get("ranking_date") or "").strip()
            if len(rd_s) != 8 or not (rd_s.isascii() and rd_s.isdigit()):
                continue
            rd_int = int(rd_s)
            if rd_int > max_date_int:
                continue
            rday_f = compact_date(rd_s)
            if not math.isfinite(rday_f):
                continue
            pid = _safe_int(row.get("player"), -1)
            entry = directory.get(pid)
            if entry is None:
                continue
            rday = int(rday_f)
            if rday < entry.last_rank_day:
                continue
            rnk = _safe_float(row.get("rank"))
            pts = _safe_float(row.get("points"))
            if math.isfinite(rnk) and rnk > 0:
                entry.last_rank = rnk
                if math.isfinite(pts):
                    entry.last_rank_pts = pts
                elif clear_stale_rank_pts and rday > entry.last_rank_day:
                    entry.last_rank_pts = math.nan
                entry.last_rank_day = rday
                count += 1
    return count


def _quote_clock_span(tier: str, level: str, draw_size: float) -> int:
    if tier == "tour":
        if level == "G" or (level == "M" and draw_size >= 96):
            return 14
        return 7
    return 7


def load_archive_records_v5(
    archive_path: str | Path,
    *,
    min_year: int = 1991,
    max_year: int = MAX_SEALED_YEAR,
    panel_path: str | Path | None = None,
    tier_results_path: str | Path | None = None,
    format_panel_path: str | Path | None = None,
    clock_mode: str = "match_date",
    include_rankings: bool = False,
    cutoff_date: str | None = None,
    allow_post_2025: bool = False,
    first_years: Mapping[str, int] | None = None,
    clear_stale_rank_pts: bool = False,
    allow_partial_df: bool = False,
) -> tuple[list[MatchRecord], dict[int, PlayerEntry], dict[str, Any]]:
    """Load and date Sackmann archive match rows strictly up to ``max_year``."""
    _assert_year_allowed(max_year, max_year=max_year, allow_post_2025=allow_post_2025, label="load")
    if clock_mode not in ("match_date", "event_end_quote"):
        raise ValueError(f"Unsupported clock_mode: {clock_mode!r}")

    f_years = dict(
        first_years or {"atp_tour": min_year, "atp_qual_chall": min_year, "atp_futures": min_year}
    )
    wanted = [
        (fam, yr, FAMILIES[fam].format(year=yr))
        for yr in range(min_year, max_year + 1)
        for fam in FAMILIES
        if yr >= int(f_years.get(fam, min_year))
    ]
    payloads, players_bytes, rankings_bytes, archive_sha = _open_archive_members(
        Path(archive_path),
        wanted,
        max_year=max_year,
        allow_post_2025=allow_post_2025,
        include_rankings=include_rankings,
    )
    directory = _parse_players_csv(players_bytes)

    panel = _read_panel_dates(Path(panel_path), max_year) if panel_path else {}
    tier_dates = (
        _read_tier_results_dates(Path(tier_results_path), max_year) if tier_results_path else {}
    )
    indoor_map = _read_format_indoor(Path(format_panel_path), max_year) if format_panel_path else {}

    cutoff_day_limit: int | None = None
    cutoff_iso: str | None = None
    if cutoff_date is not None:
        cutoff_obj = dt.date.fromisoformat(cutoff_date)
        cutoff_iso = cutoff_obj.isoformat()
        cutoff_day_limit = iso_day(cutoff_iso)
        _assert_year_allowed(
            cutoff_obj.year, max_year=max_year, allow_post_2025=allow_post_2025, label="cutoff_date"
        )

    raw_rows: list[tuple[str, int, dict[str, str]]] = []
    wtc_tids: set[str] = set()
    opened_members: list[str] = []
    for fam, yr, rel in wanted:
        blob = payloads.get(rel)
        if blob is None:
            continue
        opened_members.append(rel)
        reader = csv.DictReader(io.StringIO(blob.decode("utf-8-sig", errors="replace"), newline=""))
        fieldnames = reader.fieldnames or []
        missing = [f for f in _ARCHIVE_CORE_FIELDS if f not in fieldnames]
        if missing:
            raise ChainError(f"{rel} lacks required columns: {missing}")
        for row in reader:
            tdate_s = (row.get("tourney_date") or "").strip()
            if len(tdate_s) != 8 or not (tdate_s.isascii() and tdate_s.isdigit()):
                continue
            tyr = int(tdate_s[:4])
            if tyr > max_year:
                continue
            if not allow_post_2025 and tyr > MAX_SEALED_YEAR:
                continue
            wid = _safe_int(row.get("winner_id"), -1)
            lid = _safe_int(row.get("loser_id"), -1)
            if wid < 0 or lid < 0 or wid == lid:
                continue
            if fam == "atp_tour" and (row.get("tourney_name") or "").strip() == "Dusseldorf":
                if (row.get("round") or "").strip() == "RR":
                    wtc_tids.add((row.get("tourney_id") or "").strip())
            raw_rows.append((fam, yr, row))

    records = build_records_from_rows(
        raw_rows,
        directory,
        wtc_tids=wtc_tids,
        panel=panel,
        tier_dates=tier_dates,
        indoor_map=indoor_map,
        clock_mode=clock_mode,
        cutoff_day_limit=cutoff_day_limit,
        clear_stale_rank_pts=clear_stale_rank_pts,
        allow_partial_df=allow_partial_df,
        mutate_directory=True,
    )

    rankings_applied = 0
    if include_rankings and rankings_bytes:
        if cutoff_iso is not None:
            max_rd = int(cutoff_iso.replace("-", ""))
        else:
            max_rd = int(
                f"{min(max_year, MAX_SEALED_YEAR if not allow_post_2025 else max_year)}1230"
            )
        rankings_applied = _apply_latest_rankings(
            rankings_bytes,
            directory,
            max_date_int=max_rd,
            clear_stale_rank_pts=clear_stale_rank_pts,
        )

    meta = {
        "min_year": int(min_year),
        "max_year": int(max_year),
        "allow_post_2025": bool(allow_post_2025),
        "clock_mode": clock_mode,
        "archive_sha256": archive_sha,
        "opened_members_count": len(opened_members),
        "rows_loaded": len(records),
        "players_indexed": len(directory),
        "rankings_rows_applied": rankings_applied,
        "cutoff_date": cutoff_iso,
    }
    return records, directory, meta


def build_records_from_rows(
    raw_rows: Sequence[tuple[str, int, Mapping[str, str]]],
    directory: dict[int, PlayerEntry],
    *,
    wtc_tids: set[str] | frozenset[str] | None = None,
    panel: Mapping[str, tuple[str, int, int, int]] | None = None,
    tier_dates: Mapping[tuple[str, str], tuple[int, str]] | None = None,
    indoor_map: Mapping[str, int] | None = None,
    clock_mode: str = "match_date",
    cutoff_day_limit: int | None = None,
    clear_stale_rank_pts: bool = False,
    allow_partial_df: bool = False,
    mutate_directory: bool = True,
    use_match_date_col: bool = False,
    date_lag_days: int = 0,
) -> list[MatchRecord]:
    """Convert raw Sackmann ``(family, season, row_dict)`` tuples into :class:`MatchRecord`s.

    Shared by :func:`load_archive_records_v5` and incremental ``update-v5`` so dating,
    indoor filling, and serve-stat validation stay identical. Pass ``mutate_directory=False``
    to read existing static traits without updating ``directory`` counters or entries.
    """
    wtc = set(wtc_tids) if wtc_tids is not None else set()
    if wtc_tids is None:
        for fam, _, row in raw_rows:
            if fam == "atp_tour" and (row.get("tourney_name") or "").strip() == "Dusseldorf":
                if (row.get("round") or "").strip() == "RR":
                    wtc.add((row.get("tourney_id") or "").strip())
    panel_m = panel or {}
    tier_dates_m = tier_dates or {}
    indoor_m = indoor_map or {}
    lag_shift = int(date_lag_days)

    # First pass for lower-tier edition max dates from tier_results.
    edition_last: dict[tuple[str, str], int] = {}
    if tier_dates_m:
        for fam, _, row in raw_rows:
            if fam == "atp_tour":
                continue
            tid = (row.get("tourney_id") or "").strip()
            mnum = _safe_int(row.get("match_num"), 0)
            hit = tier_dates_m.get((fam, f"{tid}/{mnum}"))
            if hit is not None:
                ek = (fam, tid)
                edition_last[ek] = max(edition_last.get(ek, -(10**9)), hit[0])

    # Compute initial indoor flags and bulk-fill with V5 static indoor helper.
    n_raw = len(raw_rows)
    indoor_init = np.full(n_raw, -1, dtype=np.int8)
    tnames: list[str] = [""] * n_raw
    surfs: list[str] = [""] * n_raw
    seasons_l: list[int] = [0] * n_raw
    for i, (fam, yr, row) in enumerate(raw_rows):
        tn = (row.get("tourney_name") or "").strip()
        sf = (row.get("surface") or "").strip()
        tnames[i] = tn
        surfs[i] = sf
        seasons_l[i] = yr
        if fam == "atp_tour" and clock_mode == "match_date":
            tid = (row.get("tourney_id") or "").strip()
            mnum = _safe_int(row.get("match_num"), 0)
            iv = indoor_m.get(f"{tid}/{mnum}")
            if iv is not None:
                indoor_init[i] = iv
        if (
            indoor_init[i] == -1
            and "indoor" in row
            and (row.get("indoor") or "").strip() in ("0", "1")
        ):
            indoor_init[i] = int(row["indoor"].strip())
    indoor_filled = fill_indoor_static_v5(indoor_init, tnames, surfs, seasons_l)

    records: list[MatchRecord] = []
    for i, (fam, yr, row) in enumerate(raw_rows):
        tid = (row.get("tourney_id") or "").strip()
        tname = tnames[i]
        lvl = (row.get("tourney_level") or "").strip()
        rnd = (row.get("round") or "").strip()
        sf = surfs[i]
        mnum = _safe_int(row.get("match_num"), 0)
        key = f"{tid}/{mnum}"
        rid = f"{fam}:{key}"
        wid = _safe_int(row.get("winner_id"))
        lid = _safe_int(row.get("loser_id"))
        tdate_s = (row.get("tourney_date") or "").strip()
        if len(tdate_s) != 8 or not (tdate_s.isascii() and tdate_s.isdigit()):
            continue
        tday_f = compact_date(tdate_s)
        if not math.isfinite(tday_f):
            continue
        tday = int(tday_f)
        draw = _safe_float(row.get("draw_size"))
        draw_nz = 0.0 if math.isnan(draw) else draw
        bo_raw = _safe_float(row.get("best_of"))
        bo = 5 if (math.isfinite(bo_raw) and int(bo_raw) == 5) else 3
        is_uc = tid.endswith(f"-{UNITED_CUP_CODE}") or tname == "United Cup"
        is_team = (fam == "atp_tour") and (
            lvl == "D" or tname in ("Atp Cup", "Laver Cup") or tid in wtc
        )
        if clock_mode == "event_end_quote" and is_uc:
            is_team = True

        pa = wid if wid < lid else lid
        pb = lid if wid < lid else wid
        lab_mid = ""

        explicit_md: int | None = None
        if use_match_date_col and clock_mode == "match_date":
            md_raw = (row.get("match_date") or "").strip()
            if md_raw:
                try:
                    explicit_md = (
                        int(compact_date(md_raw))
                        if (len(md_raw) == 8 and md_raw.isascii() and md_raw.isdigit())
                        else iso_day(dt.date.fromisoformat(md_raw).isoformat())
                    )
                except ValueError:
                    explicit_md = None

        if fam == "atp_tour":
            tier = "tour"
            if clock_mode == "event_end_quote":
                q_day = tday
                a_day = tday + _quote_clock_span(tier, lvl, draw_nz)
            elif explicit_md is not None:
                q_day = explicit_md + lag_shift
                a_day = q_day
            elif is_team:
                if lvl == "D" or tname == "Laver Cup":
                    off = 2
                elif tname == "Atp Cup":
                    off = TEAM_OFFSET_ATPCUP.get(rnd, 6)
                elif tid in wtc:
                    off = TEAM_OFFSET_WTC.get(rnd, 6)
                else:
                    off = 6
                q_day = tday + off + lag_shift
                a_day = q_day
            else:
                hit = panel_m.get(key)
                if hit is not None and {hit[2], hit[3]} == {wid, lid}:
                    lab_mid, q_day, pa, pb = hit
                else:
                    q_day = tday + tour_offset(lvl, draw_nz, rnd)
                q_day += lag_shift
                a_day = q_day
        else:
            expected_tier = tier_of_lower(fam, lvl, rnd)
            if clock_mode == "event_end_quote":
                tier = expected_tier
                q_day = tday
                a_day = tday + _quote_clock_span(tier, lvl, draw_nz)
            elif explicit_md is not None:
                tier = expected_tier
                a_day = explicit_md + lag_shift
                q_day = a_day
            else:
                thit = tier_dates_m.get((fam, key))
                if thit is not None:
                    a_day, tier = thit
                else:
                    tier = expected_tier
                    ek = (fam, tid)
                    a_day = edition_last.get(ek, tday + UNKNOWN_EDITION_OFFSET)
                a_day += lag_shift
                q_day = a_day

        if cutoff_day_limit is not None and a_day > cutoff_day_limit and q_day > cutoff_day_limit:
            continue

        unsplit_flag = str(row.get("unsplit_played") or "").strip().lower() in ("1", "true", "yes")
        st, gw, gl, sw, sl, tb_w, tb_l = parse_score_v5(
            row.get("score") or "", unsplit_played=unsplit_flag, tier=tier
        )
        if st == PLAYED_UNSPLIT and not unsplit_flag and tier == "futures":
            if "PLAYED" in (row.get("score") or "").upper():
                unsplit_flag = True

        any_tb = 1 if (tb_w + tb_l) > 0 else 0
        if any_tb == 0 and "[" in (row.get("score") or ""):
            any_tb = 1 if re.search(r"\[\d+-\d+\]", row.get("score") or "") else 0

        w_svpt = _safe_float(row.get("w_svpt"))
        w_1in = _safe_float(row.get("w_1stIn"))
        w_1w = _safe_float(row.get("w_1stWon"))
        w_2w = _safe_float(row.get("w_2ndWon"))
        w_ace = _safe_float(row.get("w_ace"))
        w_df = _safe_float(row.get("w_df"))
        w_bps = _safe_float(row.get("w_bpSaved"))
        w_bpf = _safe_float(row.get("w_bpFaced"))
        l_svpt = _safe_float(row.get("l_svpt"))
        l_1in = _safe_float(row.get("l_1stIn"))
        l_1w = _safe_float(row.get("l_1stWon"))
        l_2w = _safe_float(row.get("l_2ndWon"))
        l_ace = _safe_float(row.get("l_ace"))
        l_df = _safe_float(row.get("l_df"))
        l_bps = _safe_float(row.get("l_bpSaved"))
        l_bpf = _safe_float(row.get("l_bpFaced"))
        w_svwon = w_1w + w_2w
        l_svwon = l_1w + l_2w

        stats_ok = (
            st in (table.COMPLETED, table.RETIRED)
            and math.isfinite(w_svpt)
            and math.isfinite(l_svpt)
            and math.isfinite(w_svwon)
            and math.isfinite(l_svwon)
            and w_svpt > 0.0
            and l_svpt > 0.0
            and 0.0 <= w_svwon <= w_svpt
            and 0.0 <= l_svwon <= l_svpt
        )
        w_df_ok = math.isfinite(w_df) and 0.0 <= w_df <= w_svpt
        l_df_ok = math.isfinite(l_df) and 0.0 <= l_df <= l_svpt
        w_df_valid = w_df_ok or (allow_partial_df and not math.isfinite(w_df))
        l_df_valid = l_df_ok or (allow_partial_df and not math.isfinite(l_df))
        anat_ok = (
            stats_ok
            and math.isfinite(w_1in)
            and math.isfinite(l_1in)
            and math.isfinite(w_ace)
            and math.isfinite(l_ace)
            and 0.0 <= w_1in <= w_svpt
            and 0.0 <= w_1w <= w_1in
            and 0.0 <= w_2w <= (w_svpt - w_1in)
            and 0.0 <= l_1in <= l_svpt
            and 0.0 <= l_1w <= l_1in
            and 0.0 <= l_2w <= (l_svpt - l_1in)
            and 0.0 <= w_ace <= w_svpt
            and 0.0 <= l_ace <= l_svpt
            and w_df_valid
            and l_df_valid
        )
        bp_ok = (
            stats_ok
            and math.isfinite(w_bpf)
            and math.isfinite(w_bps)
            and math.isfinite(l_bpf)
            and math.isfinite(l_bps)
            and w_bpf >= 0.0
            and 0.0 <= w_bps <= w_bpf
            and l_bpf >= 0.0
            and 0.0 <= l_bps <= l_bpf
        )

        mins_raw = _safe_float(row.get("minutes"))
        tot_svpt = (w_svpt + l_svpt) if stats_ok else 0.0
        est_mins = _estimate_minutes_scalar(mins_raw, st, stats_ok, tot_svpt, float(gw + gl))

        is_comp = st == table.COMPLETED
        is_ret = st == table.RETIRED
        is_wo = st == table.WALKOVER
        ret_known = st in (table.COMPLETED, table.RETIRED)
        played = st not in (table.WALKOVER, table.UNKNOWN, PLAYED_UNSPLIT) or unsplit_flag
        comp_or_ret = ret_known or (st == PLAYED_UNSPLIT and unsplit_flag)

        q_yr, q_mo, q_doy = _date_parts(q_day)
        a_yr, a_mo, _ = _date_parts(a_day)
        ind_f = int(indoor_filled[i])

        # Complete static traits from atp_players.csv and optionally keep directory up to date.
        w_ent_p = directory.get(wid)
        if w_ent_p is None:
            w_ent_p = PlayerEntry(player_id=wid, name=(row.get("winner_name") or "").strip())
            if mutate_directory:
                directory[wid] = w_ent_p
        elif mutate_directory and not w_ent_p.name and row.get("winner_name"):
            w_ent_p.name = str(row["winner_name"]).strip()

        l_ent_p = directory.get(lid)
        if l_ent_p is None:
            l_ent_p = PlayerEntry(player_id=lid, name=(row.get("loser_name") or "").strip())
            if mutate_directory:
                directory[lid] = l_ent_p
        elif mutate_directory and not l_ent_p.name and row.get("loser_name"):
            l_ent_p.name = str(row["loser_name"]).strip()

        traits_pair: list[tuple[float, float, str, str, float, float, str, float]] = []
        for side, ent_p in (("winner", w_ent_p), ("loser", l_ent_p)):
            age = _safe_float(row.get(f"{side}_age"))
            if math.isnan(age) and math.isfinite(ent_p.dob_day):
                age = (tday - ent_p.dob_day) / 365.25
            if not (13.0 <= age <= 60.0):
                age = math.nan
            ht = _safe_float(row.get(f"{side}_ht"))
            if math.isnan(ht):
                ht = ent_p.height
            if not (155.0 <= ht <= 215.0):
                ht = math.nan
            hand = (row.get(f"{side}_hand") or "").strip().upper()
            if hand not in HANDS:
                hand = ent_p.hand
            ioc = (row.get(f"{side}_ioc") or "").strip().upper() or ent_p.ioc
            rnk = _safe_float(row.get(f"{side}_rank"))
            pts = _safe_float(row.get(f"{side}_rank_points"))
            entry_c = (row.get(f"{side}_entry") or "").strip().upper()
            seed = _safe_float(row.get(f"{side}_seed"))
            # Update directory traits strictly using non-outcome metadata at <= cutoff.
            if mutate_directory and (cutoff_day_limit is None or a_day <= cutoff_day_limit):
                if not ent_p.hand and hand in HANDS:
                    ent_p.hand = hand
                if math.isnan(ent_p.height) and math.isfinite(ht):
                    ent_p.height = ht
                if not ent_p.ioc and ioc:
                    ent_p.ioc = ioc
                if math.isfinite(age) and tday >= ent_p.age_ref_day:
                    ent_p.age_ref = age
                    ent_p.age_ref_day = tday
                rank_day = tday if clear_stale_rank_pts else a_day
                if math.isfinite(rnk) and rnk > 0 and rank_day >= ent_p.last_rank_day:
                    ent_p.last_rank = rnk
                    if math.isfinite(pts):
                        ent_p.last_rank_pts = pts
                    elif clear_stale_rank_pts and rank_day > ent_p.last_rank_day:
                        ent_p.last_rank_pts = math.nan
                    ent_p.last_rank_day = rank_day
                if played:
                    if a_day > ent_p.last_match_day:
                        ent_p.last_match_day = a_day
                    ent_p.n_total_matches += 1
                    if tier == "tour":
                        ent_p.n_tour_matches += 1
            traits_pair.append((age, ht, hand, ioc, rnk, pts, entry_c, seed))

        w_age, w_ht, w_hand, w_ioc, w_rnk, w_pts, w_entry, w_seed = traits_pair[0]
        l_age, l_ht, l_hand, l_ioc, l_rnk, l_pts, l_entry, l_seed = traits_pair[1]

        records.append(
            MatchRecord(
                row_id=rid,
                family=fam,
                season=yr,
                tier=tier,
                tourney_id=tid,
                tourney_name=tname,
                tourney_level=lvl,
                match_num=mnum,
                surface=sf,
                indoor=ind_f,
                best_of=bo,
                draw_size=draw,
                round_name=rnd,
                round_sort=ROUND_SORT.get(rnd, 99),
                tourney_day=tday,
                query_day=q_day,
                avail_day=a_day,
                year=q_yr,
                month=q_mo,
                doy=q_doy,
                avail_year=a_yr,
                avail_month=a_mo,
                is_team=is_team,
                is_united_cup=is_uc,
                venue_code=_venue_code(tid, tier, is_team),
                host_ioc=resolve_host_ioc_v5(tname, yr),
                lab_match_id=lab_mid,
                player_a=pa,
                player_b=pb,
                winner_id=wid,
                loser_id=lid,
                status=st,
                unsplit_played=unsplit_flag,
                played=played,
                comp_or_ret=comp_or_ret,
                is_comp=is_comp,
                is_ret=is_ret,
                is_wo=is_wo,
                ret_status_known=ret_known,
                gw=float(gw),
                gl=float(gl),
                sw=int(sw),
                sl=int(sl),
                tb_w=int(tb_w),
                tb_l=int(tb_l),
                any_tb=int(any_tb),
                minutes=mins_raw,
                est_mins=est_mins,
                stats_ok=stats_ok,
                anat_ok=anat_ok,
                bp_ok=bp_ok,
                w_svpt=w_svpt if stats_ok else 0.0,
                w_svwon=w_svwon if stats_ok else 0.0,
                w_1stin=w_1in if anat_ok else 0.0,
                w_1stwon=w_1w if anat_ok else 0.0,
                w_2ndwon=w_2w if anat_ok else 0.0,
                w_ace=w_ace if anat_ok else 0.0,
                w_df=(w_df if w_df_ok else math.nan) if anat_ok else 0.0,
                w_bps=w_bps if bp_ok else 0.0,
                w_bpf=w_bpf if bp_ok else 0.0,
                l_svpt=l_svpt if stats_ok else 0.0,
                l_svwon=l_svwon if stats_ok else 0.0,
                l_1stin=l_1in if anat_ok else 0.0,
                l_1stwon=l_1w if anat_ok else 0.0,
                l_2ndwon=l_2w if anat_ok else 0.0,
                l_ace=l_ace if anat_ok else 0.0,
                l_df=(l_df if l_df_ok else math.nan) if anat_ok else 0.0,
                l_bps=l_bps if bp_ok else 0.0,
                l_bpf=l_bpf if bp_ok else 0.0,
                w_rank=w_rnk,
                l_rank=l_rnk,
                w_rank_pts=w_pts,
                l_rank_pts=l_pts,
                w_age=w_age,
                l_age=l_age,
                w_ht=w_ht,
                l_ht=l_ht,
                w_hand=w_hand,
                l_hand=l_hand,
                w_ioc=w_ioc,
                l_ioc=l_ioc,
                w_entry=w_entry,
                l_entry=l_entry,
                w_seed=w_seed,
                l_seed=l_seed,
            )
        )
    return records


# ------------------------------------------------------------------ streaming state classes


class _KalmanStream:
    """Streaming Kalman serve/return filter (handles both V2 and V2.5 settings)."""

    def __init__(self, settings: kalman_v25.KalmanV25Settings | kalman_v2.KalmanV2Settings) -> None:
        self.v0 = float(settings.V0)
        self.v0_r = float(settings.V0_r)
        self.q = float(settings.q)
        self.q_r = (
            float(settings.q_r)
            if settings.q_r is not None
            else (self.q * (self.v0_r / self.v0) if self.v0 > 0.0 else 0.0)
        )
        self.vs = float(settings.V_surf)
        self.vs_r = float(settings.V_surf_r)
        self.qs = self.q * (self.vs / self.v0) if self.v0 > 0.0 else 0.0
        self.qs_r = self.q_r * (self.vs_r / self.v0_r) if self.v0_r > 0.0 else 0.0
        self.v_ind = float(getattr(settings, "V_ind", 0.0))
        v_ind_r = getattr(settings, "V_ind_r", None)
        self.v_ind_r = (
            float(v_ind_r)
            if v_ind_r is not None
            else (self.v_ind * (self.vs_r / self.vs) if self.vs > 0.0 else 0.0)
        )
        self.q_ind = self.q * (self.v_ind / self.v0) if self.v0 > 0.0 else 0.0
        self.q_ind_r = self.q_r * (self.v_ind_r / self.v0_r) if self.v0_r > 0.0 else 0.0
        self.sigma_m2 = float(settings.sigma_m2)
        self.tau = float(settings.temper_lower)
        self.lam = float(settings.mu_rate)
        self.mu0 = float(settings.mu0)
        self.alpha_ou = float(settings.alpha_ou)
        self.alpha_surf = (
            float(settings.alpha_surf) if settings.alpha_surf is not None else self.alpha_ou
        )
        self.rust_s = float(settings.rust_s)
        self.rust_r = float(settings.rust_r)
        self.cb_rust = float(settings.cb_rust)
        self.v_ven = float(settings.V_ven)
        self.q_ven = float(settings.q_ven)
        self.indoor_split = bool(settings.indoor_split)
        self.use_team = bool(settings.use_team)
        self.grass_clay_beta = float(getattr(settings, "grass_clay_beta", 0.0))

        self.use_surf = self.vs > 0.0 or self.vs_r > 0.0
        self.use_ind = self.v_ind > 0.0 or self.v_ind_r > 0.0
        self.use_ven = self.v_ven > 0.0
        self.use_ou = self.alpha_ou > 0.0

        self.players: dict[int, list[float]] = {}
        self.surf_dev: dict[tuple[int, str], list[float]] = {}
        self.ind_dev: dict[int, list[float]] = {}
        self.venues: dict[str, list[float]] = {}
        self.last_played: dict[int, int] = {}
        self.comeback: dict[int, list[float]] = {}
        self.mu: dict[tuple[str, str], float] = {}

    def mu_get(self, tier: str, sf: str, ind_f: int) -> tuple[tuple[str, str], float]:
        grp = "tour" if tier == "tour" else "lower"
        sk = (
            "other"
            if sf not in SURFACES
            else ("Hard_In" if (self.indoor_split and sf == "Hard" and ind_f == 1) else sf)
        )
        key = (grp, sk)
        val = self.mu.get(key)
        if val is None:
            val = self.mu.get(("tour", sk))
            if val is None and sk == "Hard_In":
                val = self.mu.get((grp, "Hard"), self.mu.get(("tour", "Hard"), self.mu0))
            if val is None:
                val = self.mu0
        return key, val

    def _rust_val(self, pid: int, dd: int, mo: int) -> tuple[float, float]:
        lp = self.last_played.get(pid)
        if lp is None:
            return 0.0, 0.0
        gap = max(0, dd - lp)
        lm = math.log1p(gap - 30.0) if (mo != 1 and gap > 30) else 0.0
        cb_term = 0.0
        if self.cb_rust != 0.0 and lm == 0.0:
            c = self.comeback.get(pid)
            if c is not None and c[0] <= 5.0:
                cb_term = math.log1p(c[1]) / (1.0 + 0.5 * c[0])
        return lm, cb_term

    def _pstate(self, pid: int, dd: int) -> tuple[float, float, float, float]:
        e = self.players.get(pid)
        if e is None:
            return 0.0, 0.0, self.v0, self.v0_r
        dt_d = max(0.0, float(dd) - e[4])
        if self.use_ou:
            a = math.exp(-self.alpha_ou * dt_d)
            a2 = a * a
            var_s = min(
                self.v0, a2 * e[2] + (self.q * dt_d if self.q > 0.0 else self.v0 * (1.0 - a2))
            )
            var_r = min(
                self.v0_r,
                a2 * e[3] + (self.q_r * dt_d if self.q_r > 0.0 else self.v0_r * (1.0 - a2)),
            )
            return a * e[0], a * e[1], var_s, var_r
        return (
            e[0],
            e[1],
            min(self.v0, e[2] + self.q * dt_d),
            min(self.v0_r, e[3] + self.q_r * dt_d),
        )

    def _sstate_raw(self, pid: int, sf: str, dd: int) -> tuple[float, float, float, float]:
        if not self.use_surf or sf not in SURFACES:
            return 0.0, 0.0, 0.0, 0.0
        e = self.surf_dev.get((pid, sf))
        if e is None:
            return 0.0, 0.0, self.vs, self.vs_r
        dt_d = max(0.0, float(dd) - e[4])
        if self.use_ou:
            a = math.exp(-self.alpha_surf * dt_d)
            a2 = a * a
            vu = min(
                self.vs, a2 * e[2] + (self.qs * dt_d if self.qs > 0.0 else self.vs * (1.0 - a2))
            )
            vw = min(
                self.vs_r,
                a2 * e[3] + (self.qs_r * dt_d if self.qs_r > 0.0 else self.vs_r * (1.0 - a2)),
            )
            return a * e[0], a * e[1], vu, vw
        return (
            e[0],
            e[1],
            min(self.vs, e[2] + self.qs * dt_d),
            min(self.vs_r, e[3] + self.qs_r * dt_d),
        )

    def _sstate(self, pid: int, sf: str, dd: int) -> tuple[float, float, float, float]:
        u, w, vu, vw = self._sstate_raw(pid, sf, dd)
        if self.grass_clay_beta != 0.0 and sf == "Grass":
            uc, wc, _, _ = self._sstate_raw(pid, "Clay", dd)
            frac_s = (vu / self.vs) if self.vs > 0.0 else 0.0
            frac_r = (vw / self.vs_r) if self.vs_r > 0.0 else 0.0
            u += frac_s * self.grass_clay_beta * uc
            w += frac_r * self.grass_clay_beta * wc
        return u, w, vu, vw

    def _istate(self, pid: int, sf: str, ind_f: int, dd: int) -> tuple[float, float, float, float]:
        if not self.use_ind or sf != "Hard" or ind_f != 1:
            return 0.0, 0.0, 0.0, 0.0
        e = self.ind_dev.get(pid)
        if e is None:
            return 0.0, 0.0, self.v_ind, self.v_ind_r
        dt_d = max(0.0, float(dd) - e[4])
        if self.use_ou:
            a = math.exp(-self.alpha_surf * dt_d)
            a2 = a * a
            vz = min(
                self.v_ind,
                a2 * e[2] + (self.q_ind * dt_d if self.q_ind > 0.0 else self.v_ind * (1.0 - a2)),
            )
            vzr = min(
                self.v_ind_r,
                a2 * e[3]
                + (self.q_ind_r * dt_d if self.q_ind_r > 0.0 else self.v_ind_r * (1.0 - a2)),
            )
            return a * e[0], a * e[1], vz, vzr
        return (
            e[0],
            e[1],
            min(self.v_ind, e[2] + self.q_ind * dt_d),
            min(self.v_ind_r, e[3] + self.q_ind_r * dt_d),
        )

    def _vstate(self, vc: str | None, dd: int) -> tuple[float, float]:
        if not self.use_ven or vc is None:
            return 0.0, 0.0
        e = self.venues.get(vc)
        if e is None:
            return 0.0, self.v_ven
        return e[0], min(self.v_ven, e[1] + self.q_ven * max(0.0, float(dd) - e[2]))

    def release(self, rec: MatchRecord) -> None:
        if rec.is_team and not self.use_team:
            return
        ms = rec.avail_day
        mo = rec.avail_month
        wid, lid = rec.winner_id, rec.loser_id
        if rec.stats_ok:
            sf = rec.surface
            ind_f = rec.indoor
            vc = rec.venue_code
            tw = self.tau if rec.tier != "tour" else 1.0
            sw, rw, vsw, vrw = self._pstate(wid, ms)
            sl_, rl, vsl, vrl = self._pstate(lid, ms)
            uw_r, ww_r, vuw, vww = self._sstate_raw(wid, sf, ms)
            ul_r, wl_r, vul, vwl = self._sstate_raw(lid, sf, ms)
            uw, ww, _, _ = self._sstate(wid, sf, ms)
            ul, wl, _, _ = self._sstate(lid, sf, ms)
            zsw, zrw, vzsw, vzrw = self._istate(wid, sf, ind_f, ms)
            zsl, zrl, vzsl, vzrl = self._istate(lid, sf, ind_f, ms)
            vv_m, v_vv = self._vstate(vc, ms)
            key, m_val = self.mu_get(rec.tier, sf, ind_f)

            lm_w, cb_w = self._rust_val(wid, ms, mo)
            lm_l, cb_l = self._rust_val(lid, ms, mo)
            sh_sw = self.rust_s * lm_w + self.cb_rust * cb_w
            sh_rw = self.rust_r * lm_w + self.cb_rust * cb_w
            sh_sl = self.rust_s * lm_l + self.cb_rust * cb_l
            sh_rl = self.rust_r * lm_l + self.cb_rust * cb_l

            eta1 = m_val + vv_m + (sw + sh_sw) + uw + zsw - (rl + sh_rl) - wl - zrl
            eta2 = m_val + vv_m + (sl_ + sh_sl) + ul + zsl - (rw + sh_rw) - ww - zrw
            p1 = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, eta1))))
            p2 = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, eta2))))
            n1, k1 = rec.w_svpt, rec.w_svwon
            n2, k2 = rec.l_svpt, rec.l_svwon
            g1, i1 = k1 - n1 * p1, n1 * p1 * (1.0 - p1)
            g2, i2 = k2 - n2 * p2, n2 * p2 * (1.0 - p2)
            if i1 > 0.0 and i2 > 0.0:
                self.mu[key] = m_val + self.lam * (g1 / i1 + g2 / i2)
            g1, i1, g2, i2 = tw * g1, tw * i1, tw * g2, tw * i2
            den1 = 1.0 + i1 * (self.sigma_m2 + v_vv + vsw + vuw + vzsw + vrl + vwl + vzrl)
            den2 = 1.0 + i2 * (self.sigma_m2 + v_vv + vsl + vul + vzsl + vrw + vww + vzrw)
            c1, h1 = g1 / den1, i1 / den1
            c2, h2 = g2 / den2, i2 / den2

            self.players[wid] = [
                sw + vsw * c1,
                rw - vrw * c2,
                vsw - vsw * vsw * h1,
                vrw - vrw * vrw * h2,
                float(ms),
            ]
            self.players[lid] = [
                sl_ + vsl * c2,
                rl - vrl * c1,
                vsl - vsl * vsl * h2,
                vrl - vrl * vrl * h1,
                float(ms),
            ]
            if self.use_surf and sf in SURFACES:
                self.surf_dev[(wid, sf)] = [
                    uw_r + vuw * c1,
                    ww_r - vww * c2,
                    vuw - vuw * vuw * h1,
                    vww - vww * vww * h2,
                    float(ms),
                ]
                self.surf_dev[(lid, sf)] = [
                    ul_r + vul * c2,
                    wl_r - vwl * c1,
                    vul - vul * vul * h2,
                    vwl - vwl * vwl * h1,
                    float(ms),
                ]
            if self.use_ind and sf == "Hard" and ind_f == 1:
                self.ind_dev[wid] = [
                    zsw + vzsw * c1,
                    zrw - vzrw * c2,
                    vzsw - vzsw * vzsw * h1,
                    vzrw - vzrw * vzrw * h2,
                    float(ms),
                ]
                self.ind_dev[lid] = [
                    zsl + vzsl * c2,
                    zrl - vzrl * c1,
                    vzsl - vzsl * vzsl * h2,
                    vzrl - vzrl * vzrl * h1,
                    float(ms),
                ]
            if self.use_ven and vc is not None:
                self.venues[vc] = [
                    vv_m + v_vv * (c1 + c2),
                    v_vv / (1.0 + v_vv * (h1 + h2)),
                    float(ms),
                ]
        if rec.played:
            for pid in (wid, lid):
                lp = self.last_played.get(pid)
                if lp is not None:
                    gap = max(0, ms - lp)
                    if (gap >= 90) or (gap >= 60 and mo != 1):
                        self.comeback[pid] = [1.0, float(gap)]
                    elif pid in self.comeback and self.comeback[pid][0] <= 10.0:
                        self.comeback[pid][0] += 1.0
                self.last_played[pid] = ms

    def query(
        self,
        pa: int,
        pb: int,
        dd: int,
        mo: int,
        tier: str,
        sf: str,
        ind_f: int,
        vc: str | None,
    ) -> tuple[float, ...]:
        _, m_val = self.mu_get(tier, sf, ind_f)
        sa, ra, vsa, vra = self._pstate(pa, dd)
        sb, rb, vsb, vrb = self._pstate(pb, dd)
        ua, wa, vua, vwa = self._sstate(pa, sf, dd)
        ub, wb, vub, vwb = self._sstate(pb, sf, dd)
        zsa, zra, vzsa, vzra = self._istate(pa, sf, ind_f, dd)
        zsb, zrb, vzsb, vzrb = self._istate(pb, sf, ind_f, dd)
        vv_m, v_vv = self._vstate(vc, dd)
        lm_a, cb_a = self._rust_val(pa, dd, mo)
        lm_b, cb_b = self._rust_val(pb, dd, mo)
        sa_e = sa + self.rust_s * lm_a + self.cb_rust * cb_a
        ra_e = ra + self.rust_r * lm_a + self.cb_rust * cb_a
        sb_e = sb + self.rust_s * lm_b + self.cb_rust * cb_b
        rb_e = rb + self.rust_r * lm_b + self.cb_rust * cb_b
        eta_a = m_val + vv_m + sa_e + ua + zsa - rb_e - wb - zrb
        eta_b = m_val + vv_m + sb_e + ub + zsb - ra_e - wa - zra
        var_ea = v_vv + vsa + vua + vzsa + vrb + vwb + vzrb
        var_eb = v_vv + vsb + vub + vzsb + vra + vwa + vzra
        return (
            sa_e,
            ra_e,
            sb_e,
            rb_e,
            ua,
            wa,
            ub,
            wb,
            vsa + vra + vua + vwa + vzsa + vzra,
            vsb + vrb + vub + vwb + vzsb + vzrb,
            eta_a,
            eta_b,
            var_ea,
            var_eb,
            m_val + vv_m,
            vv_m,
            zsa - zsb,
            zra - zrb,
        )

    def to_dict(self, keep_pids: set[int] | None = None) -> dict[str, Any]:
        return {
            "players": {
                str(p): v for p, v in self.players.items() if keep_pids is None or p in keep_pids
            },
            "surf_dev": {
                f"{p}|{sf}": v
                for (p, sf), v in self.surf_dev.items()
                if keep_pids is None or p in keep_pids
            },
            "ind_dev": {
                str(p): v for p, v in self.ind_dev.items() if keep_pids is None or p in keep_pids
            },
            "venues": dict(self.venues),
            "last_played": {
                str(p): int(v)
                for p, v in self.last_played.items()
                if keep_pids is None or p in keep_pids
            },
            "comeback": {
                str(p): v for p, v in self.comeback.items() if keep_pids is None or p in keep_pids
            },
            "mu": {f"{g}|{s}": float(v) for (g, s), v in self.mu.items()},
        }

    def load_dict(self, data: Mapping[str, Any]) -> None:
        self.players = {int(p): [float(x) for x in v] for p, v in data["players"].items()}
        self.surf_dev = {
            (int(k.split("|", 1)[0]), k.split("|", 1)[1]): [float(x) for x in v]
            for k, v in data["surf_dev"].items()
        }
        self.ind_dev = {int(p): [float(x) for x in v] for p, v in data["ind_dev"].items()}
        self.venues = {str(k): [float(x) for x in v] for k, v in data["venues"].items()}
        self.last_played = {int(p): int(v) for p, v in data["last_played"].items()}
        self.comeback = {int(p): [float(x) for x in v] for p, v in data["comeback"].items()}
        self.mu = {
            (k.split("|", 1)[0], k.split("|", 1)[1]): float(v) for k, v in data["mu"].items()
        }


class _P4Player:
    __slots__ = (
        "elo_5s",
        "surf_d",
        "surf_dt",
        "ind_d",
        "ind_dt",
        "elo_pts",
        "elo_gms",
        "surf_d_hist",
        "surf_hist_n",
        "ytd_yr",
        "ytd_m",
        "ytd_mins",
    )

    def __init__(self, tier: str) -> None:
        init = NEWCOMER_ELO[tier]
        self.elo_5s = init
        self.surf_d: dict[str, float] = {}
        self.surf_dt: dict[str, int] = {}
        self.ind_d = 0.0
        self.ind_dt: int | None = None
        self.elo_pts = init
        self.elo_gms = init
        self.surf_d_hist: dict[str, list[int]] = {}
        self.surf_hist_n: dict[str, int] = {}
        self.ytd_yr = -1
        self.ytd_m = 0.0
        self.ytd_mins = 0.0

    def clone(self) -> _P4Player:
        dst = object.__new__(_P4Player)
        dst.elo_5s = self.elo_5s
        dst.surf_d = self.surf_d.copy()
        dst.surf_dt = self.surf_dt.copy()
        dst.ind_d = self.ind_d
        dst.ind_dt = self.ind_dt
        dst.elo_pts = self.elo_pts
        dst.elo_gms = self.elo_gms
        dst.surf_d_hist = {k: v.copy() for k, v in self.surf_d_hist.items()}
        dst.surf_hist_n = self.surf_hist_n.copy()
        dst.ytd_yr = self.ytd_yr
        dst.ytd_m = self.ytd_m
        dst.ytd_mins = self.ytd_mins
        return dst


class _P4Stream:
    """Streaming Block P4-A/P4-B Elo and workload state (replaces V4 batch loop)."""

    def __init__(self) -> None:
        self.players: dict[int, _P4Player] = {}

    def _get(self, pid: int, tier: str) -> _P4Player:
        st = self.players.get(pid)
        if st is None:
            st = _P4Player(tier)
            self.players[pid] = st
        return st

    def _peek(self, pid: int, tier: str) -> _P4Player:
        st = self.players.get(pid)
        return st if st is not None else _P4Player(tier)

    @staticmethod
    def _sd(st: _P4Player, sf: str, dd: int) -> float:
        if sf in st.surf_d:
            return st.surf_d[sf] * (
                2.0 ** (-max(0, dd - st.surf_dt[sf]) / features_v4.SURF_DELTA_HL)
            )
        return 0.0

    @staticmethod
    def _id(st: _P4Player, dd: int) -> float:
        if st.ind_dt is not None:
            return st.ind_d * (2.0 ** (-max(0, dd - st.ind_dt) / features_v4.SURF_DELTA_HL))
        return 0.0

    def release(self, rec: MatchRecord) -> None:
        ms = rec.avail_day
        yr = rec.avail_year
        sf = rec.surface
        ind_f = rec.indoor
        pw = self._get(rec.winner_id, rec.tier)
        pl = self._get(rec.loser_id, rec.tier)

        if rec.played:
            em = rec.est_mins
            for st in (pw, pl):
                if sf in SURFACES:
                    st.surf_d_hist.setdefault(sf, []).append(ms)
                    st.surf_hist_n[sf] = st.surf_hist_n.get(sf, 0) + 1
                if st.ytd_yr != yr:
                    st.ytd_yr = yr
                    st.ytd_m = 0.0
                    st.ytd_mins = 0.0
                st.ytd_m += 1.0
                st.ytd_mins += em

        if rec.comp_or_ret:
            tw = TIER_WEIGHT[rec.tier]
            rw, rl = pw.elo_5s, pl.elo_5s
            ew = 1.0 / (1.0 + 10.0 ** ((rl - rw) / 400.0))
            dlt = 32.0 * tw * (1.0 - ew)
            pw.elo_5s = rw + dlt
            pl.elo_5s = rl - dlt

            if sf in SURFACES:
                dw_s = self._sd(pw, sf, ms)
                dl_s = self._sd(pl, sf, ms)
                dw_i = self._id(pw, ms) if (sf == "Hard" and ind_f == 1) else 0.0
                dl_i = self._id(pl, ms) if (sf == "Hard" and ind_f == 1) else 0.0
                es_w = 1.0 / (1.0 + 10.0 ** (((rl + dl_s + dl_i) - (rw + dw_s + dw_i)) / 400.0))
                ds_ = features_v4.K_SURF_DELTA * tw * (1.0 - es_w)
                pw.surf_d[sf] = dw_s + ds_
                pw.surf_dt[sf] = ms
                pl.surf_d[sf] = dl_s - ds_
                pl.surf_dt[sf] = ms
                if sf == "Hard" and ind_f == 1:
                    di_ = features_v4.K_IND_DELTA * tw * (1.0 - es_w)
                    pw.ind_d = dw_i + di_
                    pw.ind_dt = ms
                    pl.ind_d = dl_i - di_
                    pl.ind_dt = ms

        if rec.is_comp:
            tw = TIER_WEIGHT[rec.tier]
            tot_g = rec.gw + rec.gl
            ln10 = features_v4.LN10_400
            if tot_g >= 4.0:
                y_g = rec.gw / tot_g
                eg = 1.0 / (1.0 + math.exp(-0.50 * (pw.elo_gms - pl.elo_gms) * ln10))
                dg = 48.0 * tw * (y_g - eg)
                pw.elo_gms += dg
                pl.elo_gms -= dg
            if rec.stats_ok:
                tot_p = rec.w_svpt + rec.l_svpt
                if tot_p >= 20.0:
                    w_pts = rec.w_svwon + (rec.l_svpt - rec.l_svwon)
                    y_p = w_pts / tot_p
                    ep = 1.0 / (1.0 + math.exp(-0.25 * (pw.elo_pts - pl.elo_pts) * ln10))
                    dp = 96.0 * tw * (y_p - ep)
                    pw.elo_pts += dp
                    pl.elo_pts -= dp
            elif tot_g >= 4.0:
                y_g = rec.gw / tot_g
                ep = 1.0 / (1.0 + math.exp(-0.50 * (pw.elo_pts - pl.elo_pts) * ln10))
                dp = 36.0 * tw * (y_g - ep)
                pw.elo_pts += dp
                pl.elo_pts -= dp

    def side(
        self, pid: int, tier: str, dd: int, yr: int, sf: str, ind_f: int, is_home: bool, ent: str
    ) -> tuple[float, ...]:
        st = self._peek(pid, tier)
        if sf == "Grass":
            gd = self._sd(st, "Grass", dd)
            cd = self._sd(st, "Clay", dd)
            ng = st.surf_hist_n.get("Grass", 0)
            sd = gd - 0.35 * (1.0 / (1.0 + ng / 8.0)) * cd
            clay_on_grass = cd * features_v4.LN10_400
        elif sf in SURFACES:
            sd = self._sd(st, sf, dd)
            clay_on_grass = 0.0
        else:
            sd = 0.0
            clay_on_grass = 0.0
        id_ = self._id(st, dd) if (sf == "Hard" and ind_f == 1) else 0.0
        ln10 = features_v4.LN10_400
        sh = st.surf_d_hist.get(sf)
        sf14 = float(len(sh) - bisect.bisect_left(sh, dd - 14)) if sh else 0.0
        ytd_m = st.ytd_m if st.ytd_yr == yr else 0.0
        ytd_min = st.ytd_mins if st.ytd_yr == yr else 0.0
        h_f = 1.0 if is_home else 0.0
        return (
            h_f,
            h_f if ent == "WC" else 0.0,
            h_f if ent in ("Q", "LL") else 0.0,
            st.elo_pts * ln10,
            st.elo_gms * ln10,
            (st.elo_5s + sd + id_) * ln10,
            id_ * ln10,
            clay_on_grass,
            sf14,
            ytd_m,
            ytd_min,
        )

    def to_dict(self, keep_pids: set[int] | None, prune_before: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for pid, st in self.players.items():
            if keep_pids is not None and pid not in keep_pids:
                continue
            out[str(pid)] = [
                st.elo_5s,
                st.surf_d,
                st.surf_dt,
                st.ind_d,
                st.ind_dt,
                st.elo_pts,
                st.elo_gms,
                {k: [d for d in v if d >= prune_before] for k, v in st.surf_d_hist.items()},
                st.surf_hist_n,
                st.ytd_yr,
                st.ytd_m,
                st.ytd_mins,
            ]
        return out

    def load_dict(self, data: Mapping[str, Any]) -> None:
        self.players = {}
        for pid_s, row in data.items():
            st = object.__new__(_P4Player)
            st.elo_5s = float(row[0])
            st.surf_d = {str(k): float(v) for k, v in row[1].items()}
            st.surf_dt = {str(k): int(v) for k, v in row[2].items()}
            st.ind_d = float(row[3])
            st.ind_dt = None if row[4] is None else int(row[4])
            st.elo_pts = float(row[5])
            st.elo_gms = float(row[6])
            st.surf_d_hist = {str(k): [int(d) for d in v] for k, v in row[7].items()}
            st.surf_hist_n = {str(k): int(v) for k, v in row[8].items()}
            st.ytd_yr = int(row[9])
            st.ytd_m = float(row[10])
            st.ytd_mins = float(row[11])
            self.players[int(pid_s)] = st


class _P2ACPlayer:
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
        "sv_df_pt",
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
        self.rd = table.RD_MAX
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
        self.sv_2w = self.sv_ace = self.sv_df = self.sv_df_pt = self.sv_w = 0.0
        self.rt_pt = self.rt_1in = self.rt_1w = self.rt_2pt = 0.0
        self.rt_2w = self.rt_ace = self.rt_w = 0.0
        self.bp_t = day
        self.bp_s = self.bp_f = self.bpc_w = self.bpc_f = 0.0
        self.s_sv: dict[str, list[float]] = {}
        self.tb_w = self.tb_n = 0.0
        self.tb_t = day

    def clone(self) -> _P2ACPlayer:
        dst = object.__new__(_P2ACPlayer)
        dst.elo = self.elo
        dst.elo_rd = self.elo_rd
        dst.rd = self.rd
        dst.rd_t = self.rd_t
        dst.surf_delta = self.surf_delta.copy()
        dst.surf_delta_t = self.surf_delta_t.copy()
        dst.elo_d = self.elo_d.copy()
        dst.elo_v = self.elo_v.copy()
        dst.perf25 = deque(self.perf25, maxlen=25)
        dst.play_d = self.play_d.copy()
        dst.play_m = self.play_m.copy()
        dst.cb_count = self.cb_count
        dst.cb_layoff = self.cb_layoff
        dst.st_t = self.st_t
        dst.sv_pt = self.sv_pt
        dst.sv_1in = self.sv_1in
        dst.sv_1w = self.sv_1w
        dst.sv_2pt = self.sv_2pt
        dst.sv_2w = self.sv_2w
        dst.sv_ace = self.sv_ace
        dst.sv_df = self.sv_df
        dst.sv_df_pt = self.sv_df_pt
        dst.sv_w = self.sv_w
        dst.rt_pt = self.rt_pt
        dst.rt_1in = self.rt_1in
        dst.rt_1w = self.rt_1w
        dst.rt_2pt = self.rt_2pt
        dst.rt_2w = self.rt_2w
        dst.rt_ace = self.rt_ace
        dst.rt_w = self.rt_w
        dst.bp_t = self.bp_t
        dst.bp_s = self.bp_s
        dst.bp_f = self.bp_f
        dst.bpc_w = self.bpc_w
        dst.bpc_f = self.bpc_f
        dst.s_sv = {k: v.copy() for k, v in self.s_sv.items()}
        dst.tb_w = self.tb_w
        dst.tb_n = self.tb_n
        dst.tb_t = self.tb_t
        return dst


class _P2ACStream:
    """Streaming Phase 2 Blocks A and C state (team-event aware, serve anatomy, workload)."""

    def __init__(self) -> None:
        self.players: dict[int, _P2ACPlayer] = {}
        self.g_svpt = self.g_1in = self.g_1w = self.g_2pt = self.g_2w = 0.0
        self.g_ace = self.g_df = self.g_df_pt = self.g_svw = self.g_bps = self.g_bpf = 0.0

    def _get(self, pid: int, tier: str, day: int) -> _P2ACPlayer:
        st = self.players.get(pid)
        if st is None:
            st = _P2ACPlayer(tier, day)
            self.players[pid] = st
        return st

    def _peek(self, pid: int, tier: str, day: int) -> _P2ACPlayer:
        st = self.players.get(pid)
        return st if st is not None else _P2ACPlayer(tier, day)

    def g_avgs(self) -> tuple[float, ...]:
        return (
            self.g_1in / self.g_svpt if self.g_svpt > 0.0 else 0.61,
            self.g_1w / self.g_1in if self.g_1in > 0.0 else 0.72,
            self.g_2w / self.g_2pt if self.g_2pt > 0.0 else 0.50,
            self.g_ace / self.g_svpt if self.g_svpt > 0.0 else 0.08,
            self.g_df / self.g_df_pt if self.g_df_pt > 0.0 else 0.04,
            self.g_svw / self.g_svpt if self.g_svpt > 0.0 else 0.62,
            self.g_bps / self.g_bpf if self.g_bpf > 0.0 else 0.60,
        )

    @staticmethod
    def _rd_update(
        p: _P2ACPlayer, opp: _P2ACPlayer, ms: int, rself: float, ropp: float
    ) -> tuple[float, float]:
        rd_pre = min(table.RD_MAX, math.sqrt(p.rd * p.rd + table.RD_C2 * max(0, ms - p.rd_t)))
        ro = min(table.RD_MAX, math.sqrt(opp.rd * opp.rd + table.RD_C2 * max(0, ms - opp.rd_t)))
        gg = 1.0 / math.sqrt(1.0 + 3.0 * table.Q_GLICKO**2 * ro * ro / (math.pi * math.pi))
        exp_val = 1.0 / (1.0 + 10.0 ** (-gg * (rself - ropp) / 400.0))
        inv_d2 = table.Q_GLICKO**2 * gg * gg * exp_val * (1.0 - exp_val)
        return rd_pre, 1.0 / math.sqrt(1.0 / (rd_pre * rd_pre) + inv_d2)

    def release(self, rec: MatchRecord) -> None:
        ms = rec.avail_day
        mo = rec.avail_month
        sf = rec.surface
        pw = self._get(rec.winner_id, rec.tier, ms)
        pl = self._get(rec.loser_id, rec.tier, ms)

        if rec.played:
            em = rec.est_mins
            for p_ in (pw, pl):
                if p_.play_d:
                    gap = max(0, ms - p_.play_d[-1])
                    if (gap >= 90) or (gap >= 60 and mo != 1):
                        p_.cb_count = 1
                        p_.cb_layoff = float(gap)
                    elif p_.cb_count <= 10:
                        p_.cb_count += 1
                p_.play_d.append(ms)
                p_.play_m.append(em)

        if rec.comp_or_ret:
            tw = TIER_WEIGHT[rec.tier]
            rw, rl = pw.elo, pl.elo
            ew = 1.0 / (1.0 + 10.0 ** ((rl - rw) / 400.0))
            pw.perf25.append(1.0 - ew)
            pl.perf25.append(-(1.0 - ew))
            rdw_pre, rdw_post = self._rd_update(pw, pl, ms, rw, rl)
            rdl_pre, rdl_post = self._rd_update(pl, pw, ms, rl, rw)
            pw.rd, pw.rd_t, pl.rd, pl.rd_t = rdw_post, ms, rdl_post, ms
            dlt = table.K_FACTOR * tw * (1.0 - ew)
            pw.elo = rw + dlt
            pl.elo = rl - dlt

            ew_rd = 1.0 / (1.0 + 10.0 ** ((pl.elo_rd - pw.elo_rd) / 400.0))
            kw_rd = table.K_FACTOR * tw * min(2.25, max(0.70, rdw_pre / 80.0))
            kl_rd = table.K_FACTOR * tw * min(2.25, max(0.70, rdl_pre / 80.0))
            pw.elo_rd += kw_rd * (1.0 - ew_rd)
            pl.elo_rd -= kl_rd * (1.0 - ew_rd)
            pw.elo_d.append(ms)
            pw.elo_v.append(pw.elo_rd)
            pl.elo_d.append(ms)
            pl.elo_v.append(pl.elo_rd)

            if sf in SURFACES:
                dw_s = (
                    pw.surf_delta[sf]
                    * (2.0 ** (-max(0, ms - pw.surf_delta_t[sf]) / features_v3.SURF_DELTA_HL))
                    if sf in pw.surf_delta
                    else 0.0
                )
                dl_s = (
                    pl.surf_delta[sf]
                    * (2.0 ** (-max(0, ms - pl.surf_delta_t[sf]) / features_v3.SURF_DELTA_HL))
                    if sf in pl.surf_delta
                    else 0.0
                )
                es_w = 1.0 / (1.0 + 10.0 ** (((rl + dl_s) - (rw + dw_s)) / 400.0))
                ds_ = features_v3.K_SURF_DELTA * tw * (1.0 - es_w)
                pw.surf_delta[sf] = dw_s + ds_
                pl.surf_delta[sf] = dl_s - ds_
                pw.surf_delta_t[sf] = ms
                pl.surf_delta_t[sf] = ms

            tot_tb = rec.tb_w + rec.tb_l
            if tot_tb > 0:
                for p_, w_c in ((pw, rec.tb_w), (pl, rec.tb_l)):
                    f_tb = 2.0 ** (-max(0, ms - p_.tb_t) / (2.0 * 365.25))
                    p_.tb_w = p_.tb_w * f_tb + w_c
                    p_.tb_n = p_.tb_n * f_tb + tot_tb
                    p_.tb_t = ms

        hl = features_v3.HALF_LIFE
        if rec.anat_ok:
            a_sv, a_1i, a_1w, a_2w = rec.w_svpt, rec.w_1stin, rec.w_1stwon, rec.w_2ndwon
            a_ac, a_df, a_sp = rec.w_ace, rec.w_df, rec.w_svwon
            b_sv, b_1i, b_1w, b_2w = rec.l_svpt, rec.l_1stin, rec.l_1stwon, rec.l_2ndwon
            b_ac, b_df, b_sp = rec.l_ace, rec.l_df, rec.l_svwon
            a_2p, b_2p = a_sv - a_1i, b_sv - b_1i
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
            ) in (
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
            ):
                f = 2.0 ** (-max(0, ms - p_.st_t) / hl)
                p_.sv_pt = p_.sv_pt * f + svp_
                p_.sv_1in = p_.sv_1in * f + s1i
                p_.sv_1w = p_.sv_1w * f + s1w
                p_.sv_2pt = p_.sv_2pt * f + s2p
                p_.sv_2w = p_.sv_2w * f + s2w
                p_.sv_ace = p_.sv_ace * f + sac
                if math.isfinite(sdf):
                    p_.sv_df = p_.sv_df * f + sdf
                    p_.sv_df_pt = p_.sv_df_pt * f + svp_
                else:
                    p_.sv_df = p_.sv_df * f
                    p_.sv_df_pt = p_.sv_df_pt * f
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
                        fs = 2.0 ** (-max(0.0, float(ms) - ss[4]) / hl)
                        ss[0] = ss[0] * fs + ssp
                        ss[1] = ss[1] * fs + svp_
                        ss[2] = ss[2] * fs + rsp
                        ss[3] = ss[3] * fs + rtp_
                        ss[4] = float(ms)
            self.g_svpt += a_sv + b_sv
            self.g_1in += a_1i + b_1i
            self.g_1w += a_1w + b_1w
            self.g_2pt += a_2p + b_2p
            self.g_2w += a_2w + b_2w
            self.g_ace += a_ac + b_ac
            if math.isfinite(a_df):
                self.g_df += a_df
                self.g_df_pt += a_sv
            if math.isfinite(b_df):
                self.g_df += b_df
                self.g_df_pt += b_sv
            self.g_svw += a_sp + b_sp
        elif rec.stats_ok and sf in SURFACES:
            a_sv, a_sp, b_sv, b_sp = rec.w_svpt, rec.w_svwon, rec.l_svpt, rec.l_svwon
            for p_, svp_, ssp, rtp_, rsp in (
                (pw, a_sv, a_sp, b_sv, b_sv - b_sp),
                (pl, b_sv, b_sp, a_sv, a_sv - a_sp),
            ):
                ss = p_.s_sv.get(sf)
                if ss is None:
                    p_.s_sv[sf] = [ssp, svp_, rsp, rtp_, float(ms)]
                else:
                    fs = 2.0 ** (-max(0.0, float(ms) - ss[4]) / hl)
                    ss[0] = ss[0] * fs + ssp
                    ss[1] = ss[1] * fs + svp_
                    ss[2] = ss[2] * fs + rsp
                    ss[3] = ss[3] * fs + rtp_
                    ss[4] = float(ms)

        if rec.bp_ok:
            for p_, bs, bf, bcw, bcf in (
                (pw, rec.w_bps, rec.w_bpf, rec.l_bpf - rec.l_bps, rec.l_bpf),
                (pl, rec.l_bps, rec.l_bpf, rec.w_bpf - rec.w_bps, rec.w_bpf),
            ):
                fbp = 2.0 ** (-max(0, ms - p_.bp_t) / hl)
                p_.bp_s = p_.bp_s * fbp + bs
                p_.bp_f = p_.bp_f * fbp + bf
                p_.bpc_w = p_.bpc_w * fbp + bcw
                p_.bpc_f = p_.bpc_f * fbp + bcf
                p_.bp_t = ms
            self.g_bps += rec.w_bps + rec.l_bps
            self.g_bpf += rec.w_bpf + rec.l_bpf

    def side(
        self, pid: int, tier: str, dd: int, mo: int, sf: str, g_avgs: tuple[float, ...]
    ) -> tuple[tuple[float, ...], tuple[float, ...], float]:
        p = self._peek(pid, tier, dd)
        elo = p.elo
        elo_rd = p.elo_rd
        if sf in SURFACES and sf in p.surf_delta:
            surf_spec = p.surf_delta[sf] * (
                2.0 ** (-max(0, dd - p.surf_delta_t[sf]) / features_v3.SURF_DELTA_HL)
            )
        else:
            surf_spec = 0.0
        shrunk_s = elo + surf_spec
        j30 = bisect.bisect_right(p.elo_d, dd - 30) - 1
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
            p10, p25 = s10 / c10, s25 / npf
        else:
            p10 = p25 = 0.0

        pd_ = p.play_d
        npd = len(pd_)
        if npd:
            ds = max(0, dd - pd_[-1])
            ds_cap = min(365.0, float(ds))
            i14 = bisect.bisect_left(pd_, dd - 14)
            i7 = bisect.bisect_left(pd_, dd - 7)
            n14 = float(npd - i14)
            m14 = float(sum(p.play_m[i14:]))
            m7 = float(sum(p.play_m[i7:]))
            last_m = float(p.play_m[-1]) if ds <= 7 else 0.0
            mid_ex30 = math.log1p(max(0.0, ds - 30.0)) if mo != 1 else 0.0
            if (ds >= 90) or (ds >= 60 and mo != 1):
                cb_dec = 1.0
                cb_llog = math.log1p(float(ds))
            elif p.cb_count <= 5:
                cb_dec = 1.0 / (1.0 + 0.5 * p.cb_count)
                cb_llog = math.log1p(p.cb_layoff) * cb_dec
            else:
                cb_dec = cb_llog = 0.0
        else:
            ds_cap = 365.0
            n14 = m14 = m7 = last_m = mid_ex30 = cb_dec = cb_llog = 0.0

        ln10 = table.LN10_400
        a_vec = (
            elo * ln10,
            elo_rd * ln10,
            shrunk_s * ln10,
            0.5 * (elo + shrunk_s) * ln10,
            surf_spec * ln10,
            elo_mom30 * ln10,
            p10,
            p25,
            ds_cap,
            n14,
            mid_ex30,
            cb_llog,
        )

        a_1in, a_1w, a_2w, a_ace, a_df, a_sv, a_bp = g_avgs
        hl = features_v3.HALF_LIFE
        pp = features_v3.PRIOR_PTS
        f = 2.0 ** (-max(0, dd - p.st_t) / hl)
        svp = p.sv_pt * f
        rtp = p.rt_pt * f
        s_1in = (p.sv_1in * f + pp * a_1in) / (svp + pp)
        s_1w = (p.sv_1w * f + 30.0 * a_1w) / (p.sv_1in * f + 30.0)
        s_2w = (p.sv_2w * f + 20.0 * a_2w) / (p.sv_2pt * f + 20.0)
        s_ace = (p.sv_ace * f + pp * a_ace) / (svp + pp)
        s_df = (p.sv_df * f + pp * a_df) / (p.sv_df_pt * f + pp)
        s_ov = (p.sv_w * f + pp * a_sv) / (svp + pp)
        r_1w = (p.rt_1w * f + 30.0 * (1.0 - a_1w)) / (p.rt_1in * f + 30.0)
        r_2w = (p.rt_2w * f + 20.0 * (1.0 - a_2w)) / (p.rt_2pt * f + 20.0)
        r_ace = (p.rt_ace * f + pp * a_ace) / (rtp + pp)
        r_ov = (p.rt_w * f + pp * (1.0 - a_sv)) / (rtp + pp)
        fbp = 2.0 ** (-max(0, dd - p.bp_t) / hl)
        pbp = features_v3.PRIOR_BP
        bp_sv = (p.bp_s * fbp + pbp * a_bp) / (p.bp_f * fbp + pbp)
        bp_cv = (p.bpc_w * fbp + pbp * (1.0 - a_bp)) / (p.bpc_f * fbp + pbp)
        dom = math.log(max(1e-4, r_ov) / max(1e-4, 1.0 - s_ov))
        ss = p.s_sv.get(sf) if sf in SURFACES else None
        if ss is not None:
            fs = 2.0 ** (-max(0.0, float(dd) - ss[4]) / hl)
            psp = features_v3.PRIOR_SURF_PTS
            surf_sv = (ss[0] * fs + psp * s_ov) / (ss[1] * fs + psp)
            surf_rt = (ss[2] * fs + psp * r_ov) / (ss[3] * fs + psp)
        else:
            surf_sv, surf_rt = s_ov, r_ov
        ftb = 2.0 ** (-max(0, dd - p.tb_t) / (2.0 * 365.25))
        tb_r = (p.tb_w * ftb + 2.5) / (p.tb_n * ftb + 5.0)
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

    def to_dict(self, keep_pids: set[int] | None, prune_before: int) -> dict[str, Any]:
        players_out: dict[str, Any] = {}
        for pid, p in self.players.items():
            if keep_pids is not None and pid not in keep_pids:
                continue
            # Keep last elo entry before prune_before plus all recent entries for elo_mom30.
            e_idx = max(0, bisect.bisect_left(p.elo_d, prune_before) - 1) if p.elo_d else 0
            p_idx = max(0, bisect.bisect_left(p.play_d, prune_before) - 1) if p.play_d else 0
            players_out[str(pid)] = [
                p.elo,
                p.elo_rd,
                p.rd,
                p.rd_t,
                p.surf_delta,
                p.surf_delta_t,
                p.elo_d[e_idx:],
                p.elo_v[e_idx:],
                list(p.perf25),
                p.play_d[p_idx:],
                p.play_m[p_idx:],
                p.cb_count,
                p.cb_layoff,
                p.st_t,
                [
                    p.sv_pt,
                    p.sv_1in,
                    p.sv_1w,
                    p.sv_2pt,
                    p.sv_2w,
                    p.sv_ace,
                    p.sv_df,
                    p.sv_w,
                    p.rt_pt,
                    p.rt_1in,
                    p.rt_1w,
                    p.rt_2pt,
                    p.rt_2w,
                    p.rt_ace,
                    p.rt_w,
                ]
                + ([p.sv_df_pt] if p.sv_df_pt != p.sv_pt else []),
                p.bp_t,
                [p.bp_s, p.bp_f, p.bpc_w, p.bpc_f],
                p.s_sv,
                [p.tb_w, p.tb_n, p.tb_t],
            ]
        return {
            "g": [
                self.g_svpt,
                self.g_1in,
                self.g_1w,
                self.g_2pt,
                self.g_2w,
                self.g_ace,
                self.g_df,
                self.g_svw,
                self.g_bps,
                self.g_bpf,
            ]
            + ([self.g_df_pt] if self.g_df_pt != self.g_svpt else []),
            "players": players_out,
        }

    def load_dict(self, data: Mapping[str, Any]) -> None:
        g = [float(x) for x in data["g"]]
        (
            self.g_svpt,
            self.g_1in,
            self.g_1w,
            self.g_2pt,
            self.g_2w,
            self.g_ace,
            self.g_df,
            self.g_svw,
            self.g_bps,
            self.g_bpf,
        ) = g[:10]
        self.g_df_pt = g[10] if len(g) > 10 else self.g_svpt
        self.players = {}
        for pid_s, row in data["players"].items():
            p = object.__new__(_P2ACPlayer)
            p.elo = float(row[0])
            p.elo_rd = float(row[1])
            p.rd = float(row[2])
            p.rd_t = int(row[3])
            p.surf_delta = {str(k): float(v) for k, v in row[4].items()}
            p.surf_delta_t = {str(k): int(v) for k, v in row[5].items()}
            p.elo_d = [int(x) for x in row[6]]
            p.elo_v = [float(x) for x in row[7]]
            p.perf25 = deque((float(x) for x in row[8]), maxlen=25)
            p.play_d = [int(x) for x in row[9]]
            p.play_m = [float(x) for x in row[10]]
            p.cb_count = int(row[11])
            p.cb_layoff = float(row[12])
            p.st_t = int(row[13])
            st = [float(x) for x in row[14]]
            (
                p.sv_pt,
                p.sv_1in,
                p.sv_1w,
                p.sv_2pt,
                p.sv_2w,
                p.sv_ace,
                p.sv_df,
                p.sv_w,
                p.rt_pt,
                p.rt_1in,
                p.rt_1w,
                p.rt_2pt,
                p.rt_2w,
                p.rt_ace,
                p.rt_w,
            ) = st[:15]
            p.sv_df_pt = st[15] if len(st) > 15 else p.sv_pt
            p.bp_t = int(row[15])
            bp = [float(x) for x in row[16]]
            p.bp_s, p.bp_f, p.bpc_w, p.bpc_f = bp
            p.s_sv = {str(k): [float(x) for x in v] for k, v in row[17].items()}
            p.tb_w = float(row[18][0])
            p.tb_n = float(row[18][1])
            p.tb_t = int(row[18][2])
            self.players[int(pid_s)] = p


class _P1BPlayer:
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

    def clone(self) -> _P1BPlayer:
        dst = object.__new__(_P1BPlayer)
        dst.ev = {k: v.copy() for k, v in self.ev.items()}
        dst.season = {k: v.copy() for k, v in self.season.items()}
        dst.tw = self.tw
        dst.tn = self.tn
        dst.gw = self.gw
        dst.gn = self.gn
        dst.b5w = self.b5w
        dst.b5n = self.b5n
        dst.streak = self.streak
        dst.surf20 = {k: deque(v, maxlen=20) for k, v in self.surf20.items()}
        dst.surf_n = self.surf_n.copy()
        dst.surf_last = self.surf_last.copy()
        dst.last_play = self.last_play
        dst.ret_last = self.ret_last
        dst.cb_count = self.cb_count
        dst.cb_layoff_days = self.cb_layoff_days
        return dst


class _P1BStream:
    """Streaming Phase 1B state (non-team rows only; preserves ``ret_last`` on ``PLAYED_UNSPLIT``)."""

    def __init__(self) -> None:
        self.players: dict[int, _P1BPlayer] = {}

    def _get(self, pid: int) -> _P1BPlayer:
        st = self.players.get(pid)
        if st is None:
            st = _P1BPlayer()
            self.players[pid] = st
        return st

    def _peek(self, pid: int) -> _P1BPlayer:
        st = self.players.get(pid)
        return st if st is not None else _P1BPlayer()

    def release(self, rec: MatchRecord) -> None:
        if rec.is_team:
            return
        ms = rec.avail_day
        mo = rec.avail_month
        pw = self._get(rec.winner_id)
        pl = self._get(rec.loser_id)
        sf = rec.surface

        if not rec.is_wo and (rec.played or rec.status == table.DEFAULTED):
            for p_ in (pw, pl):
                if p_.last_play is not None:
                    gap_d = max(0, ms - p_.last_play)
                    if (gap_d >= 90) or (gap_d >= 60 and mo != 1):
                        p_.cb_count = 1
                        p_.cb_layoff_days = float(gap_d)
                    elif p_.cb_count <= 10:
                        p_.cb_count += 1
                p_.last_play = ms
                if sf:
                    p_.surf_n[sf] = p_.surf_n.get(sf, 0) + 1
                    p_.surf_last[sf] = ms
            # V5 hygiene fix: ONLY update ret_last when retirement status is actually known.
            if rec.ret_status_known:
                pw.ret_last = 0.0
                pl.ret_last = 1.0 if rec.is_ret else 0.0

        if rec.comp_or_ret:
            tw = TIER_WEIGHT[rec.tier]
            tour = rec.tier == "tour"
            evk = rec.venue_code if tour else None
            yr = rec.avail_year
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
                    if rec.tourney_level == "G":
                        p_.gw += won
                        p_.gn += 1
                if rec.best_of == 5:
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

    def side(
        self, pid: int, dd: int, yr: int, mo: int, sf: str, evk: str | None
    ) -> tuple[float, ...]:
        p = self._peek(pid)
        ev = p.ev.get(evk) if evk is not None else None
        ev_rate = (ev[0] + 1.0) / (ev[1] + 2.0) - 0.5 if ev else 0.0
        ev_n = math.log1p(ev[1]) if ev else 0.0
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
            ds = max(0, dd - p.last_play)
            ds_cap = min(365.0, float(ds))
            mid_ex30 = math.log1p(max(0.0, ds - 30.0)) if mo != 1 else 0.0
            if (ds >= 90) or (ds >= 60 and mo != 1):
                cb_dec = 1.0
                cb_llog = math.log1p(float(ds))
            elif p.cb_count <= 5:
                cb_dec = 1.0 / (1.0 + 0.5 * p.cb_count)
                cb_llog = math.log1p(p.cb_layoff_days) * cb_dec
            else:
                cb_dec = cb_llog = 0.0
        else:
            ds_cap = 365.0
            mid_ex30 = cb_dec = cb_llog = 0.0
        sn = p.surf_n.get(sf, 0) if sf else 0
        s_last = p.surf_last.get(sf) if sf else None
        ds_surf = min(365.0, float(max(0, dd - s_last))) if s_last is not None else 365.0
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
            math.log1p(float(sn)),
            ds_surf,
        )

    def to_dict(self, keep_pids: set[int] | None, min_season_keep: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for pid, p in self.players.items():
            if keep_pids is not None and pid not in keep_pids:
                continue
            out[str(pid)] = [
                p.ev,
                {str(y): v for y, v in p.season.items() if y >= min_season_keep},
                [p.tw, p.tn, p.gw, p.gn, p.b5w, p.b5n, p.streak],
                {k: list(v) for k, v in p.surf20.items()},
                p.surf_n,
                p.surf_last,
                p.last_play,
                p.ret_last,
                p.cb_count,
                p.cb_layoff_days,
            ]
        return out

    def load_dict(self, data: Mapping[str, Any]) -> None:
        self.players = {}
        for pid_s, row in data.items():
            p = object.__new__(_P1BPlayer)
            p.ev = {str(k): [int(v[0]), int(v[1])] for k, v in row[0].items()}
            p.season = {int(y): [float(v[0]), float(v[1])] for y, v in row[1].items()}
            p.tw, p.tn, p.gw, p.gn, p.b5w, p.b5n, p.streak = (int(x) for x in row[2])
            p.surf20 = {
                str(k): deque(((int(x[0]), float(x[1])) for x in v), maxlen=20)
                for k, v in row[3].items()
            }
            p.surf_n = {str(k): int(v) for k, v in row[4].items()}
            p.surf_last = {str(k): int(v) for k, v in row[5].items()}
            p.last_play = None if row[6] is None else int(row[6])
            p.ret_last = float(row[7])
            p.cb_count = int(row[8])
            p.cb_layoff_days = float(row[9])
            self.players[int(pid_s)] = p


class _BasePlayer:
    __slots__ = (
        "init",
        "elo",
        "elo_t",
        "elo_s",
        "rd",
        "rd_t",
        "svw",
        "svp",
        "rtw",
        "rtp",
        "sv_t",
        "s",
        "r",
        "recent",
        "dates",
        "ret",
        "wo",
        "cnt",
        "titles",
        "finals",
        "slam",
        "masters",
        "top50",
        "pd",
        "pv",
        "last_ret_day",
    )

    def __init__(self, tier: str, day: int) -> None:
        self.init = NEWCOMER_ELO[tier]
        self.elo = self.init
        self.elo_t = table.TOUR_ELO_START
        self.elo_s: dict[str, float] = {}
        self.rd, self.rd_t = table.RD_MAX, day
        self.svw = self.svp = self.rtw = self.rtp = 0.0
        self.sv_t = day
        self.s = self.r = 0.0
        self.recent: deque[tuple[float, float, float, float, float, float, float]] = deque(
            maxlen=25
        )
        self.dates: list[int] = []
        self.ret: list[int] = []
        self.wo: list[int] = []
        self.cnt = [0, 0, 0, 0]
        self.titles = self.finals = self.slam = self.masters = self.top50 = 0
        self.pd: list[int] = []
        self.pv: list[float] = []
        self.last_ret_day: int | None = None

    def clone(self) -> _BasePlayer:
        dst = object.__new__(_BasePlayer)
        dst.init = self.init
        dst.elo = self.elo
        dst.elo_t = self.elo_t
        dst.elo_s = self.elo_s.copy()
        dst.rd = self.rd
        dst.rd_t = self.rd_t
        dst.svw = self.svw
        dst.svp = self.svp
        dst.rtw = self.rtw
        dst.rtp = self.rtp
        dst.sv_t = self.sv_t
        dst.s = self.s
        dst.r = self.r
        dst.recent = deque(self.recent, maxlen=25)
        dst.dates = self.dates.copy()
        dst.ret = self.ret.copy()
        dst.wo = self.wo.copy()
        dst.cnt = self.cnt.copy()
        dst.titles = self.titles
        dst.finals = self.finals
        dst.slam = self.slam
        dst.masters = self.masters
        dst.top50 = self.top50
        dst.pd = self.pd.copy()
        dst.pv = self.pv.copy()
        dst.last_ret_day = self.last_ret_day
        return dst


class _BaseStream:
    """Streaming base all-tier table state (mirrors :mod:`tennislab.alltier.table`)."""

    def __init__(self) -> None:
        self.players: dict[int, _BasePlayer] = {}
        self.h2h: dict[tuple[Any, ...], list[int]] = {}
        self.pool_svw = 0.0
        self.pool_svp = 0.0
        self.pool_mu = math.log(table.DEFAULT_SERVE_SHARE / (1.0 - table.DEFAULT_SERVE_SHARE))

    def _get(self, pid: int, tier: str, day: int) -> _BasePlayer:
        p = self.players.get(pid)
        if p is None:
            p = _BasePlayer(tier, day)
            self.players[pid] = p
        return p

    def _peek(self, pid: int, tier: str, day: int) -> _BasePlayer:
        p = self.players.get(pid)
        return p if p is not None else _BasePlayer(tier, day)

    @staticmethod
    def _elo_step(rw: float, rl: float, kk: float) -> float:
        ew = 1.0 / (1.0 + 10.0 ** ((rl - rw) / 400.0))
        return kk * (1.0 - ew)

    @staticmethod
    def _rd_update(p: _BasePlayer, opp: _BasePlayer, ms: int, rself: float, ropp: float) -> float:
        rd_pre = min(table.RD_MAX, math.sqrt(p.rd * p.rd + table.RD_C2 * max(0, ms - p.rd_t)))
        ro = min(table.RD_MAX, math.sqrt(opp.rd * opp.rd + table.RD_C2 * max(0, ms - opp.rd_t)))
        gg = 1.0 / math.sqrt(1.0 + 3.0 * table.Q_GLICKO**2 * ro * ro / (math.pi * math.pi))
        e = 1.0 / (1.0 + 10.0 ** (-gg * (rself - ropp) / 400.0))
        inv_d2 = table.Q_GLICKO**2 * gg * gg * e * (1.0 - e)
        return 1.0 / math.sqrt(1.0 / (rd_pre * rd_pre) + inv_d2)

    def release(self, rec: MatchRecord) -> None:
        if rec.is_team:
            return
        ms = rec.avail_day
        pw = self._get(rec.winner_id, rec.tier, ms)
        pl = self._get(rec.loser_id, rec.tier, ms)
        st = rec.status
        t = TIER_CODE[rec.tier]
        tour = t == 0

        if math.isfinite(rec.w_rank_pts) and rec.w_rank_pts >= 0.0:
            pw.pd.append(ms)
            pw.pv.append(math.log1p(rec.w_rank_pts))
        if math.isfinite(rec.l_rank_pts) and rec.l_rank_pts >= 0.0:
            pl.pd.append(ms)
            pl.pv.append(math.log1p(rec.l_rank_pts))

        if st == table.WALKOVER:
            pl.wo.append(ms)
        elif rec.played or st == table.DEFAULTED:
            pw.dates.append(ms)
            pl.dates.append(ms)
            pw.cnt[t] += 1
            pl.cnt[t] += 1
            if tour and rec.tourney_level == "G":
                pw.slam += 1
                pl.slam += 1
            elif tour and rec.tourney_level == "M":
                pw.masters += 1
                pl.masters += 1

        if st == table.RETIRED:
            pl.ret.append(ms)
            pl.last_ret_day = ms

        if tour and rec.round_name == "F" and st not in (table.UNKNOWN, PLAYED_UNSPLIT):
            pw.finals += 1
            pl.finals += 1
            pw.titles += 1

        if rec.comp_or_ret:
            tw = TIER_WEIGHT[rec.tier]
            rw, rl = pw.elo, pl.elo
            if rec.ret_status_known:
                tot_g = rec.gw + rec.gl
                tot_s = float(rec.sw + rec.sl)
                pw.recent.append((1.0, tw, rec.gw, tot_g, float(rec.sw), tot_s, rl))
                pl.recent.append((0.0, tw, rec.gl, tot_g, float(rec.sl), tot_s, rw))
            rdw = self._rd_update(pw, pl, ms, rw, rl)
            rdl = self._rd_update(pl, pw, ms, rl, rw)
            pw.rd, pw.rd_t, pl.rd, pl.rd_t = rdw, ms, rdl, ms
            dlt = self._elo_step(rw, rl, table.K_FACTOR * tw)
            pw.elo = rw + dlt
            pl.elo = rl - dlt
            if tour:
                dt_ = self._elo_step(pw.elo_t, pl.elo_t, table.K_FACTOR)
                pw.elo_t += dt_
                pl.elo_t -= dt_
            sf = rec.surface
            if sf in SURFACES:
                a_ = pw.elo_s.get(sf, pw.init)
                b_ = pl.elo_s.get(sf, pl.init)
                ds_ = self._elo_step(a_, b_, table.K_FACTOR * tw)
                pw.elo_s[sf] = a_ + ds_
                pl.elo_s[sf] = b_ - ds_
            lo, hi = (
                (rec.winner_id, rec.loser_id)
                if rec.winner_id < rec.loser_id
                else (rec.loser_id, rec.winner_id)
            )
            win_lo = 1 if rec.winner_id == lo else 0
            for key in ((lo, hi), (lo, hi, sf)) if sf in SURFACES else ((lo, hi),):
                e = self.h2h.get(key)
                if e is None:
                    self.h2h[key] = [1, win_lo]
                else:
                    e[0] += 1
                    e[1] += win_lo
            if math.isfinite(rec.l_rank) and rec.l_rank <= 50.0:
                pw.top50 += 1

        if rec.stats_ok:
            a1, b1, a2, b2 = rec.w_svpt, rec.w_svwon, rec.l_svpt, rec.l_svwon
            for p_, svn, svk, rtn, rtk in ((pw, a1, b1, a2, a2 - b2), (pl, a2, b2, a1, a1 - b1)):
                f = 2.0 ** (-max(0, ms - p_.sv_t) / table.HALF_LIFE_DAYS)
                p_.svw = p_.svw * f + svk
                p_.svp = p_.svp * f + svn
                p_.rtw = p_.rtw * f + rtk
                p_.rtp = p_.rtp * f + rtn
                p_.sv_t = ms
            self.pool_svw += b1 + b2
            self.pool_svp += a1 + a2
            mu = self.pool_mu
            gw_res = b1 - a1 / (1.0 + math.exp(-max(-30.0, min(30.0, mu + pw.s - pl.r))))
            gl_res = b2 - a2 / (1.0 + math.exp(-max(-30.0, min(30.0, mu + pl.s - pw.r))))
            pw.s += table.SKILL_RATE * gw_res
            pl.r -= table.SKILL_RATE * gw_res
            pl.s += table.SKILL_RATE * gl_res
            pw.r -= table.SKILL_RATE * gl_res
            self.pool_mu = mu + table.INTERCEPT_RATE * (gw_res + gl_res)

    def side(self, pid: int, tier: str, dd: int, sf: str, avg: float) -> tuple[float, ...]:
        p = self._peek(pid, tier, dd)
        rd = min(table.RD_MAX, math.sqrt(p.rd * p.rd + table.RD_C2 * max(0, dd - p.rd_t)))
        f = 2.0 ** (-max(0, dd - p.sv_t) / table.HALF_LIFE_DAYS)
        svp = p.svp * f
        pp = table.PRIOR_POINTS
        sv = (p.svw * f + pp * avg) / (svp + pp)
        rt = (p.rtw * f + pp * (1.0 - avg)) / (p.rtp * f + pp)
        nan = math.nan
        es = p.elo_s.get(sf, p.init) if sf in SURFACES else nan
        rec = p.recent
        nr = len(rec)
        w5 = w10 = w25 = g10 = g25 = s10 = s25 = oe10 = nan
        if nr:
            sw = sww = gw = gt = sw_ = st_ = oe = 0.0
            k = 0
            c5, c10, c25 = min(5, nr), min(10, nr), nr
            for e in reversed(rec):
                k += 1
                sww += e[1] * e[0]
                sw += e[1]
                gw += e[2]
                gt += e[3]
                sw_ += e[4]
                st_ += e[5]
                if k <= 10:
                    oe += e[6]
                if k == c5:
                    w5 = sww / sw
                if k == c10:
                    w10 = sww / sw
                    g10 = gw / gt if gt else nan
                    s10 = sw_ / st_ if st_ else nan
                    oe10 = oe / k
                if k == c25:
                    w25 = sww / sw
                    g25 = gw / gt if gt else nan
                    s25 = sw_ / st_ if st_ else nan
        bl, br = bisect.bisect_left, bisect.bisect_right
        ds = p.dates
        nd = len(ds)
        if nd:
            n7 = nd - bl(ds, dd - 7)
            n14 = nd - bl(ds, dd - 14)
            n30 = nd - bl(ds, dd - 30)
            n90 = nd - bl(ds, dd - 90)
            since = min(365, max(0, dd - ds[-1]))
            unseen = 0
        else:
            n7 = n14 = n30 = n90 = 0
            since = 365
            unseen = 1
        rt_ = p.ret
        wo = p.wo
        ret90 = len(rt_) - bl(rt_, dd - 90)
        ret365 = len(rt_) - bl(rt_, dd - 365)
        wo90 = len(wo) - bl(wo, dd - 90)
        wo365 = len(wo) - bl(wo, dd - 365)
        last_ret = rt_[-1] if rt_ else p.last_ret_day
        since_ret = min(365, max(0, dd - last_ret)) if last_ret is not None else 365
        j28 = br(p.pd, dd - 28) - 1
        lp28 = p.pv[j28] if j28 >= 0 else nan
        j91 = br(p.pd, dd - 91) - 1
        lp91 = p.pv[j91] if j91 >= 0 else nan
        c = p.cnt
        return (
            p.elo,
            p.elo_t,
            es,
            rd,
            sv,
            rt,
            p.s,
            p.r,
            w5,
            w10,
            w25,
            g10,
            g25,
            s10,
            s25,
            oe10,
            float(n7),
            float(n14),
            float(n30),
            float(n90),
            float(since),
            float(unseen),
            float(ret90),
            float(ret365),
            float(wo90),
            float(wo365),
            float(since_ret),
            float(c[0]),
            float(c[1]),
            float(c[2]),
            float(c[3]),
            float(p.titles),
            float(p.finals),
            float(p.slam),
            float(p.masters),
            float(p.top50),
            lp28,
            lp91,
            svp,
        )

    def h2h_vals(self, pa: int, pb: int, sf: str) -> tuple[int, float, int, float]:
        lo, hi = (pa, pb) if pa < pb else (pb, pa)
        e = self.h2h.get((lo, hi))
        hn, hw = (e[0], e[1]) if e else (0, 0)
        if pa != lo:
            hw = hn - hw
        es = self.h2h.get((lo, hi, sf))
        sn, sw = (es[0], es[1]) if es else (0, 0)
        if pa != lo:
            sw = sn - sw
        return hn, (hw + 0.5) / (hn + 1.0) - 0.5, sn, (sw + 0.5) / (sn + 1.0) - 0.5

    def to_dict(self, keep_pids: set[int] | None, prune_before: int) -> dict[str, Any]:
        players_out: dict[str, Any] = {}
        for pid, p in self.players.items():
            if keep_pids is not None and pid not in keep_pids:
                continue
            d_idx = max(0, bisect.bisect_left(p.dates, prune_before) - 1) if p.dates else 0
            r_idx = max(0, bisect.bisect_left(p.ret, prune_before)) if p.ret else 0
            w_idx = max(0, bisect.bisect_left(p.wo, prune_before)) if p.wo else 0
            p_idx = max(0, bisect.bisect_left(p.pd, prune_before) - 1) if p.pd else 0
            players_out[str(pid)] = [
                p.init,
                p.elo,
                p.elo_t,
                p.elo_s,
                p.rd,
                p.rd_t,
                [p.svw, p.svp, p.rtw, p.rtp, p.sv_t, p.s, p.r],
                [list(x) for x in p.recent],
                p.dates[d_idx:],
                p.ret[r_idx:],
                p.wo[w_idx:],
                p.cnt,
                [p.titles, p.finals, p.slam, p.masters, p.top50],
                p.pd[p_idx:],
                p.pv[p_idx:],
                p.last_ret_day,
            ]
        h2h_out: dict[str, list[int]] = {}
        for hk, hv in self.h2h.items():
            lo, hi = int(hk[0]), int(hk[1])
            if keep_pids is not None and (lo not in keep_pids or hi not in keep_pids):
                continue
            key_s = f"{lo}|{hi}|{hk[2]}" if len(hk) == 3 else f"{lo}|{hi}"
            h2h_out[key_s] = hv
        return {
            "pool": [self.pool_svw, self.pool_svp, self.pool_mu],
            "players": players_out,
            "h2h": h2h_out,
        }

    def load_dict(self, data: Mapping[str, Any]) -> None:
        self.pool_svw, self.pool_svp, self.pool_mu = (float(x) for x in data["pool"])
        self.players = {}
        for pid_s, row in data["players"].items():
            p = object.__new__(_BasePlayer)
            p.init = float(row[0])
            p.elo = float(row[1])
            p.elo_t = float(row[2])
            p.elo_s = {str(k): float(v) for k, v in row[3].items()}
            p.rd = float(row[4])
            p.rd_t = int(row[5])
            sv = [float(x) for x in row[6]]
            p.svw, p.svp, p.rtw, p.rtp = sv[0], sv[1], sv[2], sv[3]
            p.sv_t = int(sv[4])
            p.s, p.r = sv[5], sv[6]
            p.recent = deque((tuple(float(v) for v in x) for x in row[7]), maxlen=25)  # type: ignore[arg-type]
            p.dates = [int(x) for x in row[8]]
            p.ret = [int(x) for x in row[9]]
            p.wo = [int(x) for x in row[10]]
            p.cnt = [int(x) for x in row[11]]
            p.titles, p.finals, p.slam, p.masters, p.top50 = (int(x) for x in row[12])
            p.pd = [int(x) for x in row[13]]
            p.pv = [float(x) for x in row[14]]
            p.last_ret_day = None if row[15] is None else int(row[15])
            self.players[int(pid_s)] = p
        self.h2h = {}
        for ks, hv in data["h2h"].items():
            parts = ks.split("|")
            if len(parts) == 3:
                self.h2h[(int(parts[0]), int(parts[1]), parts[2])] = [int(hv[0]), int(hv[1])]
            else:
                self.h2h[(int(parts[0]), int(parts[1]))] = [int(hv[0]), int(hv[1])]


# ------------------------------------------------------------------ bundle & Option C


@dataclass(slots=True)
class QuerySpec:
    """Static pre-match specification for one feature extraction query."""

    player_a: int
    player_b: int
    day: int
    year: int
    month: int
    doy: int
    surface: str
    indoor: int
    best_of: int
    draw_size: float
    tier: str
    tourney_level: str
    round_name: str
    venue_code: str | None = None
    host_ioc: str | None = None
    tourney_id: str | None = None
    round_sort: int | None = None
    rank_a: float = math.nan
    rank_b: float = math.nan
    rank_pts_a: float = math.nan
    rank_pts_b: float = math.nan
    age_a: float = math.nan
    age_b: float = math.nan
    ht_a: float = math.nan
    ht_b: float = math.nan
    hand_a: str = ""
    hand_b: str = ""
    ioc_a: str = ""
    ioc_b: str = ""
    entry_a: str = ""
    entry_b: str = ""
    seed_a: float = math.nan
    seed_b: float = math.nan


class V5StreamBundle:
    """Unified mutable stream bundle (K2.5, K2, P4, P2AC, P1B, Base) with snapshot I/O."""

    def __init__(
        self,
        *,
        k25_settings: kalman_v25.KalmanV25Settings | None = None,
        k2_settings: kalman_v2.KalmanV2Settings | None = None,
        cutoff_day: int = 0,
    ) -> None:
        self.k25_settings = k25_settings or kalman_v25.KalmanV25Settings.locked_2000_2010()
        self.k2_settings = k2_settings or kalman_v2.KalmanV2Settings.locked_2000_2010()
        self.k25 = _KalmanStream(self.k25_settings)
        self.k2 = _KalmanStream(self.k2_settings)
        self.p4 = _P4Stream()
        self.p2ac = _P2ACStream()
        self.p1b = _P1BStream()
        self.base = _BaseStream()
        self.cutoff_day = int(cutoff_day)
        self.venue_by_name: dict[str, tuple[str, str, float]] = {}

    def release(self, rec: MatchRecord) -> None:
        self.k25.release(rec)
        self.k2.release(rec)
        self.p4.release(rec)
        self.p2ac.release(rec)
        self.p1b.release(rec)
        self.base.release(rec)
        if rec.tier == "tour" and not rec.is_team and rec.venue_code is not None:
            key = _normalize_name(strip_tourney_suffix(rec.tourney_name))
            if key:
                is_canon = rec.venue_code.isascii() and rec.venue_code.isdigit()
                prev = self.venue_by_name.get(key)
                prev_canon = prev is not None and prev[0].isascii() and prev[0].isdigit()
                if is_canon or not prev_canon:
                    ds = (
                        float(rec.draw_size)
                        if math.isfinite(rec.draw_size)
                        else (prev[2] if prev is not None else 32.0)
                    )
                    self.venue_by_name[key] = (rec.venue_code, rec.tourney_level, ds)

    def extract_raw(
        self, q: QuerySpec, *, compute_logits: bool = True
    ) -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
        """Read-only feature extraction (does NOT mutate any player or global state).

        Returns ``(signed[136], context[47], logit_inputs[10])`` where ``logit_inputs`` is
        ``(oa_xa, oa_xb, k2_ea, k2_eb, k2_vea, k2_veb, k25_ea, k25_eb, k25_vea, k25_veb)``.
        When ``compute_logits=False``, the 5 Markov/GH logit slots are left at ``0.0`` so a
        batch caller can compute them once in vectorized NumPy.
        """
        pa, pb = q.player_a, q.player_b
        dd, yr, mo, doy = q.day, q.year, q.month, q.doy
        sf, ind_f, tier, vc = q.surface, q.indoor, q.tier, q.venue_code
        bo = float(q.best_of)
        nan = math.nan
        ln10 = table.LN10_400

        avg = (
            self.base.pool_svw / self.base.pool_svp
            if self.base.pool_svp > 0.0
            else table.DEFAULT_SERVE_SHARE
        )
        mu_b = self.base.pool_mu
        fa = self.base.side(pa, tier, dd, sf, avg)
        fb = self.base.side(pb, tier, dd, sf, avg)
        hn, h_sh, sn, s_sh = self.base.h2h_vals(pa, pb, sf)

        oa_xa = mu_b + fa[6] - fb[7]
        oa_xb = mu_b + fb[6] - fa[7]

        elo_all_l = (fa[0] - fb[0]) * ln10
        elo_tour_l = (fa[1] - fb[1]) * ln10
        elo_surf_l = (fa[2] - fb[2]) * ln10

        ra, rb = q.rank_a, q.rank_b
        qa, qb = q.rank_pts_a, q.rank_pts_b
        ra_ok = math.isfinite(ra) and ra > 0.0
        rb_ok = math.isfinite(rb) and rb > 0.0
        qa_ok = math.isfinite(qa) and qa >= 0.0
        qb_ok = math.isfinite(qb) and qb >= 0.0
        log_ra = math.log(ra) if ra_ok else nan
        log_rb = math.log(rb) if rb_ok else nan
        log_qa = math.log1p(qa) if qa_ok else nan
        log_qb = math.log1p(qb) if qb_ok else nan

        ga, gb = q.age_a, q.age_b
        ha, hb = q.ht_a, q.ht_b
        hda, hdb = q.hand_a, q.hand_b
        ea_s, eb_s = q.entry_a.upper(), q.entry_b.upper()
        sa_s, sb_s = q.seed_a, q.seed_b
        sa_ok = math.isfinite(sa_s) and sa_s > 0.0
        sb_ok = math.isfinite(sb_s) and sb_s > 0.0

        # Base signed (63).
        base_s = [
            elo_all_l,
            elo_tour_l,
            elo_surf_l,
            0.5 * (elo_all_l + elo_surf_l),
            fa[3] - fb[3],
            fa[4] - fb[4],
            fa[5] - fb[5],
            math.log1p(fa[38]) - math.log1p(fb[38]),
            fa[6] - fb[6],
            fa[7] - fb[7],
            oa_xa - oa_xb,
            0.0,  # oa_match_logit
            fa[8] - fb[8],
            fa[9] - fb[9],
            fa[10] - fb[10],
            fa[11] - fb[11],
            fa[12] - fb[12],
            fa[13] - fb[13],
            fa[14] - fb[14],
            (fa[15] - fb[15]) * ln10,
            *(fa[k] - fb[k] for k in range(16, 27)),
            *(math.log1p(fa[k]) - math.log1p(fb[k]) for k in range(27, 36)),
            log_ra - log_rb,
            log_qa - log_qb,
            (0.0 if ra_ok else 1.0) - (0.0 if rb_ok else 1.0),
            (0.0 if qa_ok else 1.0) - (0.0 if qb_ok else 1.0),
            (log_qa - fa[36]) - (log_qb - fb[36]),
            (log_qa - fa[37]) - (log_qb - fb[37]),
            ga - gb,
            ga * ga - gb * gb,
            ha - hb,
            (1.0 if hda == "L" else 0.0) - (1.0 if hdb == "L" else 0.0),
            (1.0 if math.isnan(ga) else 0.0) - (1.0 if math.isnan(gb) else 0.0),
            (1.0 if math.isnan(ha) else 0.0) - (1.0 if math.isnan(hb) else 0.0),
            (0.0 if hda in HANDS else 1.0) - (0.0 if hdb in HANDS else 1.0),
            h_sh,
            s_sh,
            *((1.0 if ea_s == c else 0.0) - (1.0 if eb_s == c else 0.0) for c in ENTRY_CODES),
            (1.0 if sa_ok else 0.0) - (1.0 if sb_ok else 0.0),
            (math.log(sa_s) - math.log(sb_s)) if (sa_ok and sb_ok) else nan,
        ]
        lvl = q.tourney_level if q.tourney_level in LEVELS else "O"
        base_c = [
            float(TIER_CODE.get(tier, 0)),
            float(ROUND_CODE[q.round_name]) if q.round_name in ROUND_CODE else nan,
            1.0 if sf == "Hard" else 0.0,
            1.0 if sf == "Clay" else 0.0,
            1.0 if sf == "Grass" else 0.0,
            1.0 if sf == "Carpet" else 0.0,
            bo,
            q.draw_size,
            1.0 if (ea_s in ("Q", "LL") or eb_s in ("Q", "LL")) else 0.0,
            1.0 if (sa_ok or sb_ok) else 0.0,
            float(hn),
            float(sn),
            0.5 * (fa[0] + fb[0]),
            0.5 * (fa[3] + fb[3]),
            *(1.0 if lvl == v else 0.0 for v in LEVELS),
        ]

        # P1B (15 signed, 9 context).
        evk = vc if tier == "tour" else None
        p1a = self.p1b.side(pa, dd, yr, mo, sf, evk)
        p1b = self.p1b.side(pb, dd, yr, mo, sf, evk)
        p1_s = [
            p1a[0] - p1b[0],
            p1a[1] - p1b[1],
            p1a[2] - p1b[2],
            p1a[3] - p1b[3],
            p1a[4] - p1b[4],
            p1a[5] - p1b[5],
            p1a[6] - p1b[6],
            p1a[7] - p1b[7],
            p1a[8] - p1b[8],
            p1a[9] - p1b[9],
            p1a[10] - p1b[10],
            p1a[11] - p1b[11],
            p1a[12] - p1b[12],
            p1a[14] - p1b[14],
            p1a[15] - p1b[15],
        ]
        ang = 2.0 * math.pi * float(doy) / 365.25
        p1_c = [
            1.0 if mo == 1 else 0.0,
            math.sin(ang),
            math.cos(ang),
            p1a[10] + p1b[10],
            p1a[11] + p1b[11],
            max(p1a[13], p1b[13]),
            min(p1a[13], p1b[13]),
            min(p1a[14], p1b[14]),
            max(p1a[15], p1b[15]),
        ]

        # P2A & P2C (12+17 signed, 5+3 context).
        g_avgs = self.p2ac.g_avgs()
        p2aa, p2ca, cba = self.p2ac.side(pa, tier, dd, mo, sf, g_avgs)
        p2ab, p2cb, cbb = self.p2ac.side(pb, tier, dd, mo, sf, g_avgs)
        p2a_s = [p2aa[k] - p2ab[k] for k in range(12)]
        p2a_c = [
            max(p2aa[8], p2ab[8]),
            min(p2aa[8], p2ab[8]),
            p2aa[10] + p2ab[10],
            cba + cbb,
            0.5 * (p2aa[1] + p2ab[1]),
        ]
        p2c_s = [p2ca[k] - p2cb[k] for k in range(17)]
        p2c_c = [
            max(p2ca[13], p2cb[13]),
            max(p2ca[14], p2cb[14]),
            p2ca[3] + p2cb[3],
        ]

        # P2B (Kalman V2: 11 signed, 4 context).
        fk2 = self.k2.query(pa, pb, dd, mo, tier, sf, ind_f, evk)
        p2b_s = [
            fk2[0] - fk2[2],
            fk2[1] - fk2[3],
            fk2[4] - fk2[6],
            fk2[5] - fk2[7],
            (fk2[0] + fk2[4]) - (fk2[2] + fk2[6]),
            (fk2[1] + fk2[5]) - (fk2[3] + fk2[7]),
            fk2[10] - fk2[11],
            0.0,  # p2b_k2_match_logit_raw
            0.0,  # p2b_k2_match_logit_att
            fk2[8] - fk2[9],
            0.0,  # p2b_k2_vs_elo_diff
        ]
        p2b_c = [fk2[8] + fk2[9], max(fk2[8], fk2[9]), fk2[14], fk2[15]]

        # P4 (18 signed, 3 context).
        ha_flag = q.host_ioc is not None and q.ioc_a.upper() == q.host_ioc
        hb_flag = q.host_ioc is not None and q.ioc_b.upper() == q.host_ioc
        p4a = self.p4.side(pa, tier, dd, yr, sf, ind_f, ha_flag, ea_s)
        p4b = self.p4.side(pb, tier, dd, yr, sf, ind_f, hb_flag, eb_s)
        fk25 = self.k25.query(pa, pb, dd, mo, tier, sf, ind_f, evk)
        p4_s = [
            *(p4a[k] - p4b[k] for k in range(11)),
            0.0,  # p4b_k25_match_logit_att
            fk25[10] - fk25[11],
            fk25[16],
            fk25[17],
            fk25[4] - fk25[6],
            fk25[5] - fk25[7],
            0.0,  # p4b_k25_vs_k2_diff
        ]
        p4_c = [
            1.0 if (ha_flag or hb_flag) else 0.0,
            1.0 if ind_f == 1 else 0.0,
            max(p4a[10], p4b[10]),
        ]

        s_arr = np.array(base_s + p1_s + p2a_s + p2b_s + p2c_s + p4_s, dtype=np.float64)
        c_arr = np.array(base_c + p1_c + p2a_c + p2b_c + p2c_c + p4_c, dtype=np.float64)
        l_in = (
            oa_xa,
            oa_xb,
            fk2[10],
            fk2[11],
            fk2[12],
            fk2[13],
            fk25[10],
            fk25[11],
            fk25[12],
            fk25[13],
        )
        if compute_logits:
            fill_match_logits(
                s_arr[None, :],
                np.array([l_in], dtype=np.float64),
                np.array([bo], dtype=np.float64),
                k2_sigma_m2=self.k2_settings.sigma_m2,
                k25_sigma_m2=self.k25_settings.sigma_m2,
            )
            # Fill in-place on the 1D array (s_arr[None, :] is a view).
        return s_arr, c_arr, l_in

    def to_dict(
        self, *, keep_pids: set[int] | None = None, prune_days: int = 400
    ) -> dict[str, Any]:
        prune_before = self.cutoff_day - int(prune_days)
        min_season_keep = _date_parts(self.cutoff_day)[0] - 1 if self.cutoff_day > 0 else 0
        return {
            "schema": "v5-stream-snapshot-1",
            "cutoff_day": self.cutoff_day,
            "k25": self.k25.to_dict(keep_pids),
            "k2": self.k2.to_dict(keep_pids),
            "p4": self.p4.to_dict(keep_pids, prune_before),
            "p2ac": self.p2ac.to_dict(keep_pids, prune_before),
            "p1b": self.p1b.to_dict(keep_pids, min_season_keep),
            "base": self.base.to_dict(keep_pids, prune_before),
            "venue_by_name": {k: [v[0], v[1], v[2]] for k, v in self.venue_by_name.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> V5StreamBundle:
        if data.get("schema") == public_state.STATE_SCHEMA:
            data = public_state.expand_state(data)
        bundle = cls(cutoff_day=int(data.get("cutoff_day", 0)))
        bundle.k25.load_dict(data["k25"])
        bundle.k2.load_dict(data["k2"])
        bundle.p4.load_dict(data["p4"])
        bundle.p2ac.load_dict(data["p2ac"])
        bundle.p1b.load_dict(data["p1b"])
        bundle.base.load_dict(data["base"])
        bundle.venue_by_name = {
            str(k): (str(v[0]), str(v[1]), float(v[2]))
            for k, v in data.get("venue_by_name", {}).items()
        }
        return bundle

    def state_fingerprint(self) -> str:
        """Deterministic SHA-256 over key mutable globals + player counts (for rollback checks)."""
        h = hashlib.sha256()
        h.update(repr(sorted(self.k25.mu.items())).encode())
        h.update(repr(sorted(self.k25.venues.items())).encode())
        h.update(repr(sorted(self.k2.mu.items())).encode())
        h.update(repr(sorted(self.k2.venues.items())).encode())
        h.update(
            repr(
                (
                    self.p2ac.g_svpt,
                    self.p2ac.g_svw,
                    self.p2ac.g_bps,
                    self.p2ac.g_bpf,
                    self.base.pool_svw,
                    self.base.pool_svp,
                    self.base.pool_mu,
                )
            ).encode()
        )
        for ks in (self.k25, self.k2):
            h.update(repr(sorted(ks.players.items())).encode())
            h.update(repr(sorted(ks.surf_dev.items())).encode())
            h.update(repr(sorted(ks.ind_dev.items())).encode())
            h.update(repr(sorted(ks.last_played.items())).encode())
            h.update(repr(sorted(ks.comeback.items())).encode())
        h.update(repr(sorted(self.base.h2h.items())).encode())
        h.update(repr(sorted(self.venue_by_name.items())).encode())
        for pid in sorted(self.p2ac.players):
            p2 = self.p2ac.players[pid]
            h.update(
                repr(
                    (
                        pid,
                        p2.elo,
                        p2.elo_rd,
                        p2.rd,
                        sorted(p2.surf_delta.items()),
                        p2.play_d,
                        p2.sv_pt,
                        p2.sv_w,
                        p2.tb_n,
                    )
                ).encode()
            )
        for pid in sorted(self.base.players):
            bp = self.base.players[pid]
            h.update(
                repr(
                    (
                        pid,
                        bp.elo,
                        bp.elo_t,
                        sorted(bp.elo_s.items()),
                        bp.rd,
                        bp.s,
                        bp.r,
                        bp.dates,
                        bp.ret,
                        bp.wo,
                        bp.cnt,
                    )
                ).encode()
            )
        for pid in sorted(self.p1b.players):
            p1 = self.p1b.players[pid]
            h.update(
                repr(
                    (pid, sorted(p1.ev.items()), p1.streak, p1.last_play, p1.ret_last, p1.cb_count)
                ).encode()
            )
        for pid in sorted(self.p4.players):
            p4 = self.p4.players[pid]
            h.update(
                repr(
                    (
                        pid,
                        p4.elo_5s,
                        p4.elo_pts,
                        p4.elo_gms,
                        sorted(p4.surf_d.items()),
                        p4.ind_d,
                        p4.ytd_m,
                    )
                ).encode()
            )
        return h.hexdigest()


def fill_match_logits(
    signed: np.ndarray,
    logit_inputs: np.ndarray,
    best_of: np.ndarray,
    *,
    k2_sigma_m2: float = 0.025,
    k25_sigma_m2: float = 0.025,
) -> None:
    """Populate the 5 Markov/GH match-logit columns of ``signed`` in-place."""
    if len(signed) == 0:
        return
    oa_xa = np.clip(logit_inputs[:, 0], -30.0, 30.0)
    oa_xb = np.clip(logit_inputs[:, 1], -30.0, 30.0)
    signed[:, _SI_V5["oa_match_logit"]] = pointmodel.match_logit(
        1.0 / (1.0 + np.exp(-oa_xa)), 1.0 / (1.0 + np.exp(-oa_xb)), best_of
    )
    k2_ea = np.clip(logit_inputs[:, 2], -30.0, 30.0)
    k2_eb = np.clip(logit_inputs[:, 3], -30.0, 30.0)
    k2_raw = pointmodel.match_logit(
        1.0 / (1.0 + np.exp(-k2_ea)), 1.0 / (1.0 + np.exp(-k2_eb)), best_of
    )
    k2_att = kalman_v2.gh5_match_logit(
        k2_ea, k2_eb, logit_inputs[:, 4], logit_inputs[:, 5], k2_sigma_m2, best_of
    )
    k25_att = kalman_v2.gh5_match_logit(
        logit_inputs[:, 6],
        logit_inputs[:, 7],
        logit_inputs[:, 8],
        logit_inputs[:, 9],
        k25_sigma_m2,
        best_of,
    )
    signed[:, _SI_V5["p2b_k2_match_logit_raw"]] = k2_raw
    signed[:, _SI_V5["p2b_k2_match_logit_att"]] = k2_att
    signed[:, _SI_V5["p2b_k2_vs_elo_diff"]] = k2_att - signed[:, _SI_V5["p2a_te_elo_logit"]]
    signed[:, _SI_V5["p4b_k25_match_logit_att"]] = k25_att
    signed[:, _SI_V5["p4b_k25_vs_k2_diff"]] = k25_att - k2_att


def _save_kalman_locals(k: _KalmanStream, pids: set[int], surfaces: set[str]) -> dict[str, Any]:
    saved_p: dict[int, Any] = {}
    saved_sd: dict[tuple[int, str], Any] = {}
    saved_id: dict[int, Any] = {}
    saved_lp: dict[int, Any] = {}
    saved_cb: dict[int, Any] = {}
    for pid in pids:
        v = k.players.get(pid, _MISSING)
        saved_p[pid] = v
        if v is not _MISSING:
            k.players[pid] = v.copy()
        for sf in surfaces:
            key = (pid, sf)
            sv = k.surf_dev.get(key, _MISSING)
            saved_sd[key] = sv
            if sv is not _MISSING:
                k.surf_dev[key] = sv.copy()
        iv = k.ind_dev.get(pid, _MISSING)
        saved_id[pid] = iv
        if iv is not _MISSING:
            k.ind_dev[pid] = iv.copy()
        saved_lp[pid] = k.last_played.get(pid, _MISSING)
        cv = k.comeback.get(pid, _MISSING)
        saved_cb[pid] = cv
        if cv is not _MISSING:
            k.comeback[pid] = cv.copy()
    return {
        "players": saved_p,
        "surf_dev": saved_sd,
        "ind_dev": saved_id,
        "last_played": saved_lp,
        "comeback": saved_cb,
    }


def _restore_kalman_locals(k: _KalmanStream, snap: Mapping[str, Any]) -> None:
    for attr in ("players", "surf_dev", "ind_dev", "last_played", "comeback"):
        target: dict[Any, Any] = getattr(k, attr)
        for key, val in snap[attr].items():
            if val is _MISSING:
                target.pop(key, None)
            else:
                target[key] = val


def get_precedence_matches(
    by_ev_player: Mapping[tuple[str, int], Sequence[MatchRecord]],
    *,
    tourney_id: str,
    pa: int,
    pb: int,
    round_name: str,
    round_sort: int,
    cut_loc: int,
) -> list[MatchRecord]:
    """Return deduplicated, canonically sorted strictly earlier same-event matches of ``pa, pb``.

    Strictly invariant to swapping ``pa`` and ``pb``.
    """
    if round_name == "RR" or not tourney_id or round_name not in ROUND_SORT:
        return []
    seen: dict[tuple[Any, ...], MatchRecord] = {}
    for pid in (pa, pb):
        for pm in by_ev_player.get((tourney_id, pid), ()):
            if pm.is_team or pm.is_united_cup:
                continue
            if pm.tier not in PRECEDENCE_TIERS:
                continue
            if pm.round_name == "RR":
                continue
            if pm.round_sort >= round_sort:
                continue
            if pm.avail_day <= cut_loc:
                continue
            if pm.tourney_id != tourney_id:
                continue
            key = (pm.round_sort, TIER_CODE[pm.tier], pm.match_num, pm.winner_id, pm.loser_id)
            seen[key] = pm
    if not seen:
        return []
    return [seen[k] for k in sorted(seen)]


def apply_precedence_and_extract(
    streams: V5StreamBundle,
    prec_rows: Sequence[MatchRecord],
    q: QuerySpec,
    *,
    cut_loc: int | None = None,
    compute_logits: bool = True,
) -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
    """Apply Option C same-event precedence on scratch clones, extract, and restore bit-exact."""
    if not prec_rows:
        return streams.extract_raw(q, compute_logits=compute_logits)

    if q.round_name == "RR":
        raise V5PrecedenceError("Option C precedence is forbidden on round-robin ('RR') targets.")
    if q.round_name not in ROUND_SORT:
        raise V5PrecedenceError(
            f"Unknown target round {q.round_name!r} forbidden with Option C precedence."
        )
    if not q.tourney_id:
        raise V5PrecedenceError("Target tourney_id is required when supplying Option C rows.")

    # Fail-closed causality validation on every supplied precedence row.
    dedup: dict[tuple[Any, ...], MatchRecord] = {}
    for pm in prec_rows:
        if pm.is_team or pm.is_united_cup:
            raise V5PrecedenceError(f"Team/United Cup match forbidden in Option C: {pm.row_id}")
        if pm.tier not in PRECEDENCE_TIERS:
            raise V5PrecedenceError(f"Tier {pm.tier!r} forbidden in Option C: {pm.row_id}")
        if pm.round_name == "RR":
            raise V5PrecedenceError(f"Round-robin match forbidden in Option C: {pm.row_id}")
        if pm.round_name not in ROUND_SORT:
            raise V5PrecedenceError(f"Unknown round {pm.round_name!r} in Option C: {pm.row_id}")
        if pm.tourney_id != q.tourney_id:
            raise V5PrecedenceError(
                f"Cross-event Option C leak: target={q.tourney_id}, prec={pm.tourney_id}"
            )
        target_rs = q.round_sort if q.round_sort is not None else ROUND_SORT[q.round_name]
        if pm.round_sort >= target_rs:
            raise V5PrecedenceError(
                f"Same/future-round Option C leak: target_rs={target_rs}, prec_rs={pm.round_sort}"
            )
        if cut_loc is not None and pm.avail_day <= cut_loc:
            raise V5PrecedenceError(
                f"Already-released Option C match would double-count: {pm.row_id}"
            )
        if q.player_a not in (pm.winner_id, pm.loser_id) and q.player_b not in (
            pm.winner_id,
            pm.loser_id,
        ):
            raise V5PrecedenceError(f"Unrelated player match forbidden in Option C: {pm.row_id}")
        key = (pm.round_sort, TIER_CODE[pm.tier], pm.match_num, pm.winner_id, pm.loser_id)
        dedup[key] = pm

    ordered = [dedup[k] for k in sorted(dedup)]
    ms_eff = q.day - 1
    yr_eff, mo_eff, _ = _date_parts(ms_eff)

    touched_pids: set[int] = {q.player_a, q.player_b}
    touched_surfaces: set[str] = set()
    touched_venues: set[str | None] = set()
    touched_mu_k25: set[tuple[str, str]] = set()
    touched_mu_k2: set[tuple[str, str]] = set()
    touched_h2h: set[tuple[Any, ...]] = set()
    touched_vname: set[str] = set()

    stamped: list[MatchRecord] = []
    for pm in ordered:
        touched_pids.add(pm.winner_id)
        touched_pids.add(pm.loser_id)
        if pm.surface in SURFACES:
            touched_surfaces.add(pm.surface)
        touched_venues.add(pm.venue_code)
        touched_mu_k25.add(streams.k25.mu_get(pm.tier, pm.surface, pm.indoor)[0])
        touched_mu_k2.add(streams.k2.mu_get(pm.tier, pm.surface, pm.indoor)[0])
        lo, hi = (
            (pm.winner_id, pm.loser_id)
            if pm.winner_id < pm.loser_id
            else (pm.loser_id, pm.winner_id)
        )
        touched_h2h.add((lo, hi))
        if pm.surface in SURFACES:
            touched_h2h.add((lo, hi, pm.surface))
        if pm.tier == "tour" and not pm.is_team and pm.venue_code is not None:
            vk = _normalize_name(strip_tourney_suffix(pm.tourney_name))
            if vk:
                touched_vname.add(vk)
        stamped.append(replace(pm, avail_day=ms_eff, avail_year=yr_eff, avail_month=mo_eff))

    snap_k25 = _save_kalman_locals(streams.k25, touched_pids, touched_surfaces)
    snap_k2 = _save_kalman_locals(streams.k2, touched_pids, touched_surfaces)
    snap_p4: dict[int, Any] = {}
    snap_p2ac: dict[int, Any] = {}
    snap_p1b: dict[int, Any] = {}
    snap_base: dict[int, Any] = {}
    for pid in touched_pids:
        v4 = streams.p4.players.get(pid, _MISSING)
        snap_p4[pid] = v4
        if v4 is not _MISSING:
            streams.p4.players[pid] = v4.clone()
        v2 = streams.p2ac.players.get(pid, _MISSING)
        snap_p2ac[pid] = v2
        if v2 is not _MISSING:
            streams.p2ac.players[pid] = v2.clone()
        v1 = streams.p1b.players.get(pid, _MISSING)
        snap_p1b[pid] = v1
        if v1 is not _MISSING:
            streams.p1b.players[pid] = v1.clone()
        vb = streams.base.players.get(pid, _MISSING)
        snap_base[pid] = vb
        if vb is not _MISSING:
            streams.base.players[pid] = vb.clone()

    snap_h2h: dict[tuple[Any, ...], Any] = {}
    for hk in touched_h2h:
        hv = streams.base.h2h.get(hk, _MISSING)
        snap_h2h[hk] = hv
        if hv is not _MISSING:
            streams.base.h2h[hk] = hv.copy()

    snap_vname = {vk: streams.venue_by_name.get(vk, _MISSING) for vk in touched_vname}

    g_k25_mu = {mk: streams.k25.mu.get(mk, _MISSING) for mk in touched_mu_k25}
    g_k25_ven = {
        vc: streams.k25.venues.get(vc, _MISSING) for vc in touched_venues if vc is not None
    }
    g_k2_mu = {mk: streams.k2.mu.get(mk, _MISSING) for mk in touched_mu_k2}
    g_k2_ven = {vc: streams.k2.venues.get(vc, _MISSING) for vc in touched_venues if vc is not None}
    p2ac = streams.p2ac
    g_p2ac = (
        p2ac.g_svpt,
        p2ac.g_1in,
        p2ac.g_1w,
        p2ac.g_2pt,
        p2ac.g_2w,
        p2ac.g_ace,
        p2ac.g_df,
        p2ac.g_df_pt,
        p2ac.g_svw,
        p2ac.g_bps,
        p2ac.g_bpf,
    )
    base = streams.base
    g_base = (base.pool_svw, base.pool_svp, base.pool_mu)

    def _restore_globals() -> None:
        for mk, val in g_k25_mu.items():
            if val is _MISSING:
                streams.k25.mu.pop(mk, None)
            else:
                streams.k25.mu[mk] = val
        for vc, val in g_k25_ven.items():
            if val is _MISSING:
                streams.k25.venues.pop(vc, None)
            else:
                streams.k25.venues[vc] = val
        for mk, val in g_k2_mu.items():
            if val is _MISSING:
                streams.k2.mu.pop(mk, None)
            else:
                streams.k2.mu[mk] = val
        for vc, val in g_k2_ven.items():
            if val is _MISSING:
                streams.k2.venues.pop(vc, None)
            else:
                streams.k2.venues[vc] = val
        (
            p2ac.g_svpt,
            p2ac.g_1in,
            p2ac.g_1w,
            p2ac.g_2pt,
            p2ac.g_2w,
            p2ac.g_ace,
            p2ac.g_df,
            p2ac.g_df_pt,
            p2ac.g_svw,
            p2ac.g_bps,
            p2ac.g_bpf,
        ) = g_p2ac
        base.pool_svw, base.pool_svp, base.pool_mu = g_base

    try:
        for pm_s in stamped:
            streams.release(pm_s)
            _restore_globals()
        return streams.extract_raw(q, compute_logits=compute_logits)
    finally:
        _restore_globals()
        _restore_kalman_locals(streams.k25, snap_k25)
        _restore_kalman_locals(streams.k2, snap_k2)
        for store, snap in (
            (streams.p4.players, snap_p4),
            (streams.p2ac.players, snap_p2ac),
            (streams.p1b.players, snap_p1b),
            (streams.base.players, snap_base),
            (streams.base.h2h, snap_h2h),
            (streams.venue_by_name, snap_vname),
        ):
            for key, val in snap.items():
                if val is _MISSING:
                    store.pop(key, None)
                else:
                    store[key] = val


def query_from_record(rec: MatchRecord) -> QuerySpec:
    """Build a :class:`QuerySpec` from a historical :class:`MatchRecord`."""
    a_is_w = rec.player_a == rec.winner_id
    return QuerySpec(
        player_a=rec.player_a,
        player_b=rec.player_b,
        day=rec.query_day,
        year=rec.year,
        month=rec.month,
        doy=rec.doy,
        surface=rec.surface,
        indoor=rec.indoor,
        best_of=rec.best_of,
        draw_size=rec.draw_size,
        tier=rec.tier,
        tourney_level=rec.tourney_level,
        round_name=rec.round_name,
        venue_code=rec.venue_code,
        host_ioc=rec.host_ioc,
        tourney_id=rec.tourney_id,
        round_sort=rec.round_sort,
        rank_a=rec.w_rank if a_is_w else rec.l_rank,
        rank_b=rec.l_rank if a_is_w else rec.w_rank,
        rank_pts_a=rec.w_rank_pts if a_is_w else rec.l_rank_pts,
        rank_pts_b=rec.l_rank_pts if a_is_w else rec.w_rank_pts,
        age_a=rec.w_age if a_is_w else rec.l_age,
        age_b=rec.l_age if a_is_w else rec.w_age,
        ht_a=rec.w_ht if a_is_w else rec.l_ht,
        ht_b=rec.l_ht if a_is_w else rec.w_ht,
        hand_a=rec.w_hand if a_is_w else rec.l_hand,
        hand_b=rec.l_hand if a_is_w else rec.w_hand,
        ioc_a=rec.w_ioc if a_is_w else rec.l_ioc,
        ioc_b=rec.l_ioc if a_is_w else rec.w_ioc,
        entry_a=rec.w_entry if a_is_w else rec.l_entry,
        entry_b=rec.l_entry if a_is_w else rec.w_entry,
        seed_a=rec.w_seed if a_is_w else rec.l_seed,
        seed_b=rec.l_seed if a_is_w else rec.w_seed,
    )


def build_v5_feature_dataset(
    records: Sequence[MatchRecord],
    *,
    enable_precedence: bool = True,
    lag_days: int = LAG_DAYS,
    min_emit_year: int = 1995,
    max_emit_year: int = MAX_SEALED_YEAR,
    emit_tiers: Sequence[str] = MODEL_TIERS,
    k25_settings: kalman_v25.KalmanV25Settings | None = None,
    k2_settings: kalman_v2.KalmanV2Settings | None = None,
    capture_snapshot_at_day: int | None = None,
) -> tuple[dict[str, Any], V5StreamBundle | None]:
    """Replay ``records`` strictly causally and emit float64/float32 V5 feature matrices."""
    allowed_emit = frozenset(emit_tiers)
    by_avail = sorted(
        records,
        key=lambda r: (
            r.avail_day,
            TIER_CODE[r.tier],
            r.tourney_id,
            r.round_sort,
            r.match_num,
            r.row_id,
        ),
    )
    candidates = [
        r
        for r in records
        if not r.is_team
        and r.tier in allowed_emit
        and r.year >= min_emit_year
        and r.year <= max_emit_year
    ]
    candidates.sort(
        key=lambda r: (
            r.query_day,
            TIER_CODE[r.tier],
            r.tourney_id,
            r.round_sort,
            r.match_num,
            r.row_id,
        )
    )

    by_ev_player: dict[tuple[str, int], list[MatchRecord]] = defaultdict(list)
    if enable_precedence:
        for r in by_avail:
            if (
                r.is_team
                or r.is_united_cup
                or r.tier not in PRECEDENCE_TIERS
                or r.round_name == "RR"
            ):
                continue
            by_ev_player[(r.tourney_id, r.winner_id)].append(r)
            by_ev_player[(r.tourney_id, r.loser_id)].append(r)

    n = len(candidates)
    signed = np.empty((n, len(SIGNED_COLS_V5)), dtype=np.float64)
    context = np.empty((n, len(CONTEXT_COLS_V5)), dtype=np.float64)
    logit_in = np.empty((n, 10), dtype=np.float64)
    targets = np.empty((n, len(TARGET_COLS_V5)), dtype=np.float64)
    bo_arr = np.empty(n, dtype=np.float64)

    row_id = np.empty(n, dtype=object)
    lab_match_id = np.empty(n, dtype=object)
    tier_arr = np.empty(n, dtype=object)
    season_arr = np.empty(n, dtype=np.int32)
    year_arr = np.empty(n, dtype=np.int32)
    date_arr = np.empty(n, dtype="datetime64[D]")
    qday_arr = np.empty(n, dtype=np.int32)
    tid_arr = np.empty(n, dtype=object)
    round_arr = np.empty(n, dtype=object)
    pa_arr = np.empty(n, dtype=np.int32)
    pb_arr = np.empty(n, dtype=np.int32)
    prec_n_qual = np.zeros(n, dtype=np.int16)
    prec_n_main = np.zeros(n, dtype=np.int16)

    streams = V5StreamBundle(k25_settings=k25_settings, k2_settings=k2_settings)
    n_hist = len(by_avail)
    rel = 0

    for idx, rec in enumerate(candidates):
        cut_loc = rec.query_day - lag_days
        while rel < n_hist and by_avail[rel].avail_day <= cut_loc:
            streams.release(by_avail[rel])
            rel += 1
        q = query_from_record(rec)
        if enable_precedence and not rec.is_united_cup:
            prec = get_precedence_matches(
                by_ev_player,
                tourney_id=rec.tourney_id,
                pa=rec.player_a,
                pb=rec.player_b,
                round_name=rec.round_name,
                round_sort=rec.round_sort,
                cut_loc=cut_loc,
            )
        else:
            prec = []
        if prec:
            nq = sum(1 for pm in prec if pm.tier == "qualifying")
            prec_n_qual[idx] = nq
            prec_n_main[idx] = len(prec) - nq
        sv, cv, li = apply_precedence_and_extract(
            streams, prec, q, cut_loc=cut_loc, compute_logits=False
        )
        signed[idx] = sv
        context[idx] = cv
        logit_in[idx] = li
        bo_arr[idx] = float(rec.best_of)
        targets[idx] = (
            1.0 if rec.player_a == rec.winner_id else 0.0,
            1.0 if rec.is_comp else 0.0,
            1.0 if rec.is_ret else 0.0,
            1.0 if rec.is_wo else 0.0,
            1.0 if rec.status == PLAYED_UNSPLIT else 0.0,
            1.0 if rec.ret_status_known else 0.0,
            1.0 if rec.stats_ok else 0.0,
            float(rec.gw + rec.gl),
            float(rec.any_tb),
        )
        row_id[idx] = rec.row_id
        lab_match_id[idx] = rec.lab_match_id
        tier_arr[idx] = rec.tier
        season_arr[idx] = rec.season
        year_arr[idx] = rec.year
        date_arr[idx] = np.datetime64(day_iso(rec.query_day), "D")
        qday_arr[idx] = rec.query_day
        tid_arr[idx] = rec.tourney_id
        round_arr[idx] = rec.round_name
        pa_arr[idx] = rec.player_a
        pb_arr[idx] = rec.player_b

    fill_match_logits(
        signed,
        logit_in,
        bo_arr,
        k2_sigma_m2=streams.k2_settings.sigma_m2,
        k25_sigma_m2=streams.k25_settings.sigma_m2,
    )

    snapshot: V5StreamBundle | None = None
    if capture_snapshot_at_day is not None:
        while rel < n_hist and by_avail[rel].avail_day <= capture_snapshot_at_day:
            streams.release(by_avail[rel])
            rel += 1
        streams.cutoff_day = int(capture_snapshot_at_day)
        snapshot = streams

    dataset = {
        "signed": signed,
        "context": context,
        "targets": targets,
        "signed_cols": SIGNED_COLS_V5,
        "context_cols": CONTEXT_COLS_V5,
        "target_cols": TARGET_COLS_V5,
        "k25_eta_a": logit_in[:, 6].copy(),
        "k25_eta_b": logit_in[:, 7].copy(),
        "k25_var_ea": logit_in[:, 8].copy(),
        "k25_var_eb": logit_in[:, 9].copy(),
        "best_of": bo_arr,
        "row_id": row_id,
        "lab_match_id": lab_match_id,
        "tier": tier_arr,
        "season": season_arr,
        "year": year_arr,
        "date": date_arr,
        "query_day": qday_arr,
        "tourney_id": tid_arr,
        "round": round_arr,
        "player_a": pa_arr,
        "player_b": pb_arr,
        "prec_n_qual": prec_n_qual,
        "prec_n_main": prec_n_main,
        "enable_precedence": bool(enable_precedence),
    }
    return dataset, snapshot


_INFERENCE_TOURNEY_ALIASES: dict[str, str] = {
    "french open": "roland garros",
    "paris bercy": "paris masters",
    "atp finals": "tour finals",
    "nitto atp finals": "tour finals",
    "atp next gen finals": "next gen finals",
    "next gen atp finals": "next gen finals",
}
_INFERENCE_INDOOR_NORM: frozenset[str] = frozenset(
    {_normalize_name(n) for n in KNOWN_INDOOR_NAMES_V5} | {"davis cup finals", "laver cup"}
)
_HOST_IOC_NORM: dict[str, str] = {
    _normalize_name(k): v for k, v in features_v4.TOURNEY_HOST_IOC.items()
}


def _strip_tourney_suffix_ci(name: str) -> str:
    out = str(name).strip()
    while True:
        low = out.lower()
        if low.endswith(" ch"):
            out = out[:-3].strip()
        elif low.endswith(" q"):
            out = out[:-2].strip()
        else:
            return out


def infer_tournament_defaults(
    tournament: str | None,
    *,
    surface: str,
    best_of: int,
    year: int,
    venue_by_name: Mapping[str, tuple[str, str, float]] | None = None,
) -> tuple[str | None, str | None, str, float, int]:
    """Infer ``(venue_code, host_ioc, tourney_level, draw_size, static_indoor)`` from name."""
    if not tournament or not str(tournament).strip():
        lvl = "G" if best_of == 5 else "A"
        ds = 128.0 if best_of == 5 else 32.0
        ind = 1 if surface == "Carpet" else 0
        return None, None, lvl, ds, ind
    clean = _strip_tourney_suffix_ci(tournament)
    norm = _INFERENCE_TOURNEY_ALIASES.get(_normalize_name(clean), _normalize_name(clean))
    norm = tournaments_v5.canonical_name(clean) or norm
    vinfo = venue_by_name.get(norm) if venue_by_name else None
    vc = vinfo[0] if vinfo is not None else None
    lvl = vinfo[1] if vinfo is not None else ("G" if best_of == 5 else "A")
    ds = float(vinfo[2]) if vinfo is not None else (128.0 if best_of == 5 else 32.0)
    host = resolve_host_ioc_v5(clean, year)
    if host is None:
        if norm in ("tour finals", "masters cup"):
            host = features_v4.resolve_host_ioc("Tour Finals", int(year))
        elif norm in ("next gen finals", "nextgen finals"):
            host = features_v4.resolve_host_ioc("Next Gen Finals", int(year))
        else:
            host = _HOST_IOC_NORM.get(norm)
    sf = str(surface).strip()
    if sf == "Carpet":
        ind = 1
    elif sf == "Hard":
        if norm in ("masters cup", "tour finals") and int(year) in (2003, 2004):
            ind = 0
        elif norm in _INFERENCE_INDOOR_NORM or "indoor" in norm:
            ind = 1
        else:
            ind = 0
    else:
        ind = 0
    return vc, host, lvl, ds, ind
