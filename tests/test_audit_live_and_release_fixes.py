"""Offline regression tests for verified live, release, ratings, and chronology fixes."""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import joblib
import pytest

from tennislab.chain.common import ChainError, sha256
from tennislab.chronology import edition_index
from tennislab.chronology.ranking_lookup import EXPECTED_HEADER, RankingLookup
from tennislab.config import WORKSPACE_ENVIRONMENT_VARIABLE, reset_workspace_cache
from tennislab.live import cli, feature_replay, fixtures, settle, sources, versions, wikitext
from tennislab.live.common import LiveConfig, LiveError, set_clock
from tennislab.live.identity import IdentityTable
from tennislab.live.ledger import Ledger, OfflineProofAdapter, record_digest
from tennislab.live.receipts import begin_attempt
from tennislab.live.transport import (
    DEFAULT_MAX_BYTES,
    ReplayTransport,
    Response,
    UrllibTransport,
    decode_response_body,
    replay_key,
    write_replay_response,
)
from tennislab.models import numerical, release
from tennislab.models.pipeline import RIDGE_PARAMS
from tennislab.ratings import elo, tier_stream
from tests.live import world
from tests.live.world import CONFIG, Runner
from tests.test_ratings_tier_stream import build_fixture as build_tier_fixture

UTC = dt.UTC


@contextmanager
def _workspace_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: dt.datetime | None = None
) -> Any:
    tmp_path.mkdir(parents=True, exist_ok=True)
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


def _make_fitted_procedure() -> numerical.FittedProcedure:
    table = numerical.FeatureTable.from_rows(
        [
            {"season": "2011", "match_id": str(i), "x": str(v)}
            for i, v in enumerate((-3.0, -1.0, 1.0, 3.0))
        ],
        ("season", "match_id", "x"),
    )
    labels = numerical.LabelTable.from_values({key: i % 2 for i, key in enumerate(table.keys)})
    fitted = numerical.fit_procedure(
        {
            "config_id": "ridge__full__ridge_c001",
            "family": "joint_logistic",
            "numeric_columns": ["x"],
            "estimator_params": RIDGE_PARAMS,
        },
        table,
        labels,
    ).fitted
    assert fitted is not None
    return fitted


def _build_checkpoint_bundle(
    root: Path, *, release_id: str = "tennislab-accepted-models-2026-09-14-r2"
) -> tuple[Path, str]:
    root.mkdir(parents=True, exist_ok=True)
    fitted = _make_fitted_procedure()
    model_path = root / "models" / "atp_p0_2024.joblib"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(fitted, model_path, compress=0)
    model_sha = release.sha256_file(model_path)
    manifest = {
        "schema_version": 1,
        "release_id": release_id,
        "files": [
            {
                "path": "models/atp_p0_2024.joblib",
                "bytes": model_path.stat().st_size,
                "sha256": model_sha,
            }
        ],
        "models": [
            {
                "tour": "ATP",
                "rung": "atp_p0",
                "target_year": 2024,
                "model_id": "synthetic-atp-p0-2024",
                "config_id": "ridge__full__ridge_c001",
                "model_path": "models/atp_p0_2024.joblib",
                "model_sha256": model_sha,
                "estimator_feature_names": ["x"],
                "calibration_slope": 1.0,
                "fit_cutoff": "2023-12-31",
                "selection_cutoff_inclusive": "2023-12-31",
                "source_fit_manifest_sha256": "a" * 64,
            }
        ],
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True).encode("utf-8")
    (root / "MANIFEST.json").write_bytes(manifest_bytes)
    return root, hashlib.sha256(manifest_bytes).hexdigest()


# --- 1. models/release.py & live/feature_replay.py --------------------------------------------


def test_release_manifest_pinning_non_dict_and_bytesio_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, manifest_sha = _build_checkpoint_bundle(tmp_path / "bundle")
    assert (
        release.load_manifest(bundle, expected_manifest_sha256=manifest_sha)["schema_version"] == 1
    )
    assert (
        release.verify_bundle(bundle, expected_manifest_sha256=manifest_sha)["schema_version"] == 1
    )

    with pytest.raises(release.ReleaseBundleError, match="hash mismatch"):
        release.load_manifest(bundle, expected_manifest_sha256="0" * 64)
    with pytest.raises(release.ReleaseBundleError, match="hash mismatch"):
        release.verify_bundle(bundle, expected_manifest_sha256="0" * 64)
    with pytest.raises(release.ReleaseBundleError, match="hash mismatch"):
        release.load_checkpoint(
            bundle, tour="ATP", rung="atp_p0", year=2024, expected_manifest_sha256="0" * 64
        )
    with pytest.raises(release.ReleaseBundleError, match="hash mismatch"):
        release.CampaignBundle.open(bundle, expected_manifest_sha256="0" * 64)

    # Confirm joblib.load receives an in-memory BytesIO (no TOCTOU reopen of path)
    seen_types: list[type[object]] = []
    real_load = joblib.load

    def spy_load(obj: Any, *args: Any, **kwargs: Any) -> Any:
        seen_types.append(type(obj))
        return real_load(obj, *args, **kwargs)

    monkeypatch.setattr(release.joblib, "load", spy_load)
    ckpt = release.load_checkpoint(
        bundle, tour="ATP", rung="atp_p0", year=2024, expected_manifest_sha256=manifest_sha
    )
    assert seen_types == [io.BytesIO]
    assert ckpt.metadata["model_id"] == "synthetic-atp-p0-2024"

    # Non-dict MANIFEST.json is rejected with ReleaseBundleError
    bad_manifest_dir = tmp_path / "bad_manifest"
    bad_manifest_dir.mkdir()
    (bad_manifest_dir / "MANIFEST.json").write_text("[]", encoding="utf-8")
    with pytest.raises(release.ReleaseBundleError, match="JSON object"):
        release.load_manifest(bad_manifest_dir)

    # Non-dict campaign fit manifest is rejected
    camp_dir = tmp_path / "camp"
    camp_dir.mkdir()
    model_path = camp_dir / "m.joblib"
    joblib.dump(_make_fitted_procedure(), model_path, compress=0)
    fit_path = camp_dir / "fit.json"
    fit_path.write_text('["not-a-dict"]', encoding="utf-8")
    camp_manifest = {
        "schema_version": 1,
        "files": [
            {
                "path": "m.joblib",
                "bytes": model_path.stat().st_size,
                "sha256": release.sha256_file(model_path),
            },
            {
                "path": "fit.json",
                "bytes": fit_path.stat().st_size,
                "sha256": release.sha256_file(fit_path),
            },
        ],
        "models": [],
        "campaign_models": [
            {
                "tour": "ATP",
                "raw_year": 2014,
                "member_id": "m1",
                "config_id": "ridge__full__ridge_c001",
                "model_path": "m.joblib",
                "model_sha256": release.sha256_file(model_path),
                "fit_manifest_path": "fit.json",
                "fit_manifest_sha256": release.sha256_file(fit_path),
                "estimator_feature_names": ["x"],
                "estimator_type": "sklearn.linear_model._logistic.LogisticRegression",
            }
        ],
        "campaign_decisions": [],
    }
    (camp_dir / "MANIFEST.json").write_text(json.dumps(camp_manifest), encoding="utf-8")
    with pytest.raises(release.ReleaseBundleError, match="JSON object"):
        release.load_campaign_member(camp_dir, tour="ATP", raw_year=2014, member_id="m1")

    # Verify CampaignBundle.load_member also passes BytesIO and validates dict fit manifest
    fit_path.write_text(
        json.dumps(
            {
                "config_id": "ridge__full__ridge_c001",
                "model_sha256": release.sha256_file(model_path),
                "estimator_feature_names": ["x"],
            }
        ),
        encoding="utf-8",
    )
    camp_manifest["files"][1] = {
        "path": "fit.json",
        "bytes": fit_path.stat().st_size,
        "sha256": release.sha256_file(fit_path),
    }
    camp_manifest["campaign_models"][0]["fit_manifest_sha256"] = release.sha256_file(fit_path)
    camp_bytes = json.dumps(camp_manifest).encode("utf-8")
    (camp_dir / "MANIFEST.json").write_bytes(camp_bytes)
    seen_types.clear()
    member = release.CampaignBundle.open(
        camp_dir, expected_manifest_sha256=hashlib.sha256(camp_bytes).hexdigest()
    ).load_member(tour="ATP", raw_year=2014, member_id="m1")
    assert seen_types == [io.BytesIO]
    assert member.metadata["member_id"] == "m1"

    # Non-dict Elo state is rejected
    elo_dir = tmp_path / "elo_bad"
    elo_dir.mkdir()
    state_path = elo_dir / "state.json"
    state_path.write_text("[]", encoding="utf-8")
    elo_manifest = {
        "schema_version": 1,
        "files": [
            {
                "path": "state.json",
                "bytes": state_path.stat().st_size,
                "sha256": release.sha256_file(state_path),
            }
        ],
        "models": [],
        "elo": {"state_path": "state.json"},
    }
    (elo_dir / "MANIFEST.json").write_text(json.dumps(elo_manifest), encoding="utf-8")
    with pytest.raises(release.ReleaseBundleError, match="JSON object"):
        release.load_elo_state(elo_dir, tour="ATP")


def test_feature_replay_pinned_checkpoint_enforces_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_env(tmp_path, monkeypatch) as (_workspace, config):
        bundle, manifest_sha = _build_checkpoint_bundle(tmp_path / "bundle")
        # Default live.json manifest_sha256 does not match synthetic bundle -> refused
        with pytest.raises(LiveError, match="manifest verification failed"):
            feature_replay._load_pinned_checkpoint(
                config, bundle, tour="ATP", rung="atp_p0", year=2024
            )

        # Missing / PENDING manifest_sha256 -> refused
        for bad in (None, "", "PENDING"):
            config.document["model_release"]["manifest_sha256"] = bad
            with pytest.raises(LiveError, match="missing or PENDING"):
                feature_replay._load_pinned_checkpoint(
                    config, bundle, tour="ATP", rung="atp_p0", year=2024
                )

        # Wrong runner -> refused
        config.document["model_release"]["manifest_sha256"] = manifest_sha
        config.document["model_release"]["runner"] = "evil.runner"
        with pytest.raises(LiveError, match="runner"):
            feature_replay._load_pinned_checkpoint(
                config, bundle, tour="ATP", rung="atp_p0", year=2024
            )
        config.document["model_release"]["runner"] = "tennislab.models.release.predict_feature_row"

        # Wrong release_id -> refused
        config.document["model_release"]["release_id"] = "other-release"
        with pytest.raises(LiveError, match="identity differs"):
            feature_replay._load_pinned_checkpoint(
                config, bundle, tour="ATP", rung="atp_p0", year=2024
            )
        config.document["model_release"]["release_id"] = "tennislab-accepted-models-2026-09-14-r2"

        # Wrong schema version -> refused
        config.document["model_release"]["manifest_schema_version"] = 2
        with pytest.raises(LiveError, match="schema differs"):
            feature_replay._load_pinned_checkpoint(
                config, bundle, tour="ATP", rung="atp_p0", year=2024
            )
        config.document["model_release"]["manifest_schema_version"] = 1

        # Exact match -> succeeds
        ckpt = feature_replay._load_pinned_checkpoint(
            config, bundle, tour="ATP", rung="atp_p0", year=2024
        )
        assert ckpt.metadata["model_id"] == "synthetic-atp-p0-2024"


# --- 2. live/transport.py ---------------------------------------------------------------------


def test_urllib_transport_scheme_userinfo_handlers_and_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = UrllibTransport(
        user_agent="test-agent/1.0",
        min_interval_seconds=0.0,
        allowed_hosts={"api.wikimedia.org", "www.tennisabstract.com"},
        max_bytes=16,
    )
    assert (
        UrllibTransport(
            user_agent="test-agent/1.0",
            min_interval_seconds=0.0,
            allowed_hosts={"api.wikimedia.org"},
        ).max_bytes
        == DEFAULT_MAX_BYTES
    )

    handler_names = {type(h).__name__ for h in transport._opener.handlers}
    assert "HTTPSHandler" in handler_names
    assert not handler_names & {"FileHandler", "FTPHandler", "DataHandler", "HTTPHandler"}

    for bad_url in (
        "http://api.wikimedia.org/x",
        "file:///nonexistent/file",
        "ftp://api.wikimedia.org/x",
        "https://user@api.wikimedia.org/x",
        "https://user:pass@api.wikimedia.org/x",
        "https://evil.example/x",
    ):
        with pytest.raises(LiveError):
            transport.get(bad_url)

    # Oversized 200 body raises LiveError
    class _FakeResp(io.BytesIO):
        status = 200
        headers: dict[str, str] = {}

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *exc: object) -> None:
            self.close()

    monkeypatch.setattr(transport._opener, "open", lambda req, timeout=0.0: _FakeResp(b"x" * 17))
    with pytest.raises(LiveError, match="exceeded maximum size"):
        transport.get("https://api.wikimedia.org/big")

    # HTTPError closes FD and enforces max_bytes
    closed = {"flag": False}

    class _TrackedFP(io.BytesIO):
        def close(self) -> None:
            closed["flag"] = True
            super().close()

    def _raise_small_http_error(req: Any, timeout: float = 0.0) -> Any:
        raise urllib.error.HTTPError(
            req.full_url, 404, "Not Found", {"Content-Type": "text/plain"}, _TrackedFP(b"not found")
        )

    monkeypatch.setattr(transport._opener, "open", _raise_small_http_error)
    resp = transport.get("https://api.wikimedia.org/missing")
    assert resp.status == 404 and resp.body == b"not found" and closed["flag"] is True

    closed["flag"] = False

    def _raise_big_http_error(req: Any, timeout: float = 0.0) -> Any:
        raise urllib.error.HTTPError(req.full_url, 500, "Err", {}, _TrackedFP(b"x" * 20))

    monkeypatch.setattr(transport._opener, "open", _raise_big_http_error)
    with pytest.raises(LiveError, match="exceeded maximum size"):
        transport.get("https://api.wikimedia.org/err")
    assert closed["flag"] is True


def test_urllib_transport_redirect_policy() -> None:
    transport = UrllibTransport(
        user_agent="test-agent/1.0",
        min_interval_seconds=0.0,
        allowed_hosts={"a.example", "b.example"},
    )
    redirect_handler = next(
        h for h in transport._opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)
    )
    req = urllib.request.Request("https://a.example/start", headers={"Authorization": "Bearer tok"})

    # Reject cross-allowlist host, http downgrade, file scheme, userinfo
    for loc in (
        "https://evil.example/x",
        "http://a.example/x",
        "file:///nonexistent",
        "https://u:p@b.example/x",
    ):
        fp = io.BytesIO(b"")
        with pytest.raises(LiveError):
            redirect_handler.http_error_302(req, fp, 302, "Found", {"Location": loc})
        assert fp.closed

    # Cross-host within allowlist strips Authorization
    forwarded: list[urllib.request.Request] = []

    class _FakeParent:
        def open(self, new_req: urllib.request.Request, timeout: float = 0.0) -> str:
            forwarded.append(new_req)
            return "ok"

    redirect_handler.parent = _FakeParent()  # type: ignore[assignment]
    fp = io.BytesIO(b"")
    assert (
        redirect_handler.http_error_302(req, fp, 302, "Found", {"Location": "https://b.example/2"})
        == "ok"
    )
    assert fp.closed
    assert all(k.lower() != "authorization" for k in forwarded[0].headers)

    # Max 5 redirects enforced (6th fails)
    current = req
    for step in range(5):
        forwarded.clear()
        redirect_handler.http_error_302(
            current, io.BytesIO(b""), 302, "Found", {"Location": f"https://a.example/r{step}"}
        )
        current = forwarded[0]
    with pytest.raises(LiveError, match="too many redirects"):
        redirect_handler.http_error_302(
            current, io.BytesIO(b""), 302, "Found", {"Location": "https://a.example/r5"}
        )


def test_decode_response_body_gzip_bomb_and_replay_key() -> None:
    bomb = gzip.compress(b"A" * 2048)
    assert len(bomb) < 100
    assert decode_response_body(bomb, {"Content-Encoding": "gzip"}, max_bytes=2048) == b"A" * 2048
    with pytest.raises(LiveError, match="exceeded maximum size"):
        decode_response_body(bomb, {"Content-Encoding": "gzip"}, max_bytes=1024)

    short = "https://api.wikimedia.org/core/v1/wikipedia/en/page/2026_Sample"
    assert replay_key(short) == "api.wikimedia.org_core_v1_wikipedia_en_page_2026_Sample"
    assert len(replay_key(short)) <= 107

    prefix = "https://api.wikimedia.org/core/v1/wikipedia/en/page/" + "A" * 80
    k1 = replay_key(prefix + "_one")
    k2 = replay_key(prefix + "_two")
    assert k1 != k2
    assert len(k1) == 120 and len(k2) == 120


# --- 3. live/receipts.py & live/sources.py ----------------------------------------------------


def test_attempt_retain_rejects_traversal_and_dangling_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_env(tmp_path, monkeypatch) as (_workspace, config):
        attempt = begin_attempt(
            config, "wikipedia_results", purpose="test", transport_name="replay"
        )
        resp = Response("https://api.wikimedia.org/x", 200, {}, b"hi", "2026-01-01T00:00:00Z", "t")
        for bad_name in ("", ".", "..", "../escape.json", "sub/file.json", "a\\b.json", "a\x00b"):
            with pytest.raises(LiveError):
                attempt.retain(resp, name=bad_name, qualification={})
        assert not (attempt.directory / "escape.json").exists()

        outside = tmp_path / "outside.json"
        attempt.raw_dir.mkdir(parents=True, exist_ok=True)
        (attempt.raw_dir / "link.json").symlink_to(outside)
        with pytest.raises(LiveError, match="symbolic link"):
            attempt.retain(resp, name="link.json", qualification={})
        assert not outside.exists()


def test_sources_validation_and_wikipedia_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _yyyymmdd rejects invalid calendar dates
    assert sources._yyyymmdd("20260803") == "2026-08-03"
    with pytest.raises(ValueError):
        sources._yyyymmdd("20260230")

    # Percent-encoded /jsmatches/ is blocked
    with pytest.raises(LiveError, match="jsmatches"):
        sources.tennisabstract_player_url(
            "PlayerOne", endpoint="https://www.tennisabstract.com/%6asmatches/{slug}.js"
        )

    # validate_serve_block_18: swon + dfs <= pts - firsts, aces <= fwon + swon (allows 2nd-serve ace)
    base_row = {
        "aces": "6",
        "dfs": "2",
        "pts": "60",
        "firsts": "40",
        "fwon": "30",
        "swon": "10",
        "games": "10",
        "saved": "2",
        "chances": "3",
        "oaces": "4",
        "odfs": "2",
        "opts": "60",
        "ofirsts": "40",
        "ofwon": "28",
        "oswon": "10",
        "ogames": "10",
        "osaved": "1",
        "ochances": "2",
    }
    assert sources.validate_serve_block_18(base_row) is True
    assert sources.validate_serve_block_18({**base_row, "aces": "31"}) is True  # 1 2nd-serve ace
    assert sources.validate_serve_block_18({**base_row, "aces": "41"}) is False  # > fwon + swon
    assert sources.validate_serve_block_18({**base_row, "swon": "15", "dfs": "6"}) is False  # > 20

    with _workspace_env(tmp_path, monkeypatch) as (workspace, config):
        # ingest_rankings rejects invalid tour
        attempt = begin_attempt(config, "rankings_feed", purpose="test", transport_name="local")
        rpath = world.rankings_file(workspace)
        with pytest.raises(LiveError, match="ATP or WTA"):
            sources.ingest_rankings(config, attempt, rpath, tour="../ATP")

        # acquire_wikipedia: gzip decode, non-dict rejection, missing latest id/timestamp, slugged name
        replay = workspace / "wiki_replay"
        endpoint = config.source("wikipedia_results")["endpoint"]
        url_gz = sources.wikipedia_url(endpoint, "Page Gzip")
        url_arr = sources.wikipedia_url(endpoint, "Page Array")
        url_nots = sources.wikipedia_url(endpoint, "Page NoTS")
        env_ok = json.dumps(
            {"latest": {"id": 42, "timestamp": "2026-08-09T00:00:00Z"}, "source": "x"}
        )
        write_replay_response(
            replay,
            url_gz,
            status=200,
            body_bytes=gzip.compress(env_ok.encode("utf-8")),
            headers={"Content-Encoding": "gzip"},
        )
        write_replay_response(replay, url_arr, status=200, body="[]")
        write_replay_response(
            replay,
            url_nots,
            status=200,
            body=json.dumps({"latest": {"id": None, "timestamp": ""}, "source": "x"}),
        )
        wiki_attempt = begin_attempt(
            config, "wikipedia_results", purpose="test", transport_name="replay"
        )
        captures = sources.acquire_wikipedia(
            config,
            wiki_attempt,
            ReplayTransport(replay),
            [
                {"tour": "ATP", "event_id": "../../E1", "wikipedia_title": "Page Gzip"},
                {"tour": "ATP", "event_id": "E2", "wikipedia_title": "Page Array"},
                {"tour": "ATP", "event_id": "E3", "wikipedia_title": "Page NoTS"},
            ],
        )
        assert captures[0]["revision_id"] == "42"
        assert ".." not in Path(captures[0]["request"]["retained_path"]).parts
        assert "not a JSON object" in captures[1]["error"]
        assert "missing latest id or timestamp" in captures[2]["error"]


# --- 4. live/cli, settle, ledger, versions, identity, fixtures, wikitext ----------------------


def test_cli_players_sha256_attestation_guard_help_and_interrupted_receipts(
    tmp_path: Path, capsys: Any
) -> None:
    workspace = world.build_workspace(tmp_path)
    runner = Runner(workspace, capsys)

    # --network help mentions www.tennisabstract.com
    parser = cli.build_parser()
    help_text = parser._subparsers._group_actions[0].choices["update"].format_help()  # type: ignore[union-attr]
    assert "www.tennisabstract.com" in help_text

    # Initial update with serve + rankings, then results-only update preserves attempts & no_change
    replay = world.replay_dir_for(workspace, world.complete_rounds(), revision=100)
    feed = world.serve_feed(workspace)
    rankings = world.rankings_file(workspace)
    first = runner.ok(
        "update",
        "--config",
        CONFIG,
        "--events",
        "events.json",
        "--replay",
        replay.name,
        "--serve-feed",
        feed.name,
        "--rankings",
        f"ATP={rankings.relative_to(workspace).as_posix()}",
    )
    first_manifest = json.loads(
        (workspace / "data/live/versions" / first["version_id"] / "manifest.json").read_text()
    )
    runner.at(world.ISSUE_CLOCK + dt.timedelta(minutes=5))
    second = runner.ok(
        "update", "--config", CONFIG, "--events", "events.json", "--replay", replay.name
    )
    second_manifest = json.loads(
        (workspace / "data/live/versions" / second["version_id"] / "manifest.json").read_text()
    )
    assert second["no_change"] is True
    assert second_manifest["content_sha256"] == first_manifest["content_sha256"]
    assert (
        second_manifest["attempts"]["tennisabstract_serve"]
        == first_manifest["attempts"]["tennisabstract_serve"]
    )
    assert (
        second_manifest["attempts"]["rankings_feed"] == first_manifest["attempts"]["rankings_feed"]
    )

    # Failing serve-feed marks attempt receipt interrupted
    empty_feed = workspace / "empty_feed"
    empty_feed.mkdir()
    runner.at(world.ISSUE_CLOCK + dt.timedelta(minutes=6))
    code, _out, _err = runner.run("update", "--config", CONFIG, "--serve-feed", empty_feed.name)
    assert code == 2
    serve_attempts = sorted(
        (workspace / "data/live/sources/tennisabstract_serve/attempts").iterdir()
    )
    assert json.loads((serve_attempts[-1] / "receipt.json").read_text())["status"] == "interrupted"

    # Failing rankings marks attempt receipt interrupted
    runner.at(world.ISSUE_CLOCK + dt.timedelta(minutes=7))
    code, _out, _err = runner.run("update", "--config", CONFIG, "--rankings", "INVALID")
    assert code == 2
    rank_attempts = sorted((workspace / "data/live/sources/rankings_feed/attempts").iterdir())
    assert json.loads((rank_attempts[-1] / "receipt.json").read_text())["status"] == "interrupted"

    # proof-verify without --attestation exits 2 cleanly
    world.write_fixtures(workspace, [world.fixture_row("f1", "300001", "300004", round_code="QF")])
    fx_out = runner.ok("fixture", "--config", CONFIG, "--input", "pending.csv", "--batch-id", "b1")
    fid = fx_out["fixtures"][0]["fixture_id"]
    runner.ok("forecast", "--config", CONFIG, "--batch-id", "b1")
    code, _out, err = runner.run(
        "ledger", "proof-verify", "--config", CONFIG, "--fixture", fid[:12]
    )
    assert code == 2 and "--attestation" in err

    # forecast compares instants (parse_utc), not raw ISO strings (fractional seconds)
    world.write_fixtures(
        workspace,
        [
            world.fixture_row(
                "frac", "300002", "300003", round_code="QF", start="2026-08-10T12:00:00Z"
            )
        ],
        name="frac.csv",
    )
    runner.at(dt.datetime(2026, 8, 10, 12, 0, 0, 500000, tzinfo=UTC))
    runner.ok("fixture", "--config", CONFIG, "--input", "frac.csv", "--batch-id", "b_frac")
    frac_out = runner.ok("forecast", "--config", CONFIG, "--batch-id", "b_frac")
    assert frac_out["forecasts"][0]["status"] == "refused_late"

    # Also test offset difference in fixture record (13:00+02:00 == 11:00Z < 12:00Z)
    world.write_fixtures(
        workspace,
        [
            world.fixture_row(
                "off", "300002", "300004", round_code="QF", start="2026-08-10T13:00:00+02:00"
            )
        ],
        name="off.csv",
    )
    runner.ok("fixture", "--config", CONFIG, "--input", "off.csv", "--batch-id", "b_off")
    off_out = runner.ok("forecast", "--config", CONFIG, "--batch-id", "b_off")
    assert off_out["forecasts"][0]["status"] == "refused_late"

    # Mutating players.csv fails hash verification
    players_path = workspace / "data/live/identity/players.csv"
    players_path.write_text(players_path.read_text() + "ATP,300099,X,Y,,,,, \n", encoding="utf-8")
    code, _out, err = runner.run(
        "fixture", "--config", CONFIG, "--input", "pending.csv", "--batch-id", "b2"
    )
    assert code == 2 and "hash mismatch" in err


def test_ledger_supersession_validation_lock_and_settle_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _workspace_env(tmp_path, monkeypatch) as (workspace, config):
        ledger = Ledger(config)
        subject = "subj-1"
        base_payload = {"rung": "elo", "p_a": 0.6}
        ledger.append("fixture_proposed", subject, {"x": 1})
        ledger.append("fixture_qualified", subject, {"x": 1})
        r1 = ledger.append("forecast_issued", subject, base_payload)
        # Replacing r1 works
        r2 = ledger.append(
            "forecast_issued",
            subject,
            {"rung": "elo", "p_a": 0.7, "supersedes": r1["record_sha256"]},
        )
        # Multi-step supersession: replacing r2 (not r1) works
        r3 = ledger.append(
            "forecast_issued",
            subject,
            {"rung": "elo", "p_a": 0.8, "supersedes": r2["record_sha256"]},
        )
        # Referencing stale r1 fails
        with pytest.raises(LiveError, match="duplicate issuance refused"):
            ledger.append(
                "forecast_issued",
                subject,
                {"rung": "elo", "p_a": 0.9, "supersedes": r1["record_sha256"]},
            )
        # Lock file created alongside ledger.jsonl
        if os.name == "posix":
            assert (ledger.path.parent / f"{ledger.path.name}.lock").is_file()

        # Verify settle.score skips superseded r1 and r2, scores only r3
        ledger.append(
            "start_verified",
            subject,
            settle.verify_start_payload("2026-08-11T15:00:00Z", "src", "ev"),
        )
        for rec in (r1, r2, r3):
            ledger.append(
                "proof_requested", subject, {"forecast_record_sha256": rec["record_sha256"]}
            )
            ledger.append(
                "proof_verified",
                subject,
                {
                    "forecast_record_sha256": rec["record_sha256"],
                    "attested_time_utc": "2026-08-10T13:00:00Z",
                },
            )
        res = {
            "winner_side": "a",
            "score": "6-4 6-4",
            "status": "completed",
            "source_revision": "1",
        }
        ledger.append("result_provisional", subject, res)
        ledger.append("result_final", subject, {**res, "source_revision": "2"})
        sdir = settle.score(config, ledger, settlement_id="s1")
        with (sdir / "scores.csv").open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 1 and float(rows[0]["p_a"]) == pytest.approx(0.8)

        # Superseding r3 with r4 and re-scoring writes a new score_reported linked via supersedes_score
        r4 = ledger.append(
            "forecast_issued",
            subject,
            {"rung": "elo", "p_a": 0.75, "supersedes": r3["record_sha256"]},
        )
        ledger.append("proof_requested", subject, {"forecast_record_sha256": r4["record_sha256"]})
        ledger.append(
            "proof_verified",
            subject,
            {
                "forecast_record_sha256": r4["record_sha256"],
                "attested_time_utc": "2026-08-10T13:00:00Z",
            },
        )
        settle.score(config, ledger, settlement_id="s2")
        score_recs = [r for r in ledger.by_subject(subject) if r["kind"] == "score_reported"]
        assert len(score_recs) == 2
        assert score_recs[-1]["payload"]["forecast_record_sha256"] == r4["record_sha256"]
        assert score_recs[-1]["payload"]["supersedes_score"] == score_recs[0]["record_sha256"]

        # OfflineProofAdapter rejects non-dict attestation and reads bytes once
        adapter = OfflineProofAdapter(config)
        bad_att = workspace / "bad_att.json"
        bad_att.write_text("[]", encoding="utf-8")
        res_bad = adapter.verify(r3["record_sha256"], bad_att)
        assert res_bad["ok"] is False and "JSON object" in res_bad["reason"]

        # Reject bool seq and non-dict line and invalid recorded_at_utc
        original = ledger.path.read_text(encoding="utf-8").splitlines()
        ledger.path.write_text("[]\n", encoding="utf-8")
        with pytest.raises(LiveError, match="JSON object"):
            ledger.verify()

        first = json.loads(original[0])
        first["seq"] = True
        ledger.path.write_text(json.dumps(first) + "\n", encoding="utf-8")
        with pytest.raises(LiveError, match="seq"):
            ledger.verify()

        first = json.loads(original[0])
        first["recorded_at_utc"] = "not-a-timestamp"
        first["record_sha256"] = record_digest(first)
        ledger.path.write_text(json.dumps(first) + "\n", encoding="utf-8")
        with pytest.raises(LiveError, match="not an ISO timestamp"):
            ledger.verify()


def test_versions_identity_fixtures_and_wikitext_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Identity: alias resolves even when >1 master shares the name
    players = tmp_path / "p.csv"
    world.write_csv(
        players,
        ["player_id", "name_first", "name_last"],
        [
            {"player_id": "9", "name_first": "Alex", "name_last": "Smith"},
            {"player_id": "10", "name_first": "Alex", "name_last": "Smith"},
        ],
    )
    aliases = tmp_path / "a.csv"
    world.write_csv(
        aliases,
        ["alias", "player_id", "tour", "note"],
        [{"alias": "Alex Smith", "player_id": "9", "tour": "ATP", "note": "disambiguated"}],
    )
    table = IdentityTable(players, aliases)
    resolved = table.resolve("Alex Smith", tour="ATP")
    assert resolved.status == "resolved" and resolved.player_id == "9" and resolved.basis == "alias"
    # Without alias (other tour), still ambiguous
    assert table.resolve("Alex Smith", tour="WTA").status == "ambiguous"

    # versions: numeric player_key orientation ("9" before "10") + conflict tombstone on 3rd row
    world.write_csv(
        players,
        ["player_id", "name_first", "name_last"],
        [
            {"player_id": "9", "name_first": "Nine", "name_last": "Player"},
            {"player_id": "10", "name_first": "Ten", "name_last": "Player"},
        ],
    )
    id_table = IdentityTable(players, None)
    bracket = """==Draw==
{{4TeamBracket-Tennis3
|RD1=Semifinals
|RD2=Final
|RD1-team1='''[[Ten Player]]'''
|RD1-score1-1=6
|RD1-score1-2=6
|RD1-team2=[[Nine Player]]
|RD1-score2-1=4
|RD1-score2-2=4
|RD2-team1='''[[Ten Player]]'''
|RD2-score1-1=6
|RD2-score1-2=6
|RD2-team2=[[Nine Player]]
|RD2-score2-1=2
|RD2-score2-2=2
}}
{{4TeamBracket-Tennis3
|RD1=Semifinals
|RD1-team1=[[Ten Player]]
|RD1-score1-1=4
|RD1-score1-2=4
|RD1-team2='''[[Nine Player]]'''
|RD1-score2-1=6
|RD1-score2-2=6
}}
{{4TeamBracket-Tennis3
|RD1=Semifinals
|RD1-team1='''[[Ten Player]]'''
|RD1-score1-1=6
|RD1-score1-2=6
|RD1-team2=[[Nine Player]]
|RD1-score2-1=4
|RD1-score2-2=4
}}
"""
    event = {**world.EVENT_1, "event_id": "2026-T"}
    rows, quarantine, _ = versions.normalize_captures(
        [
            {
                "event": event,
                "source": bracket,
                "revision_id": "1",
                "revision_timestamp_utc": "2026-08-09T00:00:00Z",
            }
        ],
        id_table,
        receipt_id="wikipedia_results/a1",
    )
    # Only the Final remains; SF 3rd duplicate stayed quarantined by tombstone
    assert len(rows) == 1 and rows[0]["round"] == "F"
    assert rows[0]["player_a_id"] == "9" and rows[0]["player_b_id"] == "10"
    assert rows[0]["winner_side"] == "b"
    assert sum(1 for q in quarantine if q["round"] == "SF" and q["kind"] == "conflicting") == 2

    # versions.verify_version requires receipt.json basename
    with _workspace_env(tmp_path, monkeypatch) as (workspace, config):
        vdir = versions.write_version(
            config,
            results=[],
            serve=[],
            rankings=[],
            quarantine=[],
            completeness=[],
            attempts={},
            events=[],
            note="test",
        )
        other = workspace / "data/live/sources/wikipedia_results/attempts/a1"
        other.mkdir(parents=True)
        (other / "not_receipt.json").write_text("{}", encoding="utf-8")
        mpath = vdir / "manifest.json"
        m = json.loads(mpath.read_text())
        m["attempts"] = {"wikipedia_results": "a1"}
        m["acquisition_receipts"] = {
            "wikipedia_results": {
                "source_id": "wikipedia_results",
                "attempt_id": "a1",
                "path": "sources/wikipedia_results/attempts/a1/not_receipt.json",
                "sha256": sha256(other / "not_receipt.json"),
                "finished_utc": "2026-08-10T12:00:00Z",
            }
        }
        mpath.write_text(json.dumps(m), encoding="utf-8")
        with pytest.raises(LiveError, match="receipt.json"):
            versions.verify_version(vdir)

    # fixtures: case-insensitive outcome column refusal, negative/non-finite uncertainty, surface check, revision sort
    with pytest.raises(LiveError, match="outcome-like"):
        fixtures._refuse_outcome_columns(["fixture_ref", "SCORE"])
    with pytest.raises(LiveError, match="outcome-like"):
        fixtures._refuse_outcome_columns(["fixture_ref", "W_Ace"])

    with _workspace_env(tmp_path / "fx", monkeypatch) as (_ws, config):
        for bad_u in ("-1", "-inf", "inf", "nan"):
            rec = fixtures.construct(
                config,
                [world.fixture_row("f1", "300001", "300004", uncertainty=bad_u)],
                IdentityTable(
                    config.root / "identity/players.csv", config.root / "identity/aliases.csv"
                ),
                {"2026-E2": world.EVENT_2},
            )[0]
            assert "start_uncertainty_missing_or_too_large" in rec["exclusion_reasons"]
            if bad_u in ("-inf", "inf", "nan"):
                assert rec["start_uncertainty_hours"] is None

        # Empty surface on row 0 no longer bypasses bad surface check
        bad_version = {
            "manifest": {
                "version_id": "v1",
                "content_sha256": "a" * 64,
                "acquisition_receipts": {},
            },
            "results": [
                {
                    "row_id": "r1",
                    "tour": "ATP",
                    "event_id": "2026-E1",
                    "event_name": "E1",
                    "level": "A",
                    "round": "F",
                    "surface": "",
                    "player_a_id": "300001",
                    "player_b_id": "300002",
                    "player_a_name": "A",
                    "player_b_name": "B",
                    "winner_side": "a",
                    "status": "completed",
                    "completion_upper_bound": "2026-08-09",
                    "publication_upper_bound_utc": "2026-08-09T12:00:00Z",
                    "source_revision": "10",
                    "receipt_id": "rcpt",
                    "overlap_unresolved": "false",
                }
            ],
            "serve": [],
            "rankings": [],
        }
        qualified_fx = fixtures.construct(
            config,
            [world.fixture_row("f1", "300001", "300004", round_code="QF")],
            IdentityTable(config.root / "identity/players.csv", None),
            {"2026-E2": world.EVENT_2},
        )[0]
        with pytest.raises(LiveError, match="unsupported surface"):
            fixtures.elo_forecast(
                config,
                qualified_fx,
                bad_version,
                issue_time=world.ISSUE_CLOCK,
                receipts={"rcpt": "2026-08-09T13:00:00Z"},
            )

    assert fixtures._max_source_revision(["99", "100", "9"]) == "100"
    assert fixtures._max_source_revision([]) is None

    # wikitext: default handling, skip File/Image/Category links, zip_longest, comments, inline }}
    assert wikitext.parse_team_cell("[[File:Flag.svg|20px]] [[Ada Alpha]]")[:2] == (
        "Ada Alpha",
        "Ada Alpha",
    )
    assert wikitext.parse_team_cell("[[Image:X.png]] [[Category:Tennis]]")[0] == ""
    wiki_src = """==Draw==
<!-- {{4TeamBracket-Tennis3|RD1=Final}} -->
{{4TeamBracket-Tennis3
|RD1=Semifinals <!-- inline comment -->
|RD2=Final
|RD1-team1='''[[Ada Alpha]]'''
|RD1-score1-1=6
|RD1-score1-2=5
|RD1-team2=[[File:Flag.svg]] [[Bo Beta]]
|RD1-score2-1=4
|RD1-score2-2=6<sup>d</sup>
|RD1-score2-3=
|RD2-team1='''[[Cy Gamma]]'''
|RD2-score1-1=6
|RD2-score1-2=6
|RD2-team2=[[Di Delta]]
|RD2-score2-1=3
|RD2-score2-2=3
|RD2-score2-3=<sup>r</sup>}}
"""
    matches, _ = wikitext.parse_draw(wiki_src)
    by_round = {m.round: m for m in matches}
    assert by_round["SF"].status == "default"
    assert by_round["F"].status == "retired"  # caught 3rd-set <sup>r</sup> via zip_longest

    assert wikitext._set_cell("<small>def.</small>") == ("", "", False, False, True)
    assert wikitext._set_cell("default") == ("", "", False, False, True)

    # Inline }} template at end of line is not truncated
    templates = wikitext._templates("{{4TeamBracket-Tennis3\n|RD1-team1={{flagicon|SYN}}\n}}")
    assert templates[0][1]["RD1-team1"] == "{{flagicon|SYN}}"
    templates_same = wikitext._templates("{{4TeamBracket-Tennis3\n|RD1-team1={{flagicon|SYN}}}}")
    assert templates_same[0][1]["RD1-team1"] == "{{flagicon|SYN}}"


# --- 5. ratings/elo, ratings/tier_stream, chronology/edition_index, ranking_lookup ------------


def test_elo_cli_rejects_symlink_output_and_docstring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "0 includes same-day" in (elo.replay.__doc__ or "")
    assert "1 is the natural" in (elo.replay.__doc__ or "")

    monkeypatch.setenv(WORKSPACE_ENVIRONMENT_VARIABLE, str(tmp_path))
    reset_workspace_cache()
    try:
        src = tmp_path / "results.csv"
        src.write_text(",".join(elo.RESULT_COLUMNS) + "\n", encoding="utf-8")
        outside = tmp_path.parent / "elo_escape.jsonl"
        (tmp_path / "out.jsonl").symlink_to(outside)
        with pytest.raises(ChainError):
            elo._cli(["results.csv", "--out", "out.jsonl"])
        (tmp_path / "state.json").symlink_to(outside)
        with pytest.raises(ChainError):
            elo._cli(["results.csv", "--state-out", "state.json"])
        assert not outside.exists()
    finally:
        reset_workspace_cache()


def test_tier_stream_requires_manifest_sha_validates_dry_run_and_avoids_pid_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WORKSPACE_ENVIRONMENT_VARIABLE, str(tmp_path))
    reset_workspace_cache()
    try:
        config = build_tier_fixture(tmp_path)
        assert tier_stream.dry_run(config)["status"] == "dry_run_ok"

        # Missing archive_manifest.sha256 refused
        no_sha = json.loads(json.dumps(config))
        del no_sha["tier_stream"]["archive_manifest"]["sha256"]
        with pytest.raises(tier_stream.TierStreamError):
            tier_stream.verify_custody(no_sha["tier_stream"])

        # dry_run catches bad parameters (via read_parameters)
        bad_param = json.loads(json.dumps(config))
        bad_param["tier_stream"]["parameters"]["reported_date_offset_days"] = 3
        with pytest.raises(tier_stream.TierStreamError, match="reported_date_offset_days"):
            tier_stream.dry_run(bad_param)

        # dry_run catches tampered archive_manifest pinning (via verify_custody)
        manifest_path = tmp_path / "data/manifests/ARCHIVE01.json"
        tampered_manifest = json.loads(manifest_path.read_text())
        tampered_manifest["files"][0]["sha256"] = "0" * 64
        manifest_bytes = json.dumps(tampered_manifest).encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)
        bad_pin = json.loads(json.dumps(config))
        bad_pin["tier_stream"]["archive_manifest"]["sha256"] = hashlib.sha256(
            manifest_bytes
        ).hexdigest()
        with pytest.raises(tier_stream.TierStreamError, match="manifest does not pin"):
            tier_stream.dry_run(bad_pin)

        # write_csv_gz ignores preplanted predictable .tmp.<pid> symlink
        out_gz = tmp_path / "work" / "out.csv.gz"
        out_gz.parent.mkdir(parents=True, exist_ok=True)
        outside = tmp_path.parent / "tier_escape.gz"
        out_gz.with_suffix(out_gz.suffix + f".tmp.{os.getpid()}").symlink_to(outside)
        tier_stream.write_csv_gz(out_gz, ("a",), [{"a": "1"}])
        assert out_gz.is_file() and not out_gz.is_symlink()
        assert not outside.exists()
    finally:
        reset_workspace_cache()


def test_edition_index_empty_and_single_and_ranking_lookup_date_normalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WORKSPACE_ENVIRONMENT_VARIABLE, str(tmp_path))
    reset_workspace_cache()
    try:
        # Empty ranking file raises ChainError
        empty_gz = tmp_path / "empty.csv.gz"
        with gzip.open(empty_gz, "wt", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow(EXPECTED_HEADER)
        with pytest.raises(ChainError, match="no global editions"):
            edition_index.build(empty_gz, tmp_path / "out_empty")

        # Single-edition ranking file succeeds with longest_global_edition_gap == None
        single_gz = tmp_path / "single.csv.gz"
        with gzip.open(single_gz, "wt", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(EXPECTED_HEADER)
            writer.writerow(["20240108", "1", "100", "1000", "m.csv", "2"])
        summary = edition_index.build(single_gz, tmp_path / "out_single")
        assert summary["global_editions"] == 1
        assert summary["longest_global_edition_gap"] is None
        assert summary["first_effective_date"] == "2024-01-08"

        # RankingLookup matches non-hyphenated ISO date ("20240108") via fromisoformat
        lookup = RankingLookup.from_gzip(
            single_gz, edition_index_path=tmp_path / "out_single" / "edition_index.json"
        )
        result = lookup.lookup("2024-01-10", 100)
        assert result.rank == 1 and result.snapshot_date == dt.date(2024, 1, 8)

        # Invalid effective_date on an unrequested row raises ChainError instead of silent skip
        bad_gz = tmp_path / "bad.csv.gz"
        with gzip.open(bad_gz, "wt", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(EXPECTED_HEADER)
            writer.writerow(["2024-01-08", "1", "100", "1000", "m.csv", "2"])
            writer.writerow(["not-a-date", "2", "101", "900", "m.csv", "3"])
        idx = tmp_path / "bad_idx.json"
        idx.write_text(
            json.dumps(
                {
                    "source_sha256": sha256(bad_gz),
                    "known_player_ids": [100, 101],
                    "editions": [{"effective_date": "2024-01-08", "row_count": 1}],
                }
            ),
            encoding="utf-8",
        )
        bad_lookup = RankingLookup.from_gzip(bad_gz, edition_index_path=idx)
        with pytest.raises(ChainError, match="invalid effective_date"):
            bad_lookup.lookup("2024-01-10", 100)
    finally:
        reset_workspace_cache()
