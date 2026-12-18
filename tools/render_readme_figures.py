#!/usr/bin/env python3
"""Render the four README SVG figures directly from committed JSON files (stdlib only).

Usage:
    python3 tools/render_readme_figures.py          # write SVGs to docs/assets/
    python3 tools/render_readme_figures.py --check  # exit 1 if any SVG is stale

Outputs (840 px wide, light editorial palette matched to the Alcaraz explainer film):
- ``docs/assets/alcaraz-2026-slams.svg``: frozen 2026 Grand Slams scorecard (4 of 4 finals called).
- ``docs/assets/alcaraz-climb.svg``: vertical descending waterfall from Elo to Pinnacle.
- ``docs/assets/alcaraz-models.svg``: unified paired as-released + screened public-model comparison.
- ``docs/assets/alcaraz-2026.svg``: frozen retrospective 2026 ATP log loss by tranche.
"""

from __future__ import annotations

import argparse
import json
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

BLUE = "#2559a2"
BLUE_MID = "#5c84bc"
BLUE_LIGHT = "#92aace"
BLUE_PALE = "#ccd8ea"

AMBER = "#c7821d"
AMBER_TEXT = "#9b610c"
AMBER_SOFT = "#f5e8d4"
AMBER_BAND = "#f8efe2"  # AMBER_SOFT blended over BG at ~0.68 (matches .halo-b)

FONT = "'Helvetica Neue', -apple-system, BlinkMacSystemFont, system-ui, Arial, sans-serif"

BASELINE_NAMES = {
    "fivethirtyeight_surface": "FiveThirtyEight surface Elo",
    "k32_pooled": "pooled K=32",
    "kovalchik_overall_major": "Kovalchik Elo",
    "rank_logistic": "ranking logistic",
    "welo": "WElo",
}

SCREENED_SHORT_LABELS = {
    "danield0304": "DanielD0304 LGBM (20\u201326)",
    "francoisguan": "francoisguan LR (23\u201324)",
    "volodymyr4k_xgb": "Volodymyr4K XGB (21\u201326)",
    "volodymyr4k_elo": "Volodymyr4K Elo (10\u201326)",
    "nickdatak": "nickdatak XGB (23+)",
    "clegg_cartlidge_men": "Clegg & Cartlidge GNN",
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
    span = str(years[0]) if len(years) == 1 else f"{str(years[0])[2:]}\u2013{str(years[-1])[2:]}"
    lo, hi = (float(x) for x in brief["interval_95_block8"]["log_loss"])
    return {
        "name": name,
        "meta": f"{int(brief['n']):,} · {span}",
        "d": float(brief["difference"]["log_loss"]),
        "lo": lo,
        "hi": hi,
        "ci_text": f"[{_fmt_signed(lo, 4)}, {_fmt_signed(hi, 4)}]",
    }


def _load_paired_as_released(v5: dict[str, Any]) -> list[dict[str, Any]]:
    baselines = v5["baselines"]["current"]
    closest = max(baselines, key=lambda name: float(baselines[name]["difference"]["log_loss"]))
    display = BASELINE_NAMES.get(closest, closest)
    ui = v5["uts_ingram_derived"]
    uts_d = float(ui["current_minus_uts"])
    uts_b = float(ui["current_minus_uts_bound"])
    ing_d = float(ui["current_minus_ingram"])
    ing_b = float(ui["current_minus_ingram_bound"])
    ui_meta = f"{int(ui['rows']):,} · 24\u201325"

    rows = [
        _brief_row("tennis_elo stack (leak fixed)", v5["stack"]["current"]),
        _brief_row(
            "BuildOak XGBoost (as released)", v5["buildoak_released"]["current"]["y2017_2025"]
        ),
        _brief_row(
            "tennis-ai CatBoost (as shipped)", v5["shipped_catboost_2025"]["current"]["checkpoint"]
        ),
        _brief_row(f"Closest Elo ({display})", baselines[closest]),
        {
            "name": "Ultimate Tennis Stats (derived)",
            "meta": ui_meta,
            "d": uts_d,
            "lo": uts_d - uts_b,
            "hi": uts_d + uts_b,
            "ci_text": f"(\u00b1{uts_b:.4f})",
        },
        {
            "name": "Ingram Bayesian point (derived)",
            "meta": ui_meta,
            "d": ing_d,
            "lo": ing_d - ing_b,
            "hi": ing_d + ing_b,
            "ci_text": f"(\u00b1{ing_b:.4f})",
        },
    ]
    rows.sort(key=lambda r: float(r["d"]), reverse=True)
    return rows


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


def _check(x: float, y: float, *, stroke: str = AMBER, width: float = 1.8) -> str:
    """Minimal editorial vector checkmark aligned to text baseline y."""
    return (
        f'  <path d="M {x:.1f} {y - 3.6:.1f} L {x + 3.0:.1f} {y - 0.6:.1f} '
        f'L {x + 8.6:.1f} {y - 7.0:.1f}" fill="none" stroke="{stroke}" '
        f'stroke-width="{width:g}" stroke-linecap="round" stroke-linejoin="round"/>'
    )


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


# ---------------------------------------------------------------------------
# 1. Hero #1: Frozen 2026 Grand Slams (4 of 4 finals called)
# ---------------------------------------------------------------------------


def build_2026_slams_svg(gs26: dict[str, Any]) -> str:
    overall = gs26["overall_4_slams"]
    priced = gs26["priced_3_slams"]
    slams = gs26["slams"]
    n_fin = int(overall["n_finals"])
    fin_called = int(overall["finals_called_v5_optc"])
    tot_hits = int(overall["v5_optc"]["correct"])
    tot_n = int(overall["n_completed"])
    tot_pct = float(overall["v5_optc"]["accuracy_pct"])

    pr_n = int(priced["n_completed"])
    pr_v5_hits = int(priced["v5_optc"]["correct"])
    pr_v5_pct = float(priced["v5_optc"]["accuracy_pct"])
    pr_bf_hits = int(priced["betfair_close"]["correct"])
    pr_bf_pct = float(priced["betfair_close"]["accuracy_pct"])
    pr_delta = int(priced["v5_optc_minus_betfair"]["matches_delta"])
    ci_lo, ci_hi = (float(x) for x in priced["v5_optc_minus_betfair"]["accuracy_ci95_pp"])
    pr_fin_bf = int(priced["finals_called_betfair"])

    rows: list[dict[str, Any]] = []
    for s in slams:
        n_s = int(s["n_completed"])
        v5_s = s["v5_optc"]
        bf_s = s["betfair_close"]
        fin = s["final"]
        rows.append(
            {
                "title": str(s["name"]),
                "meta": f"{s['surface']} · {n_s} matches",
                "v5": float(v5_s["accuracy_pct"]),
                "v5_sub": f"{int(v5_s['correct'])}/{n_s}",
                "bf": float(bf_s["accuracy_pct"]) if bf_s is not None else None,
                "bf_sub": f"{int(bf_s['correct'])}/{int(bf_s['n'])}"
                if bf_s is not None
                else "unpriced",
                "final_winner": str(fin["winner_short"]),
                "final_prob": f"{round(float(fin['v5_optc_winner_prob']) * 100):.0f}%",
                "final_sub": f"d. {fin['loser_short']}",
                "called": bool(fin["v5_optc_called"]),
                "is_summary": False,
            }
        )
    rows.append(
        {
            "title": f"All {n_fin} Slams",
            "meta": f"{tot_n} completed · {pr_n} priced",
            "v5": tot_pct,
            "v5_sub": f"{tot_hits}/{tot_n}",
            "bf": None,  # Don't plot 360-match Betfair bar on 485-match axis
            "bf_text": f"{pr_bf_pct:.1f}%*",
            "bf_sub": f"{pr_bf_hits}/{pr_n}",
            "final_winner": f"{fin_called} of {n_fin} correct",
            "final_prob": "",
            "final_sub": f"pre-match · Betfair {pr_fin_bf}/{len(priced['slams_included'])} priced",
            "called": fin_called == n_fin,
            "is_summary": True,
        }
    )

    hdr, y0 = _header(
        f"2026 Grand Slams: {fin_called} of {n_fin} finals called",
        f"{tot_hits} of {tot_n} completed matches picked ({tot_pct:.1f}%) · frozen pre-2026 weights · zero betting odds",
        "higher is better \u2192",
    )
    y_leg = y0 + 10
    y_head = y_leg + 28
    top_y = y_head + 10
    row_h = 46.0
    bot_y = top_y + len(rows) * row_h
    y_note = bot_y + 42
    height = int(y_note + 32)

    out = _svg_open(
        height,
        f"2026 Grand Slams: Alcaraz 5.0 called {fin_called} of {n_fin} finals pre-match and picked {tot_hits} of {tot_n} matches ({tot_pct:.1f}%) on pre-2026 weights",
    )
    out.extend(hdr)

    lx = PAD
    out.append(_circle(lx + 4, y_leg - 3, 4.5, fill=AMBER))
    out.append(_text(lx + 13, y_leg, "Alcaraz 5.0 (Opt C)", size=11, fill=INK2))
    lx += 128
    out.append(_rect(lx + 3, y_leg - 10, 2.5, 13, fill=INK))
    out.append(_text(lx + 12, y_leg, "Betfair close", size=11, fill=INK2))

    pl = PAD + 168
    pr = PAD + 440
    pw = pr - pl
    xmin, xmax = 67.5, 81.5

    def sx(val: float) -> float:
        return pl + (val - xmin) / (xmax - xmin) * pw

    x_v5 = 532.0
    x_bf = 598.0
    x_fin = 630.0
    out.append(_text(x_v5, y_head, "V5", size=10.5, fill=INK3, anchor="end"))
    out.append(_text(x_bf, y_head, "Betfair", size=10.5, fill=INK3, anchor="end"))
    out.append(_text(x_fin, y_head, "Final winner", size=10.5, fill=INK3))
    out.append(_text(WIDTH - PAD, y_head, "V5 prob", size=10.5, fill=INK3, anchor="end"))
    out.append(_line(PAD, y_head + 7, WIDTH - PAD, y_head + 7, stroke=RULE, width=1.0))

    for tk in (68, 72, 76, 80):
        out.append(_line(sx(tk), top_y - 2, sx(tk), bot_y, stroke=RULE_SOFT, width=0.9))

    for i, r in enumerate(rows):
        cy = top_y + i * row_h + row_h / 2.0 + 1
        is_sum = bool(r["is_summary"])
        if is_sum:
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
                PAD,
                cy - 2,
                str(r["title"]),
                size=12,
                weight="500" if is_sum else "400",
                fill=INK,
            )
        )
        out.append(_text(PAD, cy + 12, str(r["meta"]), size=10.5, fill=INK3, cls="t n"))

        x_m = sx(float(r["v5"]))
        out.append(_line(pl, cy, x_m, cy, stroke=RULE_SOFT, width=2.0))

        bf_val = r["bf"]
        if bf_val is not None:
            xb = sx(float(bf_val))
            if abs(x_m - xb) > 1.0:
                out.append(_line(xb, cy, x_m, cy, stroke=AMBER_SOFT, width=5.5))
                out.append(_line(xb, cy, x_m, cy, stroke=AMBER, width=1.6, opacity=0.75))
            out.append(_rect(xb - 1.5, cy - 9, 3.0, 18, fill=INK))

        out.append(_circle(x_m, cy, 4.8, fill=AMBER, stroke=BG, stroke_width=1.1))

        out.append(
            _text(
                x_v5,
                cy - 2,
                f"{float(r['v5']):.1f}%",
                size=12,
                weight="500",
                fill=AMBER_TEXT if is_sum else INK,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(x_v5, cy + 12, str(r["v5_sub"]), size=10.2, fill=INK3, anchor="end", cls="t n")
        )

        bf_str = (
            str(r["bf_text"])
            if "bf_text" in r
            else (f"{float(bf_val):.1f}%" if bf_val is not None else "\u2014")
        )
        out.append(
            _text(
                x_bf,
                cy - 2,
                bf_str,
                size=11.5,
                fill=INK if bf_val is not None else INK3,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(x_bf, cy + 12, str(r["bf_sub"]), size=10.2, fill=INK3, anchor="end", cls="t n")
        )

        if r["called"]:
            out.append(_check(x_fin, cy - 2, stroke=AMBER, width=1.8))
        out.append(
            _text(
                x_fin + 14,
                cy - 2,
                str(r["final_winner"]),
                size=11.8,
                weight="500",
                fill=AMBER_TEXT if is_sum else INK,
            )
        )
        if r["final_prob"]:
            out.append(
                _text(
                    WIDTH - PAD,
                    cy - 2,
                    str(r["final_prob"]),
                    size=11.8,
                    weight="500",
                    fill=AMBER_TEXT,
                    anchor="end",
                    cls="t n",
                )
            )
        out.append(_text(x_fin + 14, cy + 12, str(r["final_sub"]), size=10.2, fill=INK3))

    for tk in (68, 72, 76, 80):
        out.append(
            _text(sx(tk), bot_y + 18, f"{tk}%", size=10.5, fill=INK3, anchor="middle", cls="t n")
        )

    sign_d = "+" if pr_delta >= 0 else MINUS
    out.append(
        _text(
            PAD,
            y_note,
            f"*{len(priced['slams_included'])} priced Slams (n = {pr_n}): Alcaraz 5.0 {pr_v5_pct:.1f}% "
            f"({pr_v5_hits}/{pr_n}) vs Betfair {pr_bf_pct:.1f}% ({pr_bf_hits}/{pr_n}); "
            f"{sign_d}{abs(pr_delta)} matches, 95% CI [{_fmt_signed(ci_lo, 1)}, {_fmt_signed(ci_hi, 1)} pp].",
            size=10.5,
            fill=INK2,
            cls="t n",
        )
    )
    out.append(
        _text(
            PAD,
            y_note + 16,
            "US Open closing odds unavailable locally. Finals are pre-match calls once finalists were known. Over 2017\u20132025 (21,361 matches), Pinnacle leads.",
            size=10.2,
            fill=INK3,
        )
    )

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
        f"Match-weighted log loss across {n:,} ATP matches, {years[0]}\u2013{years[-1]}",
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
    out.append(_text(pl - 8, pt - 10, "Log loss \u2193", size=10.5, fill=INK3, anchor="end"))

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
# 3. Unified public-model comparison (paired as released + screened market gaps)
# ---------------------------------------------------------------------------


def build_models_svg(
    root: Path,
    v5: dict[str, Any],
    ladder: list[tuple[str, float]],
    b26: dict[str, Any],
) -> str:
    sc = _load(root, "docs/benchmarks/screened_models_2026_12.json")
    bo25 = _load(root, "docs/benchmarks/buildoak_2017_2025.json")
    bo24 = _load(root, "docs/benchmarks/buildoak_2017_2024.json")

    paired = _load_paired_as_released(v5)

    # Audit disposition counts from screening ledger (29 distinct repos/papers)
    paired_repos = {x["repo"] for x in sc["paired_retested_repos"]}
    prior_ta = sum(1 for x in sc["prior_lab_paired_v1_era"] if x["id"] != "buhamra_groll_clean")
    screened_gap_repos = {x["repo"] for x in sc["screened_stats_only_with_market_gap"]}
    n_noref = len({x["repo"] for x in sc["screened_stats_only_no_market_ref"]})
    n_paired = len(paired_repos) + prior_ta
    n_screened_clean = len(screened_gap_repos) + n_noref
    n_tier_mix = 1
    n_leaks = len({x["repo"] for x in sc["excluded_leaks"]})
    n_odds = len({x["repo"] for x in sc["excluded_odds_or_offscope"]})
    total = n_paired + n_screened_clean + n_tier_mix + n_leaks + n_odds
    _require(total == 29, f"expected 29 distinct audited repos, got {total}")

    # Advaygupta tier-mix summary for footer
    adv_strata = {s["code"]: s for s in sc["advaygupta_tier_mix"]["strata"]}
    adv_itf_pct = float(adv_strata["25"]["share_pct"]) + float(adv_strata["15"]["share_pct"])
    adv_atp_ll = float(adv_strata["A+M+G+F"]["log_loss"])

    # Band B: Gap to closing market (log loss & Brier side-by-side)
    t1_bf = b26["tranche_1_jan_jun"]["cohorts"]["priced_betfair_exchange"]["models"]
    alc_optc_ll_gap = ladder[9][1] - ladder[10][1]
    alc_t1_d2_ll_gap = float(t1_bf["v5_d2"]["ll"]) - float(t1_bf["market"]["ll"])
    alc_t1_d2_brier_gap = float(t1_bf["v5_d2"]["brier"]) - float(t1_bf["market"]["brier"])

    pin25 = bo25["reference_lines"]["arm1_minus_pinnacle_normalised"]["right_match_weighted"]
    pin25_n = int(bo25["reference_lines"]["arm1_minus_pinnacle_normalised"]["n"])
    pin24_ll = float(
        bo24["reference_lines"]["arm1_minus_pinnacle_normalised"]["right_match_weighted"][
            "log_loss"
        ]
    )
    bo_rel = v5["buildoak_released"]["current"]["y2017_2025"]
    bo_rel_n = int(bo_rel["n"])
    bo_rel_ll_gap = float(bo_rel["right_scores"]["log_loss"]) - float(pin25["log_loss"])
    bo_rel_br = float(bo_rel["right_scores"]["brier"])
    pin25_br = float(pin25["brier"])
    bo_rel_br_gap = bo_rel_br - pin25_br

    tai_wf_ll_gap = (
        float(v5["catboost_walk_forward"]["current"]["right_scores"]["log_loss"]) - pin24_ll
    )

    ll_rows: list[tuple[str, float, str]] = [
        ("Alcaraz 5.0 · Opt C (17\u201325 Pin.)", alc_optc_ll_gap, "alc"),
        (f"Alcaraz 5.0 · D{MINUS}2 (26 T1 BF)", alc_t1_d2_ll_gap, "alc"),
        ("BuildOak (as released, 17\u201325)", bo_rel_ll_gap, "pair"),
        ("tennis-ai (walk-forward, 17\u201324)", tai_wf_ll_gap, "pair"),
    ]
    brier_rows: list[tuple[str, float, str]] = [
        (f"Alcaraz 5.0 · D{MINUS}2 (26 T1 BF)", alc_t1_d2_brier_gap, "alc"),
        ("BuildOak (as released, 17\u201325)*", bo_rel_br_gap, "pair"),
    ]
    for item in sc["screened_stats_only_with_market_gap"]:
        short = SCREENED_SHORT_LABELS.get(str(item["id"]), str(item["label"]))
        if item["gap_log_loss"] is not None:
            ll_rows.append((short, float(item["gap_log_loss"]), "scr"))
        if item["gap_brier"] is not None:
            brier_rows.append((short, float(item["gap_brier"]), "scr"))

    ll_rows.sort(key=lambda row: (row[2] != "alc", row[1]))
    brier_rows.sort(key=lambda row: (row[2] != "alc", row[1]))

    inner = WIDTH - 2 * PAD
    hdr, y0 = _header(
        "Public models tested and screened",
        "Paired head-to-head runs on identical matches (top) kept separate from unaligned market gaps (bottom)",
        f"{total} audited · Dec 2026",
    )

    ya = y0 + 6
    y_head_a = ya + 40
    top_a = y_head_a + 10
    rh_a = 33.0
    bot_a = top_a + len(paired) * rh_a

    yb = bot_a + 32
    ys = yb + 44
    rh_b = 22.0
    bot_b = ys + 8 + max(len(ll_rows), len(brier_rows)) * rh_b

    yf = bot_b + 24
    height = int(yf + 54)

    out = _svg_open(
        height,
        f"Comparison of Alcaraz 5.0 against {total} public ATP tennis models (paired as-released runs and screened market gaps)",
    )
    out.extend(hdr)

    # Band A: Paired head-to-head forest plot
    out.append(_line(PAD, ya, WIDTH - PAD, ya, stroke=RULE, width=1.0))
    out.append(
        _text(
            PAD,
            ya + 21,
            "Paired head-to-head on identical matches (as released)",
            size=13,
            weight="500",
            fill=INK,
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            ya + 21,
            "Alcaraz 5.0 minus rival log loss · 95% 8-wk block CI",
            size=11,
            fill=INK3,
            anchor="end",
        )
    )

    pl_a = PAD + 224
    pr_a = WIDTH - PAD - 216
    pw_a = pr_a - pl_a
    xmin_a, xmax_a = -0.068, 0.002

    def sx_a(val: float) -> float:
        return pl_a + (val - xmin_a) / (xmax_a - xmin_a) * pw_a

    zx = sx_a(0.0)
    x_diff = WIDTH - PAD - 122
    x_ci = WIDTH - PAD

    out.append(_text(pl_a, y_head_a, "\u2190 Alcaraz 5.0 ahead", size=10.5, fill=INK2))
    out.append(_text(zx, y_head_a, "Tie", size=10.5, fill=INK, anchor="middle"))
    out.append(_text(x_diff, y_head_a, "Diff", size=10.5, fill=INK3, anchor="end"))
    out.append(_text(x_ci, y_head_a, "95% CI", size=10.5, fill=INK3, anchor="end"))
    out.append(_line(PAD, y_head_a + 7, WIDTH - PAD, y_head_a + 7, stroke=RULE, width=1.0))

    for tk in (-0.06, -0.04, -0.02):
        out.append(_line(sx_a(tk), top_a - 2, sx_a(tk), bot_a, stroke=RULE_SOFT, width=0.9))
    out.append(_line(zx, top_a - 2, zx, bot_a, stroke=INK, width=1.1, opacity=0.75))

    for i, row in enumerate(paired):
        cy = top_a + i * rh_a + rh_a / 2.0
        out.append(_text(PAD, cy - 1, str(row["name"]), size=11.5, weight="400", fill=INK))
        out.append(_text(PAD, cy + 11.5, str(row["meta"]), size=10.2, fill=INK3, cls="t n"))

        x_lo, x_hi, x_d = sx_a(float(row["lo"])), sx_a(float(row["hi"])), sx_a(float(row["d"]))
        out.append(_line(x_lo, cy, x_hi, cy, stroke=BLUE, width=1.8))
        out.append(_line(x_lo, cy - 3.6, x_lo, cy + 3.6, stroke=BLUE, width=1.4))
        out.append(_line(x_hi, cy - 3.6, x_hi, cy + 3.6, stroke=BLUE, width=1.4))
        out.append(_circle(x_d, cy, 3.9, fill=BLUE, stroke=BG, stroke_width=1.1))

        out.append(
            _text(
                x_diff,
                cy + 3.5,
                _fmt_signed(float(row["d"]), 4),
                size=11.5,
                weight="500" if i < 3 else "400",
                fill=INK,
                anchor="end",
                cls="t n",
            )
        )
        out.append(
            _text(
                x_ci, cy + 3.5, str(row["ci_text"]), size=10.2, fill=INK3, anchor="end", cls="t n"
            )
        )

        if i < len(paired) - 1:
            out.append(
                _line(
                    PAD,
                    cy + rh_a / 2.0,
                    WIDTH - PAD,
                    cy + rh_a / 2.0,
                    stroke=RULE_SOFT,
                    width=0.8,
                )
            )

    for tk in (-0.06, -0.04, -0.02, 0.0):
        lbl = "0" if tk == 0 else f"{MINUS}{abs(tk):.2f}"
        out.append(
            _text(
                sx_a(tk),
                bot_a + 16,
                lbl,
                size=10.2,
                fill=INK if tk == 0 else INK3,
                anchor="middle",
                cls="t n",
            )
        )

    # Band B: Gap to closing market (LL & Brier side-by-side)
    out.append(_line(PAD, yb, WIDTH - PAD, yb, stroke=RULE, width=1.0))
    out.append(
        _text(
            PAD,
            yb + 21,
            "Gap to closing market (unaligned windows)",
            size=13,
            weight="500",
            fill=INK,
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            yb + 21,
            "Shorter = closer to market close",
            size=11,
            fill=INK3,
            anchor="end",
        )
    )

    gutter = 40.0
    cw_half = (inner - gutter) / 2.0

    for side, (sub_t, unit_note, rows_b, vmax_b, x_off) in enumerate(
        (
            ("Log-loss gap", "natural-log units", ll_rows, 0.035, PAD),
            ("Brier gap", "~2.5\u00d7 smaller units", brier_rows, 0.019, PAD + cw_half + gutter),
        )
    ):
        out.append(_text(x_off, ys, sub_t, size=11.5, weight="500", fill=INK2))
        out.append(_text(x_off + cw_half, ys, unit_note, size=10.2, fill=INK3, anchor="end"))
        lbl_w = 180.0
        bx0 = x_off + lbl_w
        bw = cw_half - lbl_w - 50.0
        y0_b = ys + 8
        out.append(_text(bx0, ys, "0", size=10, fill=INK, anchor="middle", cls="t n"))
        out.append(
            _line(
                bx0,
                y0_b,
                bx0,
                y0_b + len(rows_b) * rh_b + 2,
                stroke=INK,
                width=1.0,
                opacity=0.75,
            )
        )
        for i, (nm, gv, kind) in enumerate(rows_b):
            ry = y0_b + i * rh_b + rh_b / 2.0
            gx = bx0 + (gv / vmax_b) * bw
            is_alc = kind == "alc"
            is_pair = kind == "pair"
            c_dot = AMBER if is_alc else (BLUE if is_pair else BLUE_LIGHT)
            c_line = AMBER if is_alc else (BLUE_MID if is_pair else BLUE_PALE)
            c_val = AMBER_TEXT if is_alc else (INK if is_pair else INK2)
            out.append(
                _text(
                    x_off,
                    ry + 3.5,
                    nm,
                    size=10.5,
                    weight="500" if is_alc else "400",
                    fill=INK if (is_alc or is_pair) else INK2,
                )
            )
            out.append(_line(bx0, ry, gx, ry, stroke=c_line, width=2.0))
            out.append(
                _circle(gx, ry, 4.1 if is_alc else 3.5, fill=c_dot, stroke=BG, stroke_width=0.9)
            )
            out.append(
                _text(
                    x_off + cw_half,
                    ry + 3.5,
                    f"+{gv:.4f}",
                    size=10.8,
                    weight="500" if is_alc else "400",
                    fill=c_val,
                    anchor="end",
                    cls="t n",
                )
            )
        if side == 0:
            ly = y0_b + len(rows_b) * rh_b + 19
            out.append(_circle(x_off + 4, ly - 3.5, 3.6, fill=AMBER))
            out.append(_text(x_off + 12, ly, "Alcaraz 5.0", size=10.2, fill=INK2))
            out.append(_circle(x_off + 80, ly - 3.5, 3.6, fill=BLUE))
            out.append(_text(x_off + 88, ly, "Paired rival", size=10.2, fill=INK2))
            out.append(_circle(x_off + 158, ly - 3.5, 3.6, fill=BLUE_LIGHT))
            out.append(_text(x_off + 166, ly, "Screened (self-reported)", size=10.2, fill=INK2))

    out.append(
        _line(
            PAD + cw_half + gutter / 2.0,
            ys - 6,
            PAD + cw_half + gutter / 2.0,
            bot_b + 2,
            stroke=RULE_SOFT,
            width=1.0,
        )
    )

    # Editorial footer directly on pure white
    out.append(_line(PAD, yf, WIDTH - PAD, yf, stroke=RULE, width=1.0))
    out.append(
        _text(
            PAD,
            yf + 20,
            f"{total} models audited: {n_paired} paired · {n_screened_clean} screened · "
            f"{n_tier_mix} tier-mix (Advaygupta: {adv_itf_pct:.0f}% ITF Futures, {adv_atp_ll:.4f} ATP) · "
            f"{n_leaks} leaks excluded · {n_odds} odds/non-ATP.",
            size=10.4,
            fill=INK2,
        )
    )
    out.append(
        _text(
            PAD,
            yf + 36,
            f"*BuildOak Brier (+{bo_rel_br_gap:.4f}) compares released BuildOak ({bo_rel_br:.4f}, n = {bo_rel_n:,}) "
            f"to Pinnacle ({pin25_br:.4f}, n = {pin25_n:,}). Full audit: docs/BENCHMARK_SCREENING.md.",
            size=10.0,
            fill=INK3,
        )
    )

    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


# ---------------------------------------------------------------------------
# 4. Frozen 2026 retrospective test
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
            "title": "Tranche 1 · Jan\u2013Jun",
            "meta": f"{int(t1['n']):,} · Betfair priced",
            "d2": float(t1_m["v5_d2"]["ll"]),
            "optc": float(t1_m["v5_optc"]["ll"]),
            "k25": float(t1_m["k25_bo"]["ll"]),
            "elo": float(t1_m["elo"]["ll"]),
            "mkt": float(t1_m["market"]["ll"]),
            "note": f"{t1_closed:.1f}% closed",
        },
        {
            "title": "Tranche 2A · Jun\u2013Aug",
            "meta": f"{int(t2a['n']):,} · Betfair · 8-wk grass",
            "d2": float(t2a["models"]["v5_d2"]["ll"]),
            "optc": float(t2a["models"]["v5_optc"]["ll"]),
            "k25": float(t2a["models"]["k25_bo"]["ll"]),
            "elo": float(t2a["models"]["elo"]["ll"]),
            "mkt": float(t2a["models"]["market"]["ll"]),
            "note": "8-wk grass swing (noise)",
        },
        {
            "title": "Tranche 2B · Aug\u2013Nov",
            "meta": f"{int(t2b['n']):,} · unpriced",
            "d2": float(t2b["models"]["v5_d2"]["ll"]),
            "optc": float(t2b["models"]["v5_optc"]["ll"]),
            "k25": float(t2b["models"]["k25_bo"]["ll"]),
            "elo": float(t2b["models"]["elo"]["ll"]),
            "mkt": None,
            "note": f"{_fmt_signed(float(t2b['models']['v5_d2']['ll']) - float(t2b['models']['elo']['ll']), 4)} vs Elo",
        },
        {
            "title": "Full year · Jan\u2013Nov",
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
        "\u2190 lower is better",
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
                f"{float(mkt):.4f}" if mkt is not None else "\u2014",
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
    gs26 = _load(root, "docs/benchmarks/grand_slams_2026_v5.json")
    ladder, ladder_n, ladder_years = _load_ladder(root, v5)
    out_dir = root / "docs/assets"
    return {
        out_dir / "alcaraz-2026-slams.svg": build_2026_slams_svg(gs26),
        out_dir / "alcaraz-climb.svg": build_climb_svg(ladder, ladder_n, ladder_years),
        out_dir / "alcaraz-models.svg": build_models_svg(root, v5, ladder, b26),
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
