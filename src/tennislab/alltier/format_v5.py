"""Stdlib-only terminal match card formatter for Alcaraz 5.0.

Emits zero ANSI escape codes when ``color=False``. The completion-risk section is
strictly aggregate match-level only and never displays player names, IDs, or per-player
retirement probabilities.
"""

from __future__ import annotations

import math
import re
import textwrap
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

_CARD_WIDTH = 78
_INNER_WIDTH = _CARD_WIDTH - 4  # "│ " + content + " │"
_BAR_WIDTH = 24
_NAME_WIDTH = 26
_PROB_EPS = 1e-6
_ANSI_RE = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _sanitize_text(value: Any) -> str:
    """Strip ANSI/OSC escapes and replace control characters with single spaces."""
    if value is None:
        return ""
    cleaned = _ANSI_RE.sub("", str(value))
    cleaned = _CTRL_RE.sub(" ", cleaned)
    return cleaned.strip()


def _char_width(ch: str) -> int:
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def _display_width(text: str) -> int:
    return sum(_char_width(ch) for ch in text)


def _pad_right(text: str, width: int) -> str:
    gap = width - _display_width(text)
    return text + (" " * gap if gap > 0 else "")


def _clip_prob(p: float) -> float:
    p_f = float(p)
    if math.isnan(p_f):
        raise ValueError("probability cannot be NaN")
    if p_f <= _PROB_EPS:
        return _PROB_EPS
    if p_f >= 1.0 - _PROB_EPS:
        return 1.0 - _PROB_EPS
    return p_f


def fair_decimal_odds(p: float) -> float:
    """Convert win probability ``p`` to fair decimal odds (clipped to ``[1e-6, 1-1e-6]``)."""
    return 1.0 / _clip_prob(p)


def fair_american_odds(p: float) -> str:
    """Convert win probability ``p`` to rounded fair American odds."""
    p_c = _clip_prob(p)
    if abs(p_c - 0.5) < 1e-4:
        return "+100"
    if p_c > 0.5:
        return f"-{round(100.0 * p_c / (1.0 - p_c))}"
    return f"+{round(100.0 * (1.0 - p_c) / p_c)}"


def _paint(text: str, code: str, *, color: bool) -> str:
    if not color or not code:
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def _truncate(text: str, max_len: int, *, ellipsis: str = "…") -> str:
    if max_len <= 0:
        return ""
    if _display_width(text) <= max_len:
        return text
    ell_w = _display_width(ellipsis)
    if max_len <= ell_w:
        out: list[str] = []
        w = 0
        for ch in text:
            cw = _char_width(ch)
            if w + cw > max_len:
                break
            out.append(ch)
            w += cw
        return "".join(out)
    budget = max_len - ell_w
    out = []
    w = 0
    for ch in text:
        cw = _char_width(ch)
        if w + cw > budget:
            break
        out.append(ch)
        w += cw
    return "".join(out) + ellipsis


def _format_decimal(dec: float) -> str:
    if not math.isfinite(dec):
        return "  n/a"
    if dec >= 1000.0:
        return f"{dec:>5.0f}"
    if dec >= 100.0:
        return f"{dec:>5.1f}"
    return f"{dec:>5.2f}"


def _format_player_label(
    player: Mapping[str, Any], width: int = _NAME_WIDTH, *, ellipsis: str = "…"
) -> str:
    name = _sanitize_text(player.get("name")) or "Unknown"
    rank = player.get("rank")
    if rank is not None:
        try:
            rank_f = float(rank)
            if math.isfinite(rank_f) and rank_f > 0.0:
                suffix = f" (#{round(rank_f)})"
                if _display_width(name) + _display_width(suffix) <= width:
                    return name + suffix
                if width > _display_width(suffix) + 1:
                    return (
                        _truncate(name, width - _display_width(suffix), ellipsis=ellipsis) + suffix
                    )
        except (TypeError, ValueError):
            pass
    return _truncate(name, width, ellipsis=ellipsis)


def _indoor_label(indoor: Any) -> str | None:
    if indoor is True or indoor == 1:
        return "Indoor"
    if indoor is False or indoor == 0:
        return "Outdoor"
    return None


def _box_line(styled: str, visible_len: int, *, vbar: str = "│") -> str:
    pad = max(0, _INNER_WIDTH - visible_len)
    return f"{vbar} {styled}{' ' * pad} {vbar}"


def _wrap_plain(text: str, *, code: str = "", color: bool = False, vbar: str = "│") -> list[str]:
    clean = _sanitize_text(text)
    wrapped = textwrap.wrap(clean, width=_INNER_WIDTH, break_long_words=True) or [""]
    return [
        _box_line(_paint(line, code, color=color), _display_width(line), vbar=vbar)
        for line in wrapped
    ]


def _safe_float_or(value: Any, default: float) -> float:
    if value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def format_match_card(
    prediction: Mapping[str, Any], *, color: bool = False, ascii_only: bool = False
) -> str:
    """Render a crisp box-drawn terminal match card for an Alcaraz 5.0 prediction."""
    if ascii_only:
        tl, hbar, tr, ml_c, mr_c, bl, br, vbar = "+", "-", "+", "+", "+", "+", "+", "|"
        dot, fill_ch, empty_ch, arrow, geq, ellipsis, emdash = "|", "#", ".", "->", ">=", "...", "-"
    else:
        tl, hbar, tr, ml_c, mr_c, bl, br, vbar = "┌", "─", "┐", "├", "┤", "└", "┘", "│"
        dot, fill_ch, empty_ch, arrow, geq, ellipsis, emdash = "·", "█", "░", "→", "≥", "…", "—"

    top = f"{tl}{hbar * (_CARD_WIDTH - 2)}{tr}"
    sep = f"{ml_c}{hbar * (_CARD_WIDTH - 2)}{mr_c}"
    bot = f"{bl}{hbar * (_CARD_WIDTH - 2)}{br}"
    lines: list[str] = [top]

    # 1. Title banner
    raw_version = _sanitize_text(prediction.get("model_version")) or "5.0"
    version = raw_version
    if version.lower().startswith("alcaraz"):
        version = version[7:].lstrip("-_ ").strip() or "5.0"
    is_demo = bool(prediction.get("is_demo", False))
    base_title = f"ALCARAZ {version}  {dot}  MATCH CARD"
    if is_demo:
        badge = f"[DEMO {emdash} SYNTHETIC DATA]"
        plain_title = f"{base_title}  {badge}"
        styled_title = (
            f"{_paint(base_title, '1;36', color=color)}  {_paint(badge, '1;33', color=color)}"
        )
    else:
        plain_title = base_title
        styled_title = _paint(base_title, "1;36", color=color)
    lines.append(_box_line(styled_title, _display_width(plain_title), vbar=vbar))

    # 2. Context line
    ctx_parts: list[str] = []
    tournament = _sanitize_text(prediction.get("tournament"))
    if tournament:
        ctx_parts.append(tournament)
    surface = _sanitize_text(prediction.get("surface"))
    if surface:
        ctx_parts.append(surface)
    ind_txt = _indoor_label(prediction.get("indoor"))
    if ind_txt:
        ctx_parts.append(ind_txt)
    best_of = prediction.get("best_of")
    bo_int: int | None = None
    if best_of is not None and str(best_of).strip() != "":
        try:
            bo_int = int(best_of)
        except (TypeError, ValueError):
            bo_int = None
    if bo_int is not None:
        ctx_parts.append(f"BO{bo_int}")
    tier = _sanitize_text(prediction.get("tier"))
    if tier and tier.lower() != "tour":
        ctx_parts.append(tier.title())
    match_date = _sanitize_text(prediction.get("match_date"))
    if match_date:
        ctx_parts.append(match_date)
    if ctx_parts:
        lines.extend(_wrap_plain(f"  {dot}  ".join(ctx_parts), code="2", color=color, vbar=vbar))

    # 3. Win Probability & Fair Odds
    lines.append(sep)
    hdr_ml = "WIN PROBABILITY & FAIR ODDS"
    lines.append(_box_line(_paint(hdr_ml, "1", color=color), _display_width(hdr_ml), vbar=vbar))

    player_a = prediction.get("player_a") or {}
    player_b = prediction.get("player_b") or {}
    ml = prediction.get("moneyline") or {}
    p_a = _safe_float_or(ml.get("p_a"), 0.5)
    p_b = _safe_float_or(ml.get("p_b"), 1.0 - p_a)

    def _dec_for(key: str, prob: float) -> float:
        raw = ml.get(key)
        if raw is not None:
            return _safe_float_or(raw, fair_decimal_odds(prob))
        return fair_decimal_odds(prob)

    def _amer_for(key: str, prob: float) -> str:
        raw = ml.get(key)
        if raw is not None and _sanitize_text(raw):
            return _sanitize_text(raw)
        return fair_american_odds(prob)

    rows_ml = [
        (
            player_a,
            p_a,
            _dec_for("fair_decimal_a", p_a),
            _amer_for("fair_american_a", p_a),
            p_a >= p_b,
        ),
        (
            player_b,
            p_b,
            _dec_for("fair_decimal_b", p_b),
            _amer_for("fair_american_b", p_b),
            p_b > p_a,
        ),
    ]
    formatted_ml = [
        (p_info, prob, _format_decimal(dec), f"{amer:>6s}", is_fav)
        for p_info, prob, dec, amer, is_fav in rows_ml
    ]
    dec_w = max(5, *(_display_width(d) for _, _, d, _, _ in formatted_ml))
    amer_w = max(6, *(_display_width(a) for _, _, _, a, _ in formatted_ml))
    name_w = max(8, _INNER_WIDTH - (1 + 6 + 2 + _BAR_WIDTH + 2 + dec_w + 2 + amer_w))
    for p_info, prob, dec_raw, amer_raw, is_fav in formatted_ml:
        label = _pad_right(_format_player_label(p_info, width=name_w, ellipsis=ellipsis), name_w)
        pct = f"{prob * 100.0:>5.1f}%"
        prob_clamped = min(max(prob, 0.0), 1.0) if math.isfinite(prob) else 0.5
        filled = round(prob_clamped * _BAR_WIDTH)
        bar_plain = fill_ch * filled + empty_ch * (_BAR_WIDTH - filled)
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
            lines.append(_box_line(styled, _display_width(plain), vbar=vbar))
        else:
            lines.append(_box_line(plain, _display_width(plain), vbar=vbar))

    # 4. Props (Separate Head)
    lines.append(sep)
    hdr_props = f"PROPS  {dot}  SEPARATE HEAD (BO3)"
    lines.append(
        _box_line(_paint(hdr_props, "1", color=color), _display_width(hdr_props), vbar=vbar)
    )
    props_bo3 = prediction.get("props_bo3")
    if bo_int == 3 and isinstance(props_bo3, Mapping):
        prop_rows: list[tuple[str, float]] = []
        for pkey, plbl in (
            ("p_any_tb", f"Tiebreak in match ({geq}1 TB)"),
            ("p_over_21_5", "Over 21.5 games (BO3)"),
            ("p_over_22_5", "Over 22.5 games (BO3)"),
            ("p_over_23_5", "Over 23.5 games (BO3)"),
        ):
            if props_bo3.get(pkey) is not None:
                pv = _safe_float_or(props_bo3[pkey], math.nan)
                if math.isfinite(pv):
                    prop_rows.append((plbl, pv))

        if prop_rows and prop_rows[0][0].startswith("Tiebreak"):
            lbl, p_val = prop_rows[0]
            dec_s = _format_decimal(fair_decimal_odds(p_val))
            am_s = f"{fair_american_odds(p_val):>6s}"
            row_txt = f"{_pad_right(lbl, 42)} {p_val * 100.0:>5.1f}%  {dec_s}  {am_s}"
            lines.append(_box_line(row_txt, _display_width(row_txt), vbar=vbar))
            prop_rows = prop_rows[1:]

        if props_bo3.get("e_games") is not None:
            eg = _safe_float_or(props_bo3["e_games"], math.nan)
            if math.isfinite(eg):
                eg_txt = f"{'Expected total games (BO3)':<42s} {eg:>5.1f} games"
                lines.append(_box_line(eg_txt, _display_width(eg_txt), vbar=vbar))

        for lbl, p_val in prop_rows:
            dec_s = _format_decimal(fair_decimal_odds(p_val))
            am_s = f"{fair_american_odds(p_val):>6s}"
            row_txt = f"{_pad_right(lbl, 42)} {p_val * 100.0:>5.1f}%  {dec_s}  {am_s}"
            lines.append(_box_line(row_txt, _display_width(row_txt), vbar=vbar))
    else:
        props_note = _sanitize_text(prediction.get("props_note"))
        if props_note:
            note_txt = props_note
        elif bo_int is not None and bo_int != 3:
            note_txt = f"BO3-only head; omitted for best-of-{bo_int}."
        else:
            note_txt = "BO3-only head; omitted."
        lines.extend(_wrap_plain(note_txt, code="2", color=color, vbar=vbar))

    # 5. Completion Risk (Aggregate Match-Level Only — NEVER display player names/IDs/side risks)
    lines.append(sep)
    hdr_risk = f"COMPLETION RISK  {dot}  AGGREGATE MATCH-LEVEL ONLY"
    lines.append(_box_line(_paint(hdr_risk, "1", color=color), _display_width(hdr_risk), vbar=vbar))
    risk = prediction.get("completion_risk")
    if isinstance(risk, Mapping):
        p_inc = _safe_float_or(risk.get("p_incomplete"), 0.0)
        p_b1 = _safe_float_or(risk.get("p_before_set1"), 0.0)
        p_a1 = _safe_float_or(risk.get("p_after_set1"), 0.0)
        risk_line = (
            f"Match completion risk: {p_inc:.1%} "
            f"(~{p_b1:.1%} before Set 1 ends, ~{p_a1:.1%} after Set 1)"
        )
        lines.extend(_wrap_plain(risk_line, color=False, vbar=vbar))
        settlement_note = _sanitize_text(risk.get("settlement_note"))
        if settlement_note:
            lines.extend(_wrap_plain(settlement_note, code="2", color=color, vbar=vbar))
    else:
        lines.extend(
            _wrap_plain("Match completion risk unavailable.", code="2", color=color, vbar=vbar)
        )

    # 6. Top Drivers
    lines.append(sep)
    hdr_drv = "TOP DRIVERS"
    lines.append(_box_line(_paint(hdr_drv, "1", color=color), _display_width(hdr_drv), vbar=vbar))
    drivers = list(prediction.get("top_drivers") or [])[:4]
    if drivers:
        for drv in drivers:
            label = _sanitize_text(drv.get("label"))
            favors = _sanitize_text(drv.get("favors"))
            delta = _safe_float_or(drv.get("delta_logit"), 0.0)
            detail = _sanitize_text(drv.get("detail"))
            core = (
                f"{_pad_right(_truncate(label, 28, ellipsis=ellipsis), 28)} "
                f"{arrow} {_pad_right(_truncate(favors, 18, ellipsis=ellipsis), 18)} {delta:+.2f}"
            )
            core_w = _display_width(core)
            if detail:
                rem = _INNER_WIDTH - core_w - 2
                if rem >= 8:
                    plain = f"{core}  {_truncate(detail, rem, ellipsis=ellipsis)}"
                    lines.append(_box_line(plain, _display_width(plain), vbar=vbar))
                else:
                    lines.append(_box_line(core, core_w, vbar=vbar))
                    lines.extend(_wrap_plain(f"  {detail}", code="2", color=color, vbar=vbar))
            else:
                lines.append(_box_line(core, core_w, vbar=vbar))
    else:
        lines.extend(_wrap_plain("No top drivers available.", code="2", color=color, vbar=vbar))

    # 7. Footer
    lines.append(sep)
    data_cutoff = _sanitize_text(prediction.get("data_cutoff")) or "unknown"
    raw_prec = prediction.get("precedence_applied")
    try:
        prec = int(raw_prec) if raw_prec is not None else 0
    except (TypeError, ValueError):
        prec = 0
    footer = (
        f"Data cutoff: {data_cutoff}  {dot}  Same-event prior rounds: {prec}  {dot}  Research only."
    )
    lines.extend(_wrap_plain(footer, code="2", color=color, vbar=vbar))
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
