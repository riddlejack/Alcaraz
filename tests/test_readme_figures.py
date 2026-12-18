"""Checks for the deterministic README SVG figures, demo fixture, and screening ledger."""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import tennislab

ROOT = Path(".").resolve()
TOOL = ROOT / "tools" / "render_readme_figures.py"
README_SVGS = (
    ROOT / "docs" / "assets" / "alcaraz-2026-slams.svg",
    ROOT / "docs" / "assets" / "alcaraz-climb.svg",
    ROOT / "docs" / "assets" / "alcaraz-models.svg",
    ROOT / "docs" / "assets" / "alcaraz-2026.svg",
)


def _assert_nested_close(observed: Any, expected: Any, path: str = "$") -> None:
    if isinstance(expected, dict):
        assert isinstance(observed, dict) and set(observed) == set(expected), (
            f"dict mismatch at {path}"
        )
        for key in expected:
            _assert_nested_close(observed[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(observed, list) and len(observed) == len(expected), (
            f"list mismatch at {path}"
        )
        for idx, (obs_i, exp_i) in enumerate(zip(observed, expected, strict=True)):
            _assert_nested_close(obs_i, exp_i, f"{path}[{idx}]")
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        assert observed == expected, f"value mismatch at {path}: {observed!r} != {expected!r}"
    elif isinstance(expected, int | float):
        assert isinstance(observed, int | float) and not isinstance(observed, bool), (
            f"type mismatch at {path}"
        )
        assert math.isclose(float(observed), float(expected), rel_tol=0.0, abs_tol=1e-12), (
            f"float mismatch at {path}: {observed!r} != {expected!r}"
        )
    else:
        assert observed == expected, f"mismatch at {path}"


def test_demo_prediction_fixture_matches_live_inference() -> None:
    fixture = json.loads(
        (ROOT / "data/sample_v5/demo_prediction_ab.json").read_text(encoding="utf-8")
    )
    live = tennislab.predict_match("Player A", "Player B", surface="hard", demo=True).to_dict()
    _assert_nested_close(live, fixture)


def test_readme_svgs_match_committed_jsons() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"


def test_readme_svgs_are_valid_self_contained_xml() -> None:
    external_asset = re.compile(r'(?:href|src)\s*=\s*["\']\s*(?:https?:)?//|<script\b', re.I)
    forbidden_player_hazard = re.compile(
        r"\b(?:retire_prob_[ab]|player_[ab]_retire|injury_badge|p_retire_[ab])\b", re.I
    )
    for svg_path in README_SVGS:
        text = svg_path.read_text(encoding="utf-8")
        tree = ET.fromstring(text)
        assert tree.tag.endswith("svg"), f"{svg_path} root is not <svg>"
        assert not external_asset.search(text), f"{svg_path} references an external asset or script"
        assert not forbidden_player_hazard.search(text), f"{svg_path} leaks per-player hazard label"


def test_screening_ledger_integrity_and_scope() -> None:
    ledger_path = ROOT / "docs/benchmarks/screened_models_2026_12.json"
    raw = ledger_path.read_text(encoding="utf-8")
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", raw), "email found in screening ledger"
    assert not re.search(r"\b(?:kalshi|novig|polymarket)\b", raw, re.I), (
        "restricted prediction-market venue referenced in public screening ledger"
    )
    data = json.loads(raw)
    for section in (
        "paired_retested_repos",
        "screened_stats_only_with_market_gap",
        "screened_stats_only_no_market_ref",
        "excluded_leaks",
        "excluded_odds_or_offscope",
    ):
        entries = data[section]
        assert entries, f"empty section {section}"
        for item in entries:
            assert item.get("repo") and item.get("commit") and item.get("url"), (
                f"incomplete entry in {section}: {item}"
            )


def test_grand_slams_2026_receipt_integrity() -> None:
    receipt_path = ROOT / "docs/benchmarks/grand_slams_2026_v5.json"
    raw = receipt_path.read_text(encoding="utf-8")
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", raw), "email found in Grand Slams receipt"
    data = json.loads(raw)
    slams = data["slams"]
    assert len(slams) == 4
    assert sum(int(s["n_completed"]) for s in slams) == int(data["overall_4_slams"]["n_completed"])
    assert sum(int(s["v5_optc"]["correct"]) for s in slams) == int(
        data["overall_4_slams"]["v5_optc"]["correct"]
    )
    assert sum(1 for s in slams if s["final"]["v5_optc_called"]) == int(
        data["overall_4_slams"]["finals_called_v5_optc"]
    )


def test_readme_has_no_markdown_tables_or_broken_local_links() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not re.search(r"^\s*\|[\s:\-|]+\|\s*$", readme, re.M), "Markdown table left in README.md"
    assert not re.search(r"[┌┐└┘├┤┬┴┼│─]", readme), "ASCII box-drawing art left in README.md"
    for match in re.finditer(r"!?\[[^\]]*\]\(([^)]+)\)", readme):
        target = match.group(1).strip()
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        rel = target.split("#", 1)[0]
        assert (ROOT / rel).is_file(), f"broken local link/image in README.md: {target}"
