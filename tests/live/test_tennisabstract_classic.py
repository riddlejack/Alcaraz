"""Offline tests for the Tennis Abstract ``player-classic.cgi`` live source adapter.

All fixtures use synthetic player slugs and synthetic ``var matchmx`` payloads; no test
touches the network.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib import request as urllib_request

import pytest

from tennislab.config import WORKSPACE_ENVIRONMENT_VARIABLE, reset_workspace_cache
from tennislab.live import cli
from tennislab.live.common import LiveConfig, LiveError, set_clock
from tennislab.live.receipts import begin_attempt, validate_attempt, write_receipt
from tennislab.live.sources import (
    TA_COOLDOWN_SECONDS,
    TA_LEGACY_ENDPOINT,
    TA_MATCH_HEAD,
    TA_MIN_INTERVAL_SECONDS,
    TA_PRIMARY_ENDPOINT,
    TA_SERVE_FIELDS,
    TA_SLOW_RESPONSE_SECONDS,
    acquire_tennisabstract_player,
    check_ta_safety_barriers,
    parse_matchmx,
    record_ta_backoff,
    tennisabstract_player_url,
    validate_serve_block_18,
)
from tennislab.live.transport import (
    RateLimitOrBackoffError,
    ReplayTransport,
    Response,
    UrllibTransport,
    decode_response_body,
    write_replay_response,
)
from tennislab.live.versions import verify_version
from tests.live import world
from tests.live.world import CONFIG, Runner

UTC = dt.UTC


def _valid_serve_counts() -> dict[str, str]:
    return {
        "aces": "6",
        "dfs": "2",
        "pts": "64",
        "firsts": "40",
        "fwon": "31",
        "swon": "14",
        "games": "10",
        "saved": "3",
        "chances": "4",
        "oaces": "4",
        "odfs": "3",
        "opts": "60",
        "ofirsts": "38",
        "ofwon": "25",
        "oswon": "11",
        "ogames": "10",
        "osaved": "2",
        "ochances": "5",
    }


def _full_matchmx_row(
    *,
    date: str = "20260803",
    tourn: str = "Sample Open",
    surf: str = "Hard",
    level: str = "A",
    wl: str = "W",
    round_code: str = "QF",
    score: str = "6-3 6-4",
    opp: str = "Synthetic Opponent One",
    matchid: str = "2026-E1-101",
    oppid: str = "300008",
    counts: dict[str, str] | None = None,
    length: int = 48,
) -> list[Any]:
    values = {
        "date": date,
        "tourn": tourn,
        "surf": surf,
        "level": level,
        "wl": wl,
        "rank": "42",
        "seed": "5",
        "entry": "",
        "round": round_code,
        "score": score,
        "max": "3",
        "opp": opp,
        "orank": "58",
        "oseed": "",
        "oentry": "",
        "ohand": "R",
        "obday": "20000101",
        "oht": "185",
        "ocountry": "SYN",
        "oactive": "1",
        "time": "88",
        **_valid_serve_counts(),
        "obackhand": "2",
        "chartlink": "",
        "pslink": "",
        "whserver": "",
        "matchid": matchid,
        "wh": "",
        "roundnum": "3",
        "matchnum": "101",
        "oppid": oppid,
    }
    if counts is not None:
        values.update(counts)
    row: list[Any] = [values[col] for col in TA_MATCH_HEAD]
    if length < len(row):
        return row[:length]
    if length > len(row):
        return row + ["extra"] * (length - len(row))
    return row


def _wrap_html(rows: list[list[Any]]) -> str:
    payload = json.dumps(rows)
    return (
        "<!doctype html><html><head><script>\n"
        f"var matchmx = {payload};\n"
        "var other = 1;\n"
        "</script></head><body>synthetic</body></html>\n"
    )


@contextmanager
def _workspace_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: dt.datetime | None = None
) -> Any:
    workspace = world.build_workspace(tmp_path)
    monkeypatch.setenv(WORKSPACE_ENVIRONMENT_VARIABLE, str(workspace))
    reset_workspace_cache()
    set_clock(lambda: moment or world.ISSUE_CLOCK)
    try:
        yield workspace, LiveConfig(workspace / CONFIG)
    finally:
        set_clock(None)
        monkeypatch.delenv(WORKSPACE_ENVIRONMENT_VARIABLE, raising=False)
        reset_workspace_cache()


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# --- URL validation ---------------------------------------------------------------------------


def test_tennisabstract_player_url_defaults_and_allows_permitted_hosts() -> None:
    assert tennisabstract_player_url("SyntheticPlayerOne") == TA_PRIMARY_ENDPOINT.format(
        slug="SyntheticPlayerOne"
    )
    assert (
        tennisabstract_player_url("Synthetic_Player-2.0")
        == "https://www.tennisabstract.com/cgi-bin/player-classic.cgi?p=Synthetic_Player-2.0"
    )
    apex = "https://tennisabstract.com/cgi-bin/wplayer-classic.cgi?p={slug}"
    assert (
        tennisabstract_player_url("SyntheticPlayerTwo", endpoint=apex)
        == "https://tennisabstract.com/cgi-bin/wplayer-classic.cgi?p=SyntheticPlayerTwo"
    )


def test_tennisabstract_player_url_legacy_gate() -> None:
    with pytest.raises(LiveError, match="jsmatches"):
        tennisabstract_player_url("SyntheticPlayerOne", endpoint=TA_LEGACY_ENDPOINT)
    assert (
        tennisabstract_player_url(
            "SyntheticPlayerOne", endpoint=TA_LEGACY_ENDPOINT, allow_legacy_stale=True
        )
        == "https://www.tennisabstract.com/jsmatches/SyntheticPlayerOne.js"
    )


@pytest.mark.parametrize(
    "bad_slug",
    [
        "../etc",
        "",
        "Synthetic Player",
        ".",
        "..",
        "a/b",
        "SyntheticPlayer?x=1",
        "SyntheticPlayer\n",
    ],
)
def test_tennisabstract_player_url_rejects_bad_slugs(bad_slug: str) -> None:
    with pytest.raises(LiveError):
        tennisabstract_player_url(bad_slug)


@pytest.mark.parametrize(
    "bad_endpoint",
    [
        "https://example.com/cgi-bin/player-classic.cgi?p={slug}",
        "https://evil.tennisabstract.com/cgi-bin/player-classic.cgi?p={slug}",
        "http://www.tennisabstract.com/cgi-bin/player-classic.cgi?p={slug}",
    ],
)
def test_tennisabstract_player_url_rejects_unpermitted_hosts_and_schemes(bad_endpoint: str) -> None:
    with pytest.raises(LiveError):
        tennisabstract_player_url("SyntheticPlayerOne", endpoint=bad_endpoint)


# --- matchmx parsing --------------------------------------------------------------------------


def test_parse_matchmx_full_core_legacy_and_coercion() -> None:
    full_49 = _full_matchmx_row(matchid="M-49", oppid="300002", length=49)
    full_49[5] = None  # rank
    full_49[21] = 7  # aces as int
    full_44 = _full_matchmx_row(matchid="M-44", length=44)
    core_39 = _full_matchmx_row(length=39)
    legacy_base = _full_matchmx_row(length=23)
    legacy_27 = legacy_base + ["chart-1", "ps-1", "wh-1", "M-27"]

    html = _wrap_html([full_49, full_44, core_39, legacy_27])
    rows = parse_matchmx(html)
    assert len(rows) == 4
    assert len(TA_MATCH_HEAD) == 48

    assert rows[0]["matchid"] == "M-49"
    assert rows[0]["oppid"] == "300002"
    assert rows[0]["rank"] == ""
    assert rows[0]["aces"] == "7"

    assert rows[1]["matchid"] == "M-44"
    assert "oppid" not in rows[1]

    assert rows[2]["ochances"] == "5"
    assert rows[2]["obackhand"] == ""
    assert rows[2]["chartlink"] == ""
    assert rows[2]["matchid"] == ""

    assert rows[3]["aces"] == "6"
    assert rows[3]["dfs"] == "2"
    assert rows[3]["pts"] == ""
    assert rows[3]["ochances"] == ""
    assert rows[3]["obackhand"] == ""
    assert rows[3]["chartlink"] == "chart-1"
    assert rows[3]["pslink"] == "ps-1"
    assert rows[3]["whserver"] == "wh-1"
    assert rows[3]["matchid"] == "M-27"


def test_parse_matchmx_absent_and_malformed() -> None:
    assert parse_matchmx("<html><body>no match data</body></html>") == []

    for bad_len in (0, 12, 26, 28, 38, 40, 43):
        with pytest.raises(LiveError, match="fields"):
            parse_matchmx(_wrap_html([["x"] * bad_len]))

    with pytest.raises(LiveError, match="malformed"):
        parse_matchmx("var matchmx = [not json;")

    with pytest.raises(LiveError, match="JSON array"):
        parse_matchmx('var matchmx = {"a": 1};')

    with pytest.raises(LiveError, match="row 0"):
        parse_matchmx('var matchmx = [{"a": 1}];')


# --- 18-field serve-block validation ----------------------------------------------------------


def test_validate_serve_block_18_valid() -> None:
    assert validate_serve_block_18(_valid_serve_counts()) is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("pts", "0"),
        ("pts", "-5"),
        ("fwon", "41"),  # > firsts (40)
        ("swon", "25"),  # > pts - firsts (24)
        ("dfs", "25"),  # > pts - firsts (24)
        ("aces", "65"),  # > pts (64)
        ("saved", "5"),  # > chances (4)
        ("games", "-1"),
        ("aces", ""),
        ("aces", "6.0"),
        ("firsts", "abc"),
        ("opts", "0"),
        ("ofwon", "39"),  # > ofirsts (38)
        ("oswon", "23"),  # > opts - ofirsts (22)
        ("odfs", "23"),  # > opts - ofirsts (22)
        ("oaces", "61"),  # > opts (60)
        ("osaved", "6"),  # > ochances (5)
        ("ogames", "-1"),
        ("ogames", ""),
    ],
)
def test_validate_serve_block_18_invalid(field: str, value: str) -> None:
    row = _valid_serve_counts()
    row[field] = value
    assert validate_serve_block_18(row) is False


# --- transport helpers ------------------------------------------------------------------------


def test_decode_response_body_and_transport_extensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = b"var matchmx = [];"
    compressed = gzip.compress(plain)

    assert decode_response_body(plain, {}) == plain
    assert decode_response_body(compressed, {"Content-Encoding": "gzip"}) == plain
    assert decode_response_body(compressed, {}) == plain
    assert decode_response_body(b"", {"Content-Encoding": "gzip"}) == b""

    with pytest.raises(LiveError, match="decompress"):
        decode_response_body(b"not-gzip-bytes", {"content-encoding": "gzip"})
    with pytest.raises(LiveError, match="decompress"):
        decode_response_body(b"\x1f\x8btruncated", {})

    resp = Response("https://example.com", 200, {}, plain, "2026-01-01T00:00:00Z", "t")
    assert resp.elapsed_seconds is None

    url = tennisabstract_player_url("SyntheticPlayerOne")
    write_replay_response(
        tmp_path,
        url,
        status=200,
        body_bytes=compressed,
        headers={"Content-Encoding": "gzip"},
        elapsed_seconds=1.25,
    )
    replayed = ReplayTransport(tmp_path).get(url)
    assert replayed.body == compressed
    assert replayed.sha256 == hashlib.sha256(compressed).hexdigest()
    assert replayed.elapsed_seconds == pytest.approx(1.25)

    captured: dict[str, Any] = {}

    class _FakeHandle(io.BytesIO):
        status = 200
        headers = {"Content-Encoding": "gzip"}

        def __enter__(self) -> _FakeHandle:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def _fake_urlopen(req: urllib_request.Request, timeout: float = 0.0) -> _FakeHandle:
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["timeout"] = timeout
        return _FakeHandle(compressed)

    monkeypatch.setattr(
        urllib_request.OpenerDirector,
        "open",
        lambda _self, req, timeout=0.0: _fake_urlopen(req, timeout=timeout),
    )
    default_transport = UrllibTransport(
        user_agent="alcaraz-test/1.0",
        min_interval_seconds=1.0,
        allowed_hosts={"www.tennisabstract.com"},
    )
    assert default_transport.accept == "application/json"
    assert default_transport.timeout == 60.0
    assert default_transport.extra_headers == {}

    custom_transport = UrllibTransport(
        user_agent="alcaraz-test/1.0",
        min_interval_seconds=3.5,
        allowed_hosts={"www.tennisabstract.com"},
        accept="text/html,application/javascript,*/*",
        extra_headers={"Accept-Encoding": "gzip"},
        timeout=15.0,
    )
    live_resp = custom_transport.get(url)
    assert live_resp.body == compressed
    assert live_resp.elapsed_seconds is not None and live_resp.elapsed_seconds >= 0.0
    assert captured["headers"]["accept"] == "text/html,application/javascript,*/*"
    assert captured["headers"]["accept-encoding"] == "gzip"
    assert captured["timeout"] == 15.0


# --- acquire_tennisabstract_player ------------------------------------------------------------


def test_acquire_happy_path_pacing_gzip_and_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_config(tmp_path, monkeypatch) as (workspace, config):
        replay = workspace / "ta_replay"
        url_one = tennisabstract_player_url("SyntheticPlayerOne", tour="ATP")
        url_two = tennisabstract_player_url("SyntheticPlayerTwo", tour="WTA")
        assert "/player-classic.cgi?" in url_one
        assert "/wplayer-classic.cgi?" in url_two

        valid_row = _full_matchmx_row(
            date="20260803", tourn="Sample Open", matchid="M-1", oppid="300008"
        )
        invalid_serve_row = _full_matchmx_row(
            date="20260804",
            tourn="Sample Open",
            matchid="M-2",
            counts={"fwon": "99"},
        )
        blank_date_row = _full_matchmx_row(date="", matchid="M-SKIP-1")
        bad_date_row = _full_matchmx_row(date="20261399", matchid="M-SKIP-2")
        html_one = _wrap_html([valid_row, invalid_serve_row, blank_date_row, bad_date_row])
        raw_one = html_one.encode("utf-8")

        html_two = _wrap_html([_full_matchmx_row(date="20260805", matchid="M-3", oppid="300001")])
        raw_two_gz = gzip.compress(html_two.encode("utf-8"))

        write_replay_response(replay, url_one, status=200, body=html_one, elapsed_seconds=0.4)
        write_replay_response(
            replay,
            url_two,
            status=200,
            body_bytes=raw_two_gz,
            headers={"Content-Encoding": "gzip"},
            elapsed_seconds=0.3,
        )

        attempt = begin_attempt(
            config, "tennisabstract_serve", purpose="unit test", transport_name="replay"
        )
        fake_clock = _FakeClock()
        rows = acquire_tennisabstract_player(
            config,
            attempt,
            ReplayTransport(replay),
            [
                {"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"},
                {"tour": "WTA", "player_id": "400001", "slug": "SyntheticPlayerTwo"},
            ],
            sleep_fn=fake_clock.sleep,
            clock_fn=fake_clock.clock,
        )

        assert len(fake_clock.sleeps) == 1
        assert fake_clock.sleeps[0] >= TA_MIN_INTERVAL_SECONDS

        assert len(rows) == 3
        first, second, third = rows
        assert first["tour"] == "ATP"
        assert first["player_id"] == "300001"
        assert first["player_slug"] == "SyntheticPlayerOne"
        assert first["event_anchor"] == "2026-08-03"
        assert first["date_basis"] == "event_anchor"
        assert first["serve_block_valid"] is True
        assert first["fields_present"] == list(TA_SERVE_FIELDS)
        assert first["fields_missing"] == []
        assert first["counts"]["p_ace"] == 6
        assert first["counts"]["o_bpFaced"] == 5
        assert first["endpoint_mode"] == "player_classic"
        assert first["retained_file"] == "ATP_SyntheticPlayerOne.html"
        assert first["retained_sha256"] == hashlib.sha256(raw_one).hexdigest()
        assert (attempt.raw_dir / "ATP_SyntheticPlayerOne.html").read_bytes() == raw_one

        assert second["match_id"] == "M-2"
        assert second["serve_block_valid"] is False

        assert third["tour"] == "WTA"
        assert third["match_id"] == "M-3"
        assert third["serve_block_valid"] is True
        assert third["retained_file"] == "WTA_SyntheticPlayerTwo.html"
        assert third["retained_sha256"] == hashlib.sha256(raw_two_gz).hexdigest()
        assert (attempt.raw_dir / "WTA_SyntheticPlayerTwo.html").read_bytes() == raw_two_gz

        attempt.finish("complete")
        write_receipt(attempt)
        validate_attempt(attempt.directory)


def test_acquire_refuses_short_interval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _workspace_config(tmp_path, monkeypatch) as (workspace, config):
        attempt = begin_attempt(
            config, "tennisabstract_serve", purpose="interval", transport_name="replay"
        )
        with pytest.raises(LiveError, match="min_interval_seconds"):
            acquire_tennisabstract_player(
                config,
                attempt,
                ReplayTransport(workspace / "ta_replay"),
                [{"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"}],
                min_interval_seconds=3.49,
            )


def test_acquire_refuses_when_stop_file_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_config(tmp_path, monkeypatch) as (workspace, config):
        stop_file = config.sub("sources", "tennisabstract_serve", "STOP")
        stop_file.parent.mkdir(parents=True, exist_ok=True)
        stop_file.write_text("halt\n", encoding="utf-8")
        transport = ReplayTransport(workspace / "ta_replay")
        attempt = begin_attempt(
            config, "tennisabstract_serve", purpose="stop", transport_name="replay"
        )
        with pytest.raises(RateLimitOrBackoffError, match="STOP"):
            acquire_tennisabstract_player(
                config,
                attempt,
                transport,
                [{"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"}],
                stop_file=stop_file,
            )
        assert transport.served == []


@pytest.mark.parametrize(
    ("status", "elapsed"),
    [
        (403, 0.2),
        (429, 0.2),
        (500, 0.2),
        (503, 0.2),
        (200, TA_SLOW_RESPONSE_SECONDS + 0.5),
    ],
)
def test_acquire_fail_closed_backoff_and_cooldown_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, elapsed: float
) -> None:
    t0 = dt.datetime(2026, 8, 10, 12, 0, tzinfo=UTC)
    with _workspace_config(tmp_path, monkeypatch, moment=t0) as (workspace, config):
        replay = workspace / "ta_replay"
        url = tennisabstract_player_url("SyntheticPlayerOne")
        good_html = _wrap_html([_full_matchmx_row(matchid="M-OK")])
        write_replay_response(
            replay,
            url,
            status=status,
            body=good_html if status == 200 else "error",
            elapsed_seconds=elapsed,
        )
        backoff_file = config.sub("sources", "tennisabstract_serve", "BACKOFF_UNTIL.json")
        attempt1 = begin_attempt(
            config, "tennisabstract_serve", purpose="trigger", transport_name="replay"
        )
        with pytest.raises(RateLimitOrBackoffError):
            acquire_tennisabstract_player(
                config,
                attempt1,
                ReplayTransport(replay),
                [{"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"}],
                backoff_file=backoff_file,
                cooldown_seconds=TA_COOLDOWN_SECONDS,
            )

        assert backoff_file.is_file()
        lock = json.loads(backoff_file.read_text(encoding="utf-8"))
        assert lock["http_status"] == status
        assert lock["elapsed_seconds"] == pytest.approx(elapsed)
        assert lock["triggered_at_utc"] == "2026-08-10T12:00:00Z"
        assert lock["backoff_until_utc"] == "2026-08-10T12:15:00Z"

        # Before cooldown expires: zero requests served
        write_replay_response(replay, url, status=200, body=good_html, elapsed_seconds=0.1)
        set_clock(lambda: t0 + dt.timedelta(seconds=TA_COOLDOWN_SECONDS - 1))
        transport_blocked = ReplayTransport(replay)
        attempt2 = begin_attempt(
            config, "tennisabstract_serve", purpose="blocked", transport_name="replay"
        )
        with pytest.raises(RateLimitOrBackoffError, match="backoff active"):
            acquire_tennisabstract_player(
                config,
                attempt2,
                transport_blocked,
                [{"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"}],
                backoff_file=backoff_file,
            )
        assert transport_blocked.served == []

        # After cooldown expires: succeeds again
        set_clock(lambda: t0 + dt.timedelta(seconds=TA_COOLDOWN_SECONDS + 1))
        check_ta_safety_barriers(None, backoff_file)
        attempt3 = begin_attempt(
            config, "tennisabstract_serve", purpose="recovered", transport_name="replay"
        )
        rows = acquire_tennisabstract_player(
            config,
            attempt3,
            ReplayTransport(replay),
            [{"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"}],
            backoff_file=backoff_file,
        )
        assert len(rows) == 1
        assert rows[0]["match_id"] == "M-OK"


def test_acquire_404_fails_closed_without_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_config(tmp_path, monkeypatch) as (workspace, config):
        replay = workspace / "ta_replay"
        url = tennisabstract_player_url("SyntheticMissing")
        write_replay_response(replay, url, status=404, body="not found", elapsed_seconds=0.1)
        backoff_file = config.sub("sources", "tennisabstract_serve", "BACKOFF_UNTIL.json")
        attempt = begin_attempt(
            config, "tennisabstract_serve", purpose="missing", transport_name="replay"
        )
        with pytest.raises(LiveError, match="status=404") as exc_info:
            acquire_tennisabstract_player(
                config,
                attempt,
                ReplayTransport(replay),
                [{"tour": "ATP", "player_id": "300099", "slug": "SyntheticMissing"}],
                backoff_file=backoff_file,
            )
        assert not isinstance(exc_info.value, RateLimitOrBackoffError)
        assert not backoff_file.exists()


def test_record_ta_backoff_none_is_noop() -> None:
    record_ta_backoff(None, reason="HTTP_429", status=429, elapsed_seconds=0.2, cooldown_seconds=60)


def test_cli_ta_transport_network_config_no_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_config(tmp_path, monkeypatch) as (_workspace, config):
        args = argparse.Namespace(network=True, replay=None, fail_after=None)
        transport = cli._ta_transport(config, args)
        assert isinstance(transport, UrllibTransport)
        assert transport.allowed_hosts == {"www.tennisabstract.com", "tennisabstract.com"}
        assert transport.timeout == 10.0
        assert transport.min_interval >= TA_MIN_INTERVAL_SECONDS
        assert transport.accept == "text/html,application/javascript,*/*"
        assert transport.extra_headers == {"Accept-Encoding": "gzip"}


# --- CLI end-to-end offline -------------------------------------------------------------------


def test_cli_update_with_ta_players_end_to_end(tmp_path: Path, capsys: Any) -> None:
    workspace = world.build_workspace(tmp_path)
    replay = world.replay_dir_for(workspace, world.complete_rounds(), revision=100)
    url = tennisabstract_player_url("SyntheticPlayerOne")
    html = _wrap_html(
        [
            _full_matchmx_row(
                date="20260803", tourn="Sample Open", matchid="2026-E1-TA1", oppid="300008"
            ),
            _full_matchmx_row(
                date="20260803", tourn="Unlisted Cup", matchid="2026-X-TA2", oppid="300002"
            ),
        ]
    )
    write_replay_response(replay, url, status=200, body=html, elapsed_seconds=0.2)

    players_file = workspace / "ta_players.json"
    players_file.write_text(
        json.dumps([{"tour": "ATP", "player_id": "300001", "slug": "SyntheticPlayerOne"}]),
        encoding="utf-8",
    )

    runner = Runner(workspace, capsys)
    # Refuse --ta-players combined with --serve-feed
    feed = world.serve_feed(workspace)
    err = runner.fails(
        "update",
        "--config",
        CONFIG,
        "--events",
        "events.json",
        "--replay",
        replay.name,
        "--serve-feed",
        feed.name,
        "--ta-players",
        players_file.name,
    )
    assert "not both" in err

    # Happy path
    out = runner.ok(
        "update",
        "--config",
        CONFIG,
        "--events",
        "events.json",
        "--replay",
        replay.name,
        "--ta-players",
        players_file.name,
    )
    assert out["status"] == "ok"
    assert out["counts"]["serve_state"] == 2
    assert out["serve_frontier_observed"]["ATP"] == "2026-08-09"

    version_dir = workspace / "data" / "live" / "versions" / out["version_id"]
    manifest = verify_version(version_dir)
    assert "tennisabstract_serve" in manifest["attempts"]
    with (version_dir / "serve_state.csv").open(newline="", encoding="utf-8") as handle:
        serve_rows = {row["match_id"]: row for row in csv.DictReader(handle)}
    assert serve_rows["2026-E1-TA1"]["event_id"] == "2026-E1"
    assert serve_rows["2026-E1-TA1"]["overlap_unresolved"] == "false"
    assert serve_rows["2026-E1-TA1"]["serve_block_valid"] == "true"
    assert serve_rows["2026-E1-TA1"]["source_id"] == "tennisabstract_serve"
    assert serve_rows["2026-X-TA2"]["overlap_unresolved"] == "true"
    latest_before = json.loads(
        (
            workspace / "data" / "live" / "sources" / "tennisabstract_serve" / "latest.json"
        ).read_text(encoding="utf-8")
    )

    # Interrupted path on 429 records receipt, writes cooldown lockfile, exits 1
    write_replay_response(replay, url, status=429, body="slow down", elapsed_seconds=0.1)
    runner.at(world.ISSUE_CLOCK + dt.timedelta(minutes=1))
    code, stdout, _stderr = runner.run(
        "update",
        "--config",
        CONFIG,
        "--replay",
        replay.name,
        "--ta-players",
        players_file.name,
    )
    assert code == 1
    payload = json.loads(stdout)
    assert payload["status"] == "interrupted"
    assert "429" in payload["error"]
    receipt = json.loads(
        (
            workspace
            / "data"
            / "live"
            / "sources"
            / "tennisabstract_serve"
            / "attempts"
            / payload["attempt_id"]
            / "receipt.json"
        ).read_text(encoding="utf-8")
    )
    assert receipt["status"] == "interrupted"
    latest_after = json.loads(
        (
            workspace / "data" / "live" / "sources" / "tennisabstract_serve" / "latest.json"
        ).read_text(encoding="utf-8")
    )
    assert latest_after == latest_before
    backoff_file = (
        workspace / "data" / "live" / "sources" / "tennisabstract_serve" / "BACKOFF_UNTIL.json"
    )
    assert backoff_file.is_file()
