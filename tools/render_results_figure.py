"""Render benchmark SVG figures directly from committed JSON artifacts (stdlib only).

Every plotted number is read from a committed artifact; nothing is typed in by hand.
Figures are emitted directly as clean, self-contained SVG using only the Python standard
library, so this script runs cleanly under either ``python3`` or ``uv run python``::

    python3 tools/render_results_figure.py                  # writes alcaraz-lead-by-history.svg
    python3 tools/render_results_figure.py --legacy-readme  # also writes retired stacked figures

Current README figures (``alcaraz-demo-card.svg``, ``alcaraz-climb.svg``, ``alcaraz-rivals.svg``,
``alcaraz-by-season.svg``, ``alcaraz-landscape.svg``, and ``alcaraz-2026.svg``) are rendered by
``tools/render_readme_figures.py``.

- ``docs/assets/alcaraz-results.svg``:
  - Panel A, the ATP feature ladder: match-weighted log loss and winner-picking accuracy
    per rung on identical priced ATP matches (``ladder_2017_2025`` from
    ``docs/benchmarks/current_2017_2025.json``, with the P1 rung read from
    ``docs/ladder.json`` and ``docs/winner_accuracy.json`` after checking every shared
    rung matches to 1e-12).
  - Panel B, paired log-loss differences against public systems, each on its own cohort,
    with primary eight-week calendar-week block-bootstrap 95% intervals.
- ``docs/assets/alcaraz-by-season.svg``:
  - Per-season paired log-loss difference against BuildOak on identical lower-tier files
    and timing rule (``fair_buildoak/corrected``), with the pooled average and its 95%
    interval band.
- ``docs/assets/alcaraz-lead-by-history.svg``:
  - WHY01 decomposition: Alcaraz minus BuildOak and the lower-tier block's gain by the
    less-experienced player's prior main-tour matches (``why01_2017_2025.json``).

``--previous`` draws the previous version's figures (ARMS01 / UTS / Ingram layout) using
``--buildoak-json`` and optional ``--external-json``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

ROOT = Path(".")  # run from the repository root, like the other docs tools

# Editorial design tokens (rendered on a warm paper card that stays crisp on GitHub light & dark).
SURFACE = "#fcfcfb"
CARD_BORDER = "#e5e3dc"
DIVIDER = "#eae8e1"
INK1 = "#141413"
INK2 = "#4f4e4a"
INK3 = "#7d7b74"
GRID = "#ebe9e3"
ZERO = "#8f8d86"
BLUE = "#2563eb"
BLUE_DARK = "#1d4ed8"
BLUE_SOFT = "#eff5ff"
BLUE_BORDER = "#c7dcfe"
BLUE_ZONE = "#f6f9ff"
CI_BAND = "#eef3fc"
CORAL = "#dc5b32"
CORAL_DARK = "#b84420"
CORAL_SOFT = "#fdf3ef"
CORAL_ZONE = "#fdf5f2"
NEUTRAL = "#8e8c85"
NEUTRAL_BAR = "#cbc9c2"

FONT_SANS = '"Helvetica Neue", Helvetica, Arial, sans-serif'
MINUS = "\u2212"

# Ladder rung key -> (label, colour), top to bottom of the plotted order.
LADDER_RUNGS = (
    ("elo", "Elo only (K=32, overall + surface)", NEUTRAL),
    ("atp_p0", "+ boosted trees (results, ranks, workload)", NEUTRAL),
    ("atp_p1", "+ player traits & serve/return states", NEUTRAL),
    ("atp_full_tier", "+ qualifying, Challenger & Futures history", NEUTRAL),
    ("atp_full_tier_entry", "+ draw entry status & tournament level", BLUE),
    ("pinnacle_normalised", "Pinnacle closing price (normalised)", CORAL),
)
PRIMARY_BLOCK_WEEKS = 8
BUILDOAK_JSON = "buildoak_2017_2024.json"
WHY01_JSON = "why01_2017_2025.json"
CURRENT_JSON = "v5_2017_2025.json"

# Current-version ladder: rung key in benchmark JSON (None: from docs/ladder.json).
CURRENT_RUNGS = (
    ("elo", "elo", "Elo only (K=32, overall + surface)", NEUTRAL),
    ("atp_p0", "atp_p0", "+ boosted trees (results, ranks, workload)", NEUTRAL),
    (None, "atp_p1", "+ player traits & serve/return states", NEUTRAL),
    ("atp_full_tier", "atp_full_tier", "+ qualifying, Challenger & Futures history", NEUTRAL),
    ("previous", "atp_full_tier_entry", "+ draw entry status & level (V1)", NEUTRAL),
    ("current", None, "Alcaraz (50/50 blend with all-tier V2)", BLUE),
    ("pinnacle_normalised", "pinnacle_normalised", "Pinnacle closing price (normalised)", CORAL),
)
V3_RUNGS = (
    ("elo", "elo", "Elo only (K=32, overall + surface)", NEUTRAL),
    ("atp_p0", "atp_p0", "+ boosted trees (results, ranks, workload)", NEUTRAL),
    (None, "atp_p1", "+ player traits & serve/return states", NEUTRAL),
    ("atp_full_tier", "atp_full_tier", "+ qualifying, Challenger & Futures history", NEUTRAL),
    ("previous", "atp_full_tier_entry", "+ draw entry status & level (V1)", NEUTRAL),
    ("v2", None, "+ all-tier Kalman blend (V2)", NEUTRAL),
    ("current", None, "Alcaraz 3.0 (HGB + XGB-offset + Tour-LR)", BLUE),
    ("pinnacle_normalised", "pinnacle_normalised", "Pinnacle closing price (normalised)", CORAL),
)
V4_RUNGS = (
    ("elo", "elo", "Elo only (K=32, overall + surface)", NEUTRAL),
    ("atp_p0", "atp_p0", "+ boosted trees (results, ranks, workload)", NEUTRAL),
    (None, "atp_p1", "+ player traits & serve/return states", NEUTRAL),
    ("atp_full_tier", "atp_full_tier", "+ qualifying, Challenger & Futures history", NEUTRAL),
    ("previous", "atp_full_tier_entry", "+ draw entry status & level (V1)", NEUTRAL),
    ("v2", None, "+ all-tier Kalman blend (V2)", NEUTRAL),
    ("v3", None, "+ Kalman V2 + three-family blend (V3)", NEUTRAL),
    ("current", None, "Alcaraz 4.0 (CatBoost-off + Tour-LR-v2 + HGB)", BLUE),
    ("pinnacle_normalised", "pinnacle_normalised", "Pinnacle closing price (normalised)", CORAL),
)
V5_RUNGS = (
    ("elo", "elo", "Elo only (K=32, overall + surface)", NEUTRAL),
    ("atp_p0", "atp_p0", "+ boosted trees (results, ranks, workload)", NEUTRAL),
    (None, "atp_p1", "+ player traits & serve/return states", NEUTRAL),
    ("atp_full_tier", "atp_full_tier", "+ qualifying, Challenger & Futures history", NEUTRAL),
    ("previous", "atp_full_tier_entry", "+ draw entry status & level (V1)", NEUTRAL),
    ("v2", None, "+ all-tier Kalman blend (V2)", NEUTRAL),
    ("v3", None, "+ Kalman V2 + three-family blend (V3)", NEUTRAL),
    ("v4", None, "+ CatBoost-off + Tour-LR-v2 (V4, D\u22122)", NEUTRAL),
    ("v5_d2", None, "Alcaraz 5.0 (exact D\u22122 parity, frozen spec)", NEUTRAL),
    ("current", None, "Alcaraz 5.0 (Option C, same-event rounds)", BLUE),
    ("pinnacle_normalised", "pinnacle_normalised", "Pinnacle closing price (normalised)", CORAL),
)
SHARED_TOLERANCE = 1e-12
BASELINE_NAMES = {
    "fivethirtyeight_surface": "FiveThirtyEight surface Elo",
    "k32_pooled": "pooled Elo, K=32",
    "kovalchik_overall_major": "Kovalchik Elo",
    "rank_logistic": "ranking logistic",
    "welo": "WElo",
}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"render_results_figure: {message}")


def _fmt_signed(value: float, digits: int = 4) -> str:
    formatted = f"{abs(value):.{digits}f}"
    if value < 0 and float(formatted) > 0:
        return f"{MINUS}{formatted}"
    if value > 0 and float(formatted) > 0:
        return f"+{formatted}"
    return f"{MINUS if value < 0 else '+'}{formatted}"


def _fmt_tick(value: float, digits: int = 3) -> str:
    if abs(value) < 1e-12:
        return f"{0.0:.{digits}f}"
    sign = MINUS if value < 0 else ("+" if value > 0 else "")
    return f"{sign}{abs(value):.{digits}f}"


def _fmt_unsigned_tick(value: float, digits: int = 2) -> str:
    if abs(value) < 1e-12:
        return f"{0.0:.{digits}f}"
    sign = MINUS if value < 0 else ""
    return f"{sign}{abs(value):.{digits}f}"


def _fmt_ci(low: float, high: float, digits: int = 4) -> str:
    return f"[{_fmt_signed(low, digits)}, {_fmt_signed(high, digits)}]"


def _svg_open(width: int, height: int, title: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{escape(title)}">',
        f"  <title>{escape(title)}</title>",
        "  <style>",
        f"    text {{ font-family: {FONT_SANS}; }}",
        "    .num { font-variant-numeric: tabular-nums; }",
        "    .halo { paint-order: stroke; stroke: #fcfcfb; stroke-width: 4.5px; "
        "stroke-linejoin: round; }",
        f"    .halo-band {{ paint-order: stroke; stroke: {CI_BAND}; stroke-width: 5px; "
        "stroke-linejoin: round; }",
        "  </style>",
        f'  <rect x="0.75" y="0.75" width="{width - 1.5:.2f}" height="{height - 1.5:.2f}" '
        f'rx="12" fill="{SURFACE}" stroke="{CARD_BORDER}" stroke-width="1.25"/>',
    ]


def _text(
    x: float,
    y: float,
    content: str,
    *,
    size: float = 11.5,
    weight: str = "400",
    fill: str = INK1,
    anchor: str = "start",
    baseline: str = "alphabetic",
    letter_spacing: str | None = None,
    cls: str | None = None,
) -> str:
    attrs = [
        f'x="{x:.2f}"',
        f'y="{y:.2f}"',
        f'font-size="{size:g}"',
        f'font-weight="{weight}"',
        f'fill="{fill}"',
        f'text-anchor="{anchor}"',
    ]
    if baseline != "alphabetic":
        attrs.append(f'dominant-baseline="{baseline}"')
    if letter_spacing:
        attrs.append(f'letter-spacing="{letter_spacing}"')
    if cls:
        attrs.append(f'class="{cls}"')
    return f"  <text {' '.join(attrs)}>{escape(content)}</text>"


def _line(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke: str = GRID,
    width: float = 1.0,
    dash: str | None = None,
    opacity: float | None = None,
    cap: str | None = None,
) -> str:
    attrs = [
        f'x1="{x1:.2f}"',
        f'y1="{y1:.2f}"',
        f'x2="{x2:.2f}"',
        f'y2="{y2:.2f}"',
        f'stroke="{stroke}"',
        f'stroke-width="{width:g}"',
    ]
    if dash:
        attrs.append(f'stroke-dasharray="{dash}"')
    if opacity is not None:
        attrs.append(f'stroke-opacity="{opacity:g}"')
    if cap:
        attrs.append(f'stroke-linecap="{cap}"')
    return f"  <line {' '.join(attrs)}/>"


def _rect(
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: str,
    rx: float = 0.0,
    stroke: str | None = None,
    stroke_width: float = 1.0,
    opacity: float | None = None,
) -> str:
    attrs = [
        f'x="{x:.2f}"',
        f'y="{y:.2f}"',
        f'width="{w:.2f}"',
        f'height="{h:.2f}"',
        f'fill="{fill}"',
    ]
    if rx > 0:
        attrs.append(f'rx="{rx:g}"')
    if stroke:
        attrs.append(f'stroke="{stroke}"')
        attrs.append(f'stroke-width="{stroke_width:g}"')
    if opacity is not None:
        attrs.append(f'fill-opacity="{opacity:g}"')
    return f"  <rect {' '.join(attrs)}/>"


def _circle(
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str,
    stroke: str = SURFACE,
    stroke_width: float = 2.0,
) -> str:
    return (
        f'  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:g}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:g}"/>'
    )


def _rounded_vertical_bar_path(
    x: float, y_zero: float, y_tip: float, width: float, radius: float = 4.5
) -> str:
    """Path for a vertical bar with flat base at y_zero and rounded corners at y_tip."""
    h = abs(y_tip - y_zero)
    r = min(radius, width / 2.0, h)
    x2 = x + width
    if y_tip >= y_zero:
        # Extending downward from y_zero to y_tip.
        return (
            f"M {x:.2f} {y_zero:.2f} "
            f"L {x2:.2f} {y_zero:.2f} "
            f"L {x2:.2f} {y_tip - r:.2f} "
            f"Q {x2:.2f} {y_tip:.2f} {x2 - r:.2f} {y_tip:.2f} "
            f"L {x + r:.2f} {y_tip:.2f} "
            f"Q {x:.2f} {y_tip:.2f} {x:.2f} {y_tip - r:.2f} Z"
        )
    # Extending upward from y_zero to y_tip.
    return (
        f"M {x:.2f} {y_zero:.2f} "
        f"L {x:.2f} {y_tip + r:.2f} "
        f"Q {x:.2f} {y_tip:.2f} {x + r:.2f} {y_tip:.2f} "
        f"L {x2 - r:.2f} {y_tip:.2f} "
        f"Q {x2:.2f} {y_tip:.2f} {x2:.2f} {y_tip + r:.2f} "
        f"L {x2:.2f} {y_zero:.2f} Z"
    )


def ladder_rows(root: Path) -> tuple[list[tuple[str, float, float, str]], int, list[int]]:
    """Match-weighted log loss and accuracy per rung on the shared ATP cohort."""
    pooled = _load(root / "docs/ladder.json")["tours"]["ATP"]["pooled"]
    accuracy = _load(root / "docs/winner_accuracy.json")["tours"]["ATP"]["overall"]
    n = int(pooled["n"])
    rows = []
    for key, label, colour in LADDER_RUNGS:
        _require(int(accuracy[key]["n"]) == n, f"{key} accuracy n differs from ladder n {n}")
        log_loss = float(pooled[f"log_loss_{key}_match_weighted"])
        rows.append((label, log_loss, 100.0 * float(accuracy[key]["accuracy"]), colour))
    return rows, n, [int(year) for year in pooled["years"]]


def ladder_rows_current(
    root: Path, current_json: str
) -> tuple[list[tuple[str, float, float, str]], int, list[int]]:
    """The current version's ladder; P1 from the published ladder on the same matches, after
    every rung both files hold is checked equal (log loss and accuracy)."""
    current = _load(root / "docs/benchmarks" / current_json)["ladder_2017_2025"]
    pooled, accuracy = current["pooled"], current["winner_accuracy"]["overall"]
    published = _load(root / "docs/ladder.json")["tours"]["ATP"]["pooled"]
    published_accuracy = _load(root / "docs/winner_accuracy.json")["tours"]["ATP"]["overall"]
    n = int(pooled["n"])
    _require(int(published["n"]) == n, "published ladder n differs from the current ladder n")
    _require(published["years"] == pooled["years"], "published ladder years differ")
    if "log_loss_v5_d2_match_weighted" in pooled and "log_loss_v4_match_weighted" in pooled:
        rungs = V5_RUNGS
    elif "log_loss_v3_match_weighted" in pooled:
        rungs = V4_RUNGS
    elif "log_loss_v2_match_weighted" in pooled:
        rungs = V3_RUNGS
    else:
        rungs = CURRENT_RUNGS
    rows = []
    for key, old_key, label, colour in rungs:
        if key is not None and old_key is not None:
            for field in ("match_weighted", "equal_year"):
                a = float(pooled[f"log_loss_{key}_{field}"])
                b = float(published[f"log_loss_{old_key}_{field}"])
                _require(abs(a - b) <= SHARED_TOLERANCE, f"{key} {field} log loss differs: {a} {b}")
            _require(
                accuracy[key]["correct"] == published_accuracy[old_key]["correct"],
                f"{key} correct picks differ from the published ladder",
            )
        if key is None:
            log_loss = float(published[f"log_loss_{old_key}_match_weighted"])
            acc = published_accuracy[old_key]
        else:
            log_loss = float(pooled[f"log_loss_{key}_match_weighted"])
            acc = accuracy[key]
        _require(int(acc["n"]) == n, f"{key or old_key} accuracy n differs from ladder n {n}")
        rows.append((label, log_loss, 100.0 * float(acc["accuracy"]), colour))
    return rows, n, [int(year) for year in pooled["years"]]


def _brief_row(label: str, brief: dict[str, Any]) -> tuple[str, float, float, float]:
    """A row from a scorer's brief contrast block: label with its own match count and seasons,
    the match-weighted difference and the primary (eight-week block) interval."""
    years = sorted(int(year) for year in brief["annual_log_loss"])
    span = str(years[0]) if len(years) == 1 else f"{years[0]}–{str(years[-1])[2:]}"
    low, high = brief["interval_95_block8"]["log_loss"]
    return (
        f"{label}\n{int(brief['n']):,} ATP · {span}",
        float(brief["difference"]["log_loss"]),
        float(low),
        float(high),
    )


def comparison_rows_current(root: Path, current_json: str) -> list[tuple[str, float, float, float]]:
    """The current version against each public model in the JSON, each on its own matches.
    Of the five Elo and ranking baselines only the closest is drawn."""
    data = _load(root / "docs/benchmarks" / current_json)
    baselines = data["baselines"]["current"]
    closest = max(baselines, key=lambda name: float(baselines[name]["difference"]["log_loss"]))
    display = BASELINE_NAMES.get(closest, closest)
    fb_corr = data["fair_buildoak"]["corrected"]
    if "v5_d2_vs_fair_buildoak" in fb_corr:
        return [
            _brief_row(
                f"BuildOak (same files, V5 D{MINUS}2 parity)",
                fb_corr["v5_d2_vs_fair_buildoak"]["y2017_2025"],
            ),
            _brief_row(
                "BuildOak (same files, V5 Option C)",
                fb_corr["current_vs_fair_buildoak"]["y2017_2025"],
            ),
            _brief_row(
                "BuildOak (as released, vs V5 Option C)",
                data["buildoak_released"]["current"]["y2017_2025"],
            ),
            _brief_row(
                "tennis-ai CatBoost (our lower-tier files)",
                data["catboost_lower_tier"]["current"]["y2017_2024"],
            ),
            _brief_row(
                "tennis-ai CatBoost (refitted each season)",
                data["catboost_walk_forward"]["current"],
            ),
            _brief_row("tennis_elo stack (look-ahead removed)", data["stack"]["current"]),
            _brief_row(
                "tennis-ai CatBoost (as shipped)",
                data["shipped_catboost_2025"]["current"]["checkpoint"],
            ),
            _brief_row(f"Closest Elo/ranking baseline ({display})", baselines[closest]),
        ]
    return [
        _brief_row(
            "BuildOak (same files & timing)",
            fb_corr["current_vs_fair_buildoak"]["y2017_2025"],
        ),
        _brief_row("BuildOak (as released)", data["buildoak_released"]["current"]["y2017_2025"]),
        _brief_row(
            "tennis-ai CatBoost (our lower-tier files)",
            data["catboost_lower_tier"]["current"]["y2017_2024"],
        ),
        _brief_row(
            "tennis-ai CatBoost (refitted each season)", data["catboost_walk_forward"]["current"]
        ),
        _brief_row("tennis_elo stack (look-ahead removed)", data["stack"]["current"]),
        _brief_row(
            "tennis-ai CatBoost (as shipped)",
            data["shipped_catboost_2025"]["current"]["checkpoint"],
        ),
        _brief_row(f"Closest Elo/ranking baseline ({display})", baselines[closest]),
    ]


def _interval(results: dict[str, Any], weeks: int) -> tuple[float, float]:
    low, high = results[str(weeks)]["percentile_95"]
    return float(low), float(high)


def pooled_external_rows(
    external: dict[str, Any],
) -> list[tuple[str, float, float, float]]:
    rows = []
    for key, name in (("uts", "Ultimate Tennis Statistics"), ("ingram", "Ingram point model")):
        series = external[key]["primary"]
        if series is None:
            continue
        seasons = sorted(int(block) for block in series if block.isdigit())
        pooled = series[f"pooled_{seasons[0]}_{seasons[-1]}"]
        weeks = int(pooled["uncertainty"]["primary_block_weeks"])
        _require(weeks == PRIMARY_BLOCK_WEEKS, f"{name} primary block is {weeks} weeks")
        _require(
            int(pooled["n"]) == sum(int(series[str(season)]["n"]) for season in seasons),
            f"{name} pooled block is not the sum of its seasons",
        )
        rows.append(
            (
                f"{name}\n{int(pooled['n']):,} ATP · {seasons[0]}–{str(seasons[-1])[2:]}",
                float(pooled["incumbent_minus_external_log_loss"]),
                *(
                    float(bound)
                    for bound in pooled["uncertainty"]["results"][str(weeks)]["percentile_95"]
                ),
            )
        )
    return rows


def comparison_rows(
    root: Path, buildoak_json: str = BUILDOAK_JSON, external_json: str | None = None
) -> list[tuple[str, float, float, float]]:
    """Alcaraz-minus-system paired log loss and its primary interval, one cohort per row."""
    benchmarks = root / "docs/benchmarks"
    arms01 = _load(benchmarks / buildoak_json)
    buildoak = arms01["contrasts"]["contrast2_arm1_minus_buildoak"]
    _require(
        int(buildoak["primary_interval_log_loss"]["mean_block_weeks"]) == PRIMARY_BLOCK_WEEKS,
        "buildoak primary block is not eight weeks",
    )
    years = buildoak["years"]
    model = "" if external_json is not None else f" · {arms01['systems']['arm1']['label']}"
    buildoak_row = (
        f"BuildOak XGBoost\n{int(buildoak['n']):,} ATP · {years[0]}–{str(years[-1])[2:]}{model}",
        float(buildoak["difference"]["match_weighted"]["log_loss"]),
        *(float(bound) for bound in buildoak["intervals_95"]["log_loss"][str(PRIMARY_BLOCK_WEEKS)]),
    )
    if external_json is not None:
        return [buildoak_row, *pooled_external_rows(_load(benchmarks / external_json))]

    external = _load(benchmarks / "EXTERNAL_2024_2025_RESULTS.json")["comparisons"]
    uts = next(c for c in external if c["id"] == "uts_fixed_formula_adaptation_atp_2024")
    paired = uts["paired_log_loss"]
    weeks = int(paired["primary_mean_block_weeks"])
    _require(weeks == PRIMARY_BLOCK_WEEKS, f"UTS primary block is {weeks} weeks")
    uts_row = (
        f"Ultimate Tennis Statistics\n{int(uts['cohort']['matches']):,} ATP · "
        f"{uts['cohort']['season']} · full_tier",
        float(paired["alcaraz_minus_external"]),
        *(float(bound) for bound in paired["primary_95_interval"]),
    )

    ingram = _load(benchmarks / "ingram_2024.json")["primary"]
    weeks = int(ingram["uncertainty"]["primary_block_weeks"])
    _require(weeks == PRIMARY_BLOCK_WEEKS, f"Ingram primary block is {weeks} weeks")
    _require(
        int(ingram["incumbent"]["n"]) == int(ingram["ingram"]["n"]), "Ingram sides differ in size"
    )
    _require(
        int(uts["cohort"]["matches"]) == int(ingram["incumbent"]["n"]),
        "UTS and Ingram 2024 cohorts differ in size",
    )
    ingram_row = (
        f"Ingram point model\n{int(ingram['incumbent']['n']):,} ATP · "
        f"{uts['cohort']['season']} · full_tier",
        float(ingram["incumbent_minus_ingram_log_loss"]),
        *_interval(ingram["uncertainty"]["results"], weeks),
    )
    return [buildoak_row, uts_row, ingram_row]


def render(
    root: Path,
    output_dir: Path,
    buildoak_json: str = BUILDOAK_JSON,
    external_json: str | None = None,
    current_json: str | None = None,
) -> list[Path]:
    if current_json is None:
        rows, ladder_n, years = ladder_rows(root)
        comps = comparison_rows(root, buildoak_json, external_json)
        ladder_note = "Each rung adds one block of public statistics on identical priced matches."
        sources = "Sources: docs/ladder.json, docs/winner_accuracy.json, docs/benchmarks/*.json"
    else:
        rows, ladder_n, years = ladder_rows_current(root, current_json)
        comps = comparison_rows_current(root, current_json)
        if len(rows) == len(V5_RUNGS):
            ladder_note = (
                f"V1–V4 and V5 (D{MINUS}2) share the strict D{MINUS}2 clock; "
                "V5 Option C adds strictly earlier completed same-event rounds."
            )
        elif len(rows) == len(V4_RUNGS):
            ladder_note = (
                "Each step adds one block of public statistics; Alcaraz 4.0 blends "
                "CatBoost-offset, Tour-LR-v2, and HGB on Kalman V2.5 features."
            )
        elif len(rows) == len(V3_RUNGS):
            ladder_note = (
                "Each step adds one block of public statistics; Alcaraz 3.0 blends three "
                "self-contained model families (no V1)."
            )
        else:
            ladder_note = (
                "Each step adds one block of public statistics; the final model averages V1 with "
                "an all-tier second model."
            )
        sources = f"Sources: docs/benchmarks/{current_json}, docs/ladder.json (P1 rung)"

    elo_val = rows[0][1]
    model_val = rows[-2][1]
    market_val = rows[-1][1]
    gap_closed_pct = 100.0 * (elo_val - model_val) / (elo_val - market_val)
    to_market = model_val - market_val

    width = 880
    pad_l = 32.0
    pad_r = 32.0

    # Vertical geometry.
    row_h_a = 36.0
    row_h_b = 44.0

    p1_header_y = 30.0
    p1_col_hdr_y = 104.0
    p1_bracket_y = 136.0
    p1_rows_top = 158.0
    p1_rows_bottom = p1_rows_top + len(rows) * row_h_a
    p1_axis_y = p1_rows_bottom + 6.0
    divider_y = p1_axis_y + 44.0

    p2_header_y = divider_y + 28.0
    p2_col_hdr_y = p2_header_y + 68.0
    p2_rows_top = p2_col_hdr_y + 12.0
    p2_rows_bottom = p2_rows_top + len(comps) * row_h_b
    p2_axis_y = p2_rows_bottom + 6.0
    footer_rule_y = p2_axis_y + 44.0
    height = int(footer_rule_y + 38.0)

    parts = _svg_open(
        width,
        height,
        f"Alcaraz ATP results on {ladder_n:,} matches ({years[0]}–{years[-1]}) and paired "
        "comparisons against public tennis models",
    )

    # ------------------------------------------------------------------
    # PANEL A: Step-by-step climb
    # ------------------------------------------------------------------
    parts.append(
        _text(
            pad_l,
            p1_header_y,
            f"ATP FEATURE LADDER  ·  {ladder_n:,} PRICED MATCHES  ·  {years[0]}–{years[-1]}",
            size=10,
            weight="700",
            fill=BLUE,
            letter_spacing="0.08em",
        )
    )
    gap_fmt = f"{gap_closed_pct:.1f}" if len(rows) == len(V5_RUNGS) else f"{gap_closed_pct:.0f}"
    parts.append(
        _text(
            pad_l,
            p1_header_y + 25,
            f"Closing {gap_fmt}% of the Elo-to-market gap",
            size=19,
            weight="700",
            fill=INK1,
            letter_spacing="-0.015em",
        )
    )
    parts.append(
        _text(
            pad_l,
            p1_header_y + 45,
            ladder_note,
            size=12.2,
            fill=INK2,
        )
    )

    # Panel A horizontal coordinates.
    a_x0 = 330.0
    a_x1 = 694.0
    a_min = min(0.584, min(r[1] for r in rows) - 0.005)
    a_max = max(0.630, max(r[1] for r in rows) + 0.005)

    def ax_map(val: float) -> float:
        return a_x0 + (val - a_min) / (a_max - a_min) * (a_x1 - a_x0)

    col_ll_x = 774.0
    col_acc_x = width - pad_r

    # Column headers for Panel A.
    parts.append(
        _text(
            pad_l,
            p1_col_hdr_y,
            "MODEL STAGE",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.07em",
        )
    )
    parts.append(
        _text(
            a_x0,
            p1_col_hdr_y,
            "← BETTER (LOWER LOG LOSS)",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.07em",
        )
    )
    parts.append(
        _text(
            col_ll_x,
            p1_col_hdr_y,
            "LOG LOSS",
            size=9.5,
            weight="700",
            fill=INK3,
            anchor="end",
            letter_spacing="0.07em",
        )
    )
    parts.append(
        _text(
            col_acc_x,
            p1_col_hdr_y,
            "WINNERS",
            size=9.5,
            weight="700",
            fill=INK3,
            anchor="end",
            letter_spacing="0.07em",
        )
    )

    # Row highlight bands drawn first so gridlines and reference lines run cleanly across them.
    for idx, (_label, _log_loss, _acc, colour) in enumerate(rows):
        cy = p1_rows_top + idx * row_h_a + row_h_a / 2.0
        if colour == BLUE:
            parts.append(
                _rect(
                    pad_l - 10,
                    cy - row_h_a / 2.0 + 2,
                    width - pad_l - pad_r + 20,
                    row_h_a - 4,
                    fill=BLUE_SOFT,
                    rx=7,
                    stroke=BLUE_BORDER,
                    stroke_width=0.8,
                )
            )
        elif colour == CORAL:
            parts.append(
                _rect(
                    pad_l - 10,
                    cy - row_h_a / 2.0 + 2,
                    width - pad_l - pad_r + 20,
                    row_h_a - 4,
                    fill=CORAL_SOFT,
                    rx=7,
                )
            )

    # Gridlines for Panel A.
    a_ticks = [0.59, 0.60, 0.61, 0.62, 0.63]
    for tick in a_ticks:
        if a_min <= tick <= a_max:
            tx = ax_map(tick)
            parts.append(_line(tx, p1_rows_top - 6, tx, p1_axis_y, stroke=GRID, width=1.0))
            parts.append(
                _text(
                    tx,
                    p1_axis_y + 16,
                    f"{tick:.2f}",
                    size=10.5,
                    fill=INK3,
                    anchor="middle",
                    cls="num",
                )
            )

    # Gap-closure summary bar above the ladder rows.
    x_elo = ax_map(elo_val)
    x_mod = ax_map(model_val)
    x_mkt = ax_map(market_val)

    # Vertical dashed reference anchors at Pinnacle and Elo.
    parts.append(
        _line(
            x_mkt,
            p1_bracket_y + 4,
            x_mkt,
            p1_axis_y,
            stroke=CORAL,
            width=1.1,
            dash="3,3",
            opacity=0.45,
        )
    )
    parts.append(
        _line(
            x_elo,
            p1_bracket_y + 4,
            x_elo,
            p1_axis_y,
            stroke=NEUTRAL,
            width=1.0,
            dash="3,3",
            opacity=0.45,
        )
    )

    # Closed gap bar (Alcaraz -> Elo) and remaining gap bar (Pinnacle -> Alcaraz).
    parts.append(
        _rect(
            x_mod,
            p1_bracket_y - 3,
            x_elo - x_mod,
            6,
            fill=BLUE,
            rx=3,
            opacity=0.22,
        )
    )
    parts.append(
        _rect(
            x_mkt,
            p1_bracket_y - 3,
            x_mod - x_mkt,
            6,
            fill=CORAL,
            rx=3,
            opacity=0.26,
        )
    )
    parts.append(
        _text(
            (x_mod + x_elo) / 2.0,
            p1_bracket_y - 8,
            f"~{gap_fmt}% closed ({_fmt_signed(model_val - elo_val)})",
            size=10.2,
            weight="700",
            fill=BLUE_DARK,
            anchor="middle",
            cls="num",
        )
    )
    parts.append(
        _text(
            x_mkt - 4,
            p1_bracket_y - 8,
            f"+{to_market:.4f} gap",
            size=10.2,
            weight="600",
            fill=CORAL_DARK,
            anchor="start",
            cls="num",
        )
    )

    # Draw Panel A row content.
    for idx, (label, log_loss, acc, colour) in enumerate(rows):
        cy = p1_rows_top + idx * row_h_a + row_h_a / 2.0
        is_alcaraz = colour == BLUE
        is_market = colour == CORAL

        label_fill = BLUE_DARK if is_alcaraz else (CORAL_DARK if is_market else INK1)
        label_weight = "700" if (is_alcaraz or is_market) else "400"
        parts.append(
            _text(
                pad_l,
                cy,
                label,
                size=11.5,
                weight=label_weight,
                fill=label_fill,
                baseline="central",
            )
        )

        # Progress bar from Elo anchor leftward to this rung.
        px = ax_map(log_loss)
        if idx > 0:
            bar_color = BLUE if is_alcaraz else (CORAL if is_market else NEUTRAL_BAR)
            bar_h = 5.0 if (is_alcaraz or is_market) else 3.5
            bar_op = 0.85 if (is_alcaraz or is_market) else 0.75
            parts.append(
                _rect(
                    px,
                    cy - bar_h / 2.0,
                    max(0.0, x_elo - px),
                    bar_h,
                    fill=bar_color,
                    rx=bar_h / 2.0,
                    opacity=bar_op,
                )
            )
        dot_r = 6.0 if (is_alcaraz or is_market) else 4.8
        dot_stroke = BLUE_SOFT if is_alcaraz else (CORAL_SOFT if is_market else SURFACE)
        parts.append(_circle(px, cy, dot_r, fill=colour, stroke=dot_stroke, stroke_width=2.0))

        # Right-hand tabular numeric columns.
        num_fill = BLUE_DARK if is_alcaraz else (CORAL_DARK if is_market else INK1)
        acc_fill = BLUE_DARK if is_alcaraz else (CORAL_DARK if is_market else INK2)
        parts.append(
            _text(
                col_ll_x,
                cy,
                f"{log_loss:.4f}",
                size=11.5,
                weight="700" if (is_alcaraz or is_market) else "500",
                fill=num_fill,
                anchor="end",
                baseline="central",
                cls="num",
            )
        )
        parts.append(
            _text(
                col_acc_x,
                cy,
                f"{acc:.1f}%",
                size=11.2,
                weight="600" if (is_alcaraz or is_market) else "400",
                fill=acc_fill,
                anchor="end",
                baseline="central",
                cls="num",
            )
        )

    parts.append(_line(a_x0, p1_axis_y, a_x1, p1_axis_y, stroke=CARD_BORDER, width=1.0))
    parts.append(
        _text(
            (a_x0 + a_x1) / 2.0,
            p1_axis_y + 33,
            "Match-weighted log loss (lower is better)",
            size=10.8,
            fill=INK3,
            anchor="middle",
        )
    )

    # Section divider.
    parts.append(_line(pad_l, divider_y, width - pad_r, divider_y, stroke=DIVIDER, width=1.25))

    # ------------------------------------------------------------------
    # PANEL B: Paired head-to-head against public models
    # ------------------------------------------------------------------
    crossing = [label.split("\n")[0] for label, _, low, high in comps if low < 0 < high]
    clock_note = "V5 Option C unless noted · " if len(rows) == len(V5_RUNGS) else ""
    if crossing:
        noun = "interval crosses" if len(crossing) == 1 else "intervals cross"
        subtitle_b = (
            f"Paired log loss (Alcaraz minus rival) · {clock_note}95% calendar-week block "
            f"bootstrap; the {' and '.join(crossing)} {noun} zero"
        )
    else:
        subtitle_b = (
            f"Paired log loss (Alcaraz minus rival) · {clock_note}95% block bootstrap; "
            "all intervals exclude zero"
        )

    parts.append(
        _text(
            pad_l,
            p2_header_y,
            "PUBLIC MODEL BENCHMARKS  ·  PAIRED COHORTS",
            size=10,
            weight="700",
            fill=BLUE,
            letter_spacing="0.08em",
        )
    )
    parts.append(
        _text(
            pad_l,
            p2_header_y + 25,
            "Ahead of every public model tested",
            size=19,
            weight="700",
            fill=INK1,
            letter_spacing="-0.015em",
        )
    )
    parts.append(_text(pad_l, p2_header_y + 45, subtitle_b, size=12.2, fill=INK2))

    # Panel B horizontal coordinates.
    b_x0 = 330.0
    b_x1 = 668.0
    if current_json is None:
        b_min = min(-0.072, min(c[2] for c in comps) - 0.004)
        b_max = max(0.018, max(c[3] for c in comps) + 0.004)
        b_ticks = [-0.06, -0.04, -0.02, 0.0]
    else:
        b_min = min(-0.034, min(c[2] for c in comps) - 0.003)
        b_max = max(0.003, max(c[3] for c in comps) + 0.002)
        b_ticks = [-0.04, -0.03, -0.02, -0.01, 0.0]

    def bx_map(val: float) -> float:
        return b_x0 + (val - b_min) / (b_max - b_min) * (b_x1 - b_x0)

    x_zero = bx_map(0.0)

    # Soft blue zone left of zero (Alcaraz ahead), aligned strictly to row band height.
    parts.append(
        _rect(
            b_x0,
            p2_rows_top + 2,
            max(0.0, x_zero - b_x0),
            p2_rows_bottom - p2_rows_top - 4,
            fill=BLUE_ZONE,
        )
    )

    # Row highlight bands drawn before vertical gridlines and zero axis so gridlines stay unbroken.
    for idx in range(len(comps)):
        cy = p2_rows_top + idx * row_h_b + row_h_b / 2.0
        if idx == 0:
            parts.append(
                _rect(
                    pad_l - 10,
                    cy - row_h_b / 2.0 + 3,
                    width - pad_l - pad_r + 20,
                    row_h_b - 6,
                    fill=BLUE_SOFT,
                    rx=7,
                    stroke=BLUE_BORDER,
                    stroke_width=0.8,
                )
            )
        elif idx % 2 == 0:
            parts.append(
                _rect(
                    pad_l - 10,
                    cy - row_h_b / 2.0 + 3,
                    width - pad_l - pad_r + 20,
                    row_h_b - 6,
                    fill="#f6f5f1",
                    rx=6,
                    opacity=0.65,
                )
            )

    # Column headers for Panel B.
    parts.append(
        _text(
            pad_l,
            p2_col_hdr_y,
            "PUBLIC SYSTEM & COHORT",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.07em",
        )
    )
    parts.append(
        _text(
            x_zero - 8,
            p2_col_hdr_y,
            "← ALCARAZ AHEAD",
            size=9.5,
            weight="700",
            fill=BLUE_DARK,
            anchor="end",
            letter_spacing="0.06em",
        )
    )
    parts.append(
        _text(
            width - pad_r - 114,
            p2_col_hdr_y,
            "DELTA",
            size=9.5,
            weight="700",
            fill=INK3,
            anchor="end",
            letter_spacing="0.07em",
        )
    )
    parts.append(
        _text(
            width - pad_r,
            p2_col_hdr_y,
            "95% CI",
            size=9.5,
            weight="700",
            fill=INK3,
            anchor="end",
            letter_spacing="0.07em",
        )
    )

    # Gridlines & zero reference line drawn cleanly across all rows.
    for tick in b_ticks:
        if b_min <= tick <= b_max:
            tx = bx_map(tick)
            is_zero = abs(tick) < 1e-12
            parts.append(
                _line(
                    tx,
                    p2_rows_top + 2,
                    tx,
                    p2_axis_y,
                    stroke=ZERO if is_zero else GRID,
                    width=1.4 if is_zero else 1.0,
                )
            )
            parts.append(
                _text(
                    tx,
                    p2_axis_y + 16,
                    _fmt_unsigned_tick(tick, 2),
                    size=10.5,
                    weight="600" if is_zero else "400",
                    fill=INK2 if is_zero else INK3,
                    anchor="middle",
                    cls="num",
                )
            )

    # Draw Panel B row content.
    for idx, (label, delta, low, high) in enumerate(comps):
        cy = p2_rows_top + idx * row_h_b + row_h_b / 2.0
        name_line, cohort_line = label.split("\n", 1)
        is_primary = idx == 0

        # Two-line left label.
        parts.append(
            _text(
                pad_l,
                cy - 6.5,
                name_line,
                size=11.4,
                weight="700" if is_primary else "500",
                fill=BLUE_DARK if is_primary else INK1,
                baseline="central",
            )
        )
        parts.append(
            _text(
                pad_l,
                cy + 9.0,
                cohort_line,
                size=10.0,
                fill=INK3,
                baseline="central",
                cls="num",
            )
        )

        # CI whisker + dot.
        x_lo = bx_map(low)
        x_hi = bx_map(high)
        x_pt = bx_map(delta)
        parts.append(_line(x_lo, cy, x_hi, cy, stroke=BLUE, width=2.8, cap="round"))
        parts.append(_line(x_lo, cy - 3.5, x_lo, cy + 3.5, stroke=BLUE, width=1.4, cap="round"))
        parts.append(_line(x_hi, cy - 3.5, x_hi, cy + 3.5, stroke=BLUE, width=1.4, cap="round"))
        parts.append(
            _circle(
                x_pt,
                cy,
                5.5 if is_primary else 4.8,
                fill=BLUE_DARK if is_primary else BLUE,
                stroke=BLUE_SOFT if is_primary else SURFACE,
                stroke_width=2.0,
            )
        )

        # Right-hand tabular delta and CI.
        parts.append(
            _text(
                width - pad_r - 114,
                cy,
                _fmt_signed(delta),
                size=11.3,
                weight="700" if is_primary else "600",
                fill=BLUE_DARK if is_primary else INK1,
                anchor="end",
                baseline="central",
                cls="num",
            )
        )
        parts.append(
            _text(
                width - pad_r,
                cy,
                _fmt_ci(low, high),
                size=10.3,
                fill=INK2,
                anchor="end",
                baseline="central",
                cls="num",
            )
        )

    parts.append(_line(b_x0, p2_axis_y, b_x1, p2_axis_y, stroke=CARD_BORDER, width=1.0))
    parts.append(
        _text(
            (b_x0 + b_x1) / 2.0,
            p2_axis_y + 33,
            "Alcaraz minus public model, paired log loss (negative favors Alcaraz)",
            size=10.8,
            fill=INK3,
            anchor="middle",
        )
    )

    # Footer.
    parts.append(_line(pad_l, footer_rule_y, width - pad_r, footer_rule_y, stroke=DIVIDER))
    parts.append(
        _text(
            pad_l,
            footer_rule_y + 21,
            f"{sources}  ·  Retrospective, outcome-exposed development comparisons; "
            "intervals condition on saved forecasts.",
            size=9.4,
            fill=INK3,
        )
    )

    parts.append("</svg>\n")
    output_dir.mkdir(parents=True, exist_ok=True)
    svg = output_dir / "alcaraz-results.svg"
    svg.write_text("\n".join(parts), encoding="utf-8")
    return [svg]


def season_rows_current(
    root: Path, current_json: str
) -> tuple[list[tuple[int, float]], int, int, float, tuple[float, float]]:
    """The current version minus BuildOak on the same files and timing rule, per season
    (corrected 2025 pass), plus the pooled difference and its 95% block-bootstrap interval."""
    fb_corr = _load(root / "docs/benchmarks" / current_json)["fair_buildoak"]["corrected"]
    key = (
        "v5_d2_vs_fair_buildoak"
        if "v5_d2_vs_fair_buildoak" in fb_corr
        else "current_vs_fair_buildoak"
    )
    brief = fb_corr[key]["y2017_2025"]
    annual = brief["annual_log_loss"]
    rows = [(int(year), float(annual[year])) for year in sorted(annual, key=int)]
    negative = sum(1 for _year, delta in rows if delta < 0)
    _require(negative == int(brief["years_negative"]), "years_negative mismatch")
    lo, hi = brief["interval_95_block8"]["log_loss"]
    return (
        rows,
        int(brief["n"]),
        negative,
        float(brief["difference"]["log_loss"]),
        (
            float(lo),
            float(hi),
        ),
    )


def season_rows(
    root: Path, buildoak_json: str = BUILDOAK_JSON
) -> tuple[list[tuple[int, float]], int, int, float, tuple[float, float]]:
    """Alcaraz-minus-BuildOak paired log loss per season, ARMS01 contrast 2."""
    arms01 = _load(root / "docs/benchmarks" / buildoak_json)
    contrast = arms01["contrasts"]["contrast2_arm1_minus_buildoak"]
    annual = contrast["difference"]["annual_log_loss"]
    years = [int(year) for year in contrast["years"]]
    _require(sorted(annual) == [str(year) for year in years], "annual years differ from cohort")
    rows = [(year, float(annual[str(year)])) for year in years]
    negative = sum(1 for _year, delta in rows if delta < 0)
    _require(negative == int(contrast["difference"]["years_negative"]), "years_negative mismatch")
    pooled = float(contrast["difference"]["match_weighted"]["log_loss"])
    lo, hi = contrast["intervals_95"]["log_loss"][str(PRIMARY_BLOCK_WEEKS)]
    return rows, int(contrast["n"]), negative, pooled, (float(lo), float(hi))


def render_by_season(
    root: Path,
    output_dir: Path,
    buildoak_json: str = BUILDOAK_JSON,
    current_json: str | None = None,
) -> list[Path]:
    if current_json is None:
        rows, n, negative, pooled, (ci_lo, ci_hi) = season_rows(root, buildoak_json)
        subtitle = (
            f"Paired log loss (Alcaraz minus BuildOak) on {n:,} ATP matches, "
            f"{rows[0][0]}–{rows[-1][0]}"
        )
        source = f"Source: docs/benchmarks/{buildoak_json} (ARMS01 contrast 2)"
    else:
        rows, n, negative, pooled, (ci_lo, ci_hi) = season_rows_current(root, current_json)
        subtitle = (
            f"Paired log loss (Alcaraz minus BuildOak) on the same {n:,} ATP matches, "
            f"{rows[0][0]}–{rows[-1][0]}  ·  identical lower-tier files and D{MINUS}2 timing"
        )
        tag = (
            f"Alcaraz 5.0 D{MINUS}2 parity"
            if "v5" in current_json
            else (
                "Alcaraz 4.0"
                if "v4" in current_json
                else ("Alcaraz 3.0" if "v3" in current_json else "corrected 2025 pass")
            )
        )
        source = f"Source: docs/benchmarks/{current_json} (fair_buildoak, {tag})"

    width = 880
    height = 428
    pad_l = 32.0
    pad_r = 32.0

    # Plot bounds with a dedicated right annotation gutter for the pooled badge & direction cues.
    x_left = 84.0
    x_right = 674.0
    y_top = 112.0
    y_bottom = 342.0

    deltas = [delta for _year, delta in rows]
    y_max = max(0.0042, max(deltas) + 0.0020)
    y_min = min(-0.0110, min(deltas) - 0.0020)

    def y_map(val: float) -> float:
        return y_top + (y_max - val) / (y_max - y_min) * (y_bottom - y_top)

    y_zero = y_map(0.0)
    y_pooled = y_map(pooled)
    y_ci_top = y_map(ci_hi)
    y_ci_bot = y_map(ci_lo)

    parts = _svg_open(
        width,
        height,
        f"Ahead of BuildOak in {negative} of {len(rows)} seasons ({rows[0][0]}–{rows[-1][0]})",
    )

    # Header.
    parts.append(
        _text(
            pad_l,
            30,
            f"SEASON-BY-SEASON  ·  BUILDOAK HEAD-TO-HEAD  ·  {rows[0][0]}–{rows[-1][0]}",
            size=10,
            weight="700",
            fill=BLUE,
            letter_spacing="0.08em",
        )
    )
    parts.append(
        _text(
            pad_l,
            55,
            f"Ahead of BuildOak in {negative} of {len(rows)} seasons",
            size=19,
            weight="700",
            fill=INK1,
            letter_spacing="-0.015em",
        )
    )
    parts.append(_text(pad_l, 75, subtitle, size=12.1, fill=INK2))

    # Directional shaded zone above zero (BuildOak ahead).
    parts.append(
        _rect(
            x_left,
            y_top,
            x_right - x_left,
            y_zero - y_top,
            fill=CORAL_ZONE,
            opacity=0.85,
        )
    )
    parts.append(
        _text(
            pad_l,
            y_top - 10,
            "LOG LOSS DIFF",
            size=9.0,
            weight="700",
            fill=INK3,
            anchor="start",
            letter_spacing="0.06em",
        )
    )

    # Pooled 95% CI band (solid tint so text halos inside the band blend seamlessly).
    parts.append(
        _rect(
            x_left,
            y_ci_top,
            x_right - x_left,
            max(0.0, y_ci_bot - y_ci_top),
            fill=CI_BAND,
        )
    )

    # Horizontal gridlines and y-axis ticks.
    ticks = [0.004, 0.002, 0.0, -0.002, -0.004, -0.006, -0.008, -0.010, -0.012, -0.014]
    for tick in ticks:
        if y_min <= tick <= y_max:
            ty = y_map(tick)
            is_zero = abs(tick) < 1e-12
            if not is_zero:
                parts.append(_line(x_left, ty, x_right, ty, stroke=GRID, width=1.0))
            parts.append(
                _text(
                    x_left - 10,
                    ty,
                    _fmt_tick(tick, 3),
                    size=10.5,
                    weight="600" if is_zero else "400",
                    fill=INK1 if is_zero else INK3,
                    anchor="end",
                    baseline="central",
                    cls="num",
                )
            )

    # Pooled dashed reference line.
    parts.append(
        _line(
            x_left,
            y_pooled,
            x_right,
            y_pooled,
            stroke=BLUE,
            width=1.5,
            dash="5,4",
            opacity=0.8,
        )
    )

    # Bars and labels.
    pitch = (x_right - x_left) / len(rows)
    bar_w = min(44.0, pitch * 0.66)

    for idx, (year, delta) in enumerate(rows):
        cx = x_left + (idx + 0.5) * pitch
        bx = cx - bar_w / 2.0
        y_tip = y_map(delta)
        is_ahead = delta < 0
        bar_fill = BLUE if is_ahead else CORAL

        path_d = _rounded_vertical_bar_path(bx, y_zero, y_tip, bar_w, radius=4.5)
        parts.append(f'  <path d="{path_d}" fill="{bar_fill}"/>')

        # Place bar value cleanly outside the tip with a background-matched halo so the dashed
        # pooled line breaks cleanly around digits with no visible halo ring.
        if is_ahead:
            label_y = y_tip + 14.5
            label_fill = INK1
            in_band = y_ci_top - 4.0 <= label_y <= y_ci_bot + 6.0
            halo_cls = "num halo-band" if in_band else "num halo"
        else:
            label_y = y_tip - 8.5
            label_fill = CORAL_DARK
            halo_cls = "num"
        parts.append(
            _text(
                cx,
                label_y,
                _fmt_signed(delta),
                size=10.6,
                weight="700" if not is_ahead else "600",
                fill=label_fill,
                anchor="middle",
                cls=halo_cls,
            )
        )

        # Year label along bottom axis.
        parts.append(
            _text(
                cx,
                y_bottom + 20,
                str(year),
                size=11.5,
                weight="700" if not is_ahead else "500",
                fill=CORAL_DARK if not is_ahead else INK1,
                anchor="middle",
                cls="num",
            )
        )

    # Crisp zero baseline drawn cleanly over bar joins.
    parts.append(_line(x_left, y_zero, x_right, y_zero, stroke=ZERO, width=1.4))

    # Right gutter annotations (zero collisions with any bar).
    gutter_x = x_right + 14.0
    gutter_w = width - pad_r - gutter_x

    # BuildOak ahead zone cue.
    cue_top_y = (y_top + y_zero) / 2.0
    parts.append(
        _text(
            gutter_x,
            cue_top_y - 5,
            "↑ BuildOak ahead",
            size=11.0,
            weight="700",
            fill=CORAL_DARK,
        )
    )
    parts.append(
        _text(
            gutter_x,
            cue_top_y + 10,
            "positive log-loss diff",
            size=9.8,
            fill=INK3,
        )
    )

    # Pooled callout card linked directly to the dashed line.
    pill_h = 46.0
    pill_y = y_pooled - pill_h / 2.0
    parts.append(_line(x_right, y_pooled, gutter_x, y_pooled, stroke=BLUE, width=1.4))
    parts.append(
        _rect(
            gutter_x,
            pill_y,
            gutter_w,
            pill_h,
            fill=BLUE_SOFT,
            rx=7,
            stroke=BLUE_BORDER,
            stroke_width=1.0,
        )
    )
    parts.append(
        _text(
            gutter_x + 10,
            pill_y + 18,
            f"Pooled  {_fmt_signed(pooled)}",
            size=11.4,
            weight="700",
            fill=BLUE_DARK,
            cls="num",
        )
    )
    parts.append(
        _text(
            gutter_x + 10,
            pill_y + 34,
            f"95% CI {_fmt_ci(ci_lo, ci_hi)}",
            size=9.6,
            fill=INK2,
            cls="num",
        )
    )

    # Alcaraz ahead zone cue below the pooled card.
    cue_bot_y = min(y_bottom - 18.0, pill_y + pill_h + 30.0)
    parts.append(
        _text(
            gutter_x,
            cue_bot_y,
            "↓ Alcaraz ahead",
            size=11.0,
            weight="700",
            fill=BLUE_DARK,
        )
    )
    parts.append(
        _text(
            gutter_x,
            cue_bot_y + 14,
            "lower log loss",
            size=9.8,
            fill=INK3,
        )
    )

    # Footer.
    footer_rule_y = y_bottom + 42.0
    parts.append(_line(pad_l, footer_rule_y, width - pad_r, footer_rule_y, stroke=DIVIDER))
    parts.append(
        _text(
            pad_l,
            footer_rule_y + 21,
            f"{source}  ·  Shaded band: pooled 95% block-bootstrap CI  ·  "
            "Retrospective comparison.",
            size=9.4,
            fill=INK3,
        )
    )

    parts.append("</svg>\n")
    output_dir.mkdir(parents=True, exist_ok=True)
    svg = output_dir / "alcaraz-by-season.svg"
    svg.write_text("\n".join(parts), encoding="utf-8")
    return [svg]


HISTORY_BANDS = (
    ("thin_history: <10 prior main-tour matches", "Fewer than 10 matches"),
    ("thin_history: 10-24", "10 to 24 matches"),
    ("thin_history: 25-49", "25 to 49 matches"),
    ("thin_history: 50-99", "50 to 99 matches"),
    ("thin_history: >=100", "100 or more matches"),
)


def history_rows(
    root: Path, why01_json: str = WHY01_JSON
) -> tuple[list[tuple[str, int, float, float, float, float, float, float]], int, list[int]]:
    """Per history band: Alcaraz-minus-BuildOak and the lower-tier block gain, with intervals."""
    why = _load(root / "docs/benchmarks" / why01_json)
    vs = {r["segment"]: r for r in why["A"]["buildoak"]["rows"]}
    block = {r["segment"]: r for r in why["D"]["increments"]["full_tier_minus_p1"]}
    n_all = int(vs["all matches"]["n"])
    rows = []
    for key, label in HISTORY_BANDS:
        a, b = vs[key], block[key]
        _require(int(a["n"]) == int(b["n"]), f"{key}: segment sizes differ between tables")
        rows.append(
            (
                label,
                int(a["n"]),
                float(a["diff"]),
                *map(float, a["diff_ci"]),
                float(b["diff"]),
                *map(float, b["diff_ci"]),
            )
        )
    _require(sum(r[1] for r in rows) == n_all, "history bands do not partition the cohort")
    years = why["meta"].get("years", [2017, 2024])
    return rows, n_all, years


def render_by_history(root: Path, output_dir: Path, why01_json: str = WHY01_JSON) -> list[Path]:
    rows, n_all, why_years = history_rows(root, why01_json)

    width = 880
    pad_l = 32.0
    pad_r = 32.0
    row_h = 50.0
    rows_top = 148.0
    rows_bottom = rows_top + len(rows) * row_h
    axis_y = rows_bottom + 6.0
    footer_rule_y = axis_y + 44.0
    height = int(footer_rule_y + 38.0)

    x0 = 216.0
    x1 = 758.0
    xmin = min(-0.033, min(min(r[3], r[6]) for r in rows) - 0.002)
    xmax = max(0.005, max(max(r[4], r[7]) for r in rows) + 0.002)

    def x_map(val: float) -> float:
        return x0 + (val - xmin) / (xmax - xmin) * (x1 - x0)

    x_zero = x_map(0.0)

    parts = _svg_open(
        width,
        height,
        f"Alcaraz lead over BuildOak by player tour history ({why_years[0]}–{why_years[-1]})",
    )

    parts.append(
        _text(
            pad_l,
            30,
            f"LEAD DECOMPOSITION  ·  {n_all:,} ATP MATCHES  ·  {why_years[0]}–{why_years[-1]}",
            size=10,
            weight="700",
            fill=BLUE,
            letter_spacing="0.08em",
        )
    )
    parts.append(
        _text(
            pad_l,
            55,
            "The lead is largest where a player's tour record is thinnest",
            size=19,
            weight="700",
            fill=INK1,
            letter_spacing="-0.015em",
        )
    )
    parts.append(
        _text(
            pad_l,
            75,
            "Prior main-tour matches of the less-experienced player · 95% match-level bootstrap "
            "intervals · exploratory decomposition",
            size=12.0,
            fill=INK2,
        )
    )

    # Clean aligned inline legend.
    leg_y = 104.0
    parts.append(_circle(pad_l + 5, leg_y, 4.5, fill=BLUE, stroke=SURFACE, stroke_width=1.5))
    parts.append(
        _text(
            pad_l + 15,
            leg_y,
            "Alcaraz (V1) minus BuildOak",
            size=11.2,
            weight="600",
            fill=BLUE_DARK,
            baseline="central",
        )
    )
    parts.append(_circle(pad_l + 206, leg_y, 4.5, fill=NEUTRAL, stroke=SURFACE, stroke_width=1.5))
    parts.append(
        _text(
            pad_l + 216,
            leg_y,
            "Gain from adding qualifying, Challenger & Futures history",
            size=11.2,
            weight="500",
            fill=INK2,
            baseline="central",
        )
    )

    # Soft blue zone left of zero, aligned to row height.
    parts.append(
        _rect(
            x0,
            rows_top + 2,
            max(0.0, x_zero - x0),
            rows_bottom - rows_top - 4,
            fill=BLUE_ZONE,
        )
    )

    # Row alternating bands drawn before gridlines and zero line.
    for idx in range(len(rows)):
        cy = rows_top + idx * row_h + row_h / 2.0
        if idx % 2 == 0:
            parts.append(
                _rect(
                    pad_l - 10,
                    cy - row_h / 2.0 + 3,
                    width - pad_l - pad_r + 20,
                    row_h - 6,
                    fill="#f6f5f1",
                    rx=6,
                    opacity=0.65,
                )
            )

    # Column headers.
    parts.append(
        _text(
            pad_l,
            rows_top - 10,
            "PRIOR TOUR MATCHES",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.07em",
        )
    )
    parts.append(
        _text(
            x_zero - 8,
            rows_top - 10,
            "← ALCARAZ / LOWER-TIER BETTER",
            size=9.5,
            weight="700",
            fill=BLUE_DARK,
            anchor="end",
            letter_spacing="0.06em",
        )
    )
    parts.append(
        _text(
            width - pad_r,
            rows_top - 10,
            "MATCHES",
            size=9.5,
            weight="700",
            fill=INK3,
            anchor="end",
            letter_spacing="0.07em",
        )
    )

    for tick in (-0.03, -0.02, -0.01, 0.0):
        if xmin <= tick <= xmax:
            tx = x_map(tick)
            is_zero = abs(tick) < 1e-12
            parts.append(
                _line(
                    tx,
                    rows_top + 2,
                    tx,
                    axis_y,
                    stroke=ZERO if is_zero else GRID,
                    width=1.4 if is_zero else 1.0,
                )
            )
            parts.append(
                _text(
                    tx,
                    axis_y + 16,
                    _fmt_unsigned_tick(tick, 2),
                    size=10.5,
                    weight="600" if is_zero else "400",
                    fill=INK2 if is_zero else INK3,
                    anchor="middle",
                    cls="num",
                )
            )

    for idx, (label, n, d, lo, hi, g, glo, ghi) in enumerate(rows):
        cy = rows_top + idx * row_h + row_h / 2.0
        parts.append(
            _text(pad_l, cy, label, size=11.4, weight="500", fill=INK1, baseline="central")
        )

        y_top_s = cy - 8.5
        y_bot_s = cy + 8.5
        parts.append(
            _line(x_map(lo), y_top_s, x_map(hi), y_top_s, stroke=BLUE, width=2.6, cap="round")
        )
        parts.append(_circle(x_map(d), y_top_s, 4.8, fill=BLUE, stroke=SURFACE, stroke_width=1.8))

        parts.append(
            _line(x_map(glo), y_bot_s, x_map(ghi), y_bot_s, stroke=NEUTRAL, width=2.4, cap="round")
        )
        parts.append(
            _circle(x_map(g), y_bot_s, 4.5, fill=NEUTRAL, stroke=SURFACE, stroke_width=1.8)
        )

        parts.append(
            _text(
                width - pad_r,
                cy,
                f"n = {n:,}",
                size=10.5,
                fill=INK2,
                anchor="end",
                baseline="central",
                cls="num",
            )
        )

    parts.append(_line(x0, axis_y, x1, axis_y, stroke=CARD_BORDER, width=1.0))
    parts.append(
        _text(
            (x0 + x1) / 2.0,
            axis_y + 33,
            "Paired log-loss difference (negative favors Alcaraz, or the added lower-tier block)",
            size=10.8,
            fill=INK3,
            anchor="middle",
        )
    )

    parts.append(_line(pad_l, footer_rule_y, width - pad_r, footer_rule_y, stroke=DIVIDER))
    parts.append(
        _text(
            pad_l,
            footer_rule_y + 21,
            f"Source: docs/benchmarks/{why01_json} (WHY01)  ·  Post-hoc, descriptive, development "
            "data; no new model fitted.",
            size=10.0,
            fill=INK3,
        )
    )

    parts.append("</svg>\n")
    output_dir.mkdir(parents=True, exist_ok=True)
    svg = output_dir / "alcaraz-lead-by-history.svg"
    svg.write_text("\n".join(parts), encoding="utf-8")
    return [svg]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument(
        "--output-dir", type=Path, default=ROOT / "docs/assets", help="figure directory"
    )
    parser.add_argument(
        "--buildoak-json",
        default=BUILDOAK_JSON,
        help="ARMS01 comparison JSON under docs/benchmarks",
    )
    parser.add_argument("--why01-json", default=WHY01_JSON, help="WHY01 JSON under docs/benchmarks")
    parser.add_argument(
        "--external-json",
        help="EXT2025 UTS/Ingram JSON under docs/benchmarks (pooled rows replace the 2024 rows)",
    )
    parser.add_argument(
        "--current-json",
        default=CURRENT_JSON,
        help="current-version JSON under docs/benchmarks (results and per-season figures)",
    )
    parser.add_argument(
        "--previous",
        action="store_true",
        help="draw the previous version's results and per-season figures (ARMS01 layout)",
    )
    parser.add_argument(
        "--legacy-readme",
        action="store_true",
        help="also write the retired stacked alcaraz-results.svg and legacy alcaraz-by-season.svg "
        "(current README figures live in tools/render_readme_figures.py)",
    )
    args = parser.parse_args()
    if args.previous:
        args.current_json = None
    written: list[Path] = []
    if args.legacy_readme or args.previous:
        written.extend(
            render(
                args.root,
                args.output_dir,
                args.buildoak_json,
                args.external_json,
                args.current_json,
            )
        )
        written.extend(
            render_by_season(args.root, args.output_dir, args.buildoak_json, args.current_json)
        )
    written.extend(render_by_history(args.root, args.output_dir, args.why01_json))
    for path in written:
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
