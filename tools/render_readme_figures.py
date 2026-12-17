#!/usr/bin/env python3
"""Render the six README SVG figures directly from committed JSON files (stdlib only).

Usage:
    python3 tools/render_readme_figures.py          # write SVGs to docs/assets/
    python3 tools/render_readme_figures.py --check  # exit 1 if any SVG is stale

Outputs (840 px wide, light editorial palette matched to the Alcaraz explainer film):
- ``docs/assets/alcaraz-demo-card.svg``: synthetic ``--demo`` match forecast card
  with exact ITF regulation court proportions (120x60 ft pad, 78x36 ft lines).
- ``docs/assets/alcaraz-climb.svg``: vertical descending waterfall from Elo to Pinnacle.
- ``docs/assets/alcaraz-rivals.svg``: paired log-loss forest plot vs. public models.
- ``docs/assets/alcaraz-by-season.svg``: Alcaraz 5.0 minus BuildOak by season (2017-2025).
- ``docs/assets/alcaraz-landscape.svg``: 29-model screening & code-audit overview.
- ``docs/assets/alcaraz-2026.svg``: frozen retrospective 2026 ATP log loss by tranche.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from html import escape
from pathlib import Path
from typing import Any

WIDTH = 840
PAD = 28.0
MINUS = "\u2212"
SHARED_TOLERANCE = 1e-12
CURRENT_JSON = "docs/benchmarks/v5_2017_2025.json"

# Palette sampled from the Alcaraz explainer film: white, ink, hard-court blue, amber.
BG = "#ffffff"
INK = "#181715"
INK2 = "#555555"
INK3 = "#767676"
RULE = "#dde3ec"
RULE_SOFT = "#edf1f7"
TRACK = "#e9eef5"

BLUE = "#2559a2"
BLUE_MID = "#5c84bc"
BLUE_B = "#7c99c2"
BLUE_LIGHT = "#92aace"
BLUE_PALE = "#ccd8ea"
BLUE_TINT = "#dde6f2"

AMBER = "#c7821d"
AMBER_TEXT = "#9b610c"
AMBER_SOFT = "#f5e8d4"
AMBER_BAND = "#f8efe2"  # AMBER_SOFT blended over BG at ~0.68 (matches .halo-b)

FONT = "'Helvetica Neue', -apple-system, BlinkMacSystemFont, system-ui, Arial, sans-serif"

BASELINE_NAMES = {
    "fivethirtyeight_surface": "FiveThirtyEight surface Elo",
    "k32_pooled": "pooled Elo K=32",
    "kovalchik_overall_major": "Kovalchik Elo",
    "rank_logistic": "ranking logistic",
    "welo": "WElo",
}

V5_LADDER_RUNGS: tuple[tuple[str | None, str | None, str], ...] = (
    ("elo", "elo", "Elo"),
    ("atp_p0", "atp_p0", "+ trees"),
    (None, "atp_p1", "+ serve"),
    ("atp_full_tier", "atp_full_tier", "+ tiers"),
    ("previous", "atp_full_tier_entry", "V1"),
    ("v2", None, "V2"),
    ("v3", None, "V3"),
    ("v4", None, "V4"),
    ("v5_d2", None, f"V5 D{MINUS}2"),
    ("current", None, "V5 Opt C"),
    ("pinnacle_normalised", "pinnacle_normalised", "Pinnacle"),
)

# Short, commit-pinned leak summaries (full line citations in docs/BENCHMARK_SCREENING.md).
LEAK_SUMMARIES: dict[str, tuple[str, str, str, str]] = {
    "levysimon": (
        "levysimon/tennis-elo-project",
        "0.5857 LL",
        "Unflipped winner-oriented H2H",
        "0a05404",
    ),
    "briahnloo": (
        "briahnloo/tennis-match-prediction",
        "0.5688 LL",
        "Unsorted same-event Elo updated per row",
        "7ad70e4",
    ),
    "tennismatrix": (
        "Aitor-Quint-04/TennisMatrix",
        "0.224 CV",
        "Future-year CV and column passthrough",
        "ce92bcd",
    ),
    "buhamra_groll_pub": (
        "Buhamra & Groll (2025)",
        "82.0% acc",
        "End-of-match Elo (+0.1015 LL shift)",
        "EJASA",
    ),
}

DRIVER_LABELS = {
    "Surface & indoor fit": "Surface & indoor",
    "Ranking, age & H2H": "Rank, age & H2H",
    "Serve / return anatomy": "Serve & return",
    "Recent form & workload": "Form & workload",
}


def _load(root: Path, rel: str) -> Any:
    return json.loads((root / rel).read_text(encoding="utf-8"))


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"render_readme_figures: {message}")


def _fmt_signed(value: float, digits: int = 4) -> str:
    sign = MINUS if value < 0 else "+"
    return f"{sign}{abs(value):.{digits}f}"


def _load_ladder(root: Path, v5: dict[str, Any]) -> tuple[list[tuple[str, float]], int, list[int]]:
    block = v5["ladder_2017_2025"]
    pooled = block["pooled"]
    accuracy = block["winner_accuracy"]["overall"]
    published = _load(root, "docs/ladder.json")["tours"]["ATP"]["pooled"]
    pub_acc = _load(root, "docs/winner_accuracy.json")["tours"]["ATP"]["overall"]

    n = int(pooled["n"])
    years = [int(y) for y in pooled["years"]]
    _require(int(published["n"]) == n, "published ladder n differs from v5 ladder n")
    _require([int(y) for y in published["years"]] == years, "published ladder years differ")

    rows: list[tuple[str, float]] = []
    for key, old_key, label in V5_LADDER_RUNGS:
        if key is not None and old_key is not None:
            for field in ("match_weighted", "equal_year"):
                cur_val = float(pooled[f"log_loss_{key}_{field}"])
                pub_val = float(published[f"log_loss_{old_key}_{field}"])
                _require(
                    abs(cur_val - pub_val) <= SHARED_TOLERANCE,
                    f"{key} {field} log loss mismatch: {cur_val} vs {pub_val}",
                )
            _require(
                accuracy[key]["correct"] == pub_acc[old_key]["correct"],
                f"{key} correct count differs from published ladder",
            )
        if key is None:
            assert old_key is not None
            ll = float(published[f"log_loss_{old_key}_match_weighted"])
            _require(int(pub_acc[old_key]["n"]) == n, f"{old_key} accuracy n differs from {n}")
        else:
            ll = float(pooled[f"log_loss_{key}_match_weighted"])
            _require(int(accuracy[key]["n"]) == n, f"{key} accuracy n differs from {n}")
        rows.append((label, ll))
    return rows, n, years


def _brief_row(name: str, brief: dict[str, Any]) -> dict[str, Any]:
    years = sorted(int(y) for y in brief["annual_log_loss"])
    span = str(years[0]) if len(years) == 1 else f"{years[0]}–{str(years[-1])[2:]}"
    lo, hi = brief["interval_95_block8"]["log_loss"]
    return {
        "name": name,
        "meta": f"{int(brief['n']):,} · {span}",
        "d": float(brief["difference"]["log_loss"]),
        "lo": float(lo),
        "hi": float(hi),
    }


def _load_paired(v5: dict[str, Any]) -> list[dict[str, Any]]:
    baselines = v5["baselines"]["current"]
    closest = max(baselines, key=lambda name: float(baselines[name]["difference"]["log_loss"]))
    display = BASELINE_NAMES.get(closest, closest)
    fb_corr = v5["fair_buildoak"]["corrected"]
    return [
        _brief_row(
            f"BuildOak (same files, D{MINUS}2)",
            fb_corr["v5_d2_vs_fair_buildoak"]["y2017_2025"],
        ),
        _brief_row(
            "BuildOak (same files, Opt C)",
            fb_corr["current_vs_fair_buildoak"]["y2017_2025"],
        ),
        _brief_row("BuildOak (as released)", v5["buildoak_released"]["current"]["y2017_2025"]),
        _brief_row(
            "tennis-ai (our lower-tier files)",
            v5["catboost_lower_tier"]["current"]["y2017_2024"],
        ),
        _brief_row("tennis-ai (refitted each year)", v5["catboost_walk_forward"]["current"]),
        _brief_row("tennis_elo (look-ahead removed)", v5["stack"]["current"]),
        _brief_row("tennis-ai (as shipped)", v5["shipped_catboost_2025"]["current"]["checkpoint"]),
        _brief_row(f"Closest Elo ({display})", baselines[closest]),
    ]


# ---------------------------------------------------------------------------
# SVG primitives
# ---------------------------------------------------------------------------


def _svg_open(height: int, title: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" '
        f'width="{WIDTH}" height="{height}" role="img" aria-label="{escape(title)}">',
        f"  <title>{escape(title)}</title>",
        "  <style>",
        f"    .t {{ font-family: {FONT}; }}",
        "    .n { font-variant-numeric: tabular-nums; }",
        f"    .halo {{ paint-order: stroke; stroke: {BG}; stroke-width: 4.5px; stroke-linejoin: round; }}",
        f"    .halo-b {{ paint-order: stroke; stroke: {AMBER_BAND}; stroke-width: 5px; stroke-linejoin: round; }}",
        "  </style>",
        f'  <rect x="0" y="0" width="{WIDTH}" height="{height}" fill="{BG}"/>',
        f'  <line x1="{PAD:g}" y1="{height - 1}" x2="{WIDTH - PAD:g}" y2="{height - 1}" stroke="{RULE}" stroke-width="1"/>',
    ]


def _text(
    x: float,
    y: float,
    content: str,
    *,
    size: float = 12,
    weight: str = "400",
    fill: str = INK,
    anchor: str = "start",
    cls: str = "t",
    letter_spacing: str | None = None,
) -> str:
    attrs = [
        f'x="{x:.1f}"',
        f'y="{y:.1f}"',
        f'font-size="{size:g}"',
        f'font-weight="{weight}"',
        f'fill="{fill}"',
        f'text-anchor="{anchor}"',
        f'class="{cls}"',
    ]
    if letter_spacing:
        attrs.append(f'letter-spacing="{letter_spacing}"')
    return f"  <text {' '.join(attrs)}>{escape(content)}</text>"


def _line(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke: str = RULE,
    width: float = 1.0,
    dash: str | None = None,
    opacity: float | None = None,
) -> str:
    attrs = [
        f'x1="{x1:.1f}"',
        f'y1="{y1:.1f}"',
        f'x2="{x2:.1f}"',
        f'y2="{y2:.1f}"',
        f'stroke="{stroke}"',
        f'stroke-width="{width:g}"',
    ]
    if dash:
        attrs.append(f'stroke-dasharray="{dash}"')
    if opacity is not None:
        attrs.append(f'stroke-opacity="{opacity:g}"')
    return f"  <line {' '.join(attrs)}/>"


def _rect(
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    fill: str,
    rx: float = 0.0,
    stroke: str | None = None,
    stroke_width: float = 1.0,
    opacity: float | None = None,
) -> str:
    if width <= 0 or height <= 0:
        return ""
    attrs = [
        f'x="{x:.1f}"',
        f'y="{y:.1f}"',
        f'width="{width:.1f}"',
        f'height="{height:.1f}"',
        f'fill="{fill}"',
    ]
    if rx > 0:
        attrs.append(f'rx="{min(rx, width / 2, height / 2):.1f}"')
    if stroke:
        attrs.append(f'stroke="{stroke}" stroke-width="{stroke_width:g}"')
    if opacity is not None:
        attrs.append(f'fill-opacity="{opacity:g}"')
    return f"  <rect {' '.join(attrs)}/>"


def _circle(
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str,
    stroke: str | None = None,
    stroke_width: float = 1.5,
    opacity: float | None = None,
) -> str:
    attrs = [f'cx="{cx:.1f}"', f'cy="{cy:.1f}"', f'r="{r:.1f}"', f'fill="{fill}"']
    if stroke:
        attrs.append(f'stroke="{stroke}" stroke-width="{stroke_width:g}"')
    if opacity is not None:
        attrs.append(f'fill-opacity="{opacity:g}"')
    return f"  <circle {' '.join(attrs)}/>"


def _header(
    title: str, subtitle: str | None = None, right: str | None = None
) -> tuple[list[str], float]:
    out = [_text(PAD, 40, title, size=21, weight="500", fill=INK, letter_spacing="-0.02em")]
    if right:
        out.append(_text(WIDTH - PAD, 38, right, size=11.5, fill=INK3, anchor="end"))
    if subtitle:
        out.append(_text(PAD, 60, subtitle, size=12.5, fill=INK2))
        return out, 78.0
    return out, 62.0


def _draw_itf_court_lines(x: float, y: float, width: float, height: float) -> list[str]:
    """Exact ITF regulation 78x36 ft court centered inside a 120x60 ft pad (2.000:1)."""
    ft = width / 120.0
    _require(abs(ft - height / 60.0) < 1e-6, "court pad must preserve 2:1 aspect ratio")
    cx0 = x + 21.0 * ft
    cy0 = y + 12.0 * ft
    cw = 78.0 * ft
    ch = 36.0 * ft
    alley = 4.5 * ft
    srv = 21.0 * ft
    overhang = 3.0 * ft
    cmark = 1.1 * ft
    midx = cx0 + cw / 2.0
    midy = cy0 + ch / 2.0
    return [
        '  <g stroke="#ffffff" stroke-opacity="0.94" stroke-width="1.15" fill="none">',
        f'    <rect x="{cx0:.2f}" y="{cy0:.2f}" width="{cw:.2f}" height="{ch:.2f}"/>',
        f'    <line x1="{cx0:.2f}" y1="{cy0 + alley:.2f}" x2="{cx0 + cw:.2f}" y2="{cy0 + alley:.2f}"/>',
        f'    <line x1="{cx0:.2f}" y1="{cy0 + ch - alley:.2f}" x2="{cx0 + cw:.2f}" y2="{cy0 + ch - alley:.2f}"/>',
        f'    <line x1="{midx - srv:.2f}" y1="{cy0 + alley:.2f}" x2="{midx - srv:.2f}" y2="{cy0 + ch - alley:.2f}"/>',
        f'    <line x1="{midx + srv:.2f}" y1="{cy0 + alley:.2f}" x2="{midx + srv:.2f}" y2="{cy0 + ch - alley:.2f}"/>',
        f'    <line x1="{midx - srv:.2f}" y1="{midy:.2f}" x2="{midx + srv:.2f}" y2="{midy:.2f}"/>',
        f'    <line x1="{cx0:.2f}" y1="{midy:.2f}" x2="{cx0 + cmark:.2f}" y2="{midy:.2f}"/>',
        f'    <line x1="{cx0 + cw - cmark:.2f}" y1="{midy:.2f}" x2="{cx0 + cw:.2f}" y2="{midy:.2f}"/>',
        f'    <line x1="{midx:.2f}" y1="{cy0 - overhang:.2f}" x2="{midx:.2f}" y2="{cy0 + ch + overhang:.2f}" stroke-width="1.35"/>',
        "  </g>",
    ]


# ---------------------------------------------------------------------------
# 1. Synthetic demo match card
# ---------------------------------------------------------------------------


def build_demo_card_svg(root: Path) -> str:
    demo = _load(root, "data/sample_v5/demo_prediction_ab.json")
    pa = float(demo["moneyline"]["p_a"])
    pb = float(demo["moneyline"]["p_b"])
    k25 = float(demo["moneyline"]["k25_prior_p_a"])
    fa_dec = float(demo["moneyline"]["fair_decimal_a"])
    fb_dec = float(demo["moneyline"]["fair_decimal_b"])
    fa_am = str(demo["moneyline"]["fair_american_a"]).replace("-", MINUS)
    fb_am = str(demo["moneyline"]["fair_american_b"])
    name_a = str(demo["player_a"]["name"])
    name_b = str(demo["player_b"]["name"])
    rank_a = int(demo["player_a"]["rank"])
    rank_b = int(demo["player_b"]["rank"])
    surface = str(demo["surface"])
    env = "Indoor" if demo["indoor"] else "Outdoor"
    best_of = int(demo["best_of"])
    props = demo["props_bo3"]
    drivers = demo["top_drivers"]
    cr = demo["completion_risk"]

    inner = WIDTH - 2 * PAD
    cw, ch = 420.0, 210.0  # exact 2.000:1 outer pad (120x60 ft)
    cx = (WIDTH - cw) / 2.0
    cy = 82.0
    y_mid = cy + ch + 44.0
    height = int(y_mid + 240)

    out = _svg_open(height, f"Alcaraz 5.0 synthetic demo match card: {name_a} vs {name_b}")
    out.append(_text(PAD, 28, "Match forecast", size=12, weight="500", fill=INK2))
    out.append(
        _text(
            WIDTH - PAD,
            28,
            f"{surface} · {env} · Best of {best_of} · Synthetic demo",
            size=11.5,
            fill=INK3,
            anchor="end",
        )
    )

    out.append(
        _text(cx, cy - 25, name_a, size=17, weight="500", fill=INK, letter_spacing="-0.01em")
    )
    out.append(
        _text(cx, cy - 9, f"No. {rank_a} · {fa_dec:.2f} · {fa_am}", size=11, fill=INK2, cls="t n")
    )
    out.append(
        _text(
            cx + cw,
            cy - 25,
            name_b,
            size=17,
            weight="500",
            fill=INK,
            anchor="end",
            letter_spacing="-0.01em",
        )
    )
    out.append(
        _text(
            cx + cw,
            cy - 9,
            f"No. {rank_b} · {fb_dec:.2f} · {fb_am}",
            size=11,
            fill=INK2,
            anchor="end",
            cls="t n",
        )
    )

    sx = cx + pa * cw
    kx = cx + k25 * cw
    net_x = cx + 0.5 * cw
    out.append(_rect(cx, cy, sx - cx, ch, fill=BLUE))
    out.append(_rect(sx, cy, cx + cw - sx, ch, fill=BLUE_LIGHT))
    out.extend(_draw_itf_court_lines(cx, cy, cw, ch))

    out.append(_line(kx, cy, kx, cy + ch + 17, stroke=INK, width=1.2, dash="3 2.5", opacity=0.82))
    out.append(
        _text(kx + 6, cy + ch + 20, f"Kalman prior {k25 * 100:.1f}%", size=11, fill=INK2, cls="t n")
    )

    out.append(_line(sx, cy - 31, sx, cy + ch + 9, stroke=AMBER, width=2.4))
    out.append(
        _text(
            sx - 9,
            cy - 13,
            f"{pa * 100:.1f}%",
            size=20,
            weight="600",
            fill=AMBER_TEXT,
            anchor="end",
            cls="t n",
            letter_spacing="-0.02em",
        )
    )
    out.append(
        _text(
            sx + 9,
            cy - 13,
            f"{pb * 100:.1f}%",
            size=20,
            weight="400",
            fill=INK2,
            anchor="start",
            cls="t n",
            letter_spacing="-0.02em",
        )
    )

    out.append(_line(net_x, cy + ch + 2, net_x, cy + ch + 9, stroke=INK3, width=1.0))
    out.append(_text(net_x - 6, cy + ch + 20, "Net · 50%", size=11, fill=INK3, anchor="end"))

    out.append(_line(PAD, y_mid, WIDTH - PAD, y_mid, stroke=RULE, width=1.0))
    gutter = 44.0
    col_w = (inner - gutter) / 2.0
    lx = PAD
    rx_col = PAD + col_w + gutter
    out.append(
        _line(
            PAD + col_w + gutter / 2.0,
            y_mid + 16,
            PAD + col_w + gutter / 2.0,
            y_mid + 150,
            stroke=RULE_SOFT,
            width=1.0,
        )
    )

    yp = y_mid + 24
    out.append(_text(lx, yp, "Best-of-3 props", size=12, weight="500", fill=INK2))
    out.append(
        _text(
            lx,
            yp + 29,
            f"{float(props['e_games']):.1f}",
            size=26,
            weight="600",
            fill=INK,
            cls="t n",
            letter_spacing="-0.02em",
        )
    )
    out.append(_text(lx + 58, yp + 22, "expected games", size=12, fill=INK2))
    out.append(
        _text(
            lx + 58,
            yp + 36,
            f"{float(props['p_3sets']) * 100:.1f}% three sets",
            size=11,
            fill=INK3,
            cls="t n",
        )
    )

    prop_rows = (
        ("≥1 tiebreak", float(props["p_any_tb"])),
        ("Over 21.5", float(props["p_over_21_5"])),
        ("Over 22.5", float(props["p_over_22_5"])),
        ("Over 23.5", float(props["p_over_23_5"])),
    )
    bar_x0 = lx + 90
    bar_w = col_w - 144
    for i, (plbl, pval) in enumerate(prop_rows):
        ry = yp + 60 + i * 24
        px = bar_x0 + pval * bar_w
        out.append(_text(lx, ry + 4, plbl, size=12, fill=INK))
        out.append(_line(bar_x0, ry, bar_x0 + bar_w, ry, stroke=RULE, width=1.5))
        out.append(
            _line(
                bar_x0 + 0.5 * bar_w,
                ry - 4,
                bar_x0 + 0.5 * bar_w,
                ry + 4,
                stroke=BLUE_PALE,
                width=1.2,
            )
        )
        out.append(_line(bar_x0, ry, px, ry, stroke=BLUE, width=2.0))
        out.append(_circle(px, ry, 3.8, fill=BLUE, stroke=BG, stroke_width=1.0))
        out.append(
            _text(
                lx + col_w,
                ry + 4,
                f"{pval * 100:.1f}%",
                size=12,
                weight="500",
                fill=INK,
                anchor="end",
                cls="t n",
            )
        )

    out.append(_text(rx_col, yp, "Top drivers (log-odds)", size=12, weight="500", fill=INK2))
    dl_w = 136.0
    dx0 = rx_col + dl_w
    dx_w = col_w - dl_w - 52
    zero_x = dx0 + dx_w / 2.0
    max_dl = 0.30
    out.append(_text(dx0 + 2, yp + 26, "← B", size=10.5, fill=INK3, anchor="start"))
    out.append(_text(zero_x, yp + 26, "0", size=10.5, fill=INK3, anchor="middle", cls="t n"))
    out.append(_text(dx0 + dx_w - 2, yp + 26, "A →", size=10.5, fill=INK3, anchor="end"))
    out.append(_line(zero_x, yp + 32, zero_x, yp + 138, stroke=RULE, width=1.2))

    for i, drv in enumerate(drivers[:4]):
        ry = yp + 48 + i * 26
        dlbl = DRIVER_LABELS.get(str(drv["label"]), str(drv["label"]))
        val = float(drv["signed_delta_logit_a"])
        px = zero_x + max(-1.0, min(1.0, val / max_dl)) * (dx_w / 2.0 - 4)
        col = BLUE if val > 0 else BLUE_B
        who = "A" if val > 0 else "B"
        out.append(_text(rx_col, ry + 4, dlbl, size=12, fill=INK))
        out.append(_line(zero_x, ry, px, ry, stroke=col, width=2.2))
        out.append(_circle(px, ry, 4.0, fill=col, stroke=BG, stroke_width=1.0))
        out.append(
            _text(
                rx_col + col_w,
                ry + 4,
                f"+{abs(val):.2f} {who}",
                size=11.5,
                fill=INK2,
                anchor="end",
                cls="t n",
            )
        )

    yb = y_mid + 166
    p_inc = float(cr["p_incomplete"])
    p_pre = float(cr["p_before_set1"])
    p_post = float(cr["p_after_set1"])
    out.append(_line(PAD, yb, WIDTH - PAD, yb, stroke=RULE, width=1.0))
    out.append(_text(PAD, yb + 22, "Completion risk", size=12, weight="500", fill=INK2))
    out.append(
        _text(PAD + 104, yb + 22, "Aggregate match-level only · demo rate", size=11.5, fill=INK3)
    )
    out.append(
        _text(
            WIDTH - PAD,
            yb + 22,
            f"{p_inc * 100:.1f}%",
            size=14,
            weight="500",
            fill=INK,
            anchor="end",
            cls="t n",
        )
    )

    cr_y = yb + 34
    max_cr = 0.25
    w_pre = (p_pre / max_cr) * inner
    w_post = (p_post / max_cr) * inner
    out.append(_rect(PAD, cr_y, inner, 6, fill=TRACK))
    out.append(_rect(PAD, cr_y, w_pre, 6, fill=BLUE))
    out.append(_rect(PAD + w_pre + 1.5, cr_y, max(0.0, w_post - 1.5), 6, fill=BLUE_LIGHT))

    out.append(_rect(PAD, cr_y + 12, 7, 7, fill=BLUE))
    out.append(
        _text(
            PAD + 12, cr_y + 19, f"Before Set 1: {p_pre * 100:.1f}%", size=11, fill=INK2, cls="t n"
        )
    )
    ax_post = PAD + 138
    out.append(_rect(ax_post, cr_y + 12, 7, 7, fill=BLUE_LIGHT))
    out.append(
        _text(
            ax_post + 12,
            cr_y + 19,
            f"After Set 1: {p_post * 100:.1f}%",
            size=11,
            fill=INK2,
            cls="t n",
        )
    )
    out.append(_text(WIDTH - PAD, cr_y + 19, "Scale 0–25%", size=10.5, fill=INK3, anchor="end"))

    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


# ---------------------------------------------------------------------------
# 2. Gap-closing vertical waterfall
# ---------------------------------------------------------------------------


def build_climb_svg(ladder: list[tuple[str, float]], n: int, years: list[int]) -> str:
    elo = ladder[0][1]
    v5 = ladder[9][1]
    pin = ladder[10][1]
    gap_pct = 100.0 * (elo - v5) / (elo - pin)
    rem = v5 - pin
    height = 392

    out = _svg_open(height, f"Closing {gap_pct:.1f}% of the Elo-to-Pinnacle gap")
    hdr, y0 = _header(
        f"Closing {gap_pct:.1f}% of the gap to Pinnacle",
        f"Match-weighted log loss across {n:,} ATP matches, {years[0]}–{years[-1]}",
        f"Remaining: +{rem:.4f}",
    )
    out.extend(hdr)

    pl, pr = PAD + 44, WIDTH - PAD - 10
    pt, pb = y0 + 26, height - 54
    pw, ph = pr - pl, pb - pt
    y_hi, y_lo = 0.628, 0.587

    def sy(val: float) -> float:
        return pt + (y_hi - val) / (y_hi - y_lo) * ph

    for tick in (0.625, 0.615, 0.605, 0.595, 0.589):
        yy = sy(tick)
        is_pin = abs(tick - 0.589) < 1e-4
        out.append(
            _line(
                pl,
                yy,
                pr,
                yy,
                stroke=INK if is_pin else RULE_SOFT,
                width=1.0 if is_pin else 0.9,
                dash="3 3" if is_pin else None,
                opacity=0.65 if is_pin else 1.0,
            )
        )
        out.append(
            _text(
                pl - 8,
                yy + 3.5,
                f"{tick:.3f}",
                size=10.5,
                fill=INK if is_pin else INK3,
                anchor="end",
                cls="t n",
            )
        )
    out.append(_text(pl - 8, pt - 10, "Log loss ↓", size=10.5, fill=INK3, anchor="end"))

    n_cols = len(ladder)
    step_w = pw / n_cols
    bw = min(44.0, step_w * 0.58)

    for i, (label, ll) in enumerate(ladder):
        cx = pl + (i + 0.5) * step_w
        bx = cx - bw / 2.0
        yy = sy(ll)
        if i == 0:
            out.append(_line(bx, yy, bx + bw, yy, stroke=BLUE, width=2.5))
            out.append(_circle(cx, yy, 3.8, fill=BLUE))
            out.append(
                _text(cx, yy - 9, f"{ll:.4f}", size=10.5, fill=INK2, anchor="middle", cls="t n")
            )
        elif i == n_cols - 1:
            out.append(
                _rect(
                    bx,
                    sy(v5),
                    bw,
                    max(2.5, sy(pin) - sy(v5)),
                    fill=AMBER_SOFT,
                    stroke=AMBER,
                    stroke_width=1.0,
                )
            )
            out.append(_line(bx - 4, sy(pin), bx + bw + 4, sy(pin), stroke=INK, width=2.2))
            out.append(
                _text(
                    cx,
                    sy(v5) - 8,
                    f"+{rem:.4f} left",
                    size=10.5,
                    weight="500",
                    fill=AMBER_TEXT,
                    anchor="middle",
                    cls="t n",
                )
            )
            out.append(
                _text(
                    cx, sy(pin) + 14, f"{pin:.4f}", size=10.5, fill=INK, anchor="middle", cls="t n"
                )
            )
        else:
            prev = ladder[i - 1][1]
            delta = ll - prev
            y_prev = sy(prev)
            prev_cx = pl + (i - 0.5) * step_w
            out.append(
                _line(
                    prev_cx + bw / 2.0,
                    y_prev,
                    bx,
                    y_prev,
                    stroke=BLUE_PALE,
                    width=0.9,
                    dash="1.5 2",
                )
            )
            is_v5 = i == 9
            is_v5d2 = i == 8
            top_y = min(y_prev, yy)
            bh = max(2.5, abs(yy - y_prev))
            col = AMBER if is_v5 else (INK if is_v5d2 else BLUE)
            out.append(_rect(bx, top_y, bw, bh, fill=col))
            if is_v5:
                out.append(_circle(cx, yy, 3.8, fill=AMBER, stroke=BG, stroke_width=1.0))
                out.append(
                    _text(
                        cx,
                        top_y - 10,
                        f"{ll:.4f}",
                        size=10.5,
                        weight="500",
                        fill=AMBER_TEXT,
                        anchor="middle",
                        cls="t n halo",
                    )
                )
            elif is_v5d2:
                out.append(
                    _text(
                        cx, yy + 14, "tied V4", size=9.5, fill=INK3, anchor="middle", cls="t halo"
                    )
                )
            elif abs(delta) >= 0.0010:
                inside = bh >= 17
                lbl_y = top_y + bh / 2.0 + 3.5 if inside else top_y - 6
                lbl_fill = "#ffffff" if inside else INK2
                out.append(
                    _text(
                        cx,
                        lbl_y,
                        _fmt_signed(delta, 4),
                        size=9.5,
                        fill=lbl_fill,
                        anchor="middle",
                        cls="t n",
                    )
                )

        out.append(
            _text(
                cx,
                height - 22,
                label,
                size=10.5,
                weight="500" if i in (9, 10) else "400",
                fill=INK if i in (0, 9, 10) else INK2,
                anchor="middle",
            )
        )

    c9 = pl + 9.5 * step_w
    c10 = pl + 10.5 * step_w
    out.append(
        _line(c9 + bw / 2.0, sy(v5), c10 - bw / 2.0, sy(v5), stroke=AMBER, width=0.9, dash="2 2")
    )
    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


# ---------------------------------------------------------------------------
# 3. Paired public model forest plot
# ---------------------------------------------------------------------------


def build_rivals_svg(paired: list[dict[str, Any]]) -> str:
    row_h = 37.0
    hdr, y0 = _header(
        "Ahead of every public model tested",
        "Alcaraz 5.0 minus rival log loss on identical matches · 95% 8-week block bootstrap",
    )
    y_head = y0 + 10
    top_y = y_head + 12
    bot_y = top_y + len(paired) * row_h
    height = int(bot_y + 38)

    out = _svg_open(height, "Paired log-loss comparison against public tennis models")
    out.extend(hdr)

    pl = PAD + 240
    pr = WIDTH - PAD - 188
    pw = pr - pl
    xmin, xmax = -0.038, 0.0025

    def sx(val: float) -> float:
        return pl + (val - xmin) / (xmax - xmin) * pw

    zx = sx(0.0)
    out.append(_text(pl, y_head, "← Alcaraz 5.0 ahead", size=11, fill=INK2))
    out.append(_text(zx, y_head, "Tie", size=11, fill=INK, anchor="middle"))
    out.append(_text(WIDTH - PAD - 118, y_head, "Diff", size=11, fill=INK3, anchor="end"))
    out.append(_text(WIDTH - PAD, y_head, "95% CI", size=11, fill=INK3, anchor="end"))
    out.append(_line(PAD, y_head + 7, WIDTH - PAD, y_head + 7, stroke=RULE, width=1.0))

    for tk in (-0.03, -0.02, -0.01):
        out.append(_line(sx(tk), top_y - 2, sx(tk), bot_y, stroke=RULE_SOFT, width=0.9))
    out.append(_line(zx, top_y - 2, zx, bot_y, stroke=INK, width=1.1, opacity=0.75))

    for i, row in enumerate(paired):
        cy = top_y + i * row_h + row_h / 2.0
        is_first = i == 0
        out.append(
            _text(
                PAD,
                cy - 1,
                str(row["name"]),
                size=12,
                weight="500" if is_first else "400",
                fill=INK,
            )
        )
        out.append(_text(PAD, cy + 12.5, str(row["meta"]), size=10.5, fill=INK3, cls="t n"))

        x_lo, x_hi, x_d = sx(float(row["lo"])), sx(float(row["hi"])), sx(float(row["d"]))
        col = AMBER if is_first else BLUE
        out.append(_line(x_lo, cy, x_hi, cy, stroke=col, width=1.8))
        out.append(_line(x_lo, cy - 3.8, x_lo, cy + 3.8, stroke=col, width=1.4))
        out.append(_line(x_hi, cy - 3.8, x_hi, cy + 3.8, stroke=col, width=1.4))
        out.append(
            _circle(x_d, cy, 4.6 if is_first else 4.0, fill=col, stroke=BG, stroke_width=1.1)
        )

        out.append(
            _text(
                WIDTH - PAD - 118,
                cy + 3.5,
                _fmt_signed(float(row["d"]), 4),
                size=12,
                weight="500" if is_first else "400",
                fill=AMBER_TEXT if is_first else INK,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(
                WIDTH - PAD,
                cy + 3.5,
                f"[{_fmt_signed(float(row['lo']), 4)}, {_fmt_signed(float(row['hi']), 4)}]",
                size=10.5,
                fill=INK3,
                anchor="end",
                cls="t n",
            )
        )
        if i < len(paired) - 1:
            out.append(
                _line(
                    PAD,
                    cy + row_h / 2.0,
                    WIDTH - PAD,
                    cy + row_h / 2.0,
                    stroke=RULE_SOFT,
                    width=0.8,
                )
            )

    for tk in (-0.03, -0.02, -0.01, 0.0):
        lbl = "0" if tk == 0 else f"{MINUS}{abs(tk):.2f}"
        out.append(
            _text(
                sx(tk),
                bot_y + 18,
                lbl,
                size=10.5,
                fill=INK if tk == 0 else INK3,
                anchor="middle",
                cls="t n",
            )
        )

    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


# ---------------------------------------------------------------------------
# 4. 9 of 9 seasons vs. BuildOak
# ---------------------------------------------------------------------------


def build_by_season_svg(v5: dict[str, Any]) -> str:
    fb = v5["fair_buildoak"]["corrected"]["v5_d2_vs_fair_buildoak"]["y2017_2025"]
    seasons = [(int(y), float(v)) for y, v in sorted(fb["annual_log_loss"].items())]
    pooled = float(fb["difference"]["log_loss"])
    lo, hi = (float(x) for x in fb["interval_95_block8"]["log_loss"])
    n = int(fb["n"])
    n_ahead = sum(1 for _, val in seasons if val < 0)
    best_year = min(seasons, key=lambda item: item[1])[0]
    height = 250

    out = _svg_open(
        height,
        f"Ahead of BuildOak in {n_ahead} of {len(seasons)} seasons, {seasons[0][0]}–{seasons[-1][0]}",
    )
    hdr, y0 = _header(
        f"Ahead of BuildOak in {n_ahead} of {len(seasons)} seasons",
        f"Identical lower-tier files and D{MINUS}2 timing · {n:,} ATP matches",
    )
    out.extend(hdr)

    pl = PAD + 44
    pr = WIDTH - PAD - 150
    pt = y0 + 18
    pb = height - 38
    ymin, ymax = -0.0132, 0.0

    def sy(val: float) -> float:
        return pt + (ymax - val) / (ymax - ymin) * (pb - pt)

    out.append(_rect(pl, sy(hi), pr - pl, sy(lo) - sy(hi), fill=AMBER_BAND))

    for tk in (0.0, -0.004, -0.008, -0.012):
        yy = sy(tk)
        is_zero = tk == 0.0
        out.append(
            _line(
                pl,
                yy,
                pr,
                yy,
                stroke=INK if is_zero else RULE_SOFT,
                width=1.1 if is_zero else 0.9,
                opacity=0.8 if is_zero else 1.0,
            )
        )
        lbl = "0 · tie" if is_zero else f"{MINUS}{abs(tk):.3f}"
        out.append(
            _text(
                pl - 8,
                yy + 3.5,
                lbl,
                size=10.5,
                fill=INK if is_zero else INK3,
                anchor="end",
                cls="t n",
            )
        )

    yp_pool = sy(pooled)
    out.append(_line(pl, yp_pool, pr + 6, yp_pool, stroke=AMBER, width=1.25, dash="3 3"))
    out.append(
        _text(
            pr + 12,
            yp_pool - 1,
            f"Pooled {_fmt_signed(pooled, 4)}",
            size=11.5,
            weight="500",
            fill=AMBER_TEXT,
            cls="t n",
        )
    )
    out.append(
        _text(
            pr + 12,
            yp_pool + 13,
            f"95% CI [{_fmt_signed(lo, 4)}, {_fmt_signed(hi, 4)}]",
            size=10.5,
            fill=INK3,
            cls="t n",
        )
    )

    step_w = (pr - pl) / len(seasons)
    pts = [(pl + (i + 0.5) * step_w, sy(val), yr, val) for i, (yr, val) in enumerate(seasons)]
    path_d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y, _, _ in pts)
    out.append(
        f'  <path d="{path_d}" fill="none" stroke="{AMBER}" stroke-width="1.3" stroke-opacity="0.30"/>'
    )

    for x, y, yr, val in pts:
        is_best = yr == best_year
        out.append(_line(x, pt, x, y, stroke=AMBER, width=1.7, opacity=0.8))
        out.append(_circle(x, y, 4.6, fill=AMBER, stroke=BG, stroke_width=1.3))
        if is_best:
            out.append(
                _circle(x, y, 8.0, fill="none", stroke=AMBER, stroke_width=1.15, opacity=0.75)
            )

        ly = y + (19 if is_best else 15)
        if abs((ly - 4) - yp_pool) < 6.0:
            ly = y + 21
        in_band = sy(hi) - 2 <= ly - 4 <= sy(lo) + 2
        out.append(
            _text(
                x,
                ly,
                _fmt_signed(val, 4),
                size=10.0,
                fill=INK2,
                anchor="middle",
                cls="t n halo-b" if in_band else "t n halo",
            )
        )
        out.append(
            _text(
                x,
                pb + 18,
                str(yr),
                size=11,
                weight="500" if is_best else "400",
                fill=INK if is_best else INK2,
                anchor="middle",
                cls="t n",
            )
        )

    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


# ---------------------------------------------------------------------------
# 5. Full public landscape (29 audited external repos/papers)
# ---------------------------------------------------------------------------


def build_landscape_svg(root: Path, ladder: list[tuple[str, float]], b26: dict[str, Any]) -> str:
    sc = _load(root, "docs/benchmarks/screened_models_2026_12.json")
    t1_bf = b26["tranche_1_jan_jun"]["cohorts"]["priced_betfair_exchange"]["models"]
    alc_optc_ll_gap = ladder[9][1] - ladder[10][1]
    alc_t1_d2_ll_gap = float(t1_bf["v5_d2"]["ll"]) - float(t1_bf["market"]["ll"])
    alc_t1_d2_brier_gap = float(t1_bf["v5_d2"]["brier"]) - float(t1_bf["market"]["brier"])

    paired_repos = {x["repo"] for x in sc["paired_retested_repos"]}
    # Prior V1-era Tennis Abstract Elo rebuild; Buhamra & Groll is counted once under leaks.
    prior_ta = sum(1 for x in sc["prior_lab_paired_v1_era"] if x["id"] != "buhamra_groll_clean")
    screened_gap_repos = {x["repo"] for x in sc["screened_stats_only_with_market_gap"]}
    n_noref = len({x["repo"] for x in sc["screened_stats_only_no_market_ref"]})
    n_paired = len(paired_repos) + prior_ta
    n_screened = len(screened_gap_repos) + 1 + n_noref
    n_leaks = len({x["repo"] for x in sc["excluded_leaks"]})
    n_odds = len({x["repo"] for x in sc["excluded_odds_or_offscope"]})
    total = n_paired + n_screened + n_leaks + n_odds
    _require(total == 29, f"expected 29 distinct audited repos, got {total}")

    counts = (
        ("paired", n_paired),
        ("screened", n_screened),
        ("leaked", n_leaks),
        ("odds / other", n_odds),
    )

    inner = WIDTH - 2 * PAD
    height = 720
    out = _svg_open(
        height, f"{total} external ATP tennis prediction models audited through December 2026"
    )
    hdr, y0 = _header(
        f"{total} external models audited",
        "Paired runs above are kept separate from self-reported, unaligned windows below",
        "Audit Dec 2026",
    )
    out.extend(hdr)

    # 29-model disposition strip
    y_strip = y0 + 10
    gap = 3.0
    cw = (inner - (total - 1) * gap) / total
    styles: tuple[tuple[str, str | None], ...] = (
        (BLUE, None),
        (BLUE_LIGHT, None),
        (BG, INK),
        (BLUE_TINT, None),
    )
    idx = 0
    for (lbl, cnt), (fill_c, stroke_c) in zip(counts, styles, strict=True):
        x_start = PAD + idx * (cw + gap)
        for _ in range(cnt):
            tx = PAD + idx * (cw + gap)
            if stroke_c:
                out.append(
                    _rect(
                        tx + 0.6,
                        y_strip + 0.6,
                        cw - 1.2,
                        8.8,
                        fill=fill_c,
                        rx=1.2,
                        stroke=stroke_c,
                        stroke_width=1.2,
                    )
                )
            else:
                out.append(_rect(tx, y_strip, cw, 10, fill=fill_c, rx=1.5))
            idx += 1
        x_end = PAD + (idx - 1) * (cw + gap) + cw
        out.append(
            _text(
                (x_start + x_end) / 2.0,
                y_strip + 24,
                f"{cnt} {lbl}",
                size=10.5,
                fill=INK2,
                anchor="middle",
                cls="t n",
            )
        )

    # Section A: Screened stats-only vs. closing market (unaligned)
    ya = y_strip + 46
    out.append(_line(PAD, ya, WIDTH - PAD, ya, stroke=RULE, width=1.0))
    out.append(
        _text(
            PAD,
            ya + 22,
            "Gap to closing market (unaligned windows)",
            size=13,
            weight="500",
            fill=INK,
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            ya + 22,
            "Shorter = closer to market close",
            size=11,
            fill=INK3,
            anchor="end",
        )
    )

    ll_items: list[tuple[str, float, bool]] = [
        ("Alcaraz 5.0 · Opt C (17\u201325 Pin.)", alc_optc_ll_gap, True),
        (f"Alcaraz 5.0 · D{MINUS}2 (26 T1 BF)", alc_t1_d2_ll_gap, True),
    ]
    brier_items: list[tuple[str, float, bool]] = [
        (f"Alcaraz 5.0 · D{MINUS}2 (26 T1 BF)", alc_t1_d2_brier_gap, True),
    ]
    for item in sc["screened_stats_only_with_market_gap"]:
        lbl = str(item["label"])
        if item["gap_log_loss"] is not None:
            ll_items.append(
                (
                    lbl.replace(" LightGBM", "").replace(" LR", ""),
                    float(item["gap_log_loss"]),
                    False,
                )
            )
        if item["gap_brier"] is not None:
            short = lbl.replace("all-tier Elo", "Elo").replace(" (men)", "").replace(" LR", "")
            brier_items.append((short, float(item["gap_brier"]), False))

    ll_items.sort(key=lambda row: (not row[2], row[1]))
    brier_items.sort(key=lambda row: (not row[2], row[1]))

    gutter = 42.0
    cw_half = (inner - gutter) / 2.0
    for side, (sub_title, items, vmax, x_off) in enumerate(
        (
            ("Log-loss gap", ll_items, 0.036, PAD),
            ("Brier gap", brier_items, 0.020, PAD + cw_half + gutter),
        )
    ):
        ys = ya + 44
        out.append(_text(x_off, ys, sub_title, size=11.5, fill=INK2))
        lbl_w = 180.0
        bx0 = x_off + lbl_w
        bw = cw_half - lbl_w - 52
        out.append(_text(bx0, ys, "0", size=10, fill=INK, anchor="middle", cls="t n"))
        rh = 23.0
        out.append(
            _line(
                bx0, ys + 6, bx0, ys + 6 + len(items) * rh + 2, stroke=INK, width=1.0, opacity=0.8
            )
        )
        for i, (nm, gv, is_alc) in enumerate(items):
            ry = ys + 8 + i * rh + rh / 2.0
            gx = bx0 + (gv / vmax) * bw
            out.append(
                _text(
                    x_off,
                    ry + 3.5,
                    nm,
                    size=10.5,
                    weight="500" if is_alc else "400",
                    fill=INK if is_alc else INK2,
                )
            )
            out.append(_line(bx0, ry, gx, ry, stroke=AMBER if is_alc else BLUE_LIGHT, width=2.0))
            out.append(
                _circle(
                    gx,
                    ry,
                    4.1 if is_alc else 3.5,
                    fill=AMBER if is_alc else BLUE,
                    stroke=BG,
                    stroke_width=0.8,
                )
            )
            out.append(
                _text(
                    x_off + cw_half,
                    ry + 3.5,
                    f"+{gv:.4f}",
                    size=11,
                    weight="500" if is_alc else "400",
                    fill=AMBER_TEXT if is_alc else INK2,
                    anchor="end",
                    cls="t n",
                )
            )
        if side == 0:
            out.append(
                _text(
                    x_off,
                    ys + 8 + len(items) * rh + 22,
                    f"{n_noref} more screened had no market baseline",
                    size=10.5,
                    fill=INK3,
                )
            )
            out.append(
                _text(
                    x_off,
                    ys + 8 + len(items) * rh + 38,
                    "Pin. = Pinnacle close; BF = Betfair close (2026 T1)",
                    size=10.5,
                    fill=INK3,
                )
            )

    out.append(
        _line(
            PAD + cw_half + gutter / 2.0,
            ya + 40,
            PAD + cw_half + gutter / 2.0,
            ya + 190,
            stroke=RULE_SOFT,
            width=1.0,
        )
    )

    # Section B: Advaygupta tier mix (sequential hard-court blue ramp)
    adv = sc["advaygupta_tier_mix"]
    strata_by_code = {s["code"]: s for s in adv["strata"]}
    adv_main = (
        ("ITF M25", strata_by_code["25"], BLUE_PALE, -22),
        ("ITF M15", strata_by_code["15"], BLUE_LIGHT, -26),
        ("Challengers", strata_by_code["C"], BLUE_MID, 31),
        ("ATP Tour + qual", strata_by_code["A+M+G+F"], BLUE, -21),
    )
    headline_ll = float(adv["headline"]["log_loss"])
    adv_ref = adv["alcaraz_reference_unaligned"]

    yb = ya + 206
    out.append(_line(PAD, yb, WIDTH - PAD, yb, stroke=RULE, width=1.0))
    out.append(
        _text(
            PAD,
            yb + 22,
            f"Advaygupta’s {headline_ll:.4f} headline is tier mix, not a leak",
            size=13,
            weight="500",
            fill=INK,
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            yb + 22,
            "Clean 10-day lag · circle area = match share",
            size=11,
            fill=INK3,
            anchor="end",
        )
    )

    y_comp = yb + 38
    cx = PAD
    for short, stratum, col, _dy in adv_main:
        share = float(stratum["share_pct"])
        sw_s = (share / 100.0) * inner
        out.append(_rect(cx, y_comp, max(2.0, sw_s - 1.5), 7, fill=col, rx=1.5))
        out.append(
            _text(
                cx + sw_s / 2.0,
                y_comp + 19,
                f"{short} {share:.0f}%",
                size=10,
                fill=INK2,
                anchor="middle",
                cls="t n",
            )
        )
        cx += sw_s

    yd_top = y_comp + 48
    yd_mid = yd_top + 38
    pl, pr = PAD + 12, WIDTH - PAD - 12
    amin, amax = 0.525, 0.625

    def sx_a(val: float) -> float:
        return pl + (val - amin) / (amax - amin) * (pr - pl)

    xa1, xa2 = sx_a(float(adv_ref["y2026_t1_ll"])), sx_a(float(adv_ref["y2025_ll"]))
    out.append(_rect(xa1, yd_top, xa2 - xa1, 78, fill=AMBER_BAND))
    out.append(
        _text(
            (xa1 + xa2) / 2.0,
            yd_top - 6,
            f"Alcaraz ATP {float(adv_ref['y2026_t1_ll']):.3f}–{float(adv_ref['y2025_ll']):.3f} (unaligned)",
            size=10,
            fill=AMBER_TEXT,
            anchor="middle",
            cls="t n",
        )
    )

    out.append(_line(pl, yd_mid, pr, yd_mid, stroke=RULE, width=1.2))
    for tk in (0.53, 0.55, 0.57, 0.59, 0.61):
        out.append(
            _line(sx_a(tk), yd_mid - 3.5, sx_a(tk), yd_mid + 3.5, stroke=BLUE_PALE, width=1.0)
        )
        out.append(
            _text(
                sx_a(tk), yd_top + 92, f"{tk:.2f}", size=10, fill=INK3, anchor="middle", cls="t n"
            )
        )

    hx = sx_a(headline_ll)
    out.append(_line(hx, yd_top + 4, hx, yd_top + 74, stroke=INK, width=1.2, dash="2.5 2.5"))
    out.append(
        f'  <polygon points="{hx:.1f},{yd_mid + 6:.1f} {hx - 5:.1f},{yd_mid + 14:.1f} {hx + 5:.1f},{yd_mid + 14:.1f}" fill="{INK}"/>'
    )
    out.append(
        _text(
            hx - 6,
            yd_top + 70,
            f"Headline {headline_ll:.4f}",
            size=10.5,
            weight="500",
            fill=INK,
            anchor="end",
            cls="t n",
        )
    )

    for short, stratum, col, dy in adv_main:
        share = float(stratum["share_pct"])
        ll = float(stratum["log_loss"])
        rad = 3.5 + math.sqrt(share) * 2.15
        bx = sx_a(ll)
        is_atp = stratum["code"] == "A+M+G+F"
        out.append(
            _circle(
                bx,
                yd_mid,
                rad,
                fill=col,
                stroke=BG,
                stroke_width=1.6,
                opacity=0.95 if is_atp else 0.90,
            )
        )
        out.append(
            _text(
                bx,
                yd_mid + dy,
                f"{short} · {ll:.4f}",
                size=10.5,
                weight="500" if is_atp else "400",
                fill=INK if is_atp else INK2,
                anchor="middle",
                cls="t n",
            )
        )

    # Section C: 4 confirmed leaks
    yc = yb + 206
    out.append(_line(PAD, yc, WIDTH - PAD, yc, stroke=RULE, width=1.0))
    out.append(
        _text(PAD, yc + 22, "Excluded for confirmed leakage", size=13, weight="500", fill=INK)
    )
    out.append(
        _text(
            WIDTH - PAD,
            yc + 22,
            "Full line-cited audit in docs/BENCHMARK_SCREENING.md",
            size=11,
            fill=INK3,
            anchor="end",
        )
    )

    for i, entry in enumerate(sc["excluded_leaks"]):
        eid = str(entry["id"])
        if eid in LEAK_SUMMARIES:
            repo, claim, why, sha = LEAK_SUMMARIES[eid]
        else:
            repo = str(entry["repo"])
            claim = str(entry["claimed"]).split(" (")[0]
            why = str(entry["short_reason"])
            sha = str(entry["commit"])[:7]
        ry = yc + 46 + i * 24
        out.append(_circle(PAD + 3.5, ry - 3.5, 2.8, fill=BG, stroke=INK, stroke_width=1.2))
        out.append(_text(PAD + 14, ry, repo, size=11.5, fill=INK))
        out.append(_text(PAD + 275, ry, claim, size=11, fill=INK3, cls="t n"))
        out.append(_text(PAD + 356, ry, why, size=11.5, fill=INK2))
        out.append(_text(WIDTH - PAD, ry, sha, size=10.5, fill=INK3, anchor="end", cls="t n"))
        if i < len(sc["excluded_leaks"]) - 1:
            out.append(_line(PAD, ry + 8, WIDTH - PAD, ry + 8, stroke=RULE_SOFT, width=0.75))

    out.append(
        _text(
            PAD,
            yc + 46 + len(sc["excluded_leaks"]) * 24 + 4,
            f"{n_odds} odds-input or off-scope repos also excluded (none beats the closing line); Buhamra & Groll counted once under leaks.",
            size=10.5,
            fill=INK3,
        )
    )
    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


# ---------------------------------------------------------------------------
# 6. Frozen 2026 retrospective test
# ---------------------------------------------------------------------------


def build_2026_svg(b26: dict[str, Any]) -> str:
    t1 = b26["tranche_1_jan_jun"]["cohorts"]["priced_betfair_exchange"]
    t2a = b26["tranche_2_jun_nov"]["cohorts"]["priced_t2a_betfair_exchange"]
    t2b = b26["tranche_2_jun_nov"]["cohorts"]["t2b_aug_nov_unpriced"]
    full = b26["full_year_2026"]["cohorts"]["all_completed_standard"]

    t1_m = t1["models"]
    t1_closed = (
        100.0
        * (float(t1_m["elo"]["ll"]) - float(t1_m["v5_d2"]["ll"]))
        / (float(t1_m["elo"]["ll"]) - float(t1_m["market"]["ll"]))
    )

    tranches: tuple[dict[str, Any], ...] = (
        {
            "title": "Tranche 1 · Jan–Jun",
            "meta": f"{int(t1['n']):,} · Betfair priced",
            "d2": float(t1_m["v5_d2"]["ll"]),
            "optc": float(t1_m["v5_optc"]["ll"]),
            "k25": float(t1_m["k25_bo"]["ll"]),
            "elo": float(t1_m["elo"]["ll"]),
            "mkt": float(t1_m["market"]["ll"]),
            "note": f"{t1_closed:.1f}% closed",
        },
        {
            "title": "Tranche 2A · Jun–Aug",
            "meta": f"{int(t2a['n']):,} · Betfair · 8-wk grass",
            "d2": float(t2a["models"]["v5_d2"]["ll"]),
            "optc": float(t2a["models"]["v5_optc"]["ll"]),
            "k25": float(t2a["models"]["k25_bo"]["ll"]),
            "elo": float(t2a["models"]["elo"]["ll"]),
            "mkt": float(t2a["models"]["market"]["ll"]),
            "note": "8-wk grass swing (noise)",
        },
        {
            "title": "Tranche 2B · Aug–Nov",
            "meta": f"{int(t2b['n']):,} · unpriced",
            "d2": float(t2b["models"]["v5_d2"]["ll"]),
            "optc": float(t2b["models"]["v5_optc"]["ll"]),
            "k25": float(t2b["models"]["k25_bo"]["ll"]),
            "elo": float(t2b["models"]["elo"]["ll"]),
            "mkt": None,
            "note": f"{_fmt_signed(float(t2b['models']['v5_d2']['ll']) - float(t2b['models']['elo']['ll']), 4)} vs Elo",
        },
        {
            "title": "Full year · Jan–Nov",
            "meta": f"{int(full['n']):,} · all completed",
            "d2": float(full["models"]["v5_d2"]["ll"]),
            "optc": float(full["models"]["v5_optc"]["ll"]),
            "k25": float(full["models"]["k25_bo"]["ll"]),
            "elo": float(full["models"]["elo"]["ll"]),
            "mkt": None,
            "note": f"{_fmt_signed(float(full['models']['v5_d2']['ll']) - float(full['models']['elo']['ll']), 4)} vs Elo",
        },
    )

    hdr, y0 = _header(
        "Frozen 2026 test",
        "Zero 2026 training or retuning · retrospective (v5.0.0-prefreeze)",
        "← lower is better",
    )
    y_leg = y0 + 8
    y_head = y_leg + 28
    top_y = y_head + 10
    row_h = 46.0
    bot_y = top_y + len(tranches) * row_h
    height = int(bot_y + 38)

    out = _svg_open(height, "Frozen 2026 ATP log loss by tranche")
    out.extend(hdr)

    lx = PAD
    out.append(_circle(lx + 4, y_leg - 3, 4.2, fill=AMBER))
    out.append(_text(lx + 13, y_leg, f"V5 D{MINUS}2", size=11, fill=INK2))
    lx += 68
    out.append(_circle(lx + 4, y_leg - 3, 4.0, fill=BG, stroke=AMBER, stroke_width=1.7))
    out.append(_text(lx + 13, y_leg, "V5 Opt C", size=11, fill=INK2))
    lx += 78
    out.append(_circle(lx + 4, y_leg - 3, 3.6, fill=BLUE))
    out.append(_text(lx + 13, y_leg, "Kalman V2.5", size=11, fill=INK2))
    lx += 94
    out.append(_circle(lx + 4, y_leg - 3, 3.6, fill=BLUE_PALE))
    out.append(_text(lx + 13, y_leg, "Elo", size=11, fill=INK2))
    lx += 48
    out.append(_rect(lx + 3, y_leg - 10, 2.5, 13, fill=INK))
    out.append(_text(lx + 12, y_leg, "Betfair close", size=11, fill=INK2))

    pl = PAD + 178
    pr = WIDTH - PAD - 246
    pw = pr - pl
    xmin, xmax = 0.573, 0.646

    def sx(val: float) -> float:
        return pl + (val - xmin) / (xmax - xmin) * pw

    for clbl, off in ((f"V5 D{MINUS}2", 180), ("Opt C", 120), ("Betfair", 60), ("Elo", 0)):
        out.append(_text(WIDTH - PAD - off, y_head, clbl, size=10.5, fill=INK3, anchor="end"))
    out.append(_line(PAD, y_head + 7, WIDTH - PAD, y_head + 7, stroke=RULE, width=1.0))

    for tk in (0.58, 0.59, 0.60, 0.61, 0.62, 0.63, 0.64):
        out.append(_line(sx(tk), top_y - 2, sx(tk), bot_y, stroke=RULE_SOFT, width=0.9))

    for i, tr in enumerate(tranches):
        cy = top_y + i * row_h + row_h / 2.0 + 2
        if i == 3:
            out.append(
                _line(
                    PAD,
                    top_y + i * row_h,
                    WIDTH - PAD,
                    top_y + i * row_h,
                    stroke=BLUE_PALE,
                    width=1.0,
                    dash="2.5 2.5",
                )
            )
        elif i > 0:
            out.append(
                _line(
                    PAD,
                    top_y + i * row_h,
                    WIDTH - PAD,
                    top_y + i * row_h,
                    stroke=RULE_SOFT,
                    width=0.8,
                )
            )

        out.append(
            _text(
                PAD, cy - 2, str(tr["title"]), size=12, weight="500" if i == 3 else "400", fill=INK
            )
        )
        out.append(_text(PAD, cy + 12, str(tr["meta"]), size=10.5, fill=INK3, cls="t n"))

        x_d2, x_oc = sx(float(tr["d2"])), sx(float(tr["optc"]))
        x_k, x_e = sx(float(tr["k25"])), sx(float(tr["elo"]))
        out.append(_line(x_d2, cy, x_e, cy, stroke=AMBER_SOFT, width=5.0))
        out.append(_line(x_d2, cy, x_e, cy, stroke=AMBER, width=1.5, opacity=0.65))
        mkt = tr["mkt"]
        if mkt is not None:
            xm = sx(float(mkt))
            if xm < x_d2:
                out.append(_line(xm, cy, x_d2, cy, stroke=RULE, width=1.3))
            out.append(_rect(xm - 1.5, cy - 9, 3.0, 18, fill=INK))

        out.append(_circle(x_e, cy, 4.0, fill=BLUE_PALE, stroke=BG, stroke_width=1.0))
        out.append(_circle(x_k, cy, 4.0, fill=BLUE, stroke=BG, stroke_width=1.0))
        out.append(_circle(x_oc, cy, 4.4, fill=BG, stroke=AMBER, stroke_width=1.8))
        out.append(_circle(x_d2, cy, 4.8, fill=AMBER, stroke=BG, stroke_width=1.1))

        nx = (x_d2 + x_e) / 2.0 if i != 1 else sx(float(mkt))
        out.append(
            _text(nx, cy - 12, str(tr["note"]), size=10.0, fill=INK2, anchor="middle", cls="t n")
        )

        out.append(
            _text(
                WIDTH - PAD - 180,
                cy + 4,
                f"{float(tr['d2']):.4f}",
                size=12,
                weight="500",
                fill=INK,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(
                WIDTH - PAD - 120,
                cy + 4,
                f"{float(tr['optc']):.4f}",
                size=11.5,
                fill=INK2,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(
                WIDTH - PAD - 60,
                cy + 4,
                f"{float(mkt):.4f}" if mkt is not None else "—",
                size=11.5,
                fill=INK if mkt is not None else INK3,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(
                WIDTH - PAD,
                cy + 4,
                f"{float(tr['elo']):.4f}",
                size=11.5,
                fill=INK3,
                anchor="end",
                cls="t n",
            )
        )

    for tk in (0.58, 0.59, 0.60, 0.61, 0.62, 0.63, 0.64):
        out.append(
            _text(sx(tk), bot_y + 18, f"{tk:.2f}", size=10.5, fill=INK3, anchor="middle", cls="t n")
        )

    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


def render_all(root: Path) -> dict[Path, str]:
    v5 = _load(root, CURRENT_JSON)
    b26 = _load(root, "docs/benchmarks/blind_2026_v5.json")
    ladder, ladder_n, ladder_years = _load_ladder(root, v5)
    paired = _load_paired(v5)
    out_dir = root / "docs/assets"
    return {
        out_dir / "alcaraz-demo-card.svg": build_demo_card_svg(root),
        out_dir / "alcaraz-climb.svg": build_climb_svg(ladder, ladder_n, ladder_years),
        out_dir / "alcaraz-rivals.svg": build_rivals_svg(paired),
        out_dir / "alcaraz-by-season.svg": build_by_season_svg(v5),
        out_dir / "alcaraz-landscape.svg": build_landscape_svg(root, ladder, b26),
        out_dir / "alcaraz-2026.svg": build_2026_svg(b26),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Repository root directory (default: current working directory).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify committed SVGs match generated output without writing.",
    )
    args = parser.parse_args(argv)
    rendered = render_all(args.root)

    if args.check:
        stale = [
            path
            for path, expected in rendered.items()
            if not path.is_file() or path.read_text(encoding="utf-8") != expected
        ]
        if stale:
            for path in stale:
                print(f"STALE: {path}", file=sys.stderr)
            print("Run `make results-figure` to regenerate README SVGs.", file=sys.stderr)
            return 1
        print(f"OK: {len(rendered)} README SVGs match committed JSONs.")
        return 0

    for path, content in rendered.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(f"Wrote {path} ({len(content):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
