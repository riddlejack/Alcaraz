"""Stdlib-only terminal match card formatter for Alcaraz 5.0.

Emits zero ANSI escape codes when ``color=False``. The completion-risk section is
strictly aggregate match-level only and never displays player names, IDs, or per-player
retirement probabilities.
"""

from __future__ import annotations

import math
import textwrap
from collections.abc import Mapping, Sequence
from typing import Any

_CARD_WIDTH = 78
_INNER_WIDTH = _CARD_WIDTH - 4  # "│ " + content + " │"
_BAR_WIDTH = 24
_NAME_WIDTH = 26
_PROB_EPS = 1e-6


def fair_decimal_odds(p: float) -> float:
    """Convert win probability ``p`` to fair decimal odds (clipped to ``[1e-6, 1-1e-6]``)."""
    p_c = min(max(float(p), _PROB_EPS), 1.0 - _PROB_EPS)
    return 1.0 / p_c


def fair_american_odds(p: float) -> str:
    """Convert win probability ``p`` to rounded fair American odds."""
    p_c = min(max(float(p), _PROB_EPS), 1.0 - _PROB_EPS)
    if abs(p_c - 0.5) < 1e-4:
        return "+100"
    if p_c > 0.5:
        return f"-{round(100.0 * p_c / (1.0 - p_c))}"
    return f"+{round(100.0 * (1.0 - p_c) / p_c)}"


def _paint(text: str, code: str, *, color: bool) -> str:
    if not color or not code:
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    if max_len <= 1:
        return text[:max_len]
    return text[: max_len - 1] + "…"


def _format_decimal(dec: float) -> str:
    if dec >= 1000.0:
        return f"{dec:>5.0f}"
    if dec >= 100.0:
        return f"{dec:>5.1f}"
    return f"{dec:>5.2f}"


def _format_player_label(player: Mapping[str, Any], width: int = _NAME_WIDTH) -> str:
    name = str(player.get("name") or "Unknown").strip()
    rank = player.get("rank")
    if rank is not None:
        try:
            rank_f = float(rank)
            if math.isfinite(rank_f) and rank_f > 0.0:
                suffix = f" (#{round(rank_f)})"
                if len(name) + len(suffix) <= width:
                    return name + suffix
                if width > len(suffix) + 1:
                    return _truncate(name, width - len(suffix)) + suffix
        except (TypeError, ValueError):
            pass
    return _truncate(name, width)


def _indoor_label(indoor: Any) -> str | None:
    if indoor is True or indoor == 1:
        return "Indoor"
    if indoor is False or indoor == 0:
        return "Outdoor"
    return None


def _box_line(styled: str, visible_len: int) -> str:
    pad = max(0, _INNER_WIDTH - visible_len)
    return f"│ {styled}{' ' * pad} │"


def _wrap_plain(text: str, *, code: str = "", color: bool = False) -> list[str]:
    wrapped = textwrap.wrap(text, width=_INNER_WIDTH, break_long_words=True) or [""]
    return [_box_line(_paint(line, code, color=color), len(line)) for line in wrapped]


def format_match_card(prediction: Mapping[str, Any], *, color: bool = False) -> str:
    """Render a crisp box-drawn terminal match card for an Alcaraz 5.0 prediction."""
    top = f"┌{'─' * (_CARD_WIDTH - 2)}┐"
    sep = f"├{'─' * (_CARD_WIDTH - 2)}┤"
    bot = f"└{'─' * (_CARD_WIDTH - 2)}┘"

    lines: list[str] = [top]

    # 1. Title banner
    raw_version = str(prediction.get("model_version") or "5.0").strip()
    version = raw_version
    if version.lower().startswith("alcaraz"):
        version = version[7:].lstrip("-_ ").strip() or "5.0"
    is_demo = bool(prediction.get("is_demo", False))
    base_title = f"ALCARAZ {version}  ·  MATCH CARD"
    if is_demo:
        badge = "[DEMO — SYNTHETIC DATA]"
        plain_title = f"{base_title}  {badge}"
        styled_title = (
            f"{_paint(base_title, '1;36', color=color)}  {_paint(badge, '1;33', color=color)}"
        )
    else:
        plain_title = base_title
        styled_title = _paint(base_title, "1;36", color=color)
    lines.append(_box_line(styled_title, len(plain_title)))

    # 2. Context line
    ctx_parts: list[str] = []
    tournament = prediction.get("tournament")
    if tournament:
        ctx_parts.append(str(tournament).strip())
    surface = prediction.get("surface")
    if surface:
        ctx_parts.append(str(surface).strip())
    ind_txt = _indoor_label(prediction.get("indoor"))
    if ind_txt:
        ctx_parts.append(ind_txt)
    best_of = prediction.get("best_of")
    bo_int = int(best_of) if best_of is not None else None
    if bo_int is not None:
        ctx_parts.append(f"BO{bo_int}")
    tier = prediction.get("tier")
    if tier and str(tier).strip().lower() != "tour":
        ctx_parts.append(str(tier).strip().title())
    match_date = prediction.get("match_date")
    if match_date:
        ctx_parts.append(str(match_date).strip())
    if ctx_parts:
        lines.extend(_wrap_plain("  ·  ".join(ctx_parts), code="2", color=color))

    # 3. Win Probability & Fair Odds
    lines.append(sep)
    hdr_ml = "WIN PROBABILITY & FAIR ODDS"
    lines.append(_box_line(_paint(hdr_ml, "1", color=color), len(hdr_ml)))

    player_a = prediction.get("player_a") or {}
    player_b = prediction.get("player_b") or {}
    ml = prediction.get("moneyline") or {}
    p_a = float(ml.get("p_a", 0.5))
    p_b = float(ml.get("p_b", 1.0 - p_a))
    rows_ml = [
        (
            player_a,
            p_a,
            float(ml.get("fair_decimal_a", fair_decimal_odds(p_a))),
            str(ml.get("fair_american_a", fair_american_odds(p_a))),
            p_a >= p_b,
        ),
        (
            player_b,
            p_b,
            float(ml.get("fair_decimal_b", fair_decimal_odds(p_b))),
            str(ml.get("fair_american_b", fair_american_odds(p_b))),
            p_b > p_a,
        ),
    ]
    formatted_ml = [
        (p_info, prob, _format_decimal(dec), f"{amer:>6s}", is_fav)
        for p_info, prob, dec, amer, is_fav in rows_ml
    ]
    dec_w = max(5, *(len(d) for _, _, d, _, _ in formatted_ml))
    amer_w = max(6, *(len(a) for _, _, _, a, _ in formatted_ml))
    name_w = max(8, _INNER_WIDTH - (1 + 6 + 2 + _BAR_WIDTH + 2 + dec_w + 2 + amer_w))
    for p_info, prob, dec_raw, amer_raw, is_fav in formatted_ml:
        label = f"{_format_player_label(p_info, width=name_w):<{name_w}s}"
        pct = f"{prob * 100.0:>5.1f}%"
        filled = round(min(max(prob, 0.0), 1.0) * _BAR_WIDTH)
        bar_plain = "█" * filled + "░" * (_BAR_WIDTH - filled)
        dec_str = f"{dec_raw:>{dec_w}s}"
        amer_str = f"{amer_raw:>{amer_w}s}"
        plain = f"{label} {pct}  {bar_plain}  {dec_str}  {amer_str}"
        if color:
            bar_code = "32" if is_fav else "34"
            name_code = "1" if is_fav else ""
            styled = (
                f"{_paint(label, name_code, color=True)} "
                f"{_paint(pct, name_code, color=True)}  "
                f"{_paint(bar_plain, bar_code, color=True)}  "
                f"{dec_str}  {amer_str}"
            )
            lines.append(_box_line(styled, len(plain)))
        else:
            lines.append(_box_line(plain, len(plain)))

    # 4. Props (Separate Head)
    lines.append(sep)
    hdr_props = "PROPS  ·  SEPARATE HEAD (BO3)"
    lines.append(_box_line(_paint(hdr_props, "1", color=color), len(hdr_props)))
    props_bo3 = prediction.get("props_bo3")
    if bo_int == 3 and isinstance(props_bo3, Mapping):
        prop_rows: list[tuple[str, float]] = []
        if "p_any_tb" in props_bo3:
            prop_rows.append(("Tiebreak in match (≥1 TB)", float(props_bo3["p_any_tb"])))
        if "p_over_21_5" in props_bo3:
            prop_rows.append(("Over 21.5 games (BO3)", float(props_bo3["p_over_21_5"])))
        if "p_over_22_5" in props_bo3:
            prop_rows.append(("Over 22.5 games (BO3)", float(props_bo3["p_over_22_5"])))
        if "p_over_23_5" in props_bo3:
            prop_rows.append(("Over 23.5 games (BO3)", float(props_bo3["p_over_23_5"])))

        if prop_rows and prop_rows[0][0].startswith("Tiebreak"):
            lbl, p_val = prop_rows[0]
            dec_s = _format_decimal(fair_decimal_odds(p_val))
            am_s = f"{fair_american_odds(p_val):>6s}"
            row_txt = f"{lbl:<42s} {p_val * 100.0:>5.1f}%  {dec_s}  {am_s}"
            lines.append(_box_line(row_txt, len(row_txt)))
            prop_rows = prop_rows[1:]

        if "e_games" in props_bo3:
            eg = float(props_bo3["e_games"])
            eg_txt = f"{'Expected total games (BO3)':<42s} {eg:>5.1f} games"
            lines.append(_box_line(eg_txt, len(eg_txt)))

        for lbl, p_val in prop_rows:
            dec_s = _format_decimal(fair_decimal_odds(p_val))
            am_s = f"{fair_american_odds(p_val):>6s}"
            row_txt = f"{lbl:<42s} {p_val * 100.0:>5.1f}%  {dec_s}  {am_s}"
            lines.append(_box_line(row_txt, len(row_txt)))
    else:
        props_note = prediction.get("props_note")
        if props_note:
            note_txt = str(props_note).strip()
        elif bo_int is not None and bo_int != 3:
            note_txt = f"BO3-only head; omitted for best-of-{bo_int}."
        else:
            note_txt = "BO3-only head; omitted."
        lines.extend(_wrap_plain(note_txt, code="2", color=color))

    # 5. Completion Risk (Aggregate Match-Level Only — NEVER display player names/IDs/side risks)
    lines.append(sep)
    hdr_risk = "COMPLETION RISK  ·  AGGREGATE MATCH-LEVEL ONLY"
    lines.append(_box_line(_paint(hdr_risk, "1", color=color), len(hdr_risk)))
    risk = prediction.get("completion_risk")
    if isinstance(risk, Mapping):
        p_inc = float(risk.get("p_incomplete", 0.0))
        p_b1 = float(risk.get("p_before_set1", 0.0))
        p_a1 = float(risk.get("p_after_set1", 0.0))
        risk_line = (
            f"Match completion risk: {p_inc:.1%} "
            f"(~{p_b1:.1%} before Set 1 ends, ~{p_a1:.1%} after Set 1)"
        )
        lines.extend(_wrap_plain(risk_line, color=False))
        settlement_note = str(risk.get("settlement_note") or "").strip()
        if settlement_note:
            lines.extend(_wrap_plain(settlement_note, code="2", color=color))
    else:
        lines.extend(_wrap_plain("Match completion risk unavailable.", code="2", color=color))

    # 6. Top Drivers
    lines.append(sep)
    hdr_drv = "TOP DRIVERS"
    lines.append(_box_line(_paint(hdr_drv, "1", color=color), len(hdr_drv)))
    drivers = list(prediction.get("top_drivers") or [])[:4]
    if drivers:
        for drv in drivers:
            label = str(drv.get("label") or "").strip()
            favors = str(drv.get("favors") or "").strip()
            delta = float(drv.get("delta_logit", 0.0))
            detail = str(drv.get("detail") or "").strip()
            core = f"{_truncate(label, 28):<28s} → {_truncate(favors, 18):<18s} {delta:+.2f}"
            if detail:
                rem = _INNER_WIDTH - len(core) - 2
                if rem >= 8:
                    plain = f"{core}  {_truncate(detail, rem)}"
                    lines.append(_box_line(plain, len(plain)))
                else:
                    lines.append(_box_line(core, len(core)))
                    lines.extend(_wrap_plain(f"  {detail}", code="2", color=color))
            else:
                lines.append(_box_line(core, len(core)))
    else:
        lines.extend(_wrap_plain("No top drivers available.", code="2", color=color))

    # 7. Footer
    lines.append(sep)
    data_cutoff = str(prediction.get("data_cutoff") or "unknown")
    prec = int(prediction.get("precedence_applied", 0))
    footer = f"Data cutoff: {data_cutoff}  ·  Same-event prior rounds: {prec}  ·  Research only."
    lines.extend(_wrap_plain(footer, code="2", color=color))
    lines.append(bot)
    return "\n".join(lines)


def format_resolution_error(
    query: str,
    suggestions: Sequence[str],
    *,
    ambiguous: bool = False,
) -> str:
    """Format an unknown or ambiguous player resolution message with optional suggestions."""
    prefix = f"Ambiguous player name {query!r}." if ambiguous else f"Unknown player {query!r}."
    cleaned = [str(item).strip() for item in suggestions if str(item).strip()]
    if cleaned:
        return f"{prefix} Did you mean: {', '.join(cleaned)}?"
    return prefix
