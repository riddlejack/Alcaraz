"""Source adapters behind one interface: acquire → retain → normalize.

Every adapter returns plain dictionaries with the same result or serve-state vocabulary
(design §3–§4) plus a ``receipt_id`` naming the attempt the bytes came from. A source is
used only for the fields its config status qualifies; the config is the only place that
qualification lives, so a candidate source (TennisMyLife, R22) is refused here by
status, not by a missing branch.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from tennislab.chain.common import atomic_json, sha256
from tennislab.live import wikitext
from tennislab.live.common import (
    LiveConfig,
    LiveError,
    iso_utc,
    parse_date,
    parse_utc,
    read_json,
    relative_in,
    safe_slug,
    utc_now,
)
from tennislab.live.receipts import Attempt
from tennislab.live.transport import RateLimitOrBackoffError, Transport, decode_response_body

EVENT_FIELDS = (
    "event_id",
    "tour",
    "name",
    "level",
    "surface",
    "best_of",
    "draw_size",
    "wikipedia_title",
    "draw_scope",
    "window_start",
    "window_end",
)
DRAW_SCOPES = {"main", "qualifying"}
TA_SERVE_FIELDS = (
    "p_ace",
    "p_df",
    "p_svpt",
    "p_1stIn",
    "p_1stWon",
    "p_2ndWon",
    "p_SvGms",
    "p_bpSaved",
    "p_bpFaced",
    "o_ace",
    "o_df",
    "o_svpt",
    "o_1stIn",
    "o_1stWon",
    "o_2ndWon",
    "o_SvGms",
    "o_bpSaved",
    "o_bpFaced",
)
TA_PRIMARY_ENDPOINT = "https://www.tennisabstract.com/cgi-bin/player-classic.cgi?p={slug}"
TA_PRIMARY_ENDPOINT_WTA = "https://www.tennisabstract.com/cgi-bin/wplayer-classic.cgi?p={slug}"
TA_LEGACY_ENDPOINT = "https://www.tennisabstract.com/jsmatches/{slug}.js"
TA_PERMITTED_HOSTS = frozenset({"www.tennisabstract.com", "tennisabstract.com"})
TA_MIN_INTERVAL_SECONDS = 3.5
TA_SLOW_RESPONSE_SECONDS = 10.0
TA_COOLDOWN_SECONDS = 900.0
TA_MATCH_HEAD = (
    "date",
    "tourn",
    "surf",
    "level",
    "wl",
    "rank",
    "seed",
    "entry",
    "round",
    "score",
    "max",
    "opp",
    "orank",
    "oseed",
    "oentry",
    "ohand",
    "obday",
    "oht",
    "ocountry",
    "oactive",
    "time",
    "aces",
    "dfs",
    "pts",
    "firsts",
    "fwon",
    "swon",
    "games",
    "saved",
    "chances",
    "oaces",
    "odfs",
    "opts",
    "ofirsts",
    "ofwon",
    "oswon",
    "ogames",
    "osaved",
    "ochances",
    "obackhand",
    "chartlink",
    "pslink",
    "whserver",
    "matchid",
    "wh",
    "roundnum",
    "matchnum",
    "oppid",
)
TA_LEGACY_PARTIAL_FIELDS = 27
TA_CORE_PARTIAL_FIELDS = 39
TA_FULL_MATCH_FIELDS = 44

_TA_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_TA_INT_RE = re.compile(r"^-?\d+$")
_TA_SERVE_KEYS = ("aces", "dfs", "pts", "firsts", "fwon", "swon", "games", "saved", "chances")
_TA_SERVE_FIELD_MAP = (
    ("p_ace", "aces"),
    ("p_df", "dfs"),
    ("p_svpt", "pts"),
    ("p_1stIn", "firsts"),
    ("p_1stWon", "fwon"),
    ("p_2ndWon", "swon"),
    ("p_SvGms", "games"),
    ("p_bpSaved", "saved"),
    ("p_bpFaced", "chances"),
    ("o_ace", "oaces"),
    ("o_df", "odfs"),
    ("o_svpt", "opts"),
    ("o_1stIn", "ofirsts"),
    ("o_1stWon", "ofwon"),
    ("o_2ndWon", "oswon"),
    ("o_SvGms", "ogames"),
    ("o_bpSaved", "osaved"),
    ("o_bpFaced", "ochances"),
)


def read_events(path: Path) -> list[dict[str, Any]]:
    """The user-declared population of events to refresh (never inferred)."""
    document = read_json(path)
    events = document.get("events") if isinstance(document, dict) else document
    if not isinstance(events, list) or not events:
        raise LiveError(f"events file {path} has no events list")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        missing = [f for f in ("event_id", "tour", "name", "wikipedia_title") if not event.get(f)]
        if missing:
            raise LiveError(f"event {index} lacks {missing}")
        if event["event_id"] in seen:
            raise LiveError(f"duplicate event_id {event['event_id']!r}")
        seen.add(event["event_id"])
        record = {field: event.get(field, "") for field in EVENT_FIELDS}
        record["tour"] = str(record["tour"]).upper()
        if record["tour"] not in {"ATP", "WTA"}:
            raise LiveError(f"event {event['event_id']}: tour must be ATP or WTA")
        scope = str(event.get("draw_scope") or "").strip().lower()
        qualifying_identity = bool(
            re.search(r"(?:^|[-_/])q(?:$|[-_/])", str(record["event_id"]), re.IGNORECASE)
            or re.search(
                r"\bqualif(?:y|ying|ier|iers|ication)\w*\b", str(record["name"]), re.IGNORECASE
            )
        )
        if not scope:
            if qualifying_identity:
                raise LiveError(
                    f"event {event['event_id']}: qualifying event metadata requires explicit "
                    "draw_scope='qualifying'; omitted draw_scope is legacy main-draw behavior"
                )
            scope = "main"
        if scope not in DRAW_SCOPES:
            raise LiveError(
                f"event {event['event_id']}: draw_scope must be one of {sorted(DRAW_SCOPES)}, "
                f"got {scope!r}"
            )
        if scope == "main" and qualifying_identity:
            raise LiveError(
                f"event {event['event_id']}: draw_scope='main' conflicts with qualifying event "
                "metadata"
            )
        record["draw_scope"] = scope
        for field in ("window_start", "window_end"):
            if record[field]:
                parse_date(str(record[field]), label=f"event {event['event_id']} {field}")
        if record["window_start"] and record["window_end"]:
            if parse_date(record["window_end"], label="window_end") < parse_date(
                record["window_start"], label="window_start"
            ):
                raise LiveError(f"event {event['event_id']}: window_end precedes window_start")
        record["byes"] = int(event.get("byes", 0) or 0)
        out.append(record)
    return out


# --- Wikipedia results ----------------------------------------------------------------


def wikipedia_url(endpoint: str, title: str) -> str:
    return endpoint.format(title=urllib.parse.quote(title.replace(" ", "_"), safe=""))


def acquire_wikipedia(
    config: LiveConfig, attempt: Attempt, transport: Transport, events: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Fetch each event's draw page through the core REST API; retain bytes; parse."""
    source = config.require_source_fields(
        "wikipedia_results",
        statuses=("qualified",),
        fields={
            "winner",
            "score",
            "round",
            "status",
            "source_revision",
            "publication_upper_bound_utc",
        },
    )
    endpoint = str(source["endpoint"])
    for forbidden in source.get("never_request", []):
        if endpoint.startswith(str(forbidden)):
            raise LiveError(f"endpoint {endpoint} is on the never-request list")
    qualification = {
        "source_id": "wikipedia_results",
        "status": source["status"],
        "qualified_fields": list(source["qualified_fields"]),
        "terms_reference": source["terms_reference"],
    }
    captures: list[dict[str, Any]] = []
    for event in events:
        url = wikipedia_url(endpoint, str(event["wikipedia_title"]))
        response = transport.get(url)
        name = f"{safe_slug(str(event['tour']))}_{safe_slug(str(event['event_id']))}.json"
        record = attempt.retain(response, name=name, qualification=qualification)
        if record["retained_path"] is None:
            captures.append({"event": dict(event), "request": record, "error": "no body retained"})
            continue
        try:
            decoded = decode_response_body(response.body, response.headers)
            envelope = json.loads(decoded.decode("utf-8"))
        except (LiveError, ValueError, UnicodeDecodeError) as error:
            captures.append(
                {"event": dict(event), "request": record, "error": f"envelope: {error}"}
            )
            continue
        if not isinstance(envelope, dict):
            captures.append(
                {"event": dict(event), "request": record, "error": "envelope: not a JSON object"}
            )
            continue
        revision = envelope.get("latest")
        if not isinstance(revision, dict):
            captures.append(
                {"event": dict(event), "request": record, "error": "envelope: latest not an object"}
            )
            continue
        source_text = envelope.get("source")
        if not isinstance(source_text, str):
            captures.append(
                {"event": dict(event), "request": record, "error": "envelope: missing source"}
            )
            continue
        rev_id = revision.get("id")
        rev_ts = revision.get("timestamp")
        if (
            rev_id in (None, "")
            or isinstance(rev_id, bool)
            or not str(rev_id).strip()
            or not isinstance(rev_ts, str)
            or not rev_ts.strip()
        ):
            captures.append(
                {
                    "event": dict(event),
                    "request": record,
                    "error": "envelope: missing latest id or timestamp",
                }
            )
            continue
        captures.append(
            {
                "event": dict(event),
                "request": record,
                "revision_id": str(rev_id),
                "revision_timestamp_utc": rev_ts,
                "page_title": str(envelope.get("title", event["wikipedia_title"])),
                "source": source_text,
            }
        )
    return captures


def structural_probe(captures: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Outcome-free structure per capture: headings, templates, round labels, shape counts."""
    out = []
    for capture in captures:
        if "source" not in capture:
            out.append({"event_id": capture["event"]["event_id"], "error": capture.get("error")})
            continue
        draw_scope = str(capture["event"].get("draw_scope") or "main")
        try:
            probe = wikitext.structure(capture["source"], draw_scope=draw_scope)
        except LiveError as error:
            out.append(
                {
                    "event_id": capture["event"]["event_id"],
                    "revision_id": capture["revision_id"],
                    "draw_scope": draw_scope,
                    "error": str(error),
                }
            )
            continue
        out.append(
            {
                "event_id": capture["event"]["event_id"],
                "revision_id": capture["revision_id"],
                "draw_scope": probe.draw_scope,
                "headings": probe.headings,
                "templates": probe.templates,
                "round_labels": probe.round_labels,
                "slots_per_template": probe.slots_per_template,
                "parameter_shapes": probe.parameter_shapes,
            }
        )
    return out


# --- Tennis Abstract serve-state feed ----------------------------------------------------


def ingest_serve_feed(config: LiveConfig, attempt: Attempt, feed_dir: Path) -> list[dict[str, Any]]:
    """Copy a parsed TAPLAYER01-layout directory into the attempt, hash every file, and
    return the rows with their per-field presence. ``date_basis`` stays ``event_anchor``."""
    source = config.require_source_fields(
        "tennisabstract_serve",
        statuses=("qualified_serve_state",),
        fields=set(TA_SERVE_FIELDS),
    )
    if not source.get("permission_id"):
        raise LiveError("serve feed has no permission_id; refusing")
    files = sorted(p for p in feed_dir.glob("*.csv") if p.is_file())
    if not files:
        raise LiveError(f"no parsed CSV files under {feed_dir}")
    rows: list[dict[str, Any]] = []
    attempt.raw_dir.mkdir(parents=True, exist_ok=True)
    for path in files:
        target = attempt.raw_dir / path.name
        target.write_bytes(path.read_bytes())
        digest = sha256(target)
        attempt.requests.append(
            {
                "requested_url": None,
                "local_source": path.name,
                "status": None,
                "bytes": target.stat().st_size,
                "sha256": digest,
                "retained_path": relative_in(attempt.directory, target),
                "qualification": {
                    "source_id": "tennisabstract_serve",
                    "status": source["status"],
                    "permission_id": source["permission_id"],
                    "attribution": source["attribution"],
                    "date_basis": source["date_basis"],
                },
            }
        )
        with target.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            header = reader.fieldnames or []
            for needed in (
                "tour",
                "player_id",
                "date",
                "date_basis",
                "tournament_name",
                "match_id",
            ):
                if needed not in header:
                    raise LiveError(f"{path.name}: serve feed lacks column {needed!r}")
            for row in reader:
                if row.get("date_basis") != "event_anchor":
                    raise LiveError(f"{path.name}: unexpected date_basis {row.get('date_basis')!r}")
                present = [
                    f for f in TA_SERVE_FIELDS if f in header and (row.get(f) or "").strip() != ""
                ]
                rows.append(
                    {
                        "tour": row["tour"].upper(),
                        "player_id": row["player_id"].strip(),
                        "opponent_id": (row.get("opponent_id") or "").strip(),
                        "event_anchor": _yyyymmdd(row["date"]),
                        "date_basis": "event_anchor",
                        "tournament_name": row["tournament_name"],
                        "match_id": row["match_id"],
                        "fields_present": present,
                        "fields_missing": [f for f in TA_SERVE_FIELDS if f not in present],
                        "serve_block_valid": (row.get("serve_block_valid") or "").lower() == "true",
                        "retained_file": path.name,
                        "retained_sha256": digest,
                    }
                )
    return rows


def _yyyymmdd(value: str) -> str:
    text = value.strip()
    if len(text) == 8 and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return dt.date.fromisoformat(text).isoformat()


def tennisabstract_player_url(
    slug: str,
    *,
    endpoint: str | None = None,
    tour: str = "ATP",
    allow_legacy_stale: bool = False,
) -> str:
    """Build a validated Tennis Abstract player URL, defaulting to ``player-classic.cgi``."""
    if not isinstance(slug, str) or slug in {".", ".."} or _TA_SLUG_RE.fullmatch(slug) is None:
        raise LiveError(f"invalid Tennis Abstract player slug: {slug!r}")
    if endpoint is not None:
        template = str(endpoint)
    else:
        template = (
            TA_PRIMARY_ENDPOINT_WTA if str(tour).strip().upper() == "WTA" else TA_PRIMARY_ENDPOINT
        )
    try:
        url = template.format(slug=slug)
    except (KeyError, ValueError, IndexError) as error:
        raise LiveError(f"invalid Tennis Abstract endpoint template {template!r}: {error}") from (
            error
        )
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise LiveError(f"Tennis Abstract URL must use https: {url!r}")
    if parsed.netloc not in TA_PERMITTED_HOSTS:
        raise LiveError(
            f"Tennis Abstract host {parsed.netloc!r} is not in {sorted(TA_PERMITTED_HOSTS)}"
        )
    unquoted_path = urllib.parse.unquote(parsed.path).lower()
    if (
        "/jsmatches/" in parsed.path.lower()
        or "/jsmatches/" in unquoted_path
        or "/jsmatches/" in url.lower()
    ) and (not allow_legacy_stale):
        raise LiveError(
            f"refusing stale legacy /jsmatches/ endpoint without allow_legacy_stale=True: {url!r}"
        )
    return url


def parse_matchmx(content: str) -> list[dict[str, str]]:
    """Extract and normalize ``var matchmx = [...]`` rows from Tennis Abstract HTML or JS."""
    marker = "var matchmx ="
    if marker not in content:
        return []
    start = content.index(marker) + len(marker)
    try:
        values, _ = json.JSONDecoder().raw_decode(content[start:].lstrip())
    except (json.JSONDecodeError, ValueError) as error:
        raise LiveError(f"malformed matchmx JSON payload: {error}") from error
    if not isinstance(values, list):
        raise LiveError("matchmx payload is not a JSON array")
    rows: list[dict[str, str]] = []
    for index, row in enumerate(values):
        if not isinstance(row, list):
            raise LiveError(f"matchmx row {index} is not a JSON array")
        cells = ["" if cell is None else str(cell) for cell in row]
        if len(cells) >= TA_FULL_MATCH_FIELDS:
            normalized = cells
        elif len(cells) == TA_CORE_PARTIAL_FIELDS:
            normalized = cells + [""] * (TA_FULL_MATCH_FIELDS - TA_CORE_PARTIAL_FIELDS)
        elif len(cells) == TA_LEGACY_PARTIAL_FIELDS:
            normalized = cells[:23] + [""] * 17 + cells[23:]
        else:
            raise LiveError(
                f"matchmx row {index} has {len(cells)} fields; expected >= {TA_FULL_MATCH_FIELDS}, "
                f"{TA_CORE_PARTIAL_FIELDS}, or {TA_LEGACY_PARTIAL_FIELDS}"
            )
        rows.append(dict(zip(TA_MATCH_HEAD, normalized, strict=False)))
    return rows


def validate_serve_block_18(row: Mapping[str, str]) -> bool:
    """Validate all 18 player and opponent serve/return integer counts and identities."""
    for prefix in ("", "o"):
        values: list[int] = []
        for key in _TA_SERVE_KEYS:
            raw = row.get(prefix + key)
            if raw is None or isinstance(raw, bool):
                return False
            text = str(raw).strip()
            if _TA_INT_RE.fullmatch(text) is None:
                return False
            values.append(int(text))
        aces, dfs, pts, firsts, fwon, swon, games, saved, chances = values
        if not (
            pts > 0
            and 0 <= aces <= fwon + swon
            and 0 <= firsts <= pts
            and 0 <= dfs <= pts - firsts
            and 0 <= fwon <= firsts
            and 0 <= swon <= pts - firsts
            and swon + dfs <= pts - firsts
            and games >= 0
            and 0 <= saved <= chances
        ):
            return False
    return True


def check_ta_safety_barriers(stop_file: Path | None, backoff_file: Path | None) -> None:
    """Fail closed when a Tennis Abstract STOP file or active cooldown lockfile is present."""
    if stop_file is not None and stop_file.exists():
        raise RateLimitOrBackoffError(f"Tennis Abstract STOP barrier exists: {stop_file}")
    if backoff_file is not None and backoff_file.exists():
        info = read_json(backoff_file)
        if not isinstance(info, dict) or not info.get("backoff_until_utc"):
            raise RateLimitOrBackoffError(
                f"Tennis Abstract backoff file is malformed (missing backoff_until_utc): "
                f"{backoff_file}"
            )
        until = parse_utc(str(info["backoff_until_utc"]), label="backoff_until_utc")
        if utc_now() < until:
            raise RateLimitOrBackoffError(
                f"Tennis Abstract backoff active until {info['backoff_until_utc']} "
                f"(reason={info.get('reason', 'unknown')})"
            )


def record_ta_backoff(
    backoff_file: Path | None,
    *,
    reason: str,
    status: int | None,
    elapsed_seconds: float | None,
    cooldown_seconds: float,
) -> None:
    """Atomically write a Tennis Abstract cooldown lockfile when ``backoff_file`` is given."""
    if backoff_file is None:
        return
    now = utc_now()
    until = now + dt.timedelta(seconds=float(cooldown_seconds))
    atomic_json(
        backoff_file,
        {
            "triggered_at_utc": iso_utc(now),
            "backoff_until_utc": iso_utc(until),
            "reason": reason,
            "http_status": status,
            "elapsed_seconds": None
            if elapsed_seconds is None
            else round(float(elapsed_seconds), 6),
        },
    )


def acquire_tennisabstract_player(
    config: LiveConfig,
    attempt: Attempt,
    transport: Transport,
    players: Iterable[Mapping[str, Any]],
    *,
    min_interval_seconds: float = TA_MIN_INTERVAL_SECONDS,
    stop_file: Path | None = None,
    backoff_file: Path | None = None,
    slow_response_seconds: float = TA_SLOW_RESPONSE_SECONDS,
    cooldown_seconds: float = TA_COOLDOWN_SECONDS,
    allow_legacy_stale: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> list[dict[str, Any]]:
    """Fetch Tennis Abstract player pages politely, retain exact wire bytes, and parse rows."""
    source = config.require_source_fields(
        "tennisabstract_serve",
        statuses=("qualified_serve_state",),
        fields=set(TA_SERVE_FIELDS),
    )
    if not source.get("permission_id"):
        raise LiveError("tennisabstract_serve has no permission_id; refusing")
    interval = float(min_interval_seconds)
    if interval < TA_MIN_INTERVAL_SECONDS:
        raise LiveError(
            f"min_interval_seconds must be >= {TA_MIN_INTERVAL_SECONDS}, got {min_interval_seconds}"
        )
    qualification = {
        "source_id": "tennisabstract_serve",
        "status": source["status"],
        "permission_id": source["permission_id"],
        "attribution": source.get("attribution", ""),
        "date_basis": source.get("date_basis", "event_anchor"),
    }
    default_endpoint = str(source.get("http_endpoint", TA_PRIMARY_ENDPOINT))
    default_endpoint_wta = str(source.get("http_endpoint_wta", TA_PRIMARY_ENDPOINT_WTA))
    rows_out: list[dict[str, Any]] = []
    last_request_at: float | None = None
    for index, player in enumerate(players):
        if not isinstance(player, Mapping):
            raise LiveError(f"player entry {index} must be an object")
        tour = str(player.get("tour") or "").strip().upper()
        if tour not in {"ATP", "WTA"}:
            raise LiveError(f"player entry {index}: tour must be ATP or WTA, got {tour!r}")
        player_id = str(player.get("player_id") or "").strip()
        if not player_id:
            raise LiveError(f"player entry {index}: missing player_id")
        slug = player.get("slug")
        if not isinstance(slug, str) or not slug.strip():
            raise LiveError(f"player entry {index}: missing slug")
        if player.get("endpoint"):
            endpoint = str(player["endpoint"])
        else:
            endpoint = default_endpoint_wta if tour == "WTA" else default_endpoint
        url = tennisabstract_player_url(
            slug, endpoint=endpoint, tour=tour, allow_legacy_stale=allow_legacy_stale
        )
        check_ta_safety_barriers(stop_file, backoff_file)
        if last_request_at is not None:
            wait = interval - (clock_fn() - last_request_at)
            if wait > 0:
                sleep_fn(wait)
            check_ta_safety_barriers(stop_file, backoff_file)
        t0 = clock_fn()
        last_request_at = t0
        response = transport.get(url)
        elapsed = (
            response.elapsed_seconds if response.elapsed_seconds is not None else (clock_fn() - t0)
        )
        filename = f"{tour}_{safe_slug(slug)}.html"
        record = attempt.retain(response, name=filename, qualification=qualification)
        status = response.status
        if status in (403, 429) or (status is not None and 500 <= status <= 599):
            record_ta_backoff(
                backoff_file,
                reason=f"HTTP_{status}",
                status=status,
                elapsed_seconds=elapsed,
                cooldown_seconds=cooldown_seconds,
            )
            raise RateLimitOrBackoffError(
                f"Tennis Abstract returned HTTP {status} for {url}; cooldown recorded"
            )
        if elapsed > slow_response_seconds:
            record_ta_backoff(
                backoff_file,
                reason=f"SLOW_RESPONSE_{elapsed:.1f}s",
                status=status,
                elapsed_seconds=elapsed,
                cooldown_seconds=cooldown_seconds,
            )
            raise RateLimitOrBackoffError(
                f"Tennis Abstract response for {url} took {elapsed:.2f}s "
                f"(> {slow_response_seconds}s); cooldown recorded"
            )
        if status is None or not (200 <= status < 300) or record["retained_path"] is None:
            raise LiveError(
                f"Tennis Abstract request failed for {url}: "
                f"status={status!r}, error_class={response.error_class!r}"
            )
        decoded = decode_response_body(response.body, response.headers)
        text = decoded.decode("utf-8", errors="replace")
        parsed_rows = parse_matchmx(text)
        endpoint_mode = "legacy_jsmatches" if "/jsmatches/" in url.lower() else "player_classic"
        digest = response.sha256
        for row in parsed_rows:
            raw_date = (row.get("date") or "").strip()
            if not raw_date:
                continue
            try:
                event_anchor = dt.date.fromisoformat(_yyyymmdd(raw_date)).isoformat()
            except ValueError:
                continue
            counts: dict[str, int | str] = {}
            present: list[str] = []
            for out_field, src_field in _TA_SERVE_FIELD_MAP:
                cell = (row.get(src_field) or "").strip()
                if cell != "":
                    present.append(out_field)
                    counts[out_field] = int(cell) if _TA_INT_RE.fullmatch(cell) else cell
                else:
                    counts[out_field] = ""
            rows_out.append(
                {
                    "tour": tour,
                    "player_id": player_id,
                    "player_slug": slug,
                    "opponent_id": (row.get("oppid") or "").strip(),
                    "opponent_name": (row.get("opp") or "").strip(),
                    "event_anchor": event_anchor,
                    "date_basis": "event_anchor",
                    "tournament_name": (row.get("tourn") or "").strip(),
                    "tournament_level": (row.get("level") or "").strip(),
                    "surface": (row.get("surf") or "").strip(),
                    "round": (row.get("round") or "").strip(),
                    "score": (row.get("score") or "").strip(),
                    "wl": (row.get("wl") or "").strip(),
                    "match_id": (row.get("matchid") or "").strip(),
                    "fields_present": present,
                    "fields_missing": [f for f in TA_SERVE_FIELDS if f not in present],
                    "serve_block_valid": validate_serve_block_18(row),
                    "counts": counts,
                    "retained_file": filename,
                    "retained_sha256": digest,
                    "endpoint_mode": endpoint_mode,
                }
            )
    return rows_out


# --- Rankings feed ------------------------------------------------------------------------


def ingest_rankings(
    config: LiveConfig, attempt: Attempt, path: Path, *, tour: str
) -> list[dict[str, str]]:
    normalized_tour = str(tour or "").strip().upper()
    if normalized_tour not in {"ATP", "WTA"}:
        raise LiveError(f"rankings tour must be ATP or WTA, got {tour!r}")
    source = config.require_source_fields(
        "rankings_feed", statuses=("qualified_last_known",), fields={"rank", "points"}
    )
    attempt.raw_dir.mkdir(parents=True, exist_ok=True)
    target = attempt.raw_dir / f"{normalized_tour}_{path.name}"
    target.write_bytes(path.read_bytes())
    digest = sha256(target)
    attempt.requests.append(
        {
            "requested_url": None,
            "local_source": path.name,
            "status": None,
            "bytes": target.stat().st_size,
            "sha256": digest,
            "retained_path": relative_in(attempt.directory, target),
            "qualification": {
                "source_id": "rankings_feed",
                "status": source["status"],
                "publication_basis": source["publication_basis"],
            },
        }
    )
    rows: list[dict[str, str]] = []
    with target.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for needed in ("ranking_date", "rank", "player", "points"):
            if needed not in (reader.fieldnames or []):
                raise LiveError(f"rankings file lacks column {needed!r}")
        for row in reader:
            rows.append(
                {
                    "tour": normalized_tour,
                    "player_id": row["player"].strip(),
                    "ranking_date": _yyyymmdd(row["ranking_date"]),
                    "rank": row["rank"].strip(),
                    "points": row["points"].strip(),
                    "publication_basis": source["publication_basis"],
                }
            )
    return rows
