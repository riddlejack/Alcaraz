"""Render editorial README SVG figures directly from committed JSON artifacts.

Every plotted number is read from a committed JSON file; nothing is typed by hand.
Figures are emitted as self-contained SVG using only the Python standard library,
matching the warm-paper editorial design system of ``tools/render_results_figure.py``
(crisp on both GitHub light and dark backgrounds):

    python3 tools/render_readme_figures.py          # write SVGs to docs/assets/
    python3 tools/render_readme_figures.py --check  # exit 1 if any SVG is stale

Outputs:
- ``docs/assets/alcaraz-demo-card.svg``: synthetic ``--demo`` match card (from
  ``data/sample_v5/demo_prediction_ab.json``).
- ``docs/assets/alcaraz-landscape.svg``: full public-model screening landscape
  (from ``docs/benchmarks/screened_models_2026_12.json``, ``v5_2017_2025.json``,
  and ``blind_2026_v5.json``).
- ``docs/assets/alcaraz-2026.svg``: frozen one-shot 2026 out-of-time log loss
  by tranche (from ``docs/benchmarks/blind_2026_v5.json`` and ``blind_2026.json``).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

WIDTH = 880
PAD = 36

# Shared editorial tokens (matched to tools/render_results_figure.py).
SURFACE = "#fcfcfb"
SURFACE_ALT = "#f5f4ef"
SURFACE_ROW = "#f7f6f2"
CARD_BORDER = "#e5e3dc"
DIVIDER = "#eae8e1"
INK1 = "#141413"
INK2 = "#4f4e4a"
INK3 = "#7d7b74"
GRID = "#ebe9e3"
TRACK = "#eceae3"
ZERO = "#8f8d86"
BLUE = "#2563eb"
BLUE_DARK = "#1d4ed8"
BLUE_MID = "#3b82f6"
BLUE_SOFT = "#eff5ff"
BLUE_BORDER = "#c7dcfe"
CORAL = "#dc5b32"
CORAL_DARK = "#b84420"
CORAL_SOFT = "#fdf3ef"
CORAL_BORDER = "#f3cfc2"
AMBER = "#d97706"
SLATE = "#64748b"
SLATE_LIGHT = "#94a3b8"
TEAL = "#0f766e"
NEUTRAL = "#8e8c85"
NEUTRAL_BAR = "#b8b5ac"

FONT_SANS = '"Helvetica Neue", Helvetica, Arial, sans-serif'
MINUS = "\u2212"


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt_signed(value: float, digits: int = 4) -> str:
    formatted = f"{abs(value):.{digits}f}"
    if float(formatted) == 0.0:
        return f"+{formatted}" if value >= 0 else f"{MINUS}{formatted}"
    return f"+{formatted}" if value > 0 else f"{MINUS}{formatted}"


def _fmt_american(text: str) -> str:
    return text.replace("-", MINUS)


def _svg_open(width: int, height: int, title: str, extra_defs: str = "") -> list[str]:
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{escape(title)}">',
        f"  <title>{escape(title)}</title>",
        "  <style>",
        f"    text {{ font-family: {FONT_SANS}; }}",
        "    .num { font-variant-numeric: tabular-nums; }",
        f"    .halo {{ paint-order: stroke; stroke: {SURFACE}; stroke-width: 4px; "
        "stroke-linejoin: round; }",
        "  </style>",
    ]
    if extra_defs:
        out.append(f"  <defs>{extra_defs}</defs>")
    out.append(
        f'  <rect x="0.75" y="0.75" width="{width - 1.5:.2f}" height="{height - 1.5:.2f}" '
        f'rx="12" fill="{SURFACE}" stroke="{CARD_BORDER}" stroke-width="1.25"/>'
    )
    return out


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
    clip_path: str | None = None,
) -> str:
    attrs = [
        f'x="{x:.2f}"',
        f'y="{y:.2f}"',
        f'width="{max(0.0, w):.2f}"',
        f'height="{max(0.0, h):.2f}"',
        f'fill="{fill}"',
    ]
    if rx > 0:
        attrs.append(f'rx="{rx:g}"')
    if stroke:
        attrs.append(f'stroke="{stroke}"')
        attrs.append(f'stroke-width="{stroke_width:g}"')
    if opacity is not None:
        attrs.append(f'fill-opacity="{opacity:g}"')
    if clip_path:
        attrs.append(f'clip-path="url(#{clip_path})"')
    return f"  <rect {' '.join(attrs)}/>"


def _circle(
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str,
    stroke: str = SURFACE,
    stroke_width: float = 1.75,
) -> str:
    return (
        f'  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:g}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:g}"/>'
    )


def _diamond(
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str,
    stroke: str = SURFACE,
    stroke_width: float = 1.75,
) -> str:
    pts = f"{cx:.2f},{cy - r:.2f} {cx + r:.2f},{cy:.2f} {cx:.2f},{cy + r:.2f} {cx - r:.2f},{cy:.2f}"
    return (
        f'  <polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
        f'stroke-width="{stroke_width:g}"/>'
    )


def _pill(
    x: float,
    y: float,
    w: float,
    h: float,
    label: str,
    *,
    bg: str,
    fg: str,
    border: str | None = None,
    size: float = 9.5,
    weight: str = "700",
    letter_spacing: str | None = "0.06em",
) -> list[str]:
    return [
        _rect(x, y, w, h, fill=bg, rx=h / 2, stroke=border, stroke_width=1.0),
        _text(
            x + w / 2,
            y + h / 2 + 0.5,
            label,
            size=size,
            weight=weight,
            fill=fg,
            anchor="middle",
            baseline="central",
            letter_spacing=letter_spacing,
        ),
    ]


def build_demo_card_svg(root: Path) -> str:
    """Render the synthetic ``--demo`` match card SVG."""
    demo = _load(root / "data/sample_v5/demo_prediction_ab.json")
    haz = _load(root / "docs/benchmarks/v5_hazard_2022_2025.json")
    real_tour_ret_pct = float(haz["oos_2022_2025_match_level"]["tour"]["match_rate_pct"])

    pa = demo["player_a"]
    pb = demo["player_b"]
    ml = demo["moneyline"]
    props = demo["props_bo3"]
    cr = demo["completion_risk"]
    drivers = demo["top_drivers"]

    p_a = float(ml["p_a"])
    p_b = float(ml["p_b"])
    bar_x = PAD
    bar_y = 140
    bar_w = WIDTH - 2 * PAD
    bar_h = 18

    height = 556
    defs = (
        '<clipPath id="card-hdr-clip">'
        f'<rect x="1.5" y="1.5" width="{WIDTH - 3}" height="52" rx="11"/>'
        "</clipPath>"
        '<clipPath id="ml-bar-clip">'
        f'<rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="9"/>'
        "</clipPath>"
        '<clipPath id="risk-bar-clip">'
        f'<rect x="{PAD}" y="468" width="{WIDTH - 2 * PAD}" height="14" rx="7"/>'
        "</clipPath>"
    )
    title = (
        f"Alcaraz 5.0 synthetic demo match card: {pa['name']} {p_a * 100:.1f}% "
        f"vs {pb['name']} {p_b * 100:.1f}%"
    )
    out = _svg_open(WIDTH, height, title, extra_defs=defs)

    # Header band
    out.append(_rect(1.5, 1.5, WIDTH - 3, 52, fill=SURFACE_ALT, clip_path="card-hdr-clip"))
    out.append(_rect(1.5, 38, WIDTH - 3, 15.5, fill=SURFACE_ALT))
    out.append(_line(1.5, 53.5, WIDTH - 1.5, 53.5, stroke=DIVIDER, width=1.0))
    out.append(
        _text(
            PAD,
            32,
            "ALCARAZ 5.0  ·  MATCH CARD",
            size=10.5,
            weight="700",
            fill=BLUE_DARK,
            letter_spacing="0.09em",
        )
    )
    out.extend(
        _pill(
            218,
            19,
            148,
            20,
            "DEMO · SYNTHETIC DATA",
            bg=CORAL_SOFT,
            fg=CORAL_DARK,
            border=CORAL_BORDER,
            size=8.8,
        )
    )
    env_label = "Indoor" if demo["indoor"] else "Outdoor"
    meta_right = (
        f"{demo['surface']}  ·  {env_label}  ·  BO{demo['best_of']}  ·  {demo['match_date']}"
    )
    out.append(
        _text(
            WIDTH - PAD,
            32,
            meta_right,
            size=11,
            weight="500",
            fill=INK2,
            anchor="end",
            cls="num",
        )
    )

    # Section 1: Win probability hero
    out.append(
        _text(
            PAD,
            82,
            "WIN PROBABILITY & FAIR ODDS",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    # Player A (left)
    out.append(_text(PAD, 111, pa["name"], size=21, weight="700", fill=INK1))
    out.extend(
        _pill(
            PAD + 90,
            95,
            30,
            18,
            f"#{pa['rank']}",
            bg=BLUE_SOFT,
            fg=BLUE_DARK,
            border=BLUE_BORDER,
            size=9.5,
            letter_spacing="0em",
        )
    )
    out.append(
        _text(
            PAD,
            128,
            f"Fair odds {float(ml['fair_decimal_a']):.2f}  ·  "
            f"{_fmt_american(ml['fair_american_a'])}",
            size=11,
            fill=INK3,
            cls="num",
        )
    )
    out.append(
        _text(
            WIDTH / 2 - 22,
            118,
            f"{p_a * 100:.1f}%",
            size=28,
            weight="700",
            fill=BLUE,
            anchor="end",
            cls="num",
        )
    )
    # Player B (right)
    out.append(
        _text(
            WIDTH / 2 + 22,
            118,
            f"{p_b * 100:.1f}%",
            size=28,
            weight="700",
            fill=SLATE,
            anchor="start",
            cls="num",
        )
    )
    out.append(
        _text(
            WIDTH - PAD - 38,
            111,
            pb["name"],
            size=21,
            weight="700",
            fill=INK1,
            anchor="end",
        )
    )
    out.extend(
        _pill(
            WIDTH - PAD - 30,
            95,
            30,
            18,
            f"#{pb['rank']}",
            bg=SURFACE_ALT,
            fg=INK2,
            border=CARD_BORDER,
            size=9.5,
            letter_spacing="0em",
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            128,
            f"Fair odds {float(ml['fair_decimal_b']):.2f}  ·  "
            f"{_fmt_american(ml['fair_american_b'])}",
            size=11,
            fill=INK3,
            anchor="end",
            cls="num",
        )
    )

    # Split bar with crisp midpoint marker
    split_w = bar_w * p_a
    out.append(_rect(bar_x, bar_y, split_w, bar_h, fill=BLUE, clip_path="ml-bar-clip"))
    out.append(
        _rect(
            bar_x + split_w,
            bar_y,
            bar_w - split_w,
            bar_h,
            fill=SLATE_LIGHT,
            clip_path="ml-bar-clip",
        )
    )
    out.append(
        _line(
            bar_x + split_w,
            bar_y,
            bar_x + split_w,
            bar_y + bar_h,
            stroke=SURFACE,
            width=2.5,
        )
    )
    mid_x = bar_x + bar_w / 2
    out.append(
        _line(mid_x, bar_y - 4, mid_x, bar_y + bar_h + 4, stroke=ZERO, width=1.0, dash="2,2")
    )
    out.append(
        _text(mid_x, bar_y + bar_h + 15, "50%", size=9, fill=INK3, anchor="middle", cls="num")
    )

    # Divider into 2-column section
    out.append(_line(PAD, 186, WIDTH - PAD, 186, stroke=DIVIDER, width=1.0))
    out.append(_line(WIDTH / 2, 202, WIDTH / 2, 396, stroke=DIVIDER, width=1.0))

    # Left column: BO3 props
    lx = PAD
    lw = WIDTH / 2 - PAD - 24
    out.append(
        _text(
            lx,
            212,
            "BO3 PROPS  ·  SEPARATE HEAD",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    # Expected games KPI tile
    out.append(_rect(lx, 224, lw, 46, fill=SURFACE_ALT, rx=8, stroke=CARD_BORDER, stroke_width=1.0))
    out.append(_text(lx + 14, 242, "Expected total games", size=10.5, weight="500", fill=INK2))
    out.append(
        _text(
            lx + 14,
            258,
            f"3-set match probability: {float(props['p_3sets']) * 100:.1f}%",
            size=9.5,
            fill=INK3,
            cls="num",
        )
    )
    out.append(
        _text(
            lx + lw - 14,
            254,
            f"{float(props['e_games']):.1f} games",
            size=19,
            weight="700",
            fill=INK1,
            anchor="end",
            cls="num",
        )
    )

    prop_rows = [
        (
            "Tiebreak in match (≥1 TB)",
            float(props["p_any_tb"]),
            float(props["fair_decimal_any_tb"]),
        ),
        ("Over 21.5 games", float(props["p_over_21_5"]), float(props["fair_decimal_over_21_5"])),
        ("Over 22.5 games", float(props["p_over_22_5"]), float(props["fair_decimal_over_22_5"])),
        ("Over 23.5 games", float(props["p_over_23_5"]), float(props["fair_decimal_over_23_5"])),
    ]
    for idx, (label, prob, dec) in enumerate(prop_rows):
        ry = 288 + idx * 29
        out.append(_text(lx, ry, label, size=10.8, weight="500", fill=INK1))
        out.append(
            _text(
                lx + lw,
                ry,
                f"{prob * 100:.1f}%   ({dec:.2f})",
                size=10.5,
                weight="600",
                fill=INK2,
                anchor="end",
                cls="num",
            )
        )
        out.append(_rect(lx, ry + 6, lw, 7, fill=TRACK, rx=3.5))
        out.append(_rect(lx, ry + 6, lw * prob, 7, fill=BLUE_MID, rx=3.5))

    # Right column: Top drivers diverging chart
    rx = WIDTH / 2 + 24
    rw = WIDTH - PAD - rx
    out.append(
        _text(
            rx,
            212,
            "TOP DRIVERS  ·  LOG-ODDS SHIFT",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    out.append(
        _text(
            rx,
            234,
            "← Favors Player B",
            size=9.5,
            weight="600",
            fill=SLATE,
        )
    )
    out.append(
        _text(
            rx + rw,
            234,
            "Favors Player A →",
            size=9.5,
            weight="600",
            fill=BLUE,
            anchor="end",
        )
    )
    axis_left = rx + 162
    axis_w = 160
    axis_zero = axis_left + axis_w / 2
    max_abs = 0.35
    out.append(_line(axis_zero, 248, axis_zero, 376, stroke=ZERO, width=1.0))
    for tick in (-0.30, 0.0, 0.30):
        tx = axis_zero + (tick / max_abs) * (axis_w / 2)
        if tick != 0.0:
            out.append(_line(tx, 248, tx, 376, stroke=GRID, width=1.0, dash="2,2"))
        tlabel = "0" if tick == 0.0 else _fmt_signed(tick, 1)
        out.append(_text(tx, 389, tlabel, size=9, fill=INK3, anchor="middle", cls="num"))

    for idx, drv in enumerate(drivers):
        dy = 264 + idx * 30
        signed = float(drv["signed_delta_logit_a"])
        favors_a = signed >= 0
        bar_col = BLUE if favors_a else SLATE
        out.append(_text(rx, dy - 1, drv["label"], size=10.8, weight="600", fill=INK1))
        out.append(_text(rx, dy + 11, drv["detail"], size=9.2, fill=INK3))
        bw = min(abs(signed) / max_abs, 1.0) * (axis_w / 2)
        bx = axis_zero if favors_a else axis_zero - bw
        out.append(_rect(bx, dy - 6, bw, 11, fill=bar_col, rx=2.5))
        side_tag = "A" if favors_a else "B"
        out.append(
            _text(
                rx + rw,
                dy + 3,
                f"+{float(drv['delta_logit']):.2f} {side_tag}",
                size=10,
                weight="600",
                fill=bar_col,
                anchor="end",
                cls="num",
            )
        )

    # Section 3: Completion risk (aggregate match-level only)
    out.append(_line(PAD, 412, WIDTH - PAD, 412, stroke=DIVIDER, width=1.0))
    out.append(
        _text(
            PAD,
            436,
            "COMPLETION RISK",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    out.extend(
        _pill(
            PAD + 116,
            423,
            234,
            18,
            "AGGREGATE MATCH-LEVEL ONLY",
            bg=SURFACE_ALT,
            fg=INK2,
            border=CARD_BORDER,
            size=8.6,
        )
    )
    p_inc = float(cr["p_incomplete"])
    p_pre = float(cr["p_before_set1"])
    p_post = float(cr["p_after_set1"])
    out.append(
        _text(
            PAD,
            456,
            f"1-ball rules settle on retirement (~{p_inc * 100:.1f}%); "
            f"1-set rules void before Set 1 ends (~{p_pre * 100:.1f}%) "
            f"and settle after (~{p_post * 100:.1f}%).",
            size=10.5,
            fill=INK2,
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            446,
            f"{p_inc * 100:.1f}%",
            size=22,
            weight="700",
            fill=CORAL_DARK,
            anchor="end",
            cls="num",
        )
    )
    risk_scale = 0.25
    risk_w = WIDTH - 2 * PAD
    out.append(_rect(PAD, 468, risk_w, 14, fill=TRACK, rx=7))
    w_pre = risk_w * min(p_pre / risk_scale, 1.0)
    w_post = risk_w * min(p_post / risk_scale, 1.0 - min(p_pre / risk_scale, 1.0))
    out.append(_rect(PAD, 468, w_pre, 14, fill=AMBER, clip_path="risk-bar-clip"))
    out.append(_rect(PAD + w_pre, 468, w_post, 14, fill=CORAL, clip_path="risk-bar-clip"))
    out.append(_line(PAD + w_pre, 468, PAD + w_pre, 482, stroke=SURFACE, width=1.5))

    for pct in (0, 5, 10, 15, 20, 25):
        tx = PAD + (pct / 25.0) * risk_w
        out.append(_line(tx, 482, tx, 486, stroke=ZERO, width=0.8))
        anc = "start" if pct == 0 else ("end" if pct == 25 else "middle")
        out.append(_text(tx, 496, f"{pct}%", size=8.8, fill=INK3, anchor=anc, cls="num"))

    # Legend dots for risk bar (aligned cleanly with bar edges)
    out.append(_circle(PAD + 4, 511, 4, fill=AMBER, stroke_width=0))
    out.append(
        _text(
            PAD + 13,
            514.5,
            f"Before Set 1 ends ({p_pre * 100:.1f}%)",
            size=9.5,
            fill=INK2,
            cls="num",
        )
    )
    out.append(_circle(PAD + 178, 511, 4, fill=CORAL, stroke_width=0))
    out.append(
        _text(
            PAD + 187,
            514.5,
            f"After Set 1 ends ({p_post * 100:.1f}%)",
            size=9.5,
            fill=INK2,
            cls="num",
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            514.5,
            "Axis scaled 0–25% for detail · never per-player scores",
            size=9.3,
            fill=INK3,
            anchor="end",
        )
    )

    # Footer
    out.append(_line(PAD, 528, WIDTH - PAD, 528, stroke=DIVIDER, width=1.0))
    out.append(
        _text(
            PAD,
            544,
            f"Data cutoff: {demo['data_cutoff']}  ·  Same-event prior rounds: "
            f"{demo['precedence_applied']}  ·  {p_inc * 100:.1f}% is a synthetic-demo artifact "
            f"(real ATP Tour ≈ {real_tour_ret_pct:.1f}%)  ·  Research only.",
            size=9.2,
            fill=INK3,
            cls="num",
        )
    )
    out.append("</svg>\n")
    return "\n".join(out)


def build_landscape_svg(root: Path) -> str:
    """Render the full public-model screening landscape SVG."""
    scr = _load(root / "docs/benchmarks/screened_models_2026_12.json")
    v5 = _load(root / "docs/benchmarks/v5_2017_2025.json")
    b26 = _load(root / "docs/benchmarks/blind_2026_v5.json")

    v5_ll_gap = float(v5["v5_summary"]["v5_optc_minus_pinnacle"])
    t1_models = b26["tranche_1_jan_jun"]["cohorts"]["priced_betfair_exchange"]["models"]
    v5_t1_ll_gap = float(t1_models["v5_d2"]["ll"]) - float(t1_models["market"]["ll"])
    v5_t1_brier_gap = float(t1_models["v5_d2"]["brier"]) - float(t1_models["market"]["brier"])

    screened = scr["screened_stats_only_with_market_gap"]
    ll_rows = [
        ("Alcaraz 5.0 · OptC", "ATP 2017–25 (n = 21,361)", v5_ll_gap, True),
        ("Alcaraz 5.0 · D−2", "ATP 2026 T1 (n = 1,158)", v5_t1_ll_gap, True),
    ]
    for item in screened:
        if item.get("gap_log_loss") is not None:
            short_win = item["window"].replace("ATP ", "").replace(" (", " · ").rstrip(")")
            ll_rows.append((item["label"], short_win, float(item["gap_log_loss"]), False))
    ll_rows.sort(key=lambda r: r[2])

    br_rows = [
        ("Alcaraz 5.0 · D−2", "ATP 2026 T1 (n = 1,158)", v5_t1_brier_gap, True),
    ]
    for item in screened:
        if item.get("gap_brier") is not None:
            short_win = (
                item["window"]
                .replace("ATP ", "")
                .replace(" (", " · ")
                .replace("500/1000/Slams ", "500+ ")
                .rstrip(")")
            )
            br_rows.append((item["label"], short_win, float(item["gap_brier"]), False))
    br_rows.sort(key=lambda r: r[2])

    n_unique_external = (
        len(scr["paired_retested_repos"])
        + len(scr["prior_lab_paired_v1_era"])
        + len({x["repo"] for x in screened if x["repo"] != "Faxulous/intransitive-tennis-gnn"})
        + 1  # Faxulous/intransitive-tennis-gnn
        + len(scr["screened_stats_only_no_market_ref"])
        + 1  # Advaygupta
        + len([x for x in scr["excluded_leaks"] if x["id"] != "buhamra_groll_pub"])
        + len(scr["excluded_odds_or_offscope"])
    )

    height = 868
    title = (
        "Public ATP tennis prediction landscape (December 2026): "
        "screened stats-only models vs closing market, tier-mix breakdown, and audit exclusions"
    )
    out = _svg_open(WIDTH, height, title)

    # Title header
    out.append(
        _text(
            PAD,
            34,
            f"PUBLIC LANDSCAPE  ·  {n_unique_external} EXTERNAL REPOS & PAPERS AUDITED  ·  "
            f"AUDIT DATE {scr['audit_date']}",
            size=9.5,
            weight="700",
            fill=BLUE_DARK,
            letter_spacing="0.09em",
        )
    )
    out.append(
        _text(
            PAD,
            60,
            "How Alcaraz 5.0 compares across every public model we found",
            size=20.5,
            weight="700",
            fill=INK1,
        )
    )
    out.append(
        _text(
            PAD,
            79,
            "Head-to-head paired runs are plotted above. Below: screened stats-only models "
            "vs. the closing market on their own windows (unaligned — not paired wins).",
            size=11.2,
            fill=INK2,
        )
    )
    out.append(_line(PAD, 95, WIDTH - PAD, 95, stroke=DIVIDER, width=1.0))

    # Panel A: two side-by-side gap-to-market charts
    out.append(
        _text(
            PAD,
            116,
            "A · GAP TO CLOSING MARKET (SELF-REPORTED, UNALIGNED)",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            116,
            "Shorter bar = closer to Pinnacle / Betfair closing price",
            size=9.5,
            fill=INK3,
            anchor="end",
        )
    )

    def draw_gap_panel(
        x0: float,
        w: float,
        heading: str,
        rows: list[tuple[str, str, float, bool]],
        vmax: float,
        ticks: list[float],
        y_top: float,
        row_h: float,
    ) -> float:
        out.append(_text(x0, y_top, heading, size=11.5, weight="700", fill=INK1))
        label_w = 178
        val_w = 54
        bx0 = x0 + label_w
        bw_max = w - label_w - val_w
        chart_top = y_top + 14
        chart_bot = chart_top + len(rows) * row_h

        # Draw row highlight backgrounds first so gridlines and zero line stay continuous
        for i, (_, _, _, is_alc) in enumerate(rows):
            if is_alc:
                cy = chart_top + i * row_h + row_h / 2
                out.append(
                    _rect(x0 - 4, cy - row_h / 2 + 2, w + 8, row_h - 4, fill=BLUE_SOFT, rx=4)
                )

        for t in ticks:
            tx = bx0 + (t / vmax) * bw_max
            if t == 0.0:
                out.append(
                    _line(tx, chart_top - 4, tx, chart_bot + 2, stroke=CORAL, width=1.5, dash="3,2")
                )
            else:
                out.append(_line(tx, chart_top, tx, chart_bot + 2, stroke=GRID, width=1.0))
            tl = "0" if t == 0.0 else f"+{t:.3f}".rstrip("0").rstrip(".")
            if t != 0.0 and len(tl.split(".")[1]) < 2:
                tl = f"+{t:.2f}"
            out.append(
                _text(
                    tx,
                    chart_bot + 15,
                    tl,
                    size=8.8,
                    weight="700" if t == 0.0 else "400",
                    fill=CORAL_DARK if t == 0.0 else INK3,
                    anchor="middle",
                    cls="num",
                )
            )
        out.append(
            _text(bx0, chart_bot + 27, "Market close", size=8.3, fill=CORAL_DARK, anchor="middle")
        )

        for i, (name, sub, gap, is_alc) in enumerate(rows):
            cy = chart_top + i * row_h + row_h / 2
            out.append(
                _text(
                    x0 + 2,
                    cy - 2,
                    name,
                    size=10.3,
                    weight="700" if is_alc else "500",
                    fill=BLUE_DARK if is_alc else INK1,
                )
            )
            out.append(_text(x0 + 2, cy + 10, sub, size=8.6, fill=INK3, cls="num"))
            bw = max(2.0, (gap / vmax) * bw_max)
            out.append(
                _rect(
                    bx0,
                    cy - 6.5,
                    bw,
                    13,
                    fill=BLUE if is_alc else NEUTRAL_BAR,
                    rx=3,
                )
            )
            out.append(
                _text(
                    x0 + w,
                    cy + 3.5,
                    _fmt_signed(gap, 4),
                    size=10.0,
                    weight="700" if is_alc else "500",
                    fill=BLUE_DARK if is_alc else INK2,
                    anchor="end",
                    cls="num",
                )
            )
        return chart_bot + 28

    col_gap = 36
    col_w = (WIDTH - 2 * PAD - col_gap) / 2
    draw_gap_panel(
        PAD,
        col_w,
        "Log-loss gap (+ worse than market)",
        ll_rows,
        vmax=0.035,
        ticks=[0.0, 0.01, 0.02, 0.03],
        y_top=140,
        row_h=34,
    )
    out.append(
        _line(PAD + col_w + col_gap / 2, 134, PAD + col_w + col_gap / 2, 378, stroke=DIVIDER)
    )
    # Callout below shorter left panel explaining the 4 market-free screened repos
    no_mkt = scr["screened_stats_only_no_market_ref"]
    out.append(
        _rect(PAD, 330, col_w, 50, fill=SURFACE_ROW, rx=6, stroke=CARD_BORDER, stroke_width=0.9)
    )
    out.append(
        _text(
            PAD + 10,
            345,
            "Also screened (no market baseline reported):",
            size=8.8,
            weight="700",
            fill=INK2,
        )
    )
    out.append(
        _text(
            PAD + 10,
            359,
            f"· tennis-engine {no_mkt[0]['log_loss']:.4f} LL   · TennisPrediction ~{no_mkt[1]['log_loss']:.3f} LL",
            size=8.6,
            fill=INK3,
            cls="num",
        )
    )
    out.append(
        _text(
            PAD + 10,
            372,
            f"· tennis-predictor {no_mkt[2]['log_loss']:.3f} LL   · vibe-odds {no_mkt[3]['brier']:.4f} Brier",
            size=8.6,
            fill=INK3,
            cls="num",
        )
    )

    draw_gap_panel(
        PAD + col_w + col_gap,
        col_w,
        "Brier gap (+ worse than market)",
        br_rows,
        vmax=0.020,
        ticks=[0.0, 0.005, 0.01, 0.015, 0.02],
        y_top=140,
        row_h=32,
    )

    # Panel B: Advaygupta tier-mix Simpson's paradox
    out.append(_line(PAD, 396, WIDTH - PAD, 396, stroke=DIVIDER, width=1.0))
    adv = scr["advaygupta_tier_mix"]
    out.append(
        _text(
            PAD,
            417,
            "B · WHY ADVAYGUPTA'S 0.5810 LL HEADLINE IS TIER MIX, NOT A LEAK",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            417,
            f"Clean 10-day lag · n = {adv['headline']['n']:,} (Jul 2024–Jun 2026) · only "
            f"{adv['main_draw_atp_count']:,} ({100 * adv['main_draw_atp_count'] / adv['headline']['n']:.1f}%) ATP main draw",
            size=9.2,
            fill=INK3,
            anchor="end",
            cls="num",
        )
    )

    show_codes = ["25", "15", "ALL", "C", "A+M+G+F", "M"]
    by_code = {s["code"]: s for s in adv["strata"]}
    adv_rows = [by_code[c] for c in show_codes]
    ax_left = PAD + 228
    ax_right = WIDTH - PAD - 122
    ax_w = ax_right - ax_left
    amin, amax = 0.520, 0.640
    ay_top = 440
    arow_h = 25
    ay_bot = ay_top + len(adv_rows) * arow_h

    def ax_x(val: float) -> float:
        return ax_left + ((val - amin) / (amax - amin)) * ax_w

    # Draw ATP highlight band first so the blue reference band & gridlines stay unbroken
    for i, st in enumerate(adv_rows):
        if st["code"] == "A+M+G+F":
            cy = ay_top + i * arow_h + arow_h / 2
            out.append(
                _rect(
                    PAD - 4,
                    cy - arow_h / 2 + 1.5,
                    WIDTH - 2 * PAD + 8,
                    arow_h - 3,
                    fill=SURFACE_ALT,
                    rx=4,
                )
            )

    # Shaded reference band for Alcaraz 5.0 ATP main draw (2024, 2025, 2026 T1)
    v5_by_year = {
        int(r["year"]): float(r["log_loss_current"]) for r in v5["ladder_2017_2025"]["per_year"]
    }
    alc_ref_vals = (v5_by_year[2024], v5_by_year[2025], float(t1_models["v5_d2"]["ll"]))
    ref_lo = min(alc_ref_vals)
    ref_hi = max(alc_ref_vals)
    out.append(
        _rect(
            ax_x(ref_lo),
            ay_top - 4,
            ax_x(ref_hi) - ax_x(ref_lo),
            ay_bot - ay_top + 6,
            fill=BLUE_SOFT,
            opacity=0.85,
        )
    )
    out.append(
        _line(
            ax_x(ref_lo),
            ay_top - 4,
            ax_x(ref_lo),
            ay_bot + 2,
            stroke=BLUE,
            width=1.0,
            dash="2,2",
            opacity=0.6,
        )
    )
    out.append(
        _line(
            ax_x(ref_hi),
            ay_top - 4,
            ax_x(ref_hi),
            ay_bot + 2,
            stroke=BLUE,
            width=1.0,
            dash="2,2",
            opacity=0.6,
        )
    )
    out.append(
        _text(
            (ax_x(ref_lo) + ax_x(ref_hi)) / 2,
            ay_top - 8,
            f"Alcaraz 5.0 ATP ({ref_lo:.3f}–{ref_hi:.3f}, unaligned)",
            size=8.6,
            weight="600",
            fill=BLUE_DARK,
            anchor="middle",
            cls="num",
        )
    )

    for tick in (0.52, 0.54, 0.56, 0.58, 0.60, 0.62, 0.64):
        tx = ax_x(tick)
        out.append(_line(tx, ay_top, tx, ay_bot + 2, stroke=GRID, width=0.9))
        out.append(
            _text(tx, ay_bot + 14, f"{tick:.2f}", size=8.6, fill=INK3, anchor="middle", cls="num")
        )
    out.append(
        _text(
            (ax_left + ax_right) / 2,
            ay_bot + 26,
            "Log loss (lower = better)",
            size=8.6,
            fill=INK3,
            anchor="middle",
        )
    )

    for i, st in enumerate(adv_rows):
        cy = ay_top + i * arow_h + arow_h / 2
        is_all = st["code"] == "ALL"
        is_atp = st["code"] == "A+M+G+F"
        out.append(
            _text(
                PAD,
                cy + 3.5,
                f"{st['label']}  ({st['share_pct']:.1f}%)",
                size=10.2,
                weight="700" if (is_all or is_atp) else "400",
                fill=INK1 if (is_all or is_atp) else INK2,
                cls="num",
            )
        )
        cx = ax_x(float(st["log_loss"]))
        if is_all:
            out.append(_diamond(cx, cy, 5.8, fill=SURFACE, stroke=INK1, stroke_width=2.0))
        elif is_atp:
            out.append(_circle(cx, cy, 5.5, fill=CORAL_DARK, stroke=SURFACE, stroke_width=1.5))
        elif st["code"] in ("15", "25"):
            out.append(_circle(cx, cy, 4.8, fill=TEAL, stroke=SURFACE, stroke_width=1.5))
        else:
            out.append(_circle(cx, cy, 4.5, fill=NEUTRAL, stroke=SURFACE, stroke_width=1.5))
        out.append(
            _text(
                WIDTH - PAD,
                cy + 3.5,
                f"{float(st['log_loss']):.4f} LL  ·  n = {st['n']:,}",
                size=9.5,
                weight="700" if (is_all or is_atp) else "400",
                fill=CORAL_DARK if is_atp else (INK1 if is_all else INK3),
                anchor="end",
                cls="num",
            )
        )

    # Panel C: Two compact exclusion cards
    out.append(_line(PAD, 632, WIDTH - PAD, 632, stroke=DIVIDER, width=1.0))
    out.append(
        _text(
            PAD,
            652,
            "C · EXCLUDED ON CODE AUDIT (PINNED TO COMMIT & LINE)",
            size=9.5,
            weight="700",
            fill=INK3,
            letter_spacing="0.09em",
        )
    )
    out.append(
        _text(
            WIDTH - PAD,
            652,
            "Full forensic notes: docs/BENCHMARK_SCREENING.md",
            size=9.2,
            fill=INK3,
            anchor="end",
        )
    )

    card_y = 662
    card_h = 158
    card_gap = 20
    cw = (WIDTH - 2 * PAD - card_gap) / 2

    # Left card: Confirmed leaks (read directly from JSON ledger)
    leaks = scr["excluded_leaks"]
    out.append(
        _rect(PAD, card_y, cw, card_h, fill=CORAL_SOFT, rx=8, stroke=CORAL_BORDER, stroke_width=1.0)
    )
    out.append(
        _text(
            PAD + 14,
            card_y + 20,
            f"CONFIRMED LEAKAGE ({len(leaks)})",
            size=9.0,
            weight="700",
            fill=CORAL_DARK,
            letter_spacing="0.07em",
        )
    )
    compact_leak_claim = {
        "levysimon": "0.5857 LL",
        "briahnloo": "0.5688 LL / 0.773 AUC",
        "tennismatrix": "0.224 CV / 0.379 HO",
        "buhamra_groll_pub": "82.0% / 0.151 Brier",
    }
    compact_leak_reason = {
        "levysimon": "Unflipped winner-oriented H2H (#5 & #10 XGB gain)",
        "briahnloo": "Unsorted tourney_date Elo updated row-by-row",
        "tennismatrix": "Future-year CV; tree-0 AUC 0.894 passthrough",
        "buhamra_groll_pub": "End-of-match Elo (+0.1015 LL leak shift)",
    }
    for i, item in enumerate(leaks):
        ly = card_y + 40 + i * 29
        short_sha = item["commit"][:7] if len(item["commit"]) == 12 else item["commit"]
        out.append(_text(PAD + 14, ly, f"· {item['repo']}", size=9.6, weight="700", fill=INK1))
        out.append(
            _text(
                PAD + cw - 14,
                ly,
                short_sha,
                size=8.4,
                fill=INK3,
                anchor="end",
                cls="num",
            )
        )
        claim_txt = compact_leak_claim.get(item["id"], item["claimed"])
        reason_txt = compact_leak_reason.get(item["id"], item["short_reason"])
        out.append(
            _text(
                PAD + 22,
                ly + 12,
                f"{claim_txt}  —  {reason_txt}",
                size=8.4,
                fill=INK2,
                cls="num",
            )
        )

    # Right card: Odds-input / off-scope (read count from JSON ledger)
    odds_items = scr["excluded_odds_or_offscope"]
    rx = PAD + cw + card_gap
    out.append(
        _rect(rx, card_y, cw, card_h, fill=SURFACE_ROW, rx=8, stroke=CARD_BORDER, stroke_width=1.0)
    )
    out.append(
        _text(
            rx + 14,
            card_y + 20,
            f"ODDS-INPUT OR OFF-SCOPE ({len(odds_items)}) · NONE BEATS MARKET",
            size=9.0,
            weight="700",
            fill=INK2,
            letter_spacing="0.07em",
        )
    )
    odds_summary = [
        (
            "gmalbert/tennis-predictions (15★)",
            "GPL-3.0",
            "Opening odds · live CI 0.6209 LL (0.5395 note untimestamped)",
        ),
        (
            "pietroschiona/trading_alpha_tennis (8★)",
            "Apache-2.0",
            "Opening odds · 0.2357 vs 0.2167 Brier (+0.0190, −8.05% ROI)",
        ),
        (
            "gianmarcogandini / UnaBetting / Ariana-Sauvan",
            "3 repos",
            "Closing odds inputs · echo or trail the closing line",
        ),
        (
            "marcoreyess22 / Penn et al. / mkosovic1981",
            "3 entries",
            "0.606 LL (odds) · −0.71 pp vs books · rec league (not ATP)",
        ),
    ]
    for i, (who, tag, why) in enumerate(odds_summary):
        ly = card_y + 40 + i * 29
        out.append(_text(rx + 14, ly, f"· {who}", size=9.6, weight="700", fill=INK1))
        out.append(_text(rx + cw - 14, ly, tag, size=8.4, fill=INK3, anchor="end"))
        out.append(_text(rx + 22, ly + 12, why, size=8.5, fill=INK2, cls="num"))

    # Footer
    ta = scr["prior_lab_paired_v1_era"][0]
    bg = scr["prior_lab_paired_v1_era"][1]
    out.append(
        _text(
            PAD,
            840,
            f"Prior V1-era lab paired checks (independently reconstructed, not yet re-scored on V5): "
            f"Tennis Abstract Elo rebuild {_fmt_signed(ta['delta_log_loss'], 4)} LL (n = {ta['n']:,}); "
            f"Buhamra & Groll clean RF {_fmt_signed(bg['delta_log_loss'], 4)} LL (n = {bg['n']}).",
            size=8.6,
            fill=INK3,
            cls="num",
        )
    )
    ui = v5["uts_ingram_derived"]
    out.append(
        _text(
            PAD,
            854,
            f"Sources: docs/benchmarks/v5_2017_2025.json, blind_2026_v5.json, and screened_models_2026_12.json. "
            f"UTS ({_fmt_signed(float(ui['current_minus_uts']), 4)}) & Ingram "
            f"({_fmt_signed(float(ui['current_minus_ingram']), 4)}) derived V5 contrasts live in docs/V5_DETAILS.md.",
            size=8.6,
            fill=INK3,
            cls="num",
        )
    )
    out.append("</svg>\n")
    return "\n".join(out)


def build_2026_svg(root: Path) -> str:
    """Render the frozen one-shot 2026 out-of-time evaluation SVG."""
    b26v5 = _load(root / "docs/benchmarks/blind_2026_v5.json")
    b26v4 = _load(root / "docs/benchmarks/blind_2026.json")

    t1 = b26v5["tranche_1_jan_jun"]["cohorts"]["priced_betfair_exchange"]
    t2a = b26v5["tranche_2_jun_nov"]["cohorts"]["priced_t2a_betfair_exchange"]
    t2b = b26v5["tranche_2_jun_nov"]["cohorts"]["t2b_aug_nov_unpriced"]
    fy = b26v5["full_year_2026"]["cohorts"]["all_completed_standard"]
    v4_t1 = float(b26v4["cohorts"]["priced_betfair_exchange"]["models"]["v4"]["ll"])
    pool_sens = b26v5["post_scoring_addenda"]["odds_quality_sensitivity"][
        "jan_aug_bfe_excl_inverted"
    ]

    tracks: list[dict[str, Any]] = [
        {
            "title": "Jan–Jun · Tranche 1",
            "sub": f"n = {t1['n']:,} · Betfair priced · Sackmann",
            "elo": float(t1["models"]["elo"]["ll"]),
            "k25": float(t1["models"]["k25_bo"]["ll"]),
            "v4": v4_t1,
            "v5_d2": float(t1["models"]["v5_d2"]["ll"]),
            "v5_optc": float(t1["models"]["v5_optc"]["ll"]),
            "mkt": float(t1["models"]["market"]["ll"]),
            "tag": f"{float(t1['models']['v5_d2']['pct_elo_to_mkt_closed']):.1f}% closed",
        },
        {
            "title": "Jun–Aug · Tranche 2A",
            "sub": f"n = {t2a['n']:,} · Betfair priced · TML · 8-wk swing",
            "elo": float(t2a["models"]["elo"]["ll"]),
            "k25": float(t2a["models"]["k25_bo"]["ll"]),
            "v4": None,
            "v5_d2": float(t2a["models"]["v5_d2"]["ll"]),
            "v5_optc": float(t2a["models"]["v5_optc"]["ll"]),
            "mkt": float(t2a["models"]["market"]["ll"]),
            "tag": "8-wk noise",
        },
        {
            "title": "Aug–Nov · Tranche 2B",
            "sub": f"n = {t2b['n']:,} · unpriced · TML",
            "elo": float(t2b["models"]["elo"]["ll"]),
            "k25": float(t2b["models"]["k25_bo"]["ll"]),
            "v4": None,
            "v5_d2": float(t2b["models"]["v5_d2"]["ll"]),
            "v5_optc": float(t2b["models"]["v5_optc"]["ll"]),
            "mkt": None,
            "tag": "unpriced",
        },
        {
            "title": "Full year · Jan–Nov",
            "sub": f"n = {fy['n']:,} · all completed std",
            "elo": float(fy["models"]["elo"]["ll"]),
            "k25": float(fy["models"]["k25_bo"]["ll"]),
            "v4": None,
            "v5_d2": float(fy["models"]["v5_d2"]["ll"]),
            "v5_optc": float(fy["models"]["v5_optc"]["ll"]),
            "mkt": None,
            "tag": f"{float(fy['models']['v5_d2']['acc']):.1f}% acc",
        },
    ]

    height = 446
    title = (
        "Frozen one-shot 2026 ATP evaluation (v5.0.0-prefreeze, 6df41b3): "
        "log loss across Tranche 1, Tranche 2A, Tranche 2B, and full year"
    )
    out = _svg_open(WIDTH, height, title)

    # Header
    out.append(
        _text(
            PAD,
            34,
            "FROZEN 2026 OUT-OF-TIME TEST  ·  v5.0.0-prefreeze (6df41b3)  ·  RETROSPECTIVE",
            size=9.5,
            weight="700",
            fill=BLUE_DARK,
            letter_spacing="0.09em",
        )
    )
    out.append(
        _text(
            PAD,
            60,
            "Zero 2026 training or retuning — log loss by tranche",
            size=20.5,
            weight="700",
            fill=INK1,
        )
    )
    out.append(
        _text(
            PAD,
            79,
            f"Lower is better. Pooled Jan–Aug excl. 1 inverted-odds row (n = {pool_sens['n']:,}): "
            f"{float(pool_sens['v5_d2_ll']):.4f} (V5 D{MINUS}2) vs. {float(pool_sens['mkt_ll']):.4f} Betfair (dead heat).",
            size=11.0,
            fill=INK2,
            cls="num",
        )
    )

    # Legend row
    ly = 104
    legend_items = [
        ("circle", BLUE, SURFACE, f"V5 D{MINUS}2 (no prec.)"),
        ("diamond", SURFACE, BLUE_DARK, "V5 Option C"),
        ("circle", TEAL, SURFACE, "Alcaraz 4.0 (T1)"),
        ("circle", SLATE, SURFACE, "Kalman V2.5"),
        ("circle", NEUTRAL_BAR, SURFACE, "Elo only"),
        ("rect", CORAL, SURFACE, "Betfair closing"),
    ]
    lx_cur = PAD
    for kind, fill_c, stroke_c, lbl in legend_items:
        if kind == "circle":
            out.append(_circle(lx_cur + 5, ly, 4.8, fill=fill_c, stroke=stroke_c, stroke_width=1.4))
        elif kind == "diamond":
            out.append(
                _diamond(lx_cur + 5, ly, 5.2, fill=fill_c, stroke=stroke_c, stroke_width=1.8)
            )
        else:
            out.append(_rect(lx_cur + 0.5, ly - 5, 9, 10, fill=fill_c, rx=1.5))
        out.append(_text(lx_cur + 15, ly + 3.5, lbl, size=9.8, weight="500", fill=INK2))
        lx_cur += len(lbl) * 6.0 + 36

    # Plot coordinates
    px_left = PAD + 196
    px_right = WIDTH - PAD - 210
    pw = px_right - px_left
    vmin, vmax = 0.570, 0.648
    py_top = 142
    row_h = 58
    py_bot = py_top + len(tracks) * row_h

    def px(val: float) -> float:
        return px_left + ((val - vmin) / (vmax - vmin)) * pw

    # Column headers for right readout table
    col_d2 = WIDTH - PAD - 156
    col_oc = WIDTH - PAD - 102
    col_mk = WIDTH - PAD - 48
    col_el = WIDTH - PAD
    out.append(
        _text(
            col_d2,
            py_top - 10,
            f"V5 D{MINUS}2",
            size=8.8,
            weight="700",
            fill=BLUE_DARK,
            anchor="end",
        )
    )
    out.append(
        _text(col_oc, py_top - 10, "V5 OptC", size=8.8, weight="700", fill=INK2, anchor="end")
    )
    out.append(
        _text(col_mk, py_top - 10, "Betfair", size=8.8, weight="700", fill=CORAL_DARK, anchor="end")
    )
    out.append(_text(col_el, py_top - 10, "Elo", size=8.8, weight="700", fill=INK3, anchor="end"))
    out.append(_line(PAD, py_top - 4, WIDTH - PAD, py_top - 4, stroke=DIVIDER, width=1.0))

    for tick in (0.57, 0.58, 0.59, 0.60, 0.61, 0.62, 0.63, 0.64):
        tx = px(tick)
        out.append(_line(tx, py_top, tx, py_bot + 2, stroke=GRID, width=0.9))
        out.append(
            _text(tx, py_bot + 16, f"{tick:.2f}", size=9.0, fill=INK3, anchor="middle", cls="num")
        )
    out.append(
        _text(
            (px_left + px_right) / 2,
            py_bot + 30,
            "Log loss (lower is better · coin flip = 0.693)",
            size=9.2,
            fill=INK3,
            anchor="middle",
        )
    )

    for i, tr in enumerate(tracks):
        cy = py_top + i * row_h + row_h / 2
        if i % 2 == 1:
            out.append(
                _rect(
                    PAD - 4,
                    py_top + i * row_h + 2,
                    WIDTH - 2 * PAD + 8,
                    row_h - 4,
                    fill=SURFACE_ROW,
                    rx=5,
                )
            )
        if i == len(tracks) - 1:
            out.append(
                _line(
                    PAD,
                    py_top + i * row_h,
                    WIDTH - PAD,
                    py_top + i * row_h,
                    stroke=CARD_BORDER,
                    width=1.0,
                    dash="3,3",
                )
            )

        # Left label
        out.append(
            _text(
                PAD,
                cy - 4,
                tr["title"],
                size=11.3,
                weight="700",
                fill=INK1,
            )
        )
        out.append(_text(PAD, cy + 11, tr["sub"], size=8.8, fill=INK3, cls="num"))

        # Span connector Elo -> V5 D-2 (and dashed to market if present)
        vals = [
            v
            for v in (tr["elo"], tr["k25"], tr["v4"], tr["v5_d2"], tr["v5_optc"], tr["mkt"])
            if v is not None
        ]
        out.append(_line(px(min(vals)), cy, px(max(vals)), cy, stroke=CARD_BORDER, width=2.5))
        out.append(_line(px(tr["v5_d2"]), cy, px(tr["elo"]), cy, stroke=BLUE_BORDER, width=4.0))

        # Markers (draw Elo/K25 first, then OptC, Betfair, V5 D-2, and slightly offset V4 so it stays visible)
        out.append(
            _circle(px(tr["elo"]), cy, 5.2, fill=NEUTRAL_BAR, stroke=SURFACE, stroke_width=1.4)
        )
        out.append(_circle(px(tr["k25"]), cy, 5.2, fill=SLATE, stroke=SURFACE, stroke_width=1.4))
        if tr["mkt"] is not None:
            mx = px(tr["mkt"])
            out.append(
                _rect(
                    mx - 4.5, cy - 5.5, 9, 11, fill=CORAL, rx=1.8, stroke=SURFACE, stroke_width=1.2
                )
            )
        out.append(
            _diamond(px(tr["v5_optc"]), cy, 5.8, fill=SURFACE, stroke=BLUE_DARK, stroke_width=2.0)
        )
        out.append(_circle(px(tr["v5_d2"]), cy, 6.2, fill=BLUE, stroke=SURFACE, stroke_width=1.8))
        if tr["v4"] is not None:
            v4x = px(tr["v4"])
            out.append(_line(v4x, cy + 4, v4x, cy + 12, stroke=TEAL, width=1.2))
            out.append(_circle(v4x, cy + 12, 3.8, fill=TEAL, stroke=SURFACE, stroke_width=1.2))
            out.append(
                _text(
                    v4x + 7,
                    cy + 15,
                    f"V4 {tr['v4']:.4f}",
                    size=8.0,
                    weight="600",
                    fill=TEAL,
                    cls="num halo",
                )
            )

        # Subtle compact delta callout on Elo -> V5 D-2 span
        delta_elo = tr["v5_d2"] - tr["elo"]
        mid_span = (px(tr["v5_d2"]) + px(tr["elo"])) / 2
        if tr["title"].startswith("Jun–Aug"):
            # Shift tag above so it doesn't touch the Betfair marker
            out.append(
                _text(
                    px(tr["mkt"]),
                    cy - 12,
                    "8-wk swing",
                    size=8.3,
                    weight="600",
                    fill=CORAL_DARK,
                    anchor="middle",
                    cls="halo",
                )
            )
            out.append(
                _text(
                    px(tr["v5_d2"]),
                    cy - 12,
                    f"{tr['v5_d2']:.4f}",
                    size=8.6,
                    weight="700",
                    fill=BLUE_DARK,
                    anchor="middle",
                    cls="num halo",
                )
            )
        elif tr["title"].startswith("Jan–Jun"):
            out.append(
                _text(
                    mid_span,
                    cy - 11,
                    f"{_fmt_signed(delta_elo, 4)} vs Elo · {tr['tag']}",
                    size=8.4,
                    weight="600",
                    fill=BLUE_DARK,
                    anchor="middle",
                    cls="num halo",
                )
            )
        else:
            out.append(
                _text(
                    mid_span,
                    cy - 11,
                    f"{_fmt_signed(delta_elo, 4)} vs Elo",
                    size=8.4,
                    weight="600",
                    fill=BLUE_DARK,
                    anchor="middle",
                    cls="num halo",
                )
            )

        # Right numeric readout columns
        out.append(
            _text(
                col_d2,
                cy + 3.5,
                f"{tr['v5_d2']:.4f}",
                size=10.3,
                weight="700",
                fill=BLUE_DARK,
                anchor="end",
                cls="num",
            )
        )
        out.append(
            _text(
                col_oc,
                cy + 3.5,
                f"{tr['v5_optc']:.4f}",
                size=10.0,
                weight="500",
                fill=INK1,
                anchor="end",
                cls="num",
            )
        )
        mkt_txt = f"{tr['mkt']:.4f}" if tr["mkt"] is not None else "—"
        out.append(
            _text(
                col_mk,
                cy + 3.5,
                mkt_txt,
                size=10.0,
                weight="600" if tr["mkt"] else "400",
                fill=CORAL_DARK if tr["mkt"] else INK3,
                anchor="end",
                cls="num",
            )
        )
        out.append(
            _text(
                col_el, cy + 3.5, f"{tr['elo']:.4f}", size=10.0, fill=INK3, anchor="end", cls="num"
            )
        )

    # Footer
    out.append(_line(PAD, 412, WIDTH - PAD, 412, stroke=DIVIDER, width=1.0))
    out.append(
        _text(
            PAD,
            429,
            "Both V5 arms share frozen 2025-12-30 Option C weights (V4 T1 from 6efc649). "
            "T2B is unpriced; post-June uses TennisMyLife (non-commercial). Tables: docs/2026_EVALUATION.md.",
            size=8.7,
            fill=INK3,
        )
    )
    out.append("</svg>\n")
    return "\n".join(out)


def render_all(root: Path) -> dict[Path, str]:
    out_dir = root / "docs/assets"
    return {
        out_dir / "alcaraz-demo-card.svg": build_demo_card_svg(root),
        out_dir / "alcaraz-landscape.svg": build_landscape_svg(root),
        out_dir / "alcaraz-2026.svg": build_2026_svg(root),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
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
        stale: list[Path] = []
        for path, expected in rendered.items():
            if not path.is_file() or path.read_text(encoding="utf-8") != expected:
                stale.append(path)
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
