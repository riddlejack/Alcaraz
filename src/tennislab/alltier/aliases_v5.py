"""Canonical Sackmann player-ID aliases and era-split overrides for Alcaraz 5.0.

``ALIAS_PID`` holds verified duplicate IDs representing the **same** physical player
(confirmed by identical DOB+IOC or exact-match identity + IOC).

``ERA_PID_OVERRIDES`` holds verified same-name collisions where two **distinct** players
share an identifier across disjoint eras: ``(source_id, min_year) -> canonical_id``
remaps only records at ``year >= min_year``, leaving historical earlier-era records on
the original player untouched.
"""

from __future__ import annotations

from collections.abc import Mapping

# 15 verified duplicate Sackmann IDs (same person).
ALIAS_PID: dict[int, int] = {
    214862: 212670,  # Andriy Poritskyi/y (20050323, UKR)
    214682: 208397,  # Barkat Ullah/Khan (19980301, PAK)
    213206: 206736,  # Benjamin O'Connell (blank vs 19990331, AUS)
    214868: 214304,  # Emilio Camacho (20090508, ECU)
    214846: 214584,  # Eric Martins (20060821, BRA)
    213605: 213194,  # Jack Kennedy (blank vs 20080604, USA)
    149117: 210086,  # Lorenzo Angelini (blank vs 20060304, ITA)
    214855: 214566,  # Pedro Rodrigues Longobardi (20080617, BRA)
    212803: 126283,  # Yun Seong Chung -> Yunseong Chung (19980327, KOR)
    210126: 207657,  # Tristan Mccormick (19990401, USA)
    212122: 210667,  # Edoardo Cherie Ligniere (blank vs 20040619, ITA)
    214544: 213163,  # Tugra Duran -> Cemil Duran (20061104, TUR)
    214883: 214240,  # Alessandro Rubini (20091026, PER)
    214783: 214414,  # Lincoln Battle (20040729, USA)
    214861: 214645,  # Vitor Cunha (20060501, BRA)
}

# Verified same-name, distinct-person collisions keyed by (source_id, min_year).
# Do NOT merge these globally in ALIAS_PID; pre-min_year matches belong to the older player.
ERA_PID_OVERRIDES: dict[int, tuple[int, int]] = {
    118808: (
        2020,
        209226,
    ),  # Daniel Vallejo (1984 MEX, 2002-2003) -> Adolfo Daniel Vallejo (2004 PAR)
    103031: (2020, 211655),  # Julian Alonso (1977 ESP, 1994-2003) -> Julian Alonso (2005 ESP)
}

ALIAS_PID_STR: dict[str, str] = {str(k): str(v) for k, v in ALIAS_PID.items()}
ERA_PID_OVERRIDES_STR: dict[str, tuple[int, str]] = {
    str(k): (yr, str(v)) for k, (yr, v) in ERA_PID_OVERRIDES.items()
}


def canonical_pid(
    pid: int,
    *,
    year: int | None = None,
    extra_aliases: Mapping[int, int] | None = None,
) -> int:
    """Resolve ``pid`` to its canonical integer Sackmann ID (including era-split overrides)."""
    cur = int(pid)
    seen: set[int] = set()
    while cur not in seen:
        seen.add(cur)
        nxt = cur
        if extra_aliases is not None and nxt in extra_aliases:
            nxt = int(extra_aliases[nxt])
        elif nxt in ALIAS_PID:
            nxt = ALIAS_PID[nxt]
        elif year is not None and nxt in ERA_PID_OVERRIDES:
            min_yr, target = ERA_PID_OVERRIDES[nxt]
            if int(year) >= min_yr:
                nxt = target
        if nxt == cur:
            break
        cur = nxt
    return cur


def canonical_pid_str(
    pid: str,
    *,
    year: int | None = None,
    extra_aliases: Mapping[str, str] | None = None,
) -> str:
    """String-typed convenience wrapper around :func:`canonical_pid`."""
    raw = str(pid or "").strip()
    if not (raw.isascii() and raw.isdigit()):
        return raw
    if extra_aliases is not None and raw in extra_aliases:
        return str(extra_aliases[raw]).strip()
    if raw in ALIAS_PID_STR:
        return ALIAS_PID_STR[raw]
    if year is not None and raw in ERA_PID_OVERRIDES_STR:
        min_yr, target = ERA_PID_OVERRIDES_STR[raw]
        if int(year) >= min_yr:
            return target
    return raw
