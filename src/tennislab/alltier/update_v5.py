"""Incremental, offline Alcaraz 5.0 state-stepping updater (``alcaraz update-v5``).

Steps an existing Alcaraz 5.0 bundle forward from local Sackmann-layout CSVs (plus
optional local player-bio, ranking, and ID-alias files) without retraining any model
weights, leaving ``models/`` hardlinked and byte-identical.

Design and safety invariants:
- Strictly local and offline: zero network imports or calls.
- Lightweight top-level imports so registering ``add_update_v5_subparser`` loads no
  numerical, ML, or HTTP/URL modules.
- Fail-closed target safety: rejects symlink targets, missing manifests, non-demo
  bypass attempts (demo bundles require both explicit ``--model-dir`` and
  ``--allow-demo``), backwards cutoffs, future cutoffs without ``--allow-future-cutoff``,
  and post-2025 inputs unless explicitly allowed (or auto-enabled when the existing
  bundle already allows or exceeds 2025-12-31).
- Two-key idempotency via a rolling ``ingest_ledger.json(.gz)`` (exact
  ``family:tourney_id/match_num`` plus source-independent canonical
  ``(tier_code, min_pid, max_pid, round_bucket)`` within 10 tournament days),
  preventing double-application, rejecting cross-winner conflicts to quarantine, and
  enforcing ``bisect`` timestamp monotonicity via ``--late-policy`` and
  ``--include-cutoff-day`` (only allowed when the ledger covers the current cutoff).
- Atomic staging, strict RFC 8259 JSON (``allow_nan=False``), deterministic gzip
  (``mtime=0``), ``SHA256SUMS.txt`` regeneration and verification, advisory sibling
  locking with TOCTOU hash re-validation, backup rotation, and atomic rollback.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import gzip
import io
import json
import math
import os
import re
import shutil
import stat
import sys
import tempfile
import zlib
from collections import defaultdict, deque
from collections.abc import Collection, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any

from tennislab.alltier.aliases_v5 import ALIAS_PID, ERA_PID_OVERRIDES, canonical_pid
from tennislab.chain.common import ChainError, atomic_csv, sha256

INGEST_LEDGER_SCHEMA: str = "v5-ingest-ledger-1"
MINT_PID_START: int = 1_000_000_000
MINT_PID_MAX: int = 2_000_000_000
LEDGER_RETENTION_DAYS: int = 450
CANONICAL_WINDOW_DAYS: int = 10
MAX_UPDATE_HISTORY: int = 50
MAX_LEDGER_BYTES: int = 256 * 1024 * 1024
MAX_METADATA_BYTES: int = 4 * 1024 * 1024
DEFAULT_MODEL_DIR: Path = Path("data/models/v5")

VALID_FAMILIES: tuple[str, ...] = ("atp_tour", "atp_qual_chall", "atp_futures")
FAMILY_CHOICES: tuple[str, ...] = ("auto", *VALID_FAMILIES)
LATE_POLICIES: tuple[str, ...] = ("skip", "error", "rebase")
_FAMILY_ORDER: dict[str, int] = {"atp_tour": 0, "atp_qual_chall": 1, "atp_futures": 2}
_SLAM_CODES: frozenset[str] = frozenset({"520", "540", "560", "580"})
_ROLLBACK_LATEST_SENTINEL: str = "__LATEST__"

_ISO_DATE_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TOUR_FILE_RE: re.Pattern[str] = re.compile(r"^atp_matches_(\d{4})\.csv$", re.IGNORECASE)
_QUAL_CHALL_FILE_RE: re.Pattern[str] = re.compile(
    r"^atp_matches_qual_chall_(\d{4})\.csv$", re.IGNORECASE
)
_FUTURES_FILE_RE: re.Pattern[str] = re.compile(r"^atp_matches_futures_(\d{4})\.csv$", re.IGNORECASE)
_YEAR_SUFFIX_RE: re.Pattern[str] = re.compile(r"(\d{4})\.csv$", re.IGNORECASE)
_TID_3DIGIT_RE: re.Pattern[str] = re.compile(r"^(\d{4})-(\d{3})$")
_COPY_CHUNK_BYTES: int = 65_536
_STATE_PREFIXES: tuple[str, ...] = (
    "state.",
    "hazard_state.",
    "directory.",
    "ingest_ledger.",
)

_ALIAS_HEADER_PAIRS: tuple[tuple[str, str], ...] = (
    ("alias_id", "canonical_id"),
    ("source_id", "canonical_id"),
    ("source_id", "target_id"),
    ("old_id", "new_id"),
    ("alias", "player_id"),
)

QUARANTINE_FIELDS: tuple[str, ...] = (
    "reason",
    "detail",
    "source_tag",
    "family",
    "tourney_id",
    "tourney_name",
    "tourney_date",
    "match_num",
    "round",
    "winner_id",
    "winner_name",
    "loser_id",
    "loser_name",
    "score",
)


class UpdateV5Error(ChainError):
    """Fail-closed validation, safety, ledger, cutoff, or atomic-swap error for ``update-v5``."""


@dataclass(slots=True)
class _MatchInput:
    path: Path
    source_tag: str
    family_hint: str | None
    season_hint: int | None
    raw_bytes: bytes
    sha256: str


@dataclass(slots=True)
class _RowMeta:
    input_index: int
    source_tag: str
    family: str
    score: str
    winner_name: str
    loser_name: str
    raw_row: dict[str, str]
    w_rank_day_override: int | None = None
    l_rank_day_override: int | None = None


@dataclass(slots=True)
class _BatchCandidate:
    rec: Any
    meta: _RowMeta
    exact_key: str | None
    canon_key: str
    richness: tuple[int, int, int, int]


@dataclass(slots=True)
class _BatchSlot:
    members: list[_BatchCandidate]
    conflicted: bool = False


@dataclass(slots=True)
class _ParsedInputs:
    match_inputs: list[_MatchInput]
    players_bytes: bytes | None
    players_receipt: dict[str, str] | None
    rankings_inputs: list[tuple[str, bytes, str]]
    extra_aliases: dict[int, int]
    panel_path: Path | None
    tier_results_path: Path | None
    format_panel_path: Path | None
    input_receipts: list[dict[str, str]]
    source_tags: list[str]


@dataclass(slots=True)
class _StepResult:
    status_candidate: str  # "updated" | "no_op"
    has_changes: bool
    manifest: dict[str, Any]
    streams: Any
    hazard_stream: Any
    directory: Any
    ledger: dict[str, Any]
    prev_cutoff_iso: str
    new_cutoff_iso: str
    new_cutoff_day: int
    new_cutoff_obj: dt.date
    eff_allow_post_2025: bool
    eff_allow_partial_df: bool
    eff_clear_stale_rank_pts: bool
    counts: dict[str, int]
    quarantine_rows: list[dict[str, str]]
    warnings: list[str]
    new_players_added: int
    minted_players_added: int
    pruned_players: int
    cold_start_returning_players: int
    rankings_changed: int
    rankings_rows_processed: int
    state_fingerprint: str


# ------------------------------------------------------------------ path & I/O helpers


def _normalize_target_path(raw_dir: str | Path, *, label: str = "model directory") -> Path:
    if isinstance(raw_dir, str) and not raw_dir.strip():
        raise UpdateV5Error(f"{label} path must not be empty")
    raw = Path(raw_dir)
    if raw.name in ("", ".", ".."):
        raise UpdateV5Error(f"{label} path must name a directory: {raw}")
    return raw.parent.resolve() / raw.name


def _lstat_regular_dir(path: Path, *, label: str) -> os.stat_result:
    try:
        st = os.lstat(path)
    except FileNotFoundError as error:
        raise UpdateV5Error(f"{label} not found: {path}") from error
    except OSError as error:
        raise UpdateV5Error(f"cannot inspect {label} {path}: {error}") from error
    if stat.S_ISLNK(st.st_mode):
        raise UpdateV5Error(f"{label} is a symbolic link: {path}")
    if not stat.S_ISDIR(st.st_mode):
        raise UpdateV5Error(f"{label} is not a directory: {path}")
    return st


def _require_input_file(raw: str | Path, *, label: str) -> Path:
    if isinstance(raw, str) and not raw.strip():
        raise UpdateV5Error(f"{label} path must not be empty")
    path = Path(raw)
    try:
        st = os.stat(path)
    except FileNotFoundError as error:
        raise UpdateV5Error(f"{label} not found: {path}") from error
    except OSError as error:
        raise UpdateV5Error(f"cannot inspect {label} {path}: {error}") from error
    if not stat.S_ISREG(st.st_mode):
        raise UpdateV5Error(f"{label} must be a regular file: {path}")
    return path


def _validate_path_sequence(value: Any, *, label: str) -> list[str | Path]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, os.PathLike)):
        raise UpdateV5Error(f"{label} must be a sequence of paths, not a single path")
    if not isinstance(value, Iterable):
        raise UpdateV5Error(f"{label} must be a sequence of paths")
    return list(value)


def _reject_json_constant(token: str) -> Any:
    raise UpdateV5Error(f"non-standard JSON constant is not allowed: {token!r}")


def _validate_safe_rel_path(
    root_real: Path, rel: object, *, suffixes: tuple[str, ...], label: str
) -> Path:
    if not isinstance(rel, str) or not rel or "\x00" in rel or rel != rel.strip():
        raise UpdateV5Error(f"{label}: expected a non-empty relative path string")
    if "\\" in rel or PureWindowsPath(rel).drive:
        raise UpdateV5Error(f"{label}: path must use POSIX relative syntax: {rel!r}")
    p_rel = Path(rel)
    if p_rel.is_absolute() or p_rel.anchor or ".." in p_rel.parts or ":" in p_rel.parts[0]:
        raise UpdateV5Error(f"{label}: path escapes bundle root: {rel!r}")
    if not rel.endswith(suffixes):
        raise UpdateV5Error(f"{label}: unsupported file suffix: {rel!r}")
    cur = root_real
    for part in p_rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise UpdateV5Error(f"{label}: traverses a symbolic link: {rel!r}")
    try:
        st = os.lstat(cur)
    except FileNotFoundError as error:
        raise UpdateV5Error(f"{label}: file not found: {rel!r}") from error
    except OSError as error:
        raise UpdateV5Error(f"{label}: cannot inspect {rel!r}: {error}") from error
    if not stat.S_ISREG(st.st_mode):
        raise UpdateV5Error(f"{label}: not a regular file: {rel!r}")
    resolved = cur.resolve(strict=True)
    if not resolved.is_relative_to(root_real):
        raise UpdateV5Error(f"{label}: escapes bundle root: {rel!r}")
    return resolved


def _read_bounded_bytes(
    path: Path, *, max_bytes: int, label: str, decompress_gzip: bool = False
) -> bytes:
    try:
        st = os.lstat(path)
    except FileNotFoundError as error:
        raise UpdateV5Error(f"{label}: file not found: {path}") from error
    except OSError as error:
        raise UpdateV5Error(f"{label}: cannot inspect {path}: {error}") from error
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise UpdateV5Error(f"{label}: expected a regular file (not symlink): {path}")
    if not decompress_gzip:
        if st.st_size > max_bytes:
            raise UpdateV5Error(f"{label}: size {st.st_size} exceeds limit of {max_bytes} bytes")
        try:
            with path.open("rb") as handle:
                data = handle.read(max_bytes + 1)
        except OSError as error:
            raise UpdateV5Error(f"{label}: cannot read {path}: {error}") from error
        if len(data) > max_bytes:
            raise UpdateV5Error(f"{label}: size exceeds limit of {max_bytes} bytes")
        return data

    chunks: list[bytes] = []
    total = 0
    try:
        with gzip.open(path, "rb") as handle:
            while True:
                chunk = handle.read(_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise UpdateV5Error(
                        f"{label}: uncompressed size exceeds limit of {max_bytes} bytes"
                    )
                chunks.append(chunk)
    except UpdateV5Error:
        raise
    except (EOFError, OSError, zlib.error) as error:
        raise UpdateV5Error(f"{label}: invalid gzip payload: {error}") from error
    return b"".join(chunks)


def _read_strict_json(path: Path, *, max_bytes: int, label: str) -> Any:
    raw = _read_bounded_bytes(
        path, max_bytes=max_bytes, label=label, decompress_gzip=path.suffix == ".gz"
    )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UpdateV5Error(f"{label}: invalid UTF-8: {error}") from error
    try:
        return json.loads(text, parse_constant=_reject_json_constant)
    except UpdateV5Error as error:
        raise UpdateV5Error(f"{label}: {error}") from error
    except (json.JSONDecodeError, ValueError) as error:
        raise UpdateV5Error(f"{label}: invalid JSON: {error}") from error


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise UpdateV5Error(f"refusing to overwrite symbolic link: {path}")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        tmp.unlink(missing_ok=True)
        raise


def _hardlink_or_copy(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _mirror_tree(
    src_root: Path,
    dst_root: Path,
    *,
    skip_top_files: AbstractSet[str] = frozenset(),
    skip_top_prefixes: tuple[str, ...] = (),
    skip_rel_paths: AbstractSet[str] = frozenset(),
    reject_symlinks: bool = False,
) -> None:
    """Hardlink (with copy fallback) regular files from ``src_root`` into ``dst_root``."""

    def _walk(cur_src: Path, cur_dst: Path, rel_parts: tuple[str, ...]) -> None:
        for entry in sorted(os.scandir(cur_src), key=lambda e: e.name):
            name = entry.name
            if name in (".", ".."):
                continue
            child_parts = (*rel_parts, name)
            rel_posix = "/".join(child_parts)
            child_src = Path(entry.path)
            st = os.lstat(child_src)
            if stat.S_ISLNK(st.st_mode):
                if reject_symlinks:
                    raise UpdateV5Error(f"symbolic link is not allowed in bundle: {rel_posix!r}")
                continue
            if not rel_parts:
                if name in skip_top_files:
                    continue
                if any(name.startswith(pref) for pref in skip_top_prefixes):
                    continue
            if rel_posix in skip_rel_paths:
                continue
            child_dst = cur_dst / name
            if stat.S_ISDIR(st.st_mode):
                child_dst.mkdir(mode=0o755, exist_ok=True)
                _walk(child_src, child_dst, child_parts)
            elif stat.S_ISREG(st.st_mode):
                _hardlink_or_copy(child_src, child_dst)
            elif reject_symlinks:
                raise UpdateV5Error(f"unsupported non-regular bundle entry: {rel_posix!r}")

    _walk(src_root, dst_root, ())


def _bundle_state_digest(target: Path) -> tuple[str, dict[str, str]]:
    """Return a SHA-256 snapshot of ``manifest.json`` and mutable state files for TOCTOU checks."""
    _lstat_regular_dir(target, label="model directory")
    manifest_path = target / "manifest.json"
    st_m = os.lstat(manifest_path) if manifest_path.exists() or manifest_path.is_symlink() else None
    if st_m is None:
        raise UpdateV5Error(f"model directory is missing manifest.json: {target}")
    if stat.S_ISLNK(st_m.st_mode) or not stat.S_ISREG(st_m.st_mode):
        raise UpdateV5Error(f"manifest.json is not a regular file: {manifest_path}")
    manifest_sha = sha256(manifest_path)
    manifest_doc = _read_strict_json(
        manifest_path, max_bytes=MAX_METADATA_BYTES, label="manifest.json"
    )
    if not isinstance(manifest_doc, dict):
        raise UpdateV5Error("manifest.json must be a JSON object")
    digests: dict[str, str] = {"manifest.json": manifest_sha}
    root_real = target.resolve(strict=True)
    files = manifest_doc.get("files")
    if isinstance(files, Mapping):
        for key in ("state", "hazard_state", "directory", "ingest_ledger"):
            rel = files.get(key)
            if rel is None:
                continue
            resolved = _validate_safe_rel_path(
                root_real, rel, suffixes=(".json", ".json.gz"), label=f"manifest.files.{key}"
            )
            digests[f"files.{key}"] = sha256(resolved)
    return manifest_sha, digests


# ------------------------------------------------------------------ ledger helpers


def _empty_ledger() -> dict[str, Any]:
    return {
        "schema": INGEST_LEDGER_SCHEMA,
        "covered_from_day": None,
        "covered_to_day": None,
        "next_mint_id": MINT_PID_START,
        "minted_players": {},
        "exact": {},
        "canonical": {},
    }


def _validate_ledger_entry(raw: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise UpdateV5Error(f"{label}: expected a JSON object")
    winner_id = raw.get("winner_id")
    tourney_day = raw.get("tourney_day")
    avail_day = raw.get("avail_day")
    if isinstance(winner_id, bool) or not isinstance(winner_id, int) or winner_id < 1:
        raise UpdateV5Error(f"{label}: invalid winner_id")
    if isinstance(tourney_day, bool) or not isinstance(tourney_day, int):
        raise UpdateV5Error(f"{label}: invalid tourney_day")
    if isinstance(avail_day, bool) or not isinstance(avail_day, int):
        raise UpdateV5Error(f"{label}: invalid avail_day")
    has_stats = raw.get("has_stats", False)
    if not isinstance(has_stats, bool):
        raise UpdateV5Error(f"{label}: invalid has_stats")
    return {
        "winner_id": winner_id,
        "tourney_day": tourney_day,
        "avail_day": avail_day,
        "has_stats": has_stats,
        "row_id": str(raw.get("row_id") or ""),
        "source_tag": str(raw.get("source_tag") or ""),
        "score": str(raw.get("score") or ""),
    }


def _load_ledger(target: Path, manifest: Mapping[str, Any]) -> dict[str, Any]:
    files = manifest.get("files")
    if not isinstance(files, Mapping):
        return _empty_ledger()
    rel = files.get("ingest_ledger")
    if rel is None:
        return _empty_ledger()
    root_real = target.resolve(strict=True)
    path = _validate_safe_rel_path(
        root_real, rel, suffixes=(".json", ".json.gz"), label="manifest.files.ingest_ledger"
    )
    doc = _read_strict_json(path, max_bytes=MAX_LEDGER_BYTES, label="ingest_ledger")
    if not isinstance(doc, Mapping):
        raise UpdateV5Error("ingest_ledger must be a JSON object")
    if doc.get("schema") != INGEST_LEDGER_SCHEMA:
        raise UpdateV5Error(
            f"unsupported ingest_ledger schema {doc.get('schema')!r}; "
            f"expected {INGEST_LEDGER_SCHEMA!r}"
        )
    cov_from = doc.get("covered_from_day")
    cov_to = doc.get("covered_to_day")
    if cov_from is not None and (isinstance(cov_from, bool) or not isinstance(cov_from, int)):
        raise UpdateV5Error("ingest_ledger.covered_from_day must be an integer or null")
    if cov_to is not None and (isinstance(cov_to, bool) or not isinstance(cov_to, int)):
        raise UpdateV5Error("ingest_ledger.covered_to_day must be an integer or null")
    if (cov_from is None) != (cov_to is None):
        raise UpdateV5Error("ingest_ledger covered_from_day and covered_to_day must both be set")
    if cov_from is not None and cov_to is not None and cov_from > cov_to:
        raise UpdateV5Error("ingest_ledger covered_from_day exceeds covered_to_day")
    next_mint = doc.get("next_mint_id", MINT_PID_START)
    if (
        isinstance(next_mint, bool)
        or not isinstance(next_mint, int)
        or next_mint < MINT_PID_START
        or next_mint > MINT_PID_MAX
    ):
        raise UpdateV5Error(
            f"ingest_ledger.next_mint_id must be in [{MINT_PID_START}, {MINT_PID_MAX}]"
        )
    raw_minted = doc.get("minted_players", {})
    if not isinstance(raw_minted, Mapping):
        raise UpdateV5Error("ingest_ledger.minted_players must be a JSON object")
    minted_players: dict[str, str] = {}
    for k, v in raw_minted.items():
        if not (isinstance(k, str) and k.isascii() and k.isdigit()) or not isinstance(v, str):
            raise UpdateV5Error(
                "ingest_ledger.minted_players entries must map digit strings to names"
            )
        minted_players[k] = v

    raw_exact = doc.get("exact")
    if not isinstance(raw_exact, Mapping):
        raise UpdateV5Error("ingest_ledger.exact must be a JSON object")
    exact: dict[str, dict[str, Any]] = {}
    for k, v in raw_exact.items():
        if not isinstance(k, str) or not k:
            raise UpdateV5Error("ingest_ledger.exact keys must be non-empty strings")
        exact[k] = _validate_ledger_entry(v, label=f"ingest_ledger.exact[{k!r}]")

    raw_canon = doc.get("canonical")
    if not isinstance(raw_canon, Mapping):
        raise UpdateV5Error("ingest_ledger.canonical must be a JSON object")
    canonical: dict[str, list[dict[str, Any]]] = {}
    for k, v in raw_canon.items():
        if not isinstance(k, str) or not k:
            raise UpdateV5Error("ingest_ledger.canonical keys must be non-empty strings")
        if isinstance(v, list):
            canonical[k] = [
                _validate_ledger_entry(item, label=f"ingest_ledger.canonical[{k!r}][{idx}]")
                for idx, item in enumerate(v)
            ]
        elif isinstance(v, Mapping):
            canonical[k] = [_validate_ledger_entry(v, label=f"ingest_ledger.canonical[{k!r}]")]
        else:
            raise UpdateV5Error(f"ingest_ledger.canonical[{k!r}] must be a list of objects")

    return {
        "schema": INGEST_LEDGER_SCHEMA,
        "covered_from_day": cov_from,
        "covered_to_day": cov_to,
        "next_mint_id": next_mint,
        "minted_players": minted_players,
        "exact": exact,
        "canonical": canonical,
    }


def _find_canonical_hit(
    entries: Sequence[Mapping[str, Any]], tourney_day: int
) -> Mapping[str, Any] | None:
    best: Mapping[str, Any] | None = None
    best_key: tuple[int, int, str] | None = None
    for entry in entries:
        diff = abs(int(tourney_day) - int(entry["tourney_day"]))
        if diff <= CANONICAL_WINDOW_DAYS:
            key = (diff, int(entry["avail_day"]), str(entry.get("row_id") or ""))
            if best_key is None or key < best_key:
                best_key = key
                best = entry
    return best


def _prune_ledger(ledger: dict[str, Any], *, new_cutoff_day: int) -> None:
    prune_before = int(new_cutoff_day) - LEDGER_RETENTION_DAYS
    ledger["exact"] = {
        k: v for k, v in ledger["exact"].items() if int(v["avail_day"]) >= prune_before
    }
    pruned_canon: dict[str, list[dict[str, Any]]] = {}
    for k, items in ledger["canonical"].items():
        kept = [item for item in items if int(item["avail_day"]) >= prune_before]
        if kept:
            pruned_canon[k] = kept
    ledger["canonical"] = pruned_canon
    cov_from = ledger["covered_from_day"]
    cov_to = ledger["covered_to_day"]
    if cov_from is not None and cov_to is not None:
        clamped_from = max(int(cov_from), prune_before)
        if clamped_from > int(cov_to):
            ledger["covered_from_day"] = None
            ledger["covered_to_day"] = None
        else:
            ledger["covered_from_day"] = clamped_from


# ------------------------------------------------------------------ parsing helpers


def _parse_iso_date_strict(text: str, *, label: str) -> dt.date:
    if not isinstance(text, str) or not _ISO_DATE_RE.fullmatch(text):
        raise UpdateV5Error(f"{label} must be in YYYY-MM-DD format, got {text!r}")
    try:
        return dt.date.fromisoformat(text)
    except ValueError as error:
        raise UpdateV5Error(f"invalid {label} {text!r}: {error}") from error


def _parse_positive_int_cell(raw: str | None) -> tuple[int | None, bool]:
    """Return ``(pid_or_none, is_valid)``; blank returns ``(None, True)``."""
    text = str(raw or "").strip()
    if not text:
        return None, True
    if not (text.isascii() and text.isdigit()):
        return None, False
    val = int(text)
    if val < 1:
        return None, False
    return val, True


def _load_pid_aliases(path: Path) -> dict[int, int]:
    raw = _read_bounded_bytes(path, max_bytes=MAX_METADATA_BYTES, label="pid-aliases")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise UpdateV5Error(f"pid-aliases {path.name}: invalid UTF-8: {error}") from error

    mapping: dict[int, int] = {}

    def _add(src_raw: Any, dst_raw: Any, ctx: str) -> None:
        if isinstance(src_raw, bool) or isinstance(dst_raw, bool):
            raise UpdateV5Error(f"pid-aliases {ctx}: IDs must be positive integers")
        src, ok_s = _parse_positive_int_cell(str(src_raw))
        dst, ok_d = _parse_positive_int_cell(str(dst_raw))
        if not ok_s or src is None or not ok_d or dst is None:
            raise UpdateV5Error(
                f"pid-aliases {ctx}: invalid integer ID mapping {src_raw!r} -> {dst_raw!r}"
            )
        if src == dst:
            return
        prev = mapping.get(src)
        if prev is not None and prev != dst:
            raise UpdateV5Error(f"pid-aliases {ctx}: conflicting alias for {src}: {prev} vs {dst}")
        mapping[src] = dst

    if path.suffix.lower() == ".json":
        try:
            doc = json.loads(text, parse_constant=_reject_json_constant)
        except (UpdateV5Error, json.JSONDecodeError, ValueError) as error:
            raise UpdateV5Error(f"pid-aliases {path.name}: invalid JSON: {error}") from error
        if not isinstance(doc, Mapping):
            raise UpdateV5Error(f"pid-aliases {path.name}: expected a JSON object")
        for k, v in doc.items():
            _add(k, v, f"key {k!r}")
    else:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        header = [h.strip() for h in (reader.fieldnames or []) if h is not None]
        header_set = set(header)
        chosen_pair: tuple[str, str] | None = None
        for pair in _ALIAS_HEADER_PAIRS:
            if pair[0] in header_set and pair[1] in header_set:
                chosen_pair = pair
                break
        if chosen_pair is None:
            expected = ", ".join(f"({a}, {b})" for a, b in _ALIAS_HEADER_PAIRS)
            raise UpdateV5Error(
                f"pid-aliases {path.name}: unsupported header {header!r}; expected one of {expected}"
            )
        c_src, c_dst = chosen_pair
        for lineno, row in enumerate(reader, start=2):
            s_val = (row.get(c_src) or "").strip()
            d_val = (row.get(c_dst) or "").strip()
            if not s_val and not d_val:
                continue
            _add(s_val, d_val, f"line {lineno}")

    # Reject cycles among extra aliases merged with built-in ALIAS_PID.
    for start in mapping:
        cur = start
        seen: set[int] = set()
        while True:
            if cur in seen:
                raise UpdateV5Error(f"pid-aliases: cycle detected involving player ID {cur}")
            seen.add(cur)
            nxt = mapping.get(cur, ALIAS_PID.get(cur))
            if nxt is None or nxt == cur:
                break
            cur = nxt
    return mapping


def _classify_match_filename(name: str) -> tuple[str | None, int | None]:
    low = name.lower()
    if "futures" in low:
        m = _YEAR_SUFFIX_RE.search(name)
        return "atp_futures", int(m.group(1)) if m else None
    if "qual_chall" in low:
        m = _YEAR_SUFFIX_RE.search(name)
        return "atp_qual_chall", int(m.group(1)) if m else None
    m_tour = _TOUR_FILE_RE.fullmatch(name)
    if m_tour is not None:
        return "atp_tour", int(m_tour.group(1))
    m_yr = _YEAR_SUFFIX_RE.search(name)
    return None, int(m_yr.group(1)) if m_yr else None


def _discover_match_files(raw_paths: Sequence[str | Path]) -> list[_MatchInput]:
    discovered: list[tuple[Path, str | None, int | None]] = []
    for raw in raw_paths:
        if isinstance(raw, str) and not raw.strip():
            raise UpdateV5Error("--matches path must not be empty")
        path = Path(raw)
        try:
            st = os.stat(path)
        except FileNotFoundError as error:
            raise UpdateV5Error(f"--matches path not found: {path}") from error
        except OSError as error:
            raise UpdateV5Error(f"cannot inspect --matches path {path}: {error}") from error
        if stat.S_ISREG(st.st_mode):
            fam_hint, yr_hint = _classify_match_filename(path.name)
            discovered.append((path, fam_hint, yr_hint))
        elif stat.S_ISDIR(st.st_mode):
            scan_dir = path
            matched = _scan_sackmann_dir(scan_dir)
            if not matched and (scan_dir / "atp").is_dir():
                matched = _scan_sackmann_dir(scan_dir / "atp")
            if not matched:
                raise UpdateV5Error(
                    f"no Sackmann atp_matches_*.csv singles files found in directory: {path}"
                )
            discovered.extend(matched)
        else:
            raise UpdateV5Error(f"--matches path must be a regular file or directory: {path}")

    out: list[_MatchInput] = []
    for path, fam_hint, yr_hint in discovered:
        data = path.read_bytes()
        digest = sha256(path)
        out.append(
            _MatchInput(
                path=path,
                source_tag=f"sackmann:{path.name}",
                family_hint=fam_hint,
                season_hint=yr_hint,
                raw_bytes=data,
                sha256=digest,
            )
        )
    return out


def _scan_sackmann_dir(directory: Path) -> list[tuple[Path, str | None, int | None]]:
    """Return sorted Sackmann singles ``atp_matches_*.csv`` files, skipping doubles/amateur."""
    found: list[tuple[int, int, str, Path, str, int]] = []
    for entry in os.scandir(directory):
        if not entry.is_file():
            continue
        name = entry.name
        fam: str | None = None
        yr: int | None = None
        m = _TOUR_FILE_RE.fullmatch(name)
        if m is not None:
            fam, yr = "atp_tour", int(m.group(1))
        else:
            m = _QUAL_CHALL_FILE_RE.fullmatch(name)
            if m is not None:
                fam, yr = "atp_qual_chall", int(m.group(1))
            else:
                m = _FUTURES_FILE_RE.fullmatch(name)
                if m is not None:
                    fam, yr = "atp_futures", int(m.group(1))
        if fam is not None and yr is not None:
            found.append((yr, _FAMILY_ORDER[fam], name, Path(entry.path), fam, yr))
    found.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(item[3], item[4], item[5]) for item in found]


def _infer_row_family(
    row: Mapping[str, str],
    *,
    explicit_family: str,
    file_family_hint: str | None,
    qual_rounds: Collection[str],
) -> str:
    if explicit_family != "auto":
        return explicit_family
    if file_family_hint is not None:
        return file_family_hint
    col_fam = (row.get("family") or "").strip().lower()
    if col_fam in VALID_FAMILIES:
        return col_fam
    lvl = (row.get("tourney_level") or "").strip().upper()
    rnd = (row.get("round") or "").strip().upper()
    if lvl in ("15", "25", "S"):
        return "atp_futures"
    if lvl == "C" or rnd in qual_rounds:
        return "atp_qual_chall"
    return "atp_tour"


def _normalize_tourney_id(
    tid: str,
    *,
    tourney_name: str,
    family: str,
    round_name: str,
    venue_by_name: Mapping[str, tuple[str, str, float]],
    latest_venue_codes: AbstractSet[str],
    normalize_name: Any,
    strip_suffix: Any,
    qual_rounds: Collection[str],
) -> str:
    """Align 3-digit non-Slam ``tourney_id`` with the bundle's 4-digit venue code when present.

    Grand Slam codes (``520``, ``540``, ``560``, ``580``) remain 3-digit. When a bundle
    stores unpadded 3-digit codes (such as ``data/sample_v5`` or pre-2016 archives), IDs
    are preserved verbatim to match :func:`tennislab.alltier.state_v5.load_archive_records_v5`.
    """
    match = _TID_3DIGIT_RE.fullmatch(tid)
    if match is None:
        return tid
    yr, code = match.groups()
    if code in _SLAM_CODES:
        return tid
    is_tour_or_qual = (
        family == "atp_tour"
        or round_name.strip().upper() in qual_rounds
        or tourney_name.rstrip().endswith(" Q")
    )
    if not is_tour_or_qual:
        return tid
    padded = f"0{code}"
    norm_name = normalize_name(strip_suffix(tourney_name)) if tourney_name else ""
    vinfo = venue_by_name.get(norm_name) if norm_name else None
    if vinfo is not None:
        if vinfo[0] == padded:
            return f"{yr}-{padded}"
        if vinfo[0] == code:
            return tid
    if padded in latest_venue_codes and code not in latest_venue_codes:
        return f"{yr}-{padded}"
    return tid


def _make_quarantine_row(
    reason: str,
    detail: str,
    *,
    source_tag: str,
    family: str,
    row: Mapping[str, str],
) -> dict[str, str]:
    return {
        "reason": reason,
        "detail": detail,
        "source_tag": source_tag,
        "family": family,
        "tourney_id": str(row.get("tourney_id") or "").strip(),
        "tourney_name": str(row.get("tourney_name") or "").strip(),
        "tourney_date": str(row.get("tourney_date") or "").strip(),
        "match_num": str(row.get("match_num") or "").strip(),
        "round": str(row.get("round") or "").strip(),
        "winner_id": str(row.get("winner_id") or "").strip(),
        "winner_name": str(row.get("winner_name") or "").strip(),
        "loser_id": str(row.get("loser_id") or "").strip(),
        "loser_name": str(row.get("loser_name") or "").strip(),
        "score": str(row.get("score") or "").strip(),
    }


def _float_equal_nan(a: float, b: float) -> bool:
    if math.isnan(a) and math.isnan(b):
        return True
    return a == b


def _load_and_validate_inputs(
    *,
    matches: Sequence[str | Path],
    players: str | Path | None,
    rankings: Sequence[str | Path],
    pid_aliases: str | Path | None,
    panel: str | Path | None,
    tier_results: str | Path | None,
    format_panel: str | Path | None,
) -> _ParsedInputs:
    match_inputs = _discover_match_files(matches)
    receipts: list[dict[str, str]] = [
        {"kind": "matches", "name": item.path.name, "sha256": item.sha256} for item in match_inputs
    ]
    source_tags = sorted({item.source_tag for item in match_inputs})

    players_bytes: bytes | None = None
    players_receipt: dict[str, str] | None = None
    if players is not None:
        p_path = _require_input_file(players, label="--players")
        players_bytes = p_path.read_bytes()
        players_receipt = {"kind": "players", "name": p_path.name, "sha256": sha256(p_path)}
        receipts.append(players_receipt)

    extra_aliases: dict[int, int] = {}
    if pid_aliases is not None:
        a_path = _require_input_file(pid_aliases, label="--pid-aliases")
        extra_aliases = _load_pid_aliases(a_path)
        receipts.append({"kind": "pid_aliases", "name": a_path.name, "sha256": sha256(a_path)})

    rankings_inputs: list[tuple[str, bytes, str]] = []
    for raw_r in rankings:
        r_path = _require_input_file(raw_r, label="--rankings")
        r_bytes = r_path.read_bytes()
        r_sha = sha256(r_path)
        rankings_inputs.append((r_path.name, r_bytes, r_sha))
        receipts.append({"kind": "rankings", "name": r_path.name, "sha256": r_sha})
        source_tags.append(f"rankings:{r_path.name}")
    source_tags = sorted(set(source_tags))

    panel_path: Path | None = None
    if panel is not None:
        panel_path = _require_input_file(panel, label="--panel")
        receipts.append({"kind": "panel", "name": panel_path.name, "sha256": sha256(panel_path)})

    tier_results_path: Path | None = None
    if tier_results is not None:
        tier_results_path = _require_input_file(tier_results, label="--tier-results")
        receipts.append(
            {
                "kind": "tier_results",
                "name": tier_results_path.name,
                "sha256": sha256(tier_results_path),
            }
        )

    format_panel_path: Path | None = None
    if format_panel is not None:
        format_panel_path = _require_input_file(format_panel, label="--format-panel")
        receipts.append(
            {
                "kind": "format_panel",
                "name": format_panel_path.name,
                "sha256": sha256(format_panel_path),
            }
        )

    return _ParsedInputs(
        match_inputs=match_inputs,
        players_bytes=players_bytes,
        players_receipt=players_receipt,
        rankings_inputs=rankings_inputs,
        extra_aliases=extra_aliases,
        panel_path=panel_path,
        tier_results_path=tier_results_path,
        format_panel_path=format_panel_path,
        input_receipts=receipts,
        source_tags=source_tags,
    )


def _canonicalize_players_map(
    raw_players: Mapping[int, Any],
    *,
    extra_aliases: Mapping[int, int],
    hands: Collection[str],
    player_entry_cls: Any,
) -> dict[int, Any]:
    """Index parsed ``atp_players.csv`` rows by canonical PID without merging era overrides."""
    out: dict[int, Any] = {}
    # Insert entries whose ID is already canonical first so alias rows only backfill gaps.
    ordered = sorted(
        raw_players.items(),
        key=lambda kv: (
            0 if canonical_pid(kv[0], extra_aliases=extra_aliases) == kv[0] else 1,
            kv[0],
        ),
    )
    for pid, entry in ordered:
        cpid = canonical_pid(pid, extra_aliases=extra_aliases)
        existing = out.get(cpid)
        if existing is None:
            out[cpid] = player_entry_cls(
                player_id=cpid,
                name=entry.name,
                hand=entry.hand,
                height=entry.height,
                dob_day=entry.dob_day,
                ioc=entry.ioc,
            )
        else:
            if not existing.name and entry.name:
                existing.name = entry.name
            if not existing.hand and entry.hand in hands:
                existing.hand = entry.hand
            if math.isnan(existing.height) and math.isfinite(entry.height):
                existing.height = entry.height
            if math.isnan(existing.dob_day) and math.isfinite(entry.dob_day):
                existing.dob_day = entry.dob_day
            if not existing.ioc and entry.ioc:
                existing.ioc = entry.ioc
    return out


def _parse_rankings_snapshots(
    rankings_inputs: Sequence[tuple[str, bytes, str]],
    *,
    max_date_int: int,
    extra_aliases: Mapping[int, int],
    compact_date_fn: Any,
    safe_float_fn: Any,
) -> tuple[dict[int, tuple[list[int], list[tuple[float, float]]]], dict[str, bytes]]:
    """Parse local ranking CSVs up to ``max_date_int`` with canonicalized player IDs."""
    # Map (pid, rday) -> (rd_s, rank, points, was_exact_canonical)
    by_pid_day: dict[tuple[int, int], tuple[str, float, float, bool]] = {}
    for fname, payload, _ in rankings_inputs:
        text = payload.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text, newline=""))
        header = set(reader.fieldnames or ())
        missing = [c for c in ("ranking_date", "rank", "player") if c not in header]
        if missing:
            raise UpdateV5Error(f"rankings CSV {fname} lacks required columns: {missing}")
        for row in reader:
            rd_s = (row.get("ranking_date") or "").strip()
            if len(rd_s) != 8 or not (rd_s.isascii() and rd_s.isdigit()):
                continue
            rd_int = int(rd_s)
            if rd_int > max_date_int:
                continue
            rday_f = compact_date_fn(rd_s)
            if not math.isfinite(rday_f):
                continue
            raw_pid, ok = _parse_positive_int_cell(row.get("player"))
            if not ok or raw_pid is None:
                continue
            yr = int(rd_s[:4])
            cpid = canonical_pid(raw_pid, year=yr, extra_aliases=extra_aliases)
            rnk = safe_float_fn(row.get("rank"))
            if not (math.isfinite(rnk) and rnk > 0.0):
                continue
            pts = safe_float_fn(row.get("points"))
            rday = int(rday_f)
            is_canon = cpid == raw_pid
            key = (cpid, rday)
            prev = by_pid_day.get(key)
            if prev is None:
                by_pid_day[key] = (rd_s, rnk, pts, is_canon)
            else:
                prev_rd_s, prev_rnk, prev_pts, prev_canon = prev
                prev_fin = math.isfinite(prev_pts)
                cur_fin = math.isfinite(pts)
                # Prefer canonical ID over alias; break ties by finite points, then later file.
                if (is_canon and not prev_canon) or (
                    is_canon == prev_canon and (cur_fin or not prev_fin)
                ):
                    merged_pts = pts if cur_fin else (prev_pts if not prev_canon else pts)
                    by_pid_day[key] = (rd_s, rnk, merged_pts, is_canon)
                elif not prev_fin and cur_fin:
                    by_pid_day[key] = (prev_rd_s, prev_rnk, pts, prev_canon)

    if not by_pid_day:
        return {}, {}

    grouped: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
    csv_lines: list[tuple[int, int, str]] = []
    for (pid, rday), (rd_s, rnk, pts, _) in by_pid_day.items():
        grouped[pid].append((rday, rnk, pts))
        rnk_s = str(int(rnk)) if rnk.is_integer() else format(rnk, ".17g")
        pts_s = (
            ""
            if not math.isfinite(pts)
            else (str(int(pts)) if pts.is_integer() else format(pts, ".17g"))
        )
        csv_lines.append((int(rd_s), pid, f"{rd_s},{rnk_s},{pid},{pts_s}\n"))

    sorted_snaps: dict[int, tuple[list[int], list[tuple[float, float]]]] = {}
    for pid, items in grouped.items():
        items.sort(key=lambda x: x[0])
        sorted_snaps[pid] = ([x[0] for x in items], [(x[1], x[2]) for x in items])

    csv_lines.sort(key=lambda x: (x[0], x[1]))
    buf = "ranking_date,rank,player,points\n" + "".join(line for _, _, line in csv_lines)
    return sorted_snaps, {"canonicalized_rankings.csv": buf.encode("utf-8")}


def _record_match_key(
    fam: str,
    season: int,
    tid: str,
    mnum: int,
    wid: int,
    lid: int,
    tday: int,
    lvl: str,
    rnd: str,
    draw_s: str,
    tname: str,
    md_s: str,
) -> tuple[Any, ...]:
    return (fam, season, tid, mnum, wid, lid, tday, lvl, rnd, draw_s, tname, md_s)


def _compute_step(
    target: Path,
    parsed: _ParsedInputs,
    *,
    model_dir_explicit: bool,
    family: str,
    explicit_cutoff_obj: dt.date | None,
    allow_future_cutoff: bool,
    advance_cutoff_empty: bool,
    use_match_date_col: bool,
    date_lag_days: int,
    mint_new_players: bool,
    allow_demo: bool,
    allow_post_2025: bool,
    allow_partial_df: bool | None,
    clear_stale_rank_pts: bool | None,
    include_cutoff_day: bool,
    late_policy: str,
    keep_recent_years: int | None,
    compute_pruned_fp: bool,
) -> _StepResult:
    from tennislab.alltier import hazard_v5, state_v5
    from tennislab.alltier.ensemble_v5 import V5Bundle
    from tennislab.alltier.source import QUALIFYING_ROUNDS, day_iso, to_day

    manifest, streams, hazard_stream, directory = V5Bundle.load_state_only(target)
    if manifest.get("is_demo") is True and not (model_dir_explicit and allow_demo):
        raise UpdateV5Error(
            f"refusing to mutate demo bundle at {target}; pass both an explicit "
            "--model-dir and --allow-demo"
        )

    prev_cutoff_day = int(streams.cutoff_day)
    manifest_cutoff = manifest.get("data_cutoff")
    if isinstance(manifest_cutoff, str) and manifest_cutoff.strip():
        m_day = state_v5.iso_day(
            _parse_iso_date_strict(manifest_cutoff, label="manifest.data_cutoff").isoformat()
        )
        if prev_cutoff_day > 0 and m_day != prev_cutoff_day:
            raise UpdateV5Error(
                f"bundle cutoff mismatch: manifest.data_cutoff={manifest_cutoff!r} "
                f"!= state.cutoff_day={day_iso(prev_cutoff_day)!r}"
            )
        if prev_cutoff_day == 0:
            prev_cutoff_day = m_day
    prev_cutoff_iso = day_iso(prev_cutoff_day)

    sealed_end_day = state_v5.iso_day(f"{state_v5.MAX_SEALED_YEAR}-12-31")
    eff_allow_post_2025 = (
        bool(allow_post_2025)
        or bool(manifest.get("allow_post_2025", False))
        or (prev_cutoff_day > sealed_end_day)
    )

    manifest_opts = manifest.get("state_options")
    opts_map = manifest_opts if isinstance(manifest_opts, Mapping) else {}
    eff_allow_partial_df = (
        bool(opts_map.get("allow_partial_df", False))
        if allow_partial_df is None
        else bool(allow_partial_df)
    )
    eff_clear_stale_rank_pts = (
        bool(opts_map.get("clear_stale_rank_pts", False))
        if clear_stale_rank_pts is None
        else bool(clear_stale_rank_pts)
    )

    today_utc_obj = dt.datetime.now(dt.UTC).date()
    today_utc_day = to_day(today_utc_obj)

    explicit_cutoff_day: int | None = None
    if explicit_cutoff_obj is not None:
        explicit_cutoff_day = to_day(explicit_cutoff_obj)
        if explicit_cutoff_day < prev_cutoff_day:
            raise UpdateV5Error(
                f"cutoff date {explicit_cutoff_obj.isoformat()} is before current bundle "
                f"cutoff {prev_cutoff_iso}"
            )
        if explicit_cutoff_day > today_utc_day and not allow_future_cutoff:
            raise UpdateV5Error(
                f"cutoff date {explicit_cutoff_obj.isoformat()} is after today UTC "
                f"({today_utc_obj.isoformat()}); pass --allow-future-cutoff to allow"
            )
        state_v5._assert_year_allowed(
            explicit_cutoff_obj.year,
            max_year=explicit_cutoff_obj.year if eff_allow_post_2025 else state_v5.MAX_SEALED_YEAR,
            allow_post_2025=eff_allow_post_2025,
            label="update-v5 cutoff_date",
        )
        cutoff_day_limit: int | None = explicit_cutoff_day
    else:
        cutoff_day_limit = None if allow_future_cutoff else today_utc_day

    ledger = _load_ledger(target, manifest)
    cov_from = ledger["covered_from_day"]
    cov_to = ledger["covered_to_day"]
    ledger_covers_prev = (
        cov_from is not None and cov_to is not None and cov_from <= prev_cutoff_day <= cov_to
    )
    if include_cutoff_day and not ledger_covers_prev:
        raise UpdateV5Error(
            f"--include-cutoff-day requires an ingest ledger covering current cutoff "
            f"{prev_cutoff_iso} (not allowed on an un-ledgered snapshot boundary)"
        )

    raw_players = state_v5._parse_players_csv(parsed.players_bytes)
    players_map = _canonicalize_players_map(
        raw_players,
        extra_aliases=parsed.extra_aliases,
        hands=state_v5.HANDS,
        player_entry_cls=state_v5.PlayerEntry,
    )

    aux_max_year = (
        explicit_cutoff_obj.year
        if explicit_cutoff_obj is not None
        else (9999 if allow_future_cutoff else today_utc_obj.year)
    )
    if not eff_allow_post_2025:
        aux_max_year = min(aux_max_year, state_v5.MAX_SEALED_YEAR)

    panel_dates = (
        state_v5._read_panel_dates(parsed.panel_path, aux_max_year) if parsed.panel_path else {}
    )
    tier_dates = (
        state_v5._read_tier_results_dates(parsed.tier_results_path, aux_max_year)
        if parsed.tier_results_path
        else {}
    )
    indoor_map = (
        state_v5._read_format_indoor(parsed.format_panel_path, aux_max_year)
        if parsed.format_panel_path
        else {}
    )

    # Track minted player reuse within the ledger and current run.
    minted_by_norm: dict[str, list[int]] = defaultdict(list)
    existing_minted_ids: set[int] = set()
    minted_names: dict[int, str] = {}
    for pid_s, name in ledger["minted_players"].items():
        pid_i = int(pid_s)
        existing_minted_ids.add(pid_i)
        minted_names[pid_i] = name
        norm = state_v5._normalize_name(name)
        if norm and pid_i not in minted_by_norm[norm]:
            minted_by_norm[norm].append(pid_i)
    for pid_i, entry in directory.by_id.items():
        if MINT_PID_START <= pid_i < MINT_PID_MAX:
            existing_minted_ids.add(pid_i)
            minted_names.setdefault(pid_i, entry.name)
            norm = state_v5._normalize_name(entry.name)
            if norm and pid_i not in minted_by_norm[norm]:
                minted_by_norm[norm].append(pid_i)

    tentative_next_mint = max(int(ledger["next_mint_id"]), MINT_PID_START)
    if existing_minted_ids:
        tentative_next_mint = max(tentative_next_mint, max(existing_minted_ids) + 1)
    tentative_minted_new: dict[int, str] = {}

    def _resolve_blank_mint(name: str) -> tuple[int | None, str | None]:
        nonlocal tentative_next_mint
        clean = name.strip()
        norm = state_v5._normalize_name(clean)
        if not norm:
            return None, "invalid_player_id"
        hits = minted_by_norm.get(norm, [])
        if len(hits) == 1:
            return hits[0], None
        if len(hits) > 1:
            return None, "ambiguous_minted_player"
        while (
            tentative_next_mint in directory.by_id
            or tentative_next_mint in players_map
            or tentative_next_mint in existing_minted_ids
            or tentative_next_mint in tentative_minted_new
            or tentative_next_mint in ALIAS_PID
            or tentative_next_mint in ERA_PID_OVERRIDES
            or tentative_next_mint in parsed.extra_aliases
        ):
            tentative_next_mint += 1
        if tentative_next_mint >= MINT_PID_MAX:
            raise UpdateV5Error(f"minted player ID space exhausted at limit {MINT_PID_MAX}")
        new_pid = tentative_next_mint
        tentative_next_mint += 1
        tentative_minted_new[new_pid] = clean
        minted_names[new_pid] = clean
        minted_by_norm[norm].append(new_pid)
        return new_pid, None

    latest_venue_codes = {v[0] for v in streams.venue_by_name.values()}
    counts: dict[str, int] = {
        "rows_read": 0,
        "accepted": 0,
        "hazard_observed": 0,
        "skipped_duplicate": 0,
        "skipped_duplicate_within_batch": 0,
        "skipped_duplicate_richer_stats": 0,
        "skipped_before_cutoff": 0,
        "skipped_late": 0,
        "skipped_after_cutoff": 0,
        "rebased": 0,
        "conflict": 0,
        "quarantined": 0,
        "unknown_player": 0,
        "invalid_row": 0,
    }
    quarantine_rows: list[dict[str, str]] = []
    warnings: list[str] = []

    def _quarantine(
        reason: str, detail: str, *, source_tag: str, fam: str, row: Mapping[str, str]
    ) -> None:
        quarantine_rows.append(
            _make_quarantine_row(reason, detail, source_tag=source_tag, family=fam, row=row)
        )
        counts["quarantined"] += 1
        if reason == "conflict":
            counts["conflict"] += 1
        elif reason == "unknown_player":
            counts["unknown_player"] += 1
        else:
            counts["invalid_row"] += 1

    raw_rows: list[tuple[str, int, dict[str, str]]] = []
    meta_queues: dict[tuple[Any, ...], deque[_RowMeta]] = defaultdict(deque)
    meta_by_prefix: dict[tuple[Any, ...], list[tuple[str, deque[_RowMeta]]]] = defaultdict(list)
    meta_prefix_seen: set[tuple[Any, ...]] = set()
    referenced_pids: set[int] = set()
    input_index = 0

    for item in parsed.match_inputs:
        text = item.raw_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text, newline=""))
        fieldnames = list(reader.fieldnames or ())
        if not fieldnames:
            raise UpdateV5Error(f"match CSV {item.path.name} has an empty header")
        missing = [f for f in state_v5._ARCHIVE_CORE_FIELDS if f not in fieldnames]
        if missing:
            raise UpdateV5Error(f"match CSV {item.path.name} lacks required columns: {missing}")
        if len(fieldnames) != len(set(fieldnames)):
            raise UpdateV5Error(f"match CSV {item.path.name} contains duplicate header columns")

        for row in reader:
            if not row or all(not str(v or "").strip() for v in row.values()):
                continue
            counts["rows_read"] += 1
            copied: dict[str, str] = {
                k: str(v) if v is not None else "" for k, v in row.items() if k is not None
            }
            if None in row or any(row.get(f) is None for f in state_v5._ARCHIVE_CORE_FIELDS):
                _quarantine(
                    "invalid_row",
                    "ragged CSV row column count",
                    source_tag=item.source_tag,
                    fam=item.family_hint or family,
                    row=copied,
                )
                continue

            fam = _infer_row_family(
                copied,
                explicit_family=family,
                file_family_hint=item.family_hint,
                qual_rounds=QUALIFYING_ROUNDS,
            )
            tdate_s = copied["tourney_date"].strip()
            if len(tdate_s) != 8 or not (tdate_s.isascii() and tdate_s.isdigit()):
                _quarantine(
                    "invalid_tourney_date",
                    f"invalid tourney_date {tdate_s!r}",
                    source_tag=item.source_tag,
                    fam=fam,
                    row=copied,
                )
                continue
            tday_f = state_v5.compact_date(tdate_s)
            if not math.isfinite(tday_f):
                _quarantine(
                    "invalid_tourney_date",
                    f"unparseable calendar tourney_date {tdate_s!r}",
                    source_tag=item.source_tag,
                    fam=fam,
                    row=copied,
                )
                continue
            tday = int(tday_f)
            tyr = int(tdate_s[:4])
            season = item.season_hint if item.season_hint is not None else tyr
            if not eff_allow_post_2025:
                state_v5._assert_year_allowed(
                    tyr,
                    max_year=state_v5.MAX_SEALED_YEAR,
                    allow_post_2025=False,
                    label=f"update-v5 {item.path.name} tourney_date",
                )
                state_v5._assert_year_allowed(
                    season,
                    max_year=state_v5.MAX_SEALED_YEAR,
                    allow_post_2025=False,
                    label=f"update-v5 {item.path.name} season",
                )

            w_name = copied.get("winner_name", "").strip()
            l_name = copied.get("loser_name", "").strip()
            wid_raw, w_ok = _parse_positive_int_cell(copied.get("winner_id"))
            lid_raw, l_ok = _parse_positive_int_cell(copied.get("loser_id"))
            if not w_ok or not l_ok:
                _quarantine(
                    "invalid_player_id",
                    "non-integer or non-positive player ID",
                    source_tag=item.source_tag,
                    fam=fam,
                    row=copied,
                )
                continue

            if wid_raw is None:
                if not mint_new_players:
                    reason = "unknown_player" if w_name else "invalid_player_id"
                    _quarantine(
                        reason,
                        "blank winner_id (pass --mint-new-players to mint)",
                        source_tag=item.source_tag,
                        fam=fam,
                        row=copied,
                    )
                    continue
                wid, err = _resolve_blank_mint(w_name)
                if err is not None or wid is None:
                    _quarantine(
                        err or "invalid_player_id",
                        f"cannot mint winner_id for {w_name!r}",
                        source_tag=item.source_tag,
                        fam=fam,
                        row=copied,
                    )
                    continue
            else:
                wid = canonical_pid(wid_raw, year=season, extra_aliases=parsed.extra_aliases)

            if lid_raw is None:
                if not mint_new_players:
                    reason = "unknown_player" if l_name else "invalid_player_id"
                    _quarantine(
                        reason,
                        "blank loser_id (pass --mint-new-players to mint)",
                        source_tag=item.source_tag,
                        fam=fam,
                        row=copied,
                    )
                    continue
                lid, err = _resolve_blank_mint(l_name)
                if err is not None or lid is None:
                    _quarantine(
                        err or "invalid_player_id",
                        f"cannot mint loser_id for {l_name!r}",
                        source_tag=item.source_tag,
                        fam=fam,
                        row=copied,
                    )
                    continue
            else:
                lid = canonical_pid(lid_raw, year=season, extra_aliases=parsed.extra_aliases)

            if wid == lid:
                _quarantine(
                    "same_player_id",
                    f"winner_id equals loser_id ({wid})",
                    source_tag=item.source_tag,
                    fam=fam,
                    row=copied,
                )
                continue

            tname = copied["tourney_name"].strip()
            rnd = copied["round"].strip()
            tid = _normalize_tourney_id(
                copied["tourney_id"].strip(),
                tourney_name=tname,
                family=fam,
                round_name=rnd,
                venue_by_name=streams.venue_by_name,
                latest_venue_codes=latest_venue_codes,
                normalize_name=state_v5._normalize_name,
                strip_suffix=state_v5.strip_tourney_suffix,
                qual_rounds=QUALIFYING_ROUNDS,
            )
            copied["tourney_id"] = tid
            copied["tourney_date"] = tdate_s
            copied["winner_id"] = str(wid)
            copied["loser_id"] = str(lid)

            mnum = state_v5._safe_int(copied.get("match_num"), 0)
            lvl = copied["tourney_level"].strip()
            draw_s = copied["draw_size"].strip()
            md_s = copied.get("match_date", "").strip() if use_match_date_col else ""
            meta = _RowMeta(
                input_index=input_index,
                source_tag=item.source_tag,
                family=fam,
                score=copied["score"].strip(),
                winner_name=w_name,
                loser_name=l_name,
                raw_row=copied,
            )
            input_index += 1
            raw_rows.append((fam, season, copied))
            full_key = _record_match_key(
                fam, season, tid, mnum, wid, lid, tday, lvl, rnd, draw_s, tname, md_s
            )
            queue = meta_queues[full_key]
            queue.append(meta)
            if full_key not in meta_prefix_seen:
                meta_prefix_seen.add(full_key)
                prefix_key = (fam, season, tid, mnum, wid, lid, tday, lvl, rnd, tname)
                meta_by_prefix[prefix_key].append((md_s, queue))
            referenced_pids.add(wid)
            referenced_pids.add(lid)

    # Build a shallow non-mutating directory overlay covering only referenced players.
    overlay: dict[int, Any] = {}
    for pid in referenced_pids:
        existing = directory.by_id.get(pid)
        bio = players_map.get(pid)
        if existing is not None and bio is None:
            overlay[pid] = existing
        elif existing is not None and bio is not None:
            if (
                not existing.name
                or not existing.hand
                or math.isnan(existing.height)
                or math.isnan(existing.dob_day)
                or not existing.ioc
            ):
                overlay[pid] = state_v5.PlayerEntry(
                    player_id=pid,
                    name=existing.name or bio.name,
                    hand=existing.hand or bio.hand,
                    height=existing.height if math.isfinite(existing.height) else bio.height,
                    dob_day=existing.dob_day if math.isfinite(existing.dob_day) else bio.dob_day,
                    ioc=existing.ioc or bio.ioc,
                )
            else:
                overlay[pid] = existing
        elif bio is not None:
            overlay[pid] = bio
        elif pid in minted_names:
            overlay[pid] = state_v5.PlayerEntry(player_id=pid, name=minted_names[pid])

    records = state_v5.build_records_from_rows(
        raw_rows,
        overlay,
        panel=panel_dates,
        tier_dates=tier_dates,
        indoor_map=indoor_map,
        clock_mode="match_date",
        cutoff_day_limit=cutoff_day_limit,
        clear_stale_rank_pts=eff_clear_stale_rank_pts,
        allow_partial_df=eff_allow_partial_df,
        mutate_directory=False,
        use_match_date_col=use_match_date_col,
        date_lag_days=date_lag_days,
    )
    counts["skipped_after_cutoff"] = len(raw_rows) - len(records)

    # Pair each MatchRecord back with its exact input row metadata.
    paired: list[tuple[Any, _RowMeta]] = []
    if records:
        raw_meta_by_rec_key: dict[tuple[Any, ...], deque[_RowMeta]] = meta_queues
        # Match records using the exact key emitted before build_records_from_rows.
        # Since build_records_from_rows drops rows deterministically by (a_day, q_day)
        # derived solely from this key, we recover each kept row by scanning a matching
        # queue (when use_match_date_col is active, match rec.avail_day if multiple md_s).
        for rec in records:
            draw_candidates = (
                [""]
                if math.isnan(rec.draw_size)
                else [
                    str(int(rec.draw_size)) if rec.draw_size.is_integer() else str(rec.draw_size),
                    str(rec.draw_size),
                ]
            )
            found_meta: _RowMeta | None = None
            base_prefix = (
                rec.family,
                rec.season,
                rec.tourney_id,
                rec.match_num,
                rec.winner_id,
                rec.loser_id,
                rec.tourney_day,
                rec.tourney_level,
                rec.round_name,
            )
            for ds in draw_candidates:
                k_exact = (*base_prefix, ds, rec.tourney_name, "")
                q = raw_meta_by_rec_key.get(k_exact)
                if q:
                    found_meta = q.popleft()
                    break
            if found_meta is None:
                # O(1) prefix lookup for non-canonical draw_size formatting or match_date col.
                prefix_key = (*base_prefix, rec.tourney_name)
                for md_s, q in meta_by_prefix.get(prefix_key, ()):
                    if not q:
                        continue
                    if use_match_date_col and md_s:
                        try:
                            md_day = (
                                int(state_v5.compact_date(md_s))
                                if (len(md_s) == 8 and md_s.isascii() and md_s.isdigit())
                                else state_v5.iso_day(dt.date.fromisoformat(md_s).isoformat())
                            )
                            if md_day + int(date_lag_days) != rec.avail_day:
                                continue
                        except ValueError:
                            pass
                    found_meta = q.popleft()
                    break
            if found_meta is None:
                raise UpdateV5Error(f"internal error: could not pair parsed record {rec.row_id}")
            if cutoff_day_limit is not None and rec.avail_day > cutoff_day_limit:
                counts["skipped_after_cutoff"] += 1
                continue
            paired.append((rec, found_meta))

    # Two-key dedup (ledger first), cutoff/late policy, unknown-player check, then within-batch dedup.
    batch_slots: list[_BatchSlot | None] = []
    batch_exact: dict[str, int] = {}
    batch_canon: dict[str, list[int]] = defaultdict(list)

    for rec, meta in paired:
        exact_key = f"{rec.family}:{rec.tourney_id}/{rec.match_num}" if rec.match_num > 0 else None
        round_bucket = rec.round_name.strip().upper() or "UNK"
        lo_id, hi_id = (
            (rec.winner_id, rec.loser_id)
            if rec.winner_id < rec.loser_id
            else (rec.loser_id, rec.winner_id)
        )
        canon_key = f"{state_v5.TIER_CODE[rec.tier]}:{lo_id}:{hi_id}:{round_bucket}"

        # 1. Existing ledger check BEFORE cutoff/late classification.
        hit = ledger["exact"].get(exact_key) if exact_key is not None else None
        if hit is None:
            canon_entries = ledger["canonical"].get(canon_key)
            if canon_entries:
                hit = _find_canonical_hit(canon_entries, rec.tourney_day)
        if hit is not None:
            if int(rec.winner_id) != int(hit["winner_id"]):
                _quarantine(
                    "conflict",
                    f"contradicts ledger winner {hit['winner_id']} (row {hit.get('row_id', '')})",
                    source_tag=meta.source_tag,
                    fam=meta.family,
                    row=meta.raw_row,
                )
            elif rec.stats_ok and not bool(hit.get("has_stats", False)):
                counts["skipped_duplicate_richer_stats"] += 1
            else:
                counts["skipped_duplicate"] += 1
            continue

        # 2. Cutoff and late-arrival check.
        if rec.avail_day < prev_cutoff_day or (
            rec.avail_day == prev_cutoff_day and not include_cutoff_day
        ):
            in_covered = (
                cov_from is not None and cov_to is not None and cov_from <= rec.avail_day <= cov_to
            )
            if late_policy == "skip":
                if in_covered:
                    counts["skipped_late"] += 1
                else:
                    counts["skipped_before_cutoff"] += 1
                continue
            if late_policy == "error":
                kind = "inside ledger-covered window" if in_covered else "on or before cutoff"
                raise UpdateV5Error(
                    f"row {rec.row_id} has avail_day {day_iso(rec.avail_day)} ({kind}; "
                    f"current cutoff {prev_cutoff_iso})"
                )
            # late_policy == "rebase": stamp forward to preserve bisect monotonicity.
            new_a = prev_cutoff_day
            new_q = max(rec.query_day, prev_cutoff_day)
            q_yr, q_mo, q_doy = state_v5._date_parts(new_q)
            a_yr, a_mo, _ = state_v5._date_parts(new_a)
            rec = replace(
                rec,
                avail_day=new_a,
                query_day=new_q,
                year=q_yr,
                month=q_mo,
                doy=q_doy,
                avail_year=a_yr,
                avail_month=a_mo,
            )
            counts["rebased"] += 1

        # 3. Unknown numeric player check (checked after dedup/cutoff so old rows do not quarantine).
        unknown_reason: tuple[str, str] | None = None
        for pid in (rec.winner_id, rec.loser_id):
            if (
                pid in directory.by_id
                or pid in players_map
                or pid in existing_minted_ids
                or pid in tentative_minted_new
            ):
                continue
            if mint_new_players:
                if not (1 <= pid <= MINT_PID_MAX):
                    unknown_reason = (
                        "invalid_player_id",
                        f"player_id {pid} outside allowed range [1, {MINT_PID_MAX}]",
                    )
                    break
            else:
                unknown_reason = (
                    "unknown_player",
                    f"unknown player_id {pid} (supply --players or pass --mint-new-players)",
                )
                break
        if unknown_reason is not None:
            _quarantine(
                unknown_reason[0],
                unknown_reason[1],
                source_tag=meta.source_tag,
                fam=meta.family,
                row=meta.raw_row,
            )
            continue

        # 4. Within-batch deduplication & conflict grouping.
        richness = (int(rec.stats_ok), int(rec.anat_ok), int(rec.bp_ok), -meta.input_index)
        cand = _BatchCandidate(
            rec=rec, meta=meta, exact_key=exact_key, canon_key=canon_key, richness=richness
        )
        matched_slots: set[int] = set()
        if exact_key is not None and exact_key in batch_exact:
            matched_slots.add(batch_exact[exact_key])
        for si in batch_canon.get(canon_key, ()):
            slot_obj = batch_slots[si]
            if slot_obj is not None and any(
                abs(rec.tourney_day - m.rec.tourney_day) <= CANONICAL_WINDOW_DAYS
                for m in slot_obj.members
            ):
                matched_slots.add(si)

        if not matched_slots:
            si = len(batch_slots)
            batch_slots.append(_BatchSlot(members=[cand]))
            if exact_key is not None:
                batch_exact[exact_key] = si
            batch_canon[canon_key].append(si)
        else:
            primary = min(matched_slots)
            p_slot = batch_slots[primary]
            assert p_slot is not None
            for other in sorted(matched_slots):
                if other == primary:
                    continue
                o_slot = batch_slots[other]
                if o_slot is None:
                    continue
                for member in o_slot.members:
                    p_slot.members.append(member)
                    if member.exact_key is not None:
                        batch_exact[member.exact_key] = primary
                    if primary not in batch_canon[member.canon_key]:
                        batch_canon[member.canon_key].append(primary)
                p_slot.conflicted = p_slot.conflicted or o_slot.conflicted
                batch_slots[other] = None
            p_slot.members.append(cand)
            if exact_key is not None:
                batch_exact[exact_key] = primary
            if primary not in batch_canon[canon_key]:
                batch_canon[canon_key].append(primary)
            if len({m.rec.winner_id for m in p_slot.members}) > 1:
                p_slot.conflicted = True

    accepted: list[_BatchCandidate] = []
    for slot_obj in batch_slots:
        if slot_obj is None:
            continue
        if slot_obj.conflicted:
            for member in slot_obj.members:
                _quarantine(
                    "conflict",
                    "contradictory winner within incoming batch",
                    source_tag=member.meta.source_tag,
                    fam=member.meta.family,
                    row=member.meta.raw_row,
                )
        else:
            best = max(slot_obj.members, key=lambda m: m.richness)
            accepted.append(best)
            dups = len(slot_obj.members) - 1
            if dups > 0:
                counts["skipped_duplicate_within_batch"] += dups
                counts["skipped_duplicate"] += dups

    counts["accepted"] = len(accepted)
    if counts["skipped_duplicate_richer_stats"] > 0:
        warnings.append(
            f"Skipped {counts['skipped_duplicate_richer_stats']} already-ingested match(es) "
            "that now include serve stats to avoid double-applying; run --rollback and re-run "
            "with the richer CSV to incorporate those stats."
        )

    # Determine new cutoff date.
    if explicit_cutoff_day is not None:
        if explicit_cutoff_day > prev_cutoff_day and not accepted and not advance_cutoff_empty:
            raise UpdateV5Error(
                f"cutoff date {explicit_cutoff_obj.isoformat() if explicit_cutoff_obj else ''} "
                f"advances past {prev_cutoff_iso} with 0 accepted matches; "
                "pass --advance-cutoff-empty to advance the cutoff anyway"
            )
        new_cutoff_day = explicit_cutoff_day
    else:
        new_cutoff_day = (
            max(prev_cutoff_day, max(c.rec.avail_day for c in accepted))
            if accepted
            else prev_cutoff_day
        )

    new_cutoff_iso = day_iso(new_cutoff_day)
    new_cutoff_obj = dt.date.fromisoformat(new_cutoff_iso)
    state_v5._assert_year_allowed(
        new_cutoff_obj.year,
        max_year=new_cutoff_obj.year if eff_allow_post_2025 else state_v5.MAX_SEALED_YEAR,
        allow_post_2025=eff_allow_post_2025,
        label="update-v5 new_cutoff",
    )

    if new_cutoff_day > prev_cutoff_day and not accepted:
        warnings.append(
            f"Advancing bundle cutoff from {prev_cutoff_iso} to {new_cutoff_iso} with 0 new matches."
        )

    # Parse rankings strictly <= new_cutoff and hydrate accepted MatchRecords before release().
    new_cutoff_date_int = int(new_cutoff_iso.replace("-", ""))
    rank_snaps, canon_rankings_bytes = _parse_rankings_snapshots(
        parsed.rankings_inputs,
        max_date_int=new_cutoff_date_int,
        extra_aliases=parsed.extra_aliases,
        compact_date_fn=state_v5.compact_date,
        safe_float_fn=state_v5._safe_float,
    )

    if rank_snaps and accepted:
        for cand in accepted:
            rec = cand.rec
            updates: dict[str, Any] = {}
            for side, pid, cur_rnk, cur_pts, ov_attr in (
                ("w", rec.winner_id, rec.w_rank, rec.w_rank_pts, "w_rank_day_override"),
                ("l", rec.loser_id, rec.l_rank, rec.l_rank_pts, "l_rank_day_override"),
            ):
                snap = rank_snaps.get(pid)
                if snap is None:
                    continue
                days_list, vals_list = snap
                idx = bisect.bisect_right(days_list, rec.tourney_day) - 1
                if idx < 0:
                    continue
                s_day = days_list[idx]
                s_rnk, s_pts = vals_list[idx]
                has_rnk = math.isfinite(cur_rnk) and cur_rnk > 0.0
                has_pts = math.isfinite(cur_pts)
                if not has_rnk:
                    updates[f"{side}_rank"] = s_rnk
                    setattr(cand.meta, ov_attr, s_day)
                    if math.isfinite(s_pts):
                        updates[f"{side}_rank_pts"] = s_pts
                    elif not has_pts or eff_clear_stale_rank_pts:
                        updates[f"{side}_rank_pts"] = math.nan
                elif not has_pts and math.isfinite(s_pts):
                    updates[f"{side}_rank_pts"] = s_pts
            if updates:
                cand.rec = replace(rec, **updates)

    # Canonical stream release order.
    accepted_stream_order = sorted(
        accepted,
        key=lambda c: (
            c.rec.avail_day,
            state_v5.TIER_CODE[c.rec.tier],
            c.rec.tourney_id,
            c.rec.round_sort,
            c.rec.match_num,
            c.rec.row_id,
        ),
    )

    # Track cold-start returning players (in directory >400d ago, absent from live streams).
    stream_pids: set[int] = (
        set(streams.base.players)
        | set(streams.k25.players)
        | set(streams.k2.players)
        | set(streams.p4.players)
        | set(streams.p2ac.players)
        | set(streams.p1b.players)
    )
    orig_last_match: dict[int, int] = {
        pid: int(entry.last_match_day) for pid, entry in directory.by_id.items()
    }
    cold_start_pids: set[int] = set()

    for cand in accepted_stream_order:
        rec = cand.rec
        for pid in (rec.winner_id, rec.loser_id):
            prev_lmd = orig_last_match.get(pid)
            if (
                prev_lmd is not None
                and prev_lmd > -100_000
                and (rec.avail_day - prev_lmd) > 400
                and pid not in stream_pids
            ):
                cold_start_pids.add(pid)
        # Preserve canonical venue_by_name entries against blank tourney_level as well.
        saved_vinfo: tuple[str, tuple[str, str, float]] | None = None
        if rec.tier == "tour" and not rec.is_team and rec.venue_code is not None:
            vkey = state_v5._normalize_name(state_v5.strip_tourney_suffix(rec.tourney_name))
            prev_v = streams.venue_by_name.get(vkey) if vkey else None
            if (
                prev_v is not None
                and prev_v[0].isascii()
                and prev_v[0].isdigit()
                and not (rec.tourney_level or "").strip()
            ):
                saved_vinfo = (vkey, prev_v)
        streams.release(rec)
        if saved_vinfo is not None:
            cur_v = streams.venue_by_name.get(saved_vinfo[0])
            if cur_v is not None and not cur_v[1]:
                streams.venue_by_name[saved_vinfo[0]] = (cur_v[0], saved_vinfo[1][1], cur_v[2])
        if not rec.is_team:
            stream_pids.add(rec.winner_id)
            stream_pids.add(rec.loser_id)

    # Release eligible rows into HazardStreamV5 in its canonical order.
    hz_records = [
        c.rec
        for c in accepted
        if not c.rec.is_team
        and not c.rec.is_united_cup
        and c.rec.tier in hazard_v5.HAZARD_TIERS
        and int(c.rec.status) not in hazard_v5._SKIP_STATUSES
    ]
    hz_records.sort(
        key=lambda r: (int(r.query_day), int(r.round_sort), str(r.tourney_id), r.row_id)
    )
    for rec in hz_records:
        hazard_stream.observe_match(
            day=int(rec.query_day),
            tourney_id=str(rec.tourney_id),
            round_sort=int(rec.round_sort),
            tier=str(rec.tier),
            status=int(rec.status),
            winner_id=int(rec.winner_id),
            loser_id=int(rec.loser_id),
            best_of=int(rec.best_of),
            completed_sets=int(rec.sw) + int(rec.sl),
            total_games=int(rec.gw) + int(rec.gl),
            minutes=rec.minutes,
            est_mins=rec.est_mins,
            is_team=False,
            is_united_cup=False,
        )
    counts["hazard_observed"] = len(hz_records)

    # Update directory.by_id strictly for accepted records (using tourney_day for rank freshness).
    new_players_added = 0
    committed_minted_new: set[int] = set()
    for cand in accepted_stream_order:
        rec = cand.rec
        meta = cand.meta
        for pid, raw_name, age, ht, hand, ioc, rnk, pts, rday_ov in (
            (
                rec.winner_id,
                meta.winner_name,
                rec.w_age,
                rec.w_ht,
                rec.w_hand,
                rec.w_ioc,
                rec.w_rank,
                rec.w_rank_pts,
                meta.w_rank_day_override,
            ),
            (
                rec.loser_id,
                meta.loser_name,
                rec.l_age,
                rec.l_ht,
                rec.l_hand,
                rec.l_ioc,
                rec.l_rank,
                rec.l_rank_pts,
                meta.l_rank_day_override,
            ),
        ):
            if pid in tentative_minted_new:
                committed_minted_new.add(pid)
            entry = directory.by_id.get(pid)
            bio = players_map.get(pid)
            if entry is None:
                resolved_name = (
                    (bio.name if bio is not None and bio.name else "")
                    or raw_name
                    or minted_names.get(pid, "")
                )
                entry = state_v5.PlayerEntry(player_id=pid, name=resolved_name)
                if bio is not None:
                    entry.hand = bio.hand
                    entry.height = bio.height
                    entry.dob_day = bio.dob_day
                    entry.ioc = bio.ioc
                directory.by_id[pid] = entry
                new_players_added += 1
            else:
                if bio is not None:
                    if not entry.name and bio.name:
                        entry.name = bio.name
                    if not entry.hand and bio.hand in state_v5.HANDS:
                        entry.hand = bio.hand
                    if math.isnan(entry.height) and math.isfinite(bio.height):
                        entry.height = bio.height
                    if math.isnan(entry.dob_day) and math.isfinite(bio.dob_day):
                        entry.dob_day = bio.dob_day
                    if not entry.ioc and bio.ioc:
                        entry.ioc = bio.ioc
                if not entry.name and raw_name:
                    entry.name = raw_name

            if not entry.hand and hand in state_v5.HANDS:
                entry.hand = hand
            if math.isnan(entry.height) and math.isfinite(ht):
                entry.height = ht
            if not entry.ioc and ioc:
                entry.ioc = ioc
            if math.isfinite(age) and rec.tourney_day >= entry.age_ref_day:
                entry.age_ref = age
                entry.age_ref_day = rec.tourney_day
            rank_day = rec.tourney_day if rday_ov is None else int(rday_ov)
            if math.isfinite(rnk) and rnk > 0.0 and rank_day >= entry.last_rank_day:
                entry.last_rank = rnk
                if math.isfinite(pts):
                    entry.last_rank_pts = pts
                elif eff_clear_stale_rank_pts and rank_day > entry.last_rank_day:
                    entry.last_rank_pts = math.nan
                entry.last_rank_day = rank_day
            if rec.played:
                if rec.avail_day > entry.last_match_day:
                    entry.last_match_day = rec.avail_day
                entry.n_total_matches += 1
                if rec.tier == "tour":
                    entry.n_tour_matches += 1

    # Apply canonicalized rankings AFTER match rows.
    rankings_rows_processed = 0
    rankings_changed = 0
    if canon_rankings_bytes:
        before_ranks = {
            pid: (e.last_rank, e.last_rank_pts, e.last_rank_day)
            for pid, e in directory.by_id.items()
        }
        rankings_rows_processed = state_v5._apply_latest_rankings(
            canon_rankings_bytes,
            directory.by_id,
            max_date_int=new_cutoff_date_int,
            clear_stale_rank_pts=eff_clear_stale_rank_pts,
        )
        for pid, e in directory.by_id.items():
            prev_r = before_ranks[pid]
            if (
                e.last_rank_day != prev_r[2]
                or not _float_equal_nan(e.last_rank, prev_r[0])
                or not _float_equal_nan(e.last_rank_pts, prev_r[1])
            ):
                rankings_changed += 1

    # Optional pruning of stale players from directory (and therefore from saved streams).
    pruned_players = 0
    if keep_recent_years is not None:
        min_day_keep = new_cutoff_day - int(keep_recent_years) * 365
        kept_map = {
            pid: e for pid, e in directory.by_id.items() if int(e.last_match_day) >= min_day_keep
        }
        pruned_players = len(directory.by_id) - len(kept_map)
        directory_entries = kept_map.values()
    else:
        directory_entries = directory.by_id.values()

    has_changes = bool(
        accepted or new_cutoff_day != prev_cutoff_day or rankings_changed > 0 or pruned_players > 0
    )

    directory = state_v5.PlayerDirectory(directory_entries, cutoff_day=new_cutoff_day)
    streams.cutoff_day = new_cutoff_day

    # Commit accepted entries and minted player IDs into ledger, then update span & prune.
    for cand in accepted_stream_order:
        rec = cand.rec
        entry_doc = {
            "winner_id": int(rec.winner_id),
            "tourney_day": int(rec.tourney_day),
            "avail_day": int(rec.avail_day),
            "has_stats": bool(rec.stats_ok),
            "row_id": str(rec.row_id),
            "source_tag": str(cand.meta.source_tag),
            "score": str(cand.meta.score),
        }
        if cand.exact_key is not None:
            ledger["exact"][cand.exact_key] = entry_doc
        ledger["canonical"].setdefault(cand.canon_key, []).append(entry_doc)

    if committed_minted_new:
        for pid in sorted(committed_minted_new):
            ledger["minted_players"][str(pid)] = tentative_minted_new[pid]
        ledger["next_mint_id"] = max(int(ledger["next_mint_id"]), max(committed_minted_new) + 1)

    if cov_from is not None and cov_to is not None:
        span_from = min(cov_from, prev_cutoff_day + 1)
        if accepted:
            span_from = min(span_from, min(c.rec.avail_day for c in accepted))
        ledger["covered_from_day"] = span_from
        ledger["covered_to_day"] = max(cov_to, new_cutoff_day)
    elif new_cutoff_day > prev_cutoff_day:
        # Never claim coverage over the pre-existing un-ledgered snapshot boundary itself.
        ledger["covered_from_day"] = prev_cutoff_day + 1
        ledger["covered_to_day"] = new_cutoff_day

    if has_changes:
        _prune_ledger(ledger, new_cutoff_day=new_cutoff_day)

    if has_changes and compute_pruned_fp:
        keep_pids = set(directory.by_id.keys())
        state_fp = state_v5.V5StreamBundle.from_dict(
            streams.to_dict(keep_pids=keep_pids)
        ).state_fingerprint()
    else:
        state_fp = streams.state_fingerprint()

    if cold_start_pids:
        warnings.append(
            f"{len(cold_start_pids)} returning player(s) had last_match_day > 400 days ago "
            "and were absent from live streams (cold-started at tier newcomer prior)."
        )

    return _StepResult(
        status_candidate="updated" if has_changes else "no_op",
        has_changes=has_changes,
        manifest=manifest,
        streams=streams,
        hazard_stream=hazard_stream,
        directory=directory,
        ledger=ledger,
        prev_cutoff_iso=prev_cutoff_iso,
        new_cutoff_iso=new_cutoff_iso,
        new_cutoff_day=new_cutoff_day,
        new_cutoff_obj=new_cutoff_obj,
        eff_allow_post_2025=eff_allow_post_2025,
        eff_allow_partial_df=eff_allow_partial_df,
        eff_clear_stale_rank_pts=eff_clear_stale_rank_pts,
        counts=counts,
        quarantine_rows=quarantine_rows,
        warnings=warnings,
        new_players_added=new_players_added,
        minted_players_added=len(committed_minted_new),
        pruned_players=pruned_players,
        cold_start_returning_players=len(cold_start_pids),
        rankings_changed=rankings_changed,
        rankings_rows_processed=rankings_rows_processed,
        state_fingerprint=state_fp,
    )


def _write_quarantine_if_needed(
    quarantine_rows: Sequence[Mapping[str, str]],
    *,
    target: Path,
    quarantine_out: str | Path | None,
    ts_slug: str,
) -> Path | None:
    if not quarantine_rows:
        return None
    dest = (
        Path(quarantine_out)
        if quarantine_out is not None
        else target.parent / f"{target.name}.quarantine.{ts_slug}.csv"
    )
    if dest.is_symlink():
        raise UpdateV5Error(f"quarantine output path is a symbolic link: {dest}")
    if dest.exists() and dest.is_dir():
        raise UpdateV5Error(f"quarantine output path is a directory: {dest}")
    atomic_csv(dest, QUARANTINE_FIELDS, quarantine_rows)
    return dest


def _build_summary(
    step: _StepResult,
    *,
    status: str,
    target: Path,
    dry_run: bool,
    backup_path: Path | None,
    quarantine_path: Path | None,
    input_receipts: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    return {
        "status": status,
        "model_dir": str(target),
        "previous_cutoff": step.prev_cutoff_iso,
        "data_cutoff": step.new_cutoff_iso,
        "new_cutoff": step.new_cutoff_iso,
        "state_fingerprint": step.state_fingerprint,
        "n_players": len(step.directory.by_id),
        "new_players_added": step.new_players_added,
        "minted_players_added": step.minted_players_added,
        "pruned_players": step.pruned_players,
        "cold_start_returning_players": step.cold_start_returning_players,
        "rankings_applied": step.rankings_changed,
        "rankings_rows_processed": step.rankings_rows_processed,
        "counts": dict(step.counts),
        "quarantine_count": len(step.quarantine_rows),
        "quarantine_path": str(quarantine_path) if quarantine_path is not None else None,
        "backup_path": str(backup_path) if backup_path is not None else None,
        "dry_run": bool(dry_run),
        "would_modify": bool(step.has_changes),
        "allow_post_2025": bool(step.eff_allow_post_2025),
        "state_options": {
            "allow_partial_df": step.eff_allow_partial_df,
            "clear_stale_rank_pts": step.eff_clear_stale_rank_pts,
        },
        "warnings": list(step.warnings),
        "inputs": [dict(r) for r in input_receipts],
    }


# ------------------------------------------------------------------ public API


def update_v5(
    model_dir: str | Path | None = None,
    *,
    matches: Sequence[str | Path] = (),
    family: str = "auto",
    cutoff_date: str | None = None,
    allow_future_cutoff: bool = False,
    advance_cutoff_empty: bool = False,
    dry_run: bool = False,
    keep_backups: int = 3,
    no_backup: bool = False,
    quarantine_out: str | Path | None = None,
    panel: str | Path | None = None,
    tier_results: str | Path | None = None,
    format_panel: str | Path | None = None,
    use_match_date_col: bool = False,
    date_lag_days: int = 0,
    players: str | Path | None = None,
    rankings: Sequence[str | Path] = (),
    pid_aliases: str | Path | None = None,
    mint_new_players: bool = False,
    allow_demo: bool = False,
    allow_post_2025: bool = False,
    allow_partial_df: bool | None = None,
    clear_stale_rank_pts: bool | None = None,
    include_cutoff_day: bool = False,
    late_policy: str = "skip",
    keep_recent_years: int | None = None,
) -> dict[str, Any]:
    """Incrementally step an Alcaraz 5.0 bundle's streaming state from local Sackmann CSVs."""
    # Validate arguments before touching disk or importing heavy modules.
    if family not in FAMILY_CHOICES:
        raise UpdateV5Error(f"family must be one of {FAMILY_CHOICES}, got {family!r}")
    if late_policy not in LATE_POLICIES:
        raise UpdateV5Error(f"late_policy must be one of {LATE_POLICIES}, got {late_policy!r}")
    if isinstance(keep_backups, bool) or not isinstance(keep_backups, int) or keep_backups < 0:
        raise UpdateV5Error(f"keep_backups must be a non-negative integer, got {keep_backups!r}")
    if keep_recent_years is not None and (
        isinstance(keep_recent_years, bool)
        or not isinstance(keep_recent_years, int)
        or keep_recent_years < 1
    ):
        raise UpdateV5Error(
            f"keep_recent_years must be a positive integer, got {keep_recent_years!r}"
        )
    if isinstance(date_lag_days, bool) or not isinstance(date_lag_days, int):
        raise UpdateV5Error(f"date_lag_days must be an integer, got {date_lag_days!r}")
    explicit_cutoff_obj = (
        _parse_iso_date_strict(cutoff_date, label="cutoff_date")
        if cutoff_date is not None
        else None
    )
    if quarantine_out is not None:
        if isinstance(quarantine_out, str) and not quarantine_out.strip():
            raise UpdateV5Error("quarantine_out path must not be empty")
        q_check = Path(quarantine_out)
        if q_check.is_symlink():
            raise UpdateV5Error(f"quarantine output path is a symbolic link: {q_check}")
        if q_check.exists() and q_check.is_dir():
            raise UpdateV5Error(f"quarantine output path is a directory: {q_check}")

    match_list = _validate_path_sequence(matches, label="matches")
    rankings_list = _validate_path_sequence(rankings, label="rankings")

    if model_dir is not None and isinstance(model_dir, str) and not model_dir.strip():
        raise UpdateV5Error("model directory path must not be empty")
    model_dir_explicit = model_dir is not None

    parsed = _load_and_validate_inputs(
        matches=match_list,
        players=players,
        rankings=rankings_list,
        pid_aliases=pid_aliases,
        panel=panel,
        tier_results=tier_results,
        format_panel=format_panel,
    )

    from tennislab.alltier import state_v5
    from tennislab.alltier.ensemble_v5 import V5Bundle, resolve_bundle_dir
    from tennislab.alltier.pull_weights import (
        BUNDLE_SCHEMA,
        atomic_swap_bundle_dir,
        bundle_dir_lock,
        verify_sha256sums_file,
        write_sha256sums_file,
    )

    target = _normalize_target_path(resolve_bundle_dir(model_dir))
    pre_manifest_sha, pre_digests = _bundle_state_digest(target)
    if quarantine_out is not None:
        q_norm = Path(quarantine_out).parent.resolve() / Path(quarantine_out).name
        target_real = target.resolve(strict=True)
        if q_norm.is_relative_to(target_real):
            raise UpdateV5Error(
                f"quarantine output path must not be inside the target model directory: {quarantine_out}"
            )

    step_kwargs: dict[str, Any] = {
        "model_dir_explicit": model_dir_explicit,
        "family": family,
        "explicit_cutoff_obj": explicit_cutoff_obj,
        "allow_future_cutoff": bool(allow_future_cutoff),
        "advance_cutoff_empty": bool(advance_cutoff_empty),
        "use_match_date_col": bool(use_match_date_col),
        "date_lag_days": int(date_lag_days),
        "mint_new_players": bool(mint_new_players),
        "allow_demo": bool(allow_demo),
        "allow_post_2025": bool(allow_post_2025),
        "allow_partial_df": allow_partial_df,
        "clear_stale_rank_pts": clear_stale_rank_pts,
        "include_cutoff_day": bool(include_cutoff_day),
        "late_policy": late_policy,
        "keep_recent_years": keep_recent_years,
    }

    now_utc = dt.datetime.now(dt.UTC)
    ts_iso = now_utc.isoformat()
    ts_slug = now_utc.strftime("%Y%m%dT%H%M%S%fZ")

    # Lock-free pre-flight so --dry-run and strict no-ops never create a sibling .lock file.
    step = _compute_step(target, parsed, compute_pruned_fp=bool(dry_run), **step_kwargs)
    if dry_run:
        return _build_summary(
            step,
            status="dry_run",
            target=target,
            dry_run=True,
            backup_path=None,
            quarantine_path=None,
            input_receipts=parsed.input_receipts,
        )
    if not step.has_changes:
        q_written = _write_quarantine_if_needed(
            step.quarantine_rows, target=target, quarantine_out=quarantine_out, ts_slug=ts_slug
        )
        return _build_summary(
            step,
            status="no_op",
            target=target,
            dry_run=False,
            backup_path=None,
            quarantine_path=q_written,
            input_receipts=parsed.input_receipts,
        )

    backup_path: Path | None = None
    with bundle_dir_lock(target):
        locked_manifest_sha, locked_digests = _bundle_state_digest(target)
        if locked_manifest_sha != pre_manifest_sha or locked_digests != pre_digests:
            # Concurrent writer updated target before we acquired the lock; recompute cleanly.
            step = _compute_step(target, parsed, compute_pruned_fp=False, **step_kwargs)
        if not step.has_changes:
            q_written = _write_quarantine_if_needed(
                step.quarantine_rows,
                target=target,
                quarantine_out=quarantine_out,
                ts_slug=ts_slug,
            )
            return _build_summary(
                step,
                status="no_op",
                target=target,
                dry_run=False,
                backup_path=None,
                quarantine_path=q_written,
                input_receipts=parsed.input_receipts,
            )

        prev_files = (
            step.manifest.get("files") if isinstance(step.manifest.get("files"), Mapping) else {}
        )
        compress_state = str(prev_files.get("state", "state.json.gz")).endswith(".gz")
        ledger_fname = "ingest_ledger.json.gz" if compress_state else "ingest_ledger.json"

        skip_rel = {
            str(prev_files[k])
            for k in ("state", "hazard_state", "directory", "ingest_ledger")
            if isinstance(prev_files.get(k), str)
        }
        staging_root = Path(tempfile.mkdtemp(prefix=f".{target.name}.staging.", dir=target.parent))
        staging = staging_root / "bundle"
        try:
            staging.mkdir()
            _mirror_tree(
                target,
                staging,
                skip_top_files={"manifest.json", "SHA256SUMS.txt"},
                skip_top_prefixes=_STATE_PREFIXES,
                skip_rel_paths=skip_rel,
                reject_symlinks=False,
            )
            updated_files = V5Bundle.save_state_only(
                staging,
                step.streams,
                step.hazard_stream,
                step.directory,
                compress_state=compress_state,
                extra_files={"ingest_ledger": ledger_fname},
            )
            merged_files = {
                str(k): str(v)
                for k, v in prev_files.items()
                if isinstance(k, str) and isinstance(v, str)
            }
            merged_files.update(updated_files)

            ledger_raw = json.dumps(
                step.ledger, separators=(",", ":"), sort_keys=True, allow_nan=False
            ).encode("utf-8")
            if compress_state:
                _atomic_write_bytes(staging / ledger_fname, gzip.compress(ledger_raw, mtime=0))
            else:
                _atomic_write_bytes(staging / ledger_fname, ledger_raw + b"\n")

            # Compute state_fingerprint from the serialized (pruned) state file on disk so
            # manifest, returned summary, dry-run, and subsequent loads all agree exactly.
            state_doc = _read_strict_json(
                staging / merged_files["state"],
                max_bytes=MAX_LEDGER_BYTES,
                label="staged state",
            )
            step.state_fingerprint = state_v5.V5StreamBundle.from_dict(
                state_doc
            ).state_fingerprint()

            prev_history_raw = step.manifest.get("update_history", [])
            history = list(prev_history_raw) if isinstance(prev_history_raw, list) else []
            history.append(
                {
                    "timestamp_utc": ts_iso,
                    "previous_cutoff": step.prev_cutoff_iso,
                    "data_cutoff": step.new_cutoff_iso,
                    "state_fingerprint": step.state_fingerprint,
                    "counts": dict(step.counts),
                    "n_players": len(step.directory.by_id),
                    "new_players_added": step.new_players_added,
                    "minted_players_added": step.minted_players_added,
                    "pruned_players": step.pruned_players,
                    "cold_start_returning_players": step.cold_start_returning_players,
                    "rankings_applied": step.rankings_changed,
                    "source_tags": list(parsed.source_tags),
                    "inputs": [dict(r) for r in parsed.input_receipts],
                    "state_options": {
                        "allow_partial_df": step.eff_allow_partial_df,
                        "clear_stale_rank_pts": step.eff_clear_stale_rank_pts,
                    },
                    "late_policy": late_policy,
                    "include_cutoff_day": bool(include_cutoff_day),
                }
            )
            if len(history) > MAX_UPDATE_HISTORY:
                history = history[-MAX_UPDATE_HISTORY:]

            prev_max_year = step.manifest.get("max_year", 0)
            max_year_val = (
                int(prev_max_year)
                if isinstance(prev_max_year, int) and not isinstance(prev_max_year, bool)
                else 0
            )
            new_manifest = {
                **step.manifest,
                "schema": BUNDLE_SCHEMA,
                "data_cutoff": step.new_cutoff_iso,
                "max_year": max(max_year_val, step.new_cutoff_obj.year),
                "allow_post_2025": bool(step.eff_allow_post_2025),
                "n_players": len(step.directory.by_id),
                "files": merged_files,
                "modified_from_release": True,
                "state_options": {
                    "allow_partial_df": step.eff_allow_partial_df,
                    "clear_stale_rank_pts": step.eff_clear_stale_rank_pts,
                },
                "update_history": history,
            }
            manifest_bytes = (
                json.dumps(new_manifest, indent=2, sort_keys=True, allow_nan=False) + "\n"
            ).encode("utf-8")
            _atomic_write_bytes(staging / "manifest.json", manifest_bytes)

            write_sha256sums_file(staging, filename="SHA256SUMS.txt")
            verify_sha256sums_file(staging, filename="SHA256SUMS.txt", require_exact_set=True)
            _, verified_streams, _, _ = V5Bundle.load_state_only(staging)
            if verified_streams.state_fingerprint() != step.state_fingerprint:
                raise UpdateV5Error("staged state fingerprint verification mismatch")

            backup_path = atomic_swap_bundle_dir(
                staging,
                target,
                keep_backups=keep_backups,
                no_backup=no_backup,
                prev_cutoff=step.prev_cutoff_iso,
            )
        finally:
            if staging_root.exists():
                shutil.rmtree(staging_root, ignore_errors=True)

    q_written = _write_quarantine_if_needed(
        step.quarantine_rows, target=target, quarantine_out=quarantine_out, ts_slug=ts_slug
    )
    return _build_summary(
        step,
        status="updated",
        target=target,
        dry_run=False,
        backup_path=backup_path,
        quarantine_path=q_written,
        input_receipts=parsed.input_receipts,
    )


def rollback_v5(
    model_dir: str | Path | None,
    backup_path: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Atomically restore ``model_dir`` from ``backup_path`` or its newest sibling backup."""
    if model_dir is not None and isinstance(model_dir, str) and not model_dir.strip():
        raise UpdateV5Error("model directory path must not be empty")
    if backup_path is not None and isinstance(backup_path, str) and not backup_path.strip():
        raise UpdateV5Error("backup path must not be empty")

    from tennislab.alltier.ensemble_v5 import V5Bundle, resolve_bundle_dir
    from tennislab.alltier.pull_weights import (
        BUNDLE_SCHEMA,
        atomic_swap_bundle_dir,
        bundle_dir_lock,
        list_bundle_backups,
        verify_sha256sums_file,
    )
    from tennislab.alltier.source import day_iso

    target = _normalize_target_path(resolve_bundle_dir(model_dir))
    if target.is_symlink():
        raise UpdateV5Error(f"model directory is a symbolic link: {target}")
    if target.exists() and not target.is_dir():
        raise UpdateV5Error(f"model directory is not a directory: {target}")

    prev_cutoff_iso: str | None = None
    m_cur = target / "manifest.json"
    if m_cur.is_file() and not m_cur.is_symlink():
        try:
            cur_doc = _read_strict_json(m_cur, max_bytes=MAX_METADATA_BYTES, label="manifest.json")
            if isinstance(cur_doc, Mapping) and isinstance(cur_doc.get("data_cutoff"), str):
                prev_cutoff_iso = cur_doc["data_cutoff"]
        except UpdateV5Error:
            prev_cutoff_iso = None

    if backup_path is None:
        backups = list_bundle_backups(target)
        if not backups:
            raise UpdateV5Error(f"no bundle backups found for {target}")
        chosen = backups[0]
    else:
        chosen = _normalize_target_path(backup_path, label="backup directory")

    _lstat_regular_dir(chosen, label="backup directory")
    if chosen == target:
        raise UpdateV5Error(f"backup directory must differ from target model directory: {target}")

    b_manifest_path = chosen / "manifest.json"
    if not b_manifest_path.exists() or b_manifest_path.is_symlink():
        raise UpdateV5Error(f"backup directory is missing regular manifest.json: {chosen}")
    b_manifest = _read_strict_json(
        b_manifest_path, max_bytes=MAX_METADATA_BYTES, label="backup manifest.json"
    )
    if not isinstance(b_manifest, Mapping) or b_manifest.get("schema") != BUNDLE_SCHEMA:
        raise UpdateV5Error(
            f"backup manifest schema mismatch: expected {BUNDLE_SCHEMA!r}, "
            f"got {b_manifest.get('schema') if isinstance(b_manifest, Mapping) else None!r}"
        )

    sums_path = chosen / "SHA256SUMS.txt"
    has_sums = sums_path.exists() or sums_path.is_symlink()
    if has_sums:
        verify_sha256sums_file(chosen, filename="SHA256SUMS.txt", require_exact_set=True)

    loaded_manifest, loaded_streams, _, loaded_dir = V5Bundle.load_state_only(chosen)
    restored_cutoff = str(loaded_manifest.get("data_cutoff") or day_iso(loaded_streams.cutoff_day))
    restored_fp = loaded_streams.state_fingerprint()

    summary: dict[str, Any] = {
        "status": "dry_run" if dry_run else "rolled_back",
        "action": "rollback",
        "model_dir": str(target),
        "backup_path": str(chosen),
        "previous_cutoff": prev_cutoff_iso,
        "data_cutoff": restored_cutoff,
        "new_cutoff": restored_cutoff,
        "state_fingerprint": restored_fp,
        "n_players": len(loaded_dir.by_id),
        "dry_run": bool(dry_run),
    }
    if dry_run:
        return summary

    target.parent.mkdir(parents=True, exist_ok=True)
    with bundle_dir_lock(target):
        staging_root = Path(tempfile.mkdtemp(prefix=f".{target.name}.staging.", dir=target.parent))
        staging = staging_root / "bundle"
        try:
            staging.mkdir()
            _mirror_tree(chosen, staging, reject_symlinks=True)
            if has_sums:
                verify_sha256sums_file(staging, filename="SHA256SUMS.txt", require_exact_set=True)
            V5Bundle.load_state_only(staging)
            atomic_swap_bundle_dir(staging, target, no_backup=True)
        finally:
            if staging_root.exists():
                shutil.rmtree(staging_root, ignore_errors=True)
    return summary


# ------------------------------------------------------------------ CLI


def add_update_v5_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """Register the ``update-v5`` subcommand on an argparse subparsers action."""
    parser = subparsers.add_parser(
        "update-v5",
        help="incrementally step an Alcaraz 5.0 bundle's state from local Sackmann CSVs",
        description=(
            "Incrementally step an existing Alcaraz 5.0 bundle forward from local "
            "Sackmann-layout match, player, and ranking CSVs without retraining weights."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--model-dir",
        default=None,
        help=(
            "target bundle directory "
            f"(default: TENNISLAB_MODEL_DIR or {DEFAULT_MODEL_DIR.as_posix()})"
        ),
    )
    parser.add_argument(
        "--cutoff-date",
        default=None,
        help="target cutoff date YYYY-MM-DD (default: max avail_day of accepted rows <= today UTC)",
    )
    parser.add_argument(
        "--allow-future-cutoff",
        action="store_true",
        help="allow cutoff dates and match rows beyond today UTC",
    )
    parser.add_argument(
        "--advance-cutoff-empty",
        action="store_true",
        help="allow advancing an explicit --cutoff-date when 0 new matches are accepted",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and compute counts/fingerprint without writing any files or backups",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="emit strict RFC 8259 JSON summary",
    )
    parser.add_argument(
        "--keep-backups",
        type=int,
        default=3,
        help="number of previous bundle backups to retain (default: 3)",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="discard the previous bundle immediately after swap instead of keeping a backup",
    )
    parser.add_argument(
        "--rollback",
        nargs="?",
        const=_ROLLBACK_LATEST_SENTINEL,
        default=None,
        metavar="BACKUP_PATH",
        help="restore the target bundle from BACKUP_PATH (or the newest sibling backup)",
    )
    parser.add_argument(
        "--quarantine-out",
        default=None,
        help="destination CSV for quarantined rows (written only when non-empty)",
    )
    parser.add_argument(
        "--matches",
        action="append",
        default=[],
        help="local Sackmann match CSV or directory of atp_matches_*.csv files (repeatable)",
    )
    parser.add_argument(
        "--family",
        choices=FAMILY_CHOICES,
        default="auto",
        help="match family override (default: auto)",
    )
    parser.add_argument(
        "--panel",
        default=None,
        help="optional local panel CSV for tour match dates",
    )
    parser.add_argument(
        "--tier-results",
        default=None,
        help="optional local tier_results CSV(.gz) for lower-tier release dates",
    )
    parser.add_argument(
        "--format-panel",
        default=None,
        help="optional local format panel CSV for recorded indoor/outdoor flags",
    )
    parser.add_argument(
        "--use-match-date-col",
        action="store_true",
        help="use per-row match_date column when present",
    )
    parser.add_argument(
        "--date-lag-days",
        type=int,
        default=0,
        help="optional integer day shift applied to computed match dates (default: 0)",
    )
    parser.add_argument(
        "--players",
        default=None,
        help="optional local atp_players.csv to admit known players and backfill static bios",
    )
    parser.add_argument(
        "--rankings",
        action="append",
        default=[],
        help="optional local Sackmann rankings CSV (repeatable)",
    )
    parser.add_argument(
        "--pid-aliases",
        default=None,
        help="optional local player-ID alias CSV or JSON merged on top of ALIAS_PID",
    )
    parser.add_argument(
        "--mint-new-players",
        action="store_true",
        help="admit unknown numeric IDs (<= 2e9) and mint IDs (>= 1e9) for blank-ID named players",
    )
    parser.add_argument(
        "--allow-demo",
        action="store_true",
        help="permit mutating a demo bundle (also requires an explicit --model-dir)",
    )
    parser.add_argument(
        "--allow-post-2025",
        action="store_true",
        help="explicitly allow 2026+ rows and cutoffs (auto-enabled on post-2025 bundles)",
    )
    parser.add_argument(
        "--allow-partial-df",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="allow missing double-fault counts when validating serve anatomy (default: inherit)",
    )
    parser.add_argument(
        "--clear-stale-rank-pts",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="clear stale ranking points when a newer ranking has blank points (default: inherit)",
    )
    parser.add_argument(
        "--include-cutoff-day",
        action="store_true",
        help="admit rows on the current cutoff day (only when the ingest ledger covers it)",
    )
    parser.add_argument(
        "--late-policy",
        choices=LATE_POLICIES,
        default="skip",
        help="how to handle non-duplicate rows on/before the current cutoff (default: skip)",
    )
    parser.add_argument(
        "--keep-recent-years",
        type=int,
        default=None,
        help="optionally prune directory players inactive for more than N years",
    )
    return parser


def run_update_v5_cli(args: argparse.Namespace) -> int:
    """Execute parsed ``update-v5`` CLI arguments and return an exit status."""
    try:
        if args.rollback is not None:
            conflicts: list[str] = []
            if args.matches:
                conflicts.append("--matches")
            if args.rankings:
                conflicts.append("--rankings")
            if args.cutoff_date is not None:
                conflicts.append("--cutoff-date")
            if args.players is not None:
                conflicts.append("--players")
            if args.pid_aliases is not None:
                conflicts.append("--pid-aliases")
            if args.panel is not None:
                conflicts.append("--panel")
            if args.tier_results is not None:
                conflicts.append("--tier-results")
            if args.format_panel is not None:
                conflicts.append("--format-panel")
            if args.quarantine_out is not None:
                conflicts.append("--quarantine-out")
            if args.advance_cutoff_empty:
                conflicts.append("--advance-cutoff-empty")
            if args.include_cutoff_day:
                conflicts.append("--include-cutoff-day")
            if args.mint_new_players:
                conflicts.append("--mint-new-players")
            if args.keep_recent_years is not None:
                conflicts.append("--keep-recent-years")
            if conflicts:
                raise UpdateV5Error(f"cannot combine --rollback with {', '.join(conflicts)}")
            backup_arg = None if args.rollback == _ROLLBACK_LATEST_SENTINEL else args.rollback
            summary = rollback_v5(args.model_dir, backup_arg, dry_run=bool(args.dry_run))
        else:
            summary = update_v5(
                model_dir=args.model_dir,
                matches=args.matches,
                family=args.family,
                cutoff_date=args.cutoff_date,
                allow_future_cutoff=bool(args.allow_future_cutoff),
                advance_cutoff_empty=bool(args.advance_cutoff_empty),
                dry_run=bool(args.dry_run),
                keep_backups=args.keep_backups,
                no_backup=bool(args.no_backup),
                quarantine_out=args.quarantine_out,
                panel=args.panel,
                tier_results=args.tier_results,
                format_panel=args.format_panel,
                use_match_date_col=bool(args.use_match_date_col),
                date_lag_days=args.date_lag_days,
                players=args.players,
                rankings=args.rankings,
                pid_aliases=args.pid_aliases,
                mint_new_players=bool(args.mint_new_players),
                allow_demo=bool(args.allow_demo),
                allow_post_2025=bool(args.allow_post_2025),
                allow_partial_df=args.allow_partial_df,
                clear_stale_rank_pts=args.clear_stale_rank_pts,
                include_cutoff_day=bool(args.include_cutoff_day),
                late_policy=args.late_policy,
                keep_recent_years=args.keep_recent_years,
            )
    except (UpdateV5Error, ChainError, ValueError, FileNotFoundError, OSError, csv.Error) as error:
        print(f"alcaraz update-v5: {error}", file=sys.stderr)
        return 2

    if getattr(args, "as_json", False):
        print(json.dumps(summary, indent=2, sort_keys=True, allow_nan=False))
        return 0

    lines = [
        f"Status:       {summary['status']}",
        f"Model dir:    {summary['model_dir']}",
        f"Cutoff:       {summary.get('previous_cutoff') or 'none'} -> {summary['data_cutoff']}",
        f"Players:      {summary['n_players']}",
        f"Fingerprint:  {summary['state_fingerprint'][:16]}",
    ]
    if "counts" in summary:
        c = summary["counts"]
        lines.append(
            f"Matches:      {c['accepted']} accepted, {c['skipped_duplicate']} duplicate, "
            f"{c['skipped_before_cutoff']} before-cutoff, {c['skipped_late']} late, "
            f"{c['quarantined']} quarantined"
        )
        lines.append(f"Rankings:     {summary['rankings_applied']} updated")
    if summary.get("backup_path") is not None:
        lines.append(f"Backup:       {summary['backup_path']}")
    if summary.get("quarantine_path") is not None:
        lines.append(f"Quarantine:   {summary['quarantine_path']}")
    for warn in summary.get("warnings", ()):
        lines.append(f"Warning:      {warn}")
    print("\n".join(lines))
    return 0
