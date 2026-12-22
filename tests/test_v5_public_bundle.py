"""The public bundle holds player summaries only, and tournaments get their own surface."""

from __future__ import annotations

import datetime as dt
import json
import random
from collections import Counter, defaultdict

import pytest

import tennislab
from tennislab import cli
from tennislab.alltier import hazard_v5, public_state, state_v5, tournaments_v5
from tennislab.alltier.source import to_day
from tests.test_v5_alltier import _make_record

COUNT_GROUPS = "cr st an bp tb cr_ind st_ind tour ytd cr_sf st_sf st_ven".split()


def _season() -> tuple[state_v5.V5StreamBundle, hazard_v5.HazardStreamV5, dict, list]:
    rng = random.Random(7)
    streams, hazard = state_v5.V5StreamBundle(), hazard_v5.HazardStreamV5()
    counts: dict[str, Counter] = defaultdict(Counter)
    start = to_day(dt.date(2024, 1, 2))
    records = []
    for i in range(160):
        winner, loser = rng.sample(range(1, 9), 2)
        if i == 100:
            loser = 99  # a player with a single match
        surface = rng.choice(["Hard", "Hard", "Clay"])
        rec = _make_record(
            row_id=f"t:{i}",
            tourney_id=f"2024-{100 + i // 8}",
            query_day=start + 2 * i,
            winner_id=winner,
            loser_id=loser,
            surface=surface,
            w_svwon=float(rng.randint(38, 50)),
            l_svwon=float(rng.randint(28, 38)),
        )
        records.append(rec)
        streams.release(rec)
        hazard.observe_match(
            day=rec.query_day,
            tourney_id=rec.tourney_id,
            round_sort=rec.round_sort,
            tier=rec.tier,
            status=rec.status,
            winner_id=winner,
            loser_id=loser,
            best_of=rec.best_of,
            completed_sets=rec.sw + rec.sl,
            total_games=int(rec.gw + rec.gl),
            minutes=rec.minutes,
        )
        for pid in (winner, loser):
            for group in ("cr", "st", "an", "bp", "tb", "tour", "ytd"):
                counts[group][pid] += 1
            counts["cr_sf"][pid, surface] += 1
            counts["st_sf"][pid, surface] += 1
    streams.cutoff_day = records[-1].avail_day
    return streams, hazard, counts, records


def test_public_summary_has_no_match_rows_and_forecasts_stay_close() -> None:
    streams, hazard, counts, records = _season()
    state = public_state.summarise_state(streams, counts)
    risk = public_state.summarise_hazard(hazard, streams.cutoff_day)
    for data in (state, risk):
        public_state.check_no_match_rows(data)
        assert "h2h" not in json.dumps(data)
        assert "2024-1" not in json.dumps(data)
        assert "99" not in data["players"]
    restored = state_v5.V5StreamBundle.from_dict(json.loads(json.dumps(state)))
    assert restored.base.h2h == {}
    probe = _make_record(
        row_id="t:x",
        tourney_id="2024-900",
        query_day=streams.cutoff_day + 1,
        winner_id=1,
        loser_id=2,
    )
    q = state_v5.query_from_record(probe)
    old, _, _ = streams.extract_raw(q)
    new, _, _ = restored.extract_raw(q)
    cols = state_v5.SIGNED_COLS_V5
    for name in ("elo_all_logit", "p4b_k25_match_logit_att", "oa_match_logit"):
        if name in cols:
            assert new[cols.index(name)] == pytest.approx(old[cols.index(name)], abs=0.02)
    streams.base.h2h.clear()
    no_h2h, _, _ = streams.extract_raw(q)
    i = cols.index("h2h_share_c")
    assert new[i] == no_h2h[i] == 0.0
    risk_stream = hazard_v5.HazardStreamV5.from_dict(json.loads(json.dumps(risk)))
    assert risk_stream._states[1].career_started == hazard._states[1].career_started


def test_stand_in_days_never_shorten_a_layoff() -> None:
    bins = ((0, 6, 0), (7, 13, 0), (14, 89, 6))
    days = public_state._spread(1000, bins, 9)
    assert max(days) == 1000 - (7 * 9 + 3)
    assert len(days) == 6 and min(days) >= 1000 - 89


def test_one_match_cannot_be_read_off_by_subtraction() -> None:
    streams, _, counts, records = _season()
    # Player 1 plays one match on grass: total less hard and clay would be its serve line.
    grass = _make_record(
        row_id="t:grass",
        tourney_id="2024-540",
        query_day=records[-1].query_day + 2,
        winner_id=1,
        loser_id=2,
        surface="Grass",
        w_svwon=49.0,
    )
    streams.release(grass)
    streams.cutoff_day = grass.avail_day
    for pid in (1, 2):
        for group in ("cr", "st", "an", "bp", "tb", "tour", "ytd"):
            counts[group][pid] += 1
        counts["cr_sf"][pid, "Grass"] += 1
        counts["st_sf"][pid, "Grass"] += 1
    state = public_state.summarise_state(streams, counts)
    public_state.check_no_match_rows(state)
    cols = state["columns"]
    player = dict(zip(cols["players"], state["players"]["1"], strict=True))
    rows = {
        key.split("|")[1]: dict(zip(cols["surfaces"], vals, strict=True))
        for key, vals in state["surfaces"].items()
        if key.startswith("1|")
    }
    assert rows["Grass"]["n"] == public_state.FEW and not any(state["surfaces"]["1|Grass"][1:])
    for total, part in (("sv_pt", "sv_n"), ("sv_w", "sv_w"), ("rt_pt", "rt_n"), ("rt_w", "rt_w")):
        published = sum(rows[sf][part] for sf in ("Hard", "Clay"))
        assert player[total] == pytest.approx(published, rel=1e-4)
    assert streams.p2ac.players[1].sv_pt > player["sv_pt"] + 40  # the grass match is left out

    player_row = state["players"]["1"]
    player_row[cols["players"].index("base_sv_n")] *= 1.1
    with pytest.raises(ValueError, match="do not match its surfaces"):
        public_state.check_no_match_rows(state)


def test_a_total_that_is_really_one_recent_match_is_held_back() -> None:
    streams, _, counts, records = _season()
    # Six years later the old matches have faded; one new match would be nearly the whole total.
    late = _make_record(
        row_id="t:late",
        tourney_id="2030-339",
        query_day=records[-1].query_day + 2200,
        winner_id=1,
        loser_id=2,
        surface="Clay",
    )
    streams.release(late)
    streams.cutoff_day = late.avail_day
    state = public_state.summarise_state(streams, counts)
    cols = state["columns"]
    player = dict(zip(cols["players"], state["players"]["1"], strict=True))
    clay = dict(zip(cols["surfaces"], state["surfaces"]["1|Clay"], strict=True))
    assert clay["n"] > 5 and clay["elo"] is not None
    assert clay["sv_n"] is None and player["base_sv_n"] is None and player["sv_pt"] is None


def test_overlapping_win_totals_never_leave_a_few_matches() -> None:
    row = dict.fromkeys(public_state.PLAYER_COLS)
    row.update(tour_w=30, tour_n=44, slam_w=12, slam_n=20, bo5_w=13, bo5_n=21)
    row.update(n_form=25, win5=0.4, win10=0.5, win25=0.6, ytd_weight=11.0, ytd_win_weight=8.0)
    events = {"580": [5, 9], "540": [5, 8], "0403": [14, 21]}
    public_state._close_gaps(row, {}, events, 60, 11, 5)
    assert (row["slam_w"], row["slam_n"]) == (10, 17)  # three other Slam matches dropped
    assert (row["bo5_w"], row["bo5_n"]) == (10, 17)
    assert (row["tour_w"], row["tour_n"]) == (30, 44)  # 6 matches outside the listed events
    assert row["ytd_win_weight"] == 5.5  # the last ten matches stand in for the last eleven


def test_check_rejects_a_table_keyed_by_two_players() -> None:
    streams, _, counts, _ = _season()
    state = public_state.summarise_state(streams, counts)
    state["players"]["1|2"] = next(iter(state["players"].values()))
    with pytest.raises(ValueError, match="names more than a player"):
        public_state.check_no_match_rows(state)


@pytest.mark.parametrize(
    ("name", "surface"),
    [
        ("Wimbledon", "Grass"),
        ("wimbledon championships", "Grass"),
        ("Roland Garros", "Clay"),
        ("French Open", "Clay"),
        ("US Open", "Hard"),
        ("Australian Open", "Hard"),
        ("Monte-Carlo", "Clay"),
        ("Rome", "Clay"),
        ("Italian Open", "Clay"),
        ("Madrid", "Clay"),
        ("Madrid Open", "Clay"),
        ("Shanghai", "Hard"),
        ("Queen's Club", "Grass"),
        ("'s-Hertogenbosch", "Grass"),
        ("Halle", "Grass"),
        ("Indian Wells", "Hard"),
        ("Paris", "Hard"),
        (None, "Hard"),
    ],
)
def test_tournament_sets_the_surface(name: str | None, surface: str) -> None:
    assert tournaments_v5.surface_for(name) == surface


def test_cli_uses_the_tournament_surface(capsys: pytest.CaptureFixture[str]) -> None:
    base = ["predict", "Player A", "Player B", "--demo", "--json"]
    assert cli.main([*base, "--tournament", "Wimbledon"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["surface"], out["best_of"]) == ("Grass", 5)
    assert cli.main([*base, "--tournament", "Wimbledon", "--surface", "clay"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["surface"] == "Clay"
    assert "Wimbledon is played on grass" in captured.err
    assert cli.main([*base, "--tournament", "Nowhere Cup"]) == 2
    assert "add --surface" in capsys.readouterr().err
    assert cli.main([*base, "--tournament", "Nowhere Cup", "--surface", "clay"]) == 0


def test_python_call_uses_the_tournament_surface() -> None:
    pred = tennislab.predict_match("Player A", "Player B", tournament="Roland Garros", demo=True)
    assert (pred.surface, pred.best_of) == ("Clay", 5)
