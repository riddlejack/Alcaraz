"""Generate the MIT-licensed synthetic Alcaraz 5.0 demo archive and bundle under data/sample_v5.

Every player name, rating, scoreline, and serve count is 100% synthetic (zero real player rows,
zero third-party archive data). The committed demo bundle uses plain JSON (no pickle/joblib/CBM)
so ``alcaraz predict "Player A" "Player B" --surface hard --demo`` works out of the box in
milliseconds; ``make reproduce-v5`` trains the full three-family stack on the synthetic CSVs.
"""

from __future__ import annotations

import csv
import math
import shutil
from pathlib import Path

import numpy as np

from tennislab.alltier.ensemble_v5 import train_v5_bundle

PLAYERS = [
    # (id, first, last, hand, dob, ioc, height, base_skill, serve_bias, clay_bias, rank, pts)
    (1001, "Player", "A", "R", "20010314", "AUS", 185, 0.34, 0.05, 0.04, 2, 8900),
    (1002, "Player", "B", "R", "20000819", "CAN", 188, 0.28, 0.08, -0.04, 4, 7400),
    (1003, "Player", "C", "L", "19980522", "ESP", 182, 0.18, -0.02, 0.14, 9, 4100),
    (1004, "Player", "D", "R", "19971104", "USA", 198, 0.14, 0.18, -0.10, 14, 2950),
    (1005, "Alex", "North", "R", "19990112", "GBR", 180, 0.04, -0.04, 0.02, 28, 1650),
    (1006, "Sam", "North", "L", "20020608", "GBR", 184, -0.02, 0.01, -0.01, 44, 1180),
    (1007, "Jordan", "Vale", "R", "19960927", "FRA", 186, -0.08, 0.03, 0.06, 63, 860),
    (1008, "Casey", "Brook", "R", "20030417", "GER", 190, -0.14, 0.06, -0.02, 88, 640),
    (1009, "Morgan", "Ridge", "R", "20040203", "JPN", 178, -0.22, -0.06, 0.03, 128, 460),
    (1010, "Taylor", "Crest", "R", "19951211", "ITA", 192, -0.26, 0.10, -0.06, 162, 340),
]

HEADER = [
    "tourney_id",
    "tourney_name",
    "surface",
    "draw_size",
    "tourney_level",
    "tourney_date",
    "match_num",
    "winner_id",
    "winner_seed",
    "winner_entry",
    "winner_name",
    "winner_hand",
    "winner_ht",
    "winner_ioc",
    "winner_age",
    "loser_id",
    "loser_seed",
    "loser_entry",
    "loser_name",
    "loser_hand",
    "loser_ht",
    "loser_ioc",
    "loser_age",
    "score",
    "best_of",
    "round",
    "minutes",
    "w_ace",
    "w_df",
    "w_svpt",
    "w_1stIn",
    "w_1stWon",
    "w_2ndWon",
    "w_SvGms",
    "w_bpSaved",
    "w_bpFaced",
    "l_ace",
    "l_df",
    "l_svpt",
    "l_1stIn",
    "l_1stWon",
    "l_2ndWon",
    "l_SvGms",
    "l_bpSaved",
    "l_bpFaced",
    "winner_rank",
    "winner_rank_points",
    "loser_rank",
    "loser_rank_points",
]

EVENTS = [
    # (code, name, surface, draw, level, mmdd, best_of)
    ("580", "Australian Open", "Hard", 128, "G", "0115", 5),
    ("407", "Rotterdam", "Hard", 32, "A", "0212", 3),
    ("404", "Indian Wells Masters", "Hard", 96, "M", "0306", 3),
    ("410", "Monte Carlo Masters", "Clay", 64, "M", "0408", 3),
    ("520", "Roland Garros", "Clay", 128, "G", "0527", 5),
    ("540", "Wimbledon", "Grass", 128, "G", "0701", 5),
    ("421", "Canada Masters", "Hard", 64, "M", "0805", 3),
    ("560", "US Open", "Hard", 128, "G", "0826", 5),
    ("352", "Paris Masters", "Hard", 64, "M", "1028", 3),
]

CHALL_EVENTS = [
    ("901", "Rotterdam CH", "Hard", 32, "C", "0219", 3),
    ("902", "Lyon CH", "Clay", 32, "C", "0610", 3),
    ("903", "Nordic CH", "Carpet", 32, "C", "1104", 3),
]


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _make_serve_block(rng: np.random.Generator, p_srv: float, n_pts: int, n_gms: int) -> list[int]:
    first_in = int(rng.binomial(n_pts, 0.62))
    second = n_pts - first_in
    p1 = min(0.88, max(0.50, p_srv + 0.11))
    p2 = min(0.72, max(0.32, p_srv - 0.12))
    first_won = int(rng.binomial(first_in, p1))
    second_won = int(rng.binomial(second, p2))
    ace = int(min(first_won, rng.binomial(max(1, first_in), 0.14)))
    df = int(min(second - second_won, rng.binomial(max(1, second), 0.10)))
    bp_faced = int(rng.integers(1, 10))
    bp_saved = int(rng.binomial(bp_faced, 0.62))
    return [ace, df, n_pts, first_in, first_won, second_won, n_gms, bp_saved, bp_faced]


def _make_score(
    rng: np.random.Generator, bo: int, margin: float, retired: bool
) -> tuple[str, int, int]:
    if retired:
        return "6-4 2-1 RET", 7, 6
    sets_needed = 3 if bo == 5 else 2
    p_set = _sigmoid(0.9 + 2.2 * abs(margin))
    w_s = l_s = 0
    w_g = l_g = 0
    tokens: list[str] = []
    while w_s < sets_needed:
        need_win = (l_s == sets_needed - 1) or (rng.random() < p_set)
        if need_win:
            opt = rng.choice(
                ["6-2", "6-3", "6-4", "7-5", "7-6(4)"], p=[0.12, 0.22, 0.30, 0.12, 0.24]
            )
            tokens.append(str(opt))
            a, b = (int(x.split("(")[0]) for x in str(opt).split("-"))
            w_g += a
            l_g += b
            w_s += 1
        else:
            opt = rng.choice(["4-6", "3-6", "6-7(5)"], p=[0.42, 0.28, 0.30])
            tokens.append(str(opt))
            a, b = (int(x.split("(")[0]) for x in str(opt).split("-"))
            w_g += a
            l_g += b
            l_s += 1
    return " ".join(tokens), w_g, l_g


def _build_row(
    rng: np.random.Generator,
    *,
    yr: int,
    tid: str,
    tname: str,
    surf: str,
    draw: int,
    lvl: str,
    tdate: str,
    mnum: int,
    bo: int,
    rnd: str,
    pa: tuple,
    pb: tuple,
    force_score: str | None = None,
    w_entry: str = "",
    l_entry: str = "",
) -> list[object]:
    clay_f = 1.0 if surf == "Clay" else (-0.4 if surf == "Grass" else 0.0)
    sa = pa[7] + clay_f * pa[9]
    sb = pb[7] + clay_f * pb[9]
    diff = sa - sb
    p_a_win = _sigmoid(2.6 * diff)
    w, l_ = (pa, pb) if rng.random() < p_a_win else (pb, pa)
    w_age = round(yr - int(w[4][:4]) + 0.3, 1)
    l_age = round(yr - int(l_[4][:4]) + 0.3, 1)

    if force_score is not None:
        score = force_score
        w_blk = [""] * 9
        l_blk = [""] * 9
        mins: object = ""
    else:
        retired = (rnd not in ("F",)) and (rng.random() < 0.03)
        score, wg, lg = _make_score(rng, bo, diff, retired)
        n_pts_w = int(max(30, wg * 6 + rng.integers(-6, 8)))
        n_pts_l = int(max(30, lg * 6 + rng.integers(-6, 8)))
        pw = _sigmoid(0.62 + w[7] + w[8] - 0.5 * l_[7] + clay_f * 0.5 * w[9])
        pl = _sigmoid(0.56 + l_[7] + l_[8] - 0.5 * w[7] + clay_f * 0.5 * l_[9])
        w_blk = _make_serve_block(rng, pw, n_pts_w, max(1, (wg + lg) // 2))
        l_blk = _make_serve_block(rng, pl, n_pts_l, max(1, (wg + lg + 1) // 2))
        mins = int(min(300, max(35, round(4.2 * (wg + lg) + rng.integers(-8, 12)))))

    return [
        tid,
        tname,
        surf,
        draw,
        lvl,
        tdate,
        mnum,
        w[0],
        w[10]
        if (
            lvl in ("G", "M", "A")
            and w[10] <= 16
            and not (len(rnd) >= 2 and rnd[0] == "Q" and rnd[1:].isdigit())
        )
        else "",
        w_entry,
        f"{w[1]} {w[2]}",
        w[3],
        w[6],
        w[5],
        w_age,
        l_[0],
        l_[10]
        if (
            lvl in ("G", "M", "A")
            and l_[10] <= 16
            and not (len(rnd) >= 2 and rnd[0] == "Q" and rnd[1:].isdigit())
        )
        else "",
        l_entry,
        f"{l_[1]} {l_[2]}",
        l_[3],
        l_[6],
        l_[5],
        l_age,
        score,
        bo,
        rnd,
        mins,
        *w_blk,
        *l_blk,
        w[10],
        w[11],
        l_[10],
        l_[11],
    ]


def generate(out_root: Path) -> None:
    generated_names = (
        "synthetic_archive",
        "models",
        "directory.json",
        "hazard_head.json",
        "hazard_state.json",
        "manifest.json",
        "props.json",
        "state.json",
        "README.md",
    )
    if out_root.exists():
        # Preserve pinned verification fixtures (expected_v5.json, demo_prediction_ab.json).
        for name in generated_names:
            target = out_root / name
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
    arch = out_root / "synthetic_archive" / "atp"
    arch.mkdir(parents=True, exist_ok=True)

    with (arch / "atp_players.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(
            ["player_id", "name_first", "name_last", "hand", "dob", "ioc", "height", "wikidata_id"]
        )
        for p in PLAYERS:
            w.writerow([p[0], p[1], p[2], p[3], p[4], p[5], p[6], ""])

    rng = np.random.default_rng(20260501)
    for yr in range(2020, 2025):
        tour_rows: list[list[object]] = []
        qc_rows: list[list[object]] = []
        fut_rows: list[list[object]] = []

        for code, tname, surf, draw, lvl, mmdd, bo in EVENTS:
            tid = f"{yr}-{code}"
            tdate = f"{yr}{mmdd}"
            # Qualifying rows sharing exact parent tourney_id (exercises Option C qual -> main).
            q1 = _build_row(
                rng,
                yr=yr,
                tid=tid,
                tname=f"{tname} Q",
                surf=surf,
                draw=16,
                lvl=lvl,
                tdate=tdate,
                mnum=1,
                bo=3,
                rnd="Q1",
                pa=PLAYERS[7],
                pb=PLAYERS[9],
            )
            q2 = _build_row(
                rng,
                yr=yr,
                tid=tid,
                tname=f"{tname} Q",
                surf=surf,
                draw=16,
                lvl=lvl,
                tdate=tdate,
                mnum=2,
                bo=3,
                rnd="Q2",
                pa=PLAYERS[8],
                pb=PLAYERS[6],
            )
            qc_rows.extend([q1, q2])

            mnum = 100
            pool_p = PLAYERS[:8]
            for rnd, n_matches in (("R32", 4), ("R16", 2), ("QF", 2), ("SF", 2), ("F", 1)):
                for k in range(n_matches):
                    i, j = rng.choice(len(pool_p), size=2, replace=False)
                    tour_rows.append(
                        _build_row(
                            rng,
                            yr=yr,
                            tid=tid,
                            tname=tname,
                            surf=surf,
                            draw=draw,
                            lvl=lvl,
                            tdate=tdate,
                            mnum=mnum,
                            bo=bo,
                            rnd=rnd,
                            pa=pool_p[i],
                            pb=pool_p[j],
                            w_entry="Q" if (rnd == "R32" and k == 0) else "",
                        )
                    )
                    mnum += 1

        for code, tname, surf, draw, lvl, mmdd, bo in CHALL_EVENTS:
            tid = f"{yr}-{code}"
            tdate = f"{yr}{mmdd}"
            mnum = 10
            pool_c = PLAYERS[4:]
            for rnd, n_matches in (("R32", 3), ("R16", 2), ("QF", 2), ("SF", 1), ("F", 1)):
                for _ in range(n_matches):
                    i, j = rng.choice(len(pool_c), size=2, replace=False)
                    qc_rows.append(
                        _build_row(
                            rng,
                            yr=yr,
                            tid=tid,
                            tname=tname,
                            surf=surf,
                            draw=draw,
                            lvl=lvl,
                            tdate=tdate,
                            mnum=mnum,
                            bo=bo,
                            rnd=rnd,
                            pa=pool_c[i],
                            pb=pool_c[j],
                        )
                    )
                    mnum += 1

        # Small Futures stream including PLAYED unsplit sentinel and W/O.
        fut_rows.append(
            _build_row(
                rng,
                yr=yr,
                tid=f"{yr}-991",
                tname="Valley M15",
                surf="Hard",
                draw=32,
                lvl="15",
                tdate=f"{yr}0916",
                mnum=1,
                bo=3,
                rnd="R32",
                pa=PLAYERS[8],
                pb=PLAYERS[9],
                force_score="Played",
            )
        )
        fut_rows.append(
            _build_row(
                rng,
                yr=yr,
                tid=f"{yr}-991",
                tname="Valley M15",
                surf="Hard",
                draw=32,
                lvl="15",
                tdate=f"{yr}0916",
                mnum=2,
                bo=3,
                rnd="R16",
                pa=PLAYERS[7],
                pb=PLAYERS[8],
                force_score="W/O",
            )
        )
        for k in range(6):
            i, j = rng.choice([6, 7, 8, 9], size=2, replace=False)
            fut_rows.append(
                _build_row(
                    rng,
                    yr=yr,
                    tid=f"{yr}-991",
                    tname="Valley M15",
                    surf="Hard",
                    draw=32,
                    lvl="15",
                    tdate=f"{yr}0916",
                    mnum=3 + k,
                    bo=3,
                    rnd="R32",
                    pa=PLAYERS[i],
                    pb=PLAYERS[j],
                )
            )

        for fname, rows in (
            (f"atp_matches_{yr}.csv", tour_rows),
            (f"atp_matches_qual_chall_{yr}.csv", qc_rows),
            (f"atp_matches_futures_{yr}.csv", fut_rows),
        ):
            with (arch / fname).open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh, lineterminator="\n")
                writer.writerow(HEADER)
                writer.writerows(rows)

    # Train compact, pickle-free JSON demo bundle (Tour-LR-v2 + Props + Hazard + State).
    train_v5_bundle(
        out_root / "synthetic_archive",
        out_root,
        min_year=2020,
        max_year=2024,
        cutoff_date="2024-12-30",
        windows=(5,),
        threads=1,
        include_rankings=False,
        include_catboost=False,
        include_hgb=False,
        fit_calibration_slopes=False,
        props_min_year=2020,
        hazard_min_year=2020,
        is_demo=True,
        compress_state=False,
    )

    (out_root / "README.md").write_text(
        "# Alcaraz 5.0 Synthetic Demo Bundle (`data/sample_v5`)\n\n"
        "**License:** MIT (same as this repository).\n\n"
        "Every player, match scoreline, ranking, and serve count under `data/sample_v5/` is "
        "100% synthetic, generated deterministically by `tools/make_sample_v5.py`. It contains "
        "**zero** real player records, **zero** Jeff Sackmann archive rows, and **zero** "
        "exchange or sportsbook data.\n\n"
        "The committed demo bundle stores plain JSON weights (no pickle, joblib, or binary "
        'model blobs) so `uv run alcaraz predict "Player A" "Player B" --surface hard --demo` '
        "runs immediately on a fresh clone. `make reproduce-v5` trains all three Alcaraz 5.0 "
        "families (`CatBoost-offset`, `Tour-LR-v2`, `QualFreeHGB`) plus the props and "
        "completion-risk heads from scratch on `synthetic_archive/` and checks the pinned "
        "outputs in `expected_v5.json`.\n",
        encoding="utf-8",
    )


def main() -> None:
    cwd = Path.cwd()
    if not (cwd / "pyproject.toml").is_file():
        raise SystemExit("make_sample_v5: run from the repository root (pyproject.toml not found)")
    root = cwd / "data" / "sample_v5"
    generate(root)
    print(f"wrote synthetic demo bundle to {root}")


if __name__ == "__main__":
    main()
