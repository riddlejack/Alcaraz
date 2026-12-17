"""Verified, redirect-safe GitHub Release downloader for Alcaraz 5.0 bundles.

Implements ``alcaraz pull-weights`` (stdlib-only on top of :mod:`tennislab.chain.common`)
plus shared checksum, directory-lock, and atomic directory-swap helpers reused by
incremental bundle updaters.

Security invariants:
- HTTPS-only transport on an explicit GitHub host allowlist; no ``file://``, ``ftp://``,
  or ``data://`` handlers; every redirect hop is re-validated (max 5 hops).
- ``GITHUB_TOKEN`` / ``GH_TOKEN`` is sent solely to ``api.github.com`` and stripped on any
  redirect to another host.
- Outer ``SHA256SUMS`` (and optional ``--expected-sha256`` pin) are verified in constant
  time before extraction; downloads are streamed and capped at ``MAX_TARBALL_BYTES``.
- Extraction stages inside a sibling directory, runs :func:`tarfile.data_filter` alongside
  explicit path/type/suffix checks (rejecting links, devices, traversal, Windows drive
  prefixes, and pickle/joblib/torch suffixes), and bounds member count and total decoded
  bytes via chunked copy.
- Root ``SHA256SUMS.txt`` must cover the exact set of extracted files (no missing or
  unlisted stray files); ``manifest.json`` must declare ``schema == "v5-bundle-1"`` under
  strict RFC 8259 JSON, with every referenced file present, every CatBoost member ending
  in ``.cbm``, and every HGB member stored as strict JSON (``.json`` / ``.json.gz``) with
  ``format == "hgb-json-1"``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import ssl
import stat
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Collection, Iterator, Mapping
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from tennislab import __version__
from tennislab.chain.common import ChainError, sha256

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows fallback
    _fcntl = None  # type: ignore[assignment]

BUNDLE_SCHEMA: str = "v5-bundle-1"
DEFAULT_MODEL_DIR: Path = Path("data/models/v5")
DEFAULT_REPO: str = "riddlejack/Alcaraz"
TAG_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9._-]+$")
REPO_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DIRECT_TAG_RE: re.Pattern[str] = re.compile(r"^models-v5-\d{4}-\d{2}-\d{2}(?:[.-]r\d+)?$")
HEX_SHA256_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{64}$")
ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
MAX_REDIRECTS: int = 5
MAX_TARBALL_BYTES: int = 256 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES: int = 512 * 1024 * 1024
MAX_HGB_JSON_BYTES: int = 64 * 1024 * 1024
MAX_METADATA_BYTES: int = 4 * 1024 * 1024
MAX_MEMBERS: int = 64
DEFAULT_TIMEOUT: float = 60.0
COPY_CHUNK_BYTES: int = 65_536
FORBIDDEN_SUFFIXES: frozenset[str] = frozenset({".joblib", ".pkl", ".pickle", ".pt", ".pth"})
SHA256_LINE_RE: re.Pattern[str] = re.compile(r"^([0-9a-fA-F]{64}) [ *](.+)$")
HGB_JSON_FORMAT: str = "hgb-json-1"
RELEASE_TAG_PREFIX: str = "models-v5-"
USER_AGENT: str = f"alcaraz/{__version__} (+https://github.com/riddlejack/Alcaraz)"
LICENSE_NAME: str = "CC BY-NC-SA 4.0"
LICENSE_NOTICE: str = (
    "Model weights and compacted state are licensed under CC BY-NC-SA 4.0 "
    "(non-commercial use only); see DATA_LICENSES.md."
)

_SENSITIVE_REDIRECT_HEADERS: frozenset[str] = frozenset(
    {"authorization", "proxy-authorization", "cookie"}
)
_ALLOWED_REDIRECT_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_BACKUP_SUFFIX_RE: re.Pattern[str] = re.compile(
    r"^(?P<cutoff>[^.]+)\.(?P<ts>\d{8}T\d{6}(?:\d{6})?Z)_(?P<pid>\d+)(?:_(?P<seq>\d+))?$"
)
_O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY: int = getattr(os, "O_DIRECTORY", 0)
_FSYNC_IGNORABLE_ERRNOS: frozenset[int] = frozenset(
    {
        code
        for code in (
            getattr(errno, "EINVAL", None),
            getattr(errno, "EBADF", None),
            getattr(errno, "EROFS", None),
        )
        if code is not None
    }
)


class PullWeightsError(ChainError):
    """Fail-closed download, verification, overwrite-guard, or swap error."""


# ------------------------------------------------------------------ path & checksum helpers


def _normalize_target_path(target_dir: str | Path) -> Path:
    if isinstance(target_dir, str) and not target_dir.strip():
        raise PullWeightsError("model directory path must not be empty")
    raw = Path(target_dir)
    if raw.name in ("", ".", ".."):
        raise PullWeightsError(f"model directory path must name a target directory: {raw}")
    # Resolve only the parent so a symlink at ``raw`` itself remains detectable.
    return raw.parent.resolve() / raw.name


def _validate_rel_posix_path(
    value: Any,
    *,
    allow_subpaths: bool,
    label: str,
    reject_forbidden_suffixes: bool = False,
) -> str:
    if not isinstance(value, str) or not value or not value.strip() or value != value.strip():
        raise PullWeightsError(f"{label}: expected a non-empty relative path string")
    if "\x00" in value or "\r" in value or "\n" in value:
        raise PullWeightsError(f"{label}: path contains forbidden control character: {value!r}")
    if "\\" in value:
        raise PullWeightsError(f"{label}: backslash is not allowed in path: {value!r}")
    if value.startswith("/"):
        raise PullWeightsError(f"{label}: absolute path is not allowed: {value!r}")
    if PureWindowsPath(value).drive:
        raise PullWeightsError(f"{label}: drive prefix is not allowed in path: {value!r}")
    if not allow_subpaths and "/" in value:
        raise PullWeightsError(f"{label}: path separators are not allowed: {value!r}")
    parts = value.split("/")
    if ":" in parts[0]:
        raise PullWeightsError(f"{label}: colon in leading path segment is not allowed: {value!r}")
    if any(part in ("", ".", "..") for part in parts):
        raise PullWeightsError(f"{label}: invalid relative path segment: {value!r}")
    if reject_forbidden_suffixes:
        suffixes = {suf.lower() for suf in PurePosixPath(value).suffixes}
        blocked = sorted(suffixes & FORBIDDEN_SUFFIXES)
        if blocked:
            raise PullWeightsError(f"{label}: forbidden file suffix {blocked[0]!r}: {value!r}")
    return value


def _lstat_no_symlink(path: Path, *, label: str) -> os.stat_result:
    try:
        st = os.lstat(path)
    except FileNotFoundError as error:
        raise PullWeightsError(f"{label}: not found: {path}") from error
    except OSError as error:
        raise PullWeightsError(f"{label}: cannot stat {path}: {error}") from error
    if stat.S_ISLNK(st.st_mode):
        raise PullWeightsError(f"{label}: symbolic link is not allowed: {path}")
    return st


def _iter_bundle_files(root: Path, *, exclude_names: Collection[str] = ()) -> dict[str, Path]:
    st_root = _lstat_no_symlink(root, label="bundle directory")
    if not stat.S_ISDIR(st_root.st_mode):
        raise PullWeightsError(f"bundle directory is not a directory: {root}")
    excluded = set(exclude_names)
    found: dict[str, Path] = {}
    root_resolved = root.resolve()

    def _walk(current: Path, rel_prefix: tuple[str, ...]) -> None:
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError as error:
            raise PullWeightsError(f"cannot list bundle directory {current}: {error}") from error
        for entry in entries:
            name = entry.name
            if name in (".", ".."):
                continue
            rel_parts = (*rel_prefix, name)
            rel_posix = "/".join(rel_parts)
            entry_path = Path(entry.path)
            st = _lstat_no_symlink(entry_path, label=f"bundle entry {rel_posix!r}")
            if stat.S_ISDIR(st.st_mode):
                _walk(entry_path, rel_parts)
            elif stat.S_ISREG(st.st_mode):
                if not entry_path.resolve().is_relative_to(root_resolved):
                    raise PullWeightsError(f"bundle entry escapes root directory: {rel_posix!r}")
                if rel_posix not in excluded:
                    found[rel_posix] = entry_path
            else:
                raise PullWeightsError(f"bundle entry is not a regular file: {rel_posix!r}")

    _walk(root, ())
    return dict(sorted(found.items()))


def _read_bounded_bytes(
    path: Path,
    *,
    max_bytes: int,
    label: str,
    decompress_gzip: bool = False,
) -> bytes:
    st = _lstat_no_symlink(path, label=label)
    if not stat.S_ISREG(st.st_mode):
        raise PullWeightsError(f"{label}: expected a regular file: {path}")
    if st.st_size > max_bytes:
        raise PullWeightsError(f"{label}: size {st.st_size} exceeds limit of {max_bytes} bytes")
    if not decompress_gzip:
        try:
            with path.open("rb") as handle:
                data = handle.read(max_bytes + 1)
        except OSError as error:
            raise PullWeightsError(f"{label}: cannot read {path}: {error}") from error
        if len(data) > max_bytes:
            raise PullWeightsError(f"{label}: size exceeds limit of {max_bytes} bytes")
        return data

    chunks: list[bytes] = []
    total = 0
    try:
        with gzip.open(path, "rb") as handle:
            while True:
                chunk = handle.read(COPY_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise PullWeightsError(
                        f"{label}: uncompressed size exceeds limit of {max_bytes} bytes"
                    )
                chunks.append(chunk)
    except PullWeightsError:
        raise
    except (EOFError, OSError, zlib.error) as error:
        raise PullWeightsError(f"{label}: invalid gzip payload in {path}: {error}") from error
    return b"".join(chunks)


def _reject_json_constant(token: str) -> Any:
    raise PullWeightsError(f"non-standard JSON constant is not allowed: {token!r}")


def _loads_strict_json(raw: bytes, *, label: str) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise PullWeightsError(f"{label}: invalid UTF-8: {error}") from error
    try:
        return json.loads(text, parse_constant=_reject_json_constant)
    except PullWeightsError as error:
        raise PullWeightsError(f"{label}: {error}") from error
    except (json.JSONDecodeError, ValueError) as error:
        raise PullWeightsError(f"{label}: invalid JSON: {error}") from error


def parse_sha256sums(
    text: str,
    *,
    allow_subpaths: bool = False,
    source_label: str = "SHA256SUMS",
) -> dict[str, str]:
    """Strictly parse a ``SHA256SUMS`` manifest into ``{relative_path: sha256_hex}``."""
    entries: dict[str, str] = {}
    for lineno, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if not line:
            continue
        match = SHA256_LINE_RE.fullmatch(line)
        if match is None:
            raise PullWeightsError(f"{source_label}:{lineno}: malformed checksum line")
        digest = match.group(1).lower()
        rel_path = _validate_rel_posix_path(
            match.group(2),
            allow_subpaths=allow_subpaths,
            label=f"{source_label}:{lineno}",
        )
        if rel_path in entries:
            raise PullWeightsError(
                f"{source_label}:{lineno}: duplicate checksum entry {rel_path!r}"
            )
        entries[rel_path] = digest
    if not entries:
        raise PullWeightsError(f"{source_label}: contains no checksum entries")
    return entries


def write_sha256sums_file(
    root: str | Path,
    *,
    filename: str = "SHA256SUMS.txt",
    exclude: Collection[str] = (),
) -> Path:
    """Atomically write ``SHA256SUMS.txt`` covering every regular file under ``root``."""
    root_path = Path(root)
    sums_name = _validate_rel_posix_path(filename, allow_subpaths=False, label="checksum filename")
    files = _iter_bundle_files(root_path, exclude_names={sums_name, *exclude})
    if not files:
        raise PullWeightsError(f"cannot write {sums_name}: bundle directory is empty: {root_path}")
    dest = root_path / sums_name
    if dest.is_symlink():
        raise PullWeightsError(f"checksum destination is a symbolic link: {dest}")
    lines = [f"{sha256(path)}  {rel}\n" for rel, path in sorted(files.items())]
    payload = "".join(lines).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{sums_name}.tmp.", dir=root_path)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, dest)
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def verify_sha256sums_file(
    root: str | Path,
    *,
    filename: str = "SHA256SUMS.txt",
    require_exact_set: bool = True,
    max_bytes: int = MAX_METADATA_BYTES,
) -> dict[str, str]:
    """Verify every file under ``root`` against ``SHA256SUMS.txt`` using constant-time digests."""
    root_path = Path(root)
    sums_name = _validate_rel_posix_path(filename, allow_subpaths=False, label="checksum filename")
    sums_path = root_path / sums_name
    raw = _read_bounded_bytes(sums_path, max_bytes=max_bytes, label=sums_name)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise PullWeightsError(f"{sums_name}: invalid UTF-8: {error}") from error
    listed = parse_sha256sums(text, allow_subpaths=True, source_label=sums_name)
    if sums_name in listed:
        raise PullWeightsError(f"{sums_name}: must not list itself")
    actual = _iter_bundle_files(root_path, exclude_names={sums_name})
    missing = sorted(set(listed) - set(actual))
    if missing:
        raise PullWeightsError(f"{sums_name}: missing listed file(s): {', '.join(missing)}")
    if require_exact_set:
        extra = sorted(set(actual) - set(listed))
        if extra:
            raise PullWeightsError(f"{sums_name}: unlisted stray file(s): {', '.join(extra)}")
    for rel, expected in sorted(listed.items()):
        observed = sha256(actual[rel])
        if not hmac.compare_digest(observed, expected):
            raise PullWeightsError(
                f"{sums_name}: digest mismatch for {rel!r}: expected {expected}, got {observed}"
            )
    return listed


# ------------------------------------------------------------------ locking, fsync & atomic swap


def _fsync_file(path: Path) -> None:
    flags = os.O_RDONLY | _O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as error:
        if error.errno in _FSYNC_IGNORABLE_ERRNOS:
            return
        raise
    try:
        os.fsync(fd)
    except OSError as error:
        if error.errno not in _FSYNC_IGNORABLE_ERRNOS:
            raise
    finally:
        os.close(fd)


def _fsync_dir(path: Path) -> None:
    if _O_DIRECTORY == 0:
        return
    try:
        fd = os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _fsync_tree(root: Path) -> None:
    dirs: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames.sort()
        dirs.append(current)
        for fname in sorted(filenames):
            _fsync_file(current / fname)
    for directory in reversed(dirs):
        _fsync_dir(directory)


@contextmanager
def bundle_dir_lock(target_dir: str | Path) -> Iterator[Path | None]:
    """Acquire an exclusive sibling advisory lock for ``target_dir``.

    Not re-entrant within the same thread: callers should acquire this once around
    the check/write/swap sequence before calling :func:`atomic_swap_bundle_dir`.
    Acts as a no-op when :mod:`fcntl` is unavailable.
    """
    target = _normalize_target_path(target_dir)
    if _fcntl is None:  # pragma: no cover - Windows fallback
        yield None
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.parent / f".{target.name}.lock"
    if lock_path.is_symlink():
        raise PullWeightsError(f"bundle lock path is a symbolic link: {lock_path}")
    flags = os.O_CREAT | os.O_RDWR | _O_NOFOLLOW
    try:
        fd = os.open(lock_path, flags, 0o644)
    except OSError as error:
        raise PullWeightsError(f"cannot open bundle lock {lock_path}: {error}") from error
    try:
        _fcntl.flock(fd, _fcntl.LOCK_EX)
        yield lock_path
    finally:
        try:
            _fcntl.flock(fd, _fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def _sanitize_cutoff_slug(value: str | None) -> str:
    raw = str(value or "").strip()
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")
    return slug[:32] if slug else "unknown"


def _backup_sort_key(path: Path, prefix: str) -> tuple[int, str, int, int, str]:
    suffix = path.name.removeprefix(prefix)
    match = _BACKUP_SUFFIX_RE.fullmatch(suffix)
    try:
        mtime_ns = os.lstat(path).st_mtime_ns
    except OSError:
        mtime_ns = 0
    if match is not None:
        ts = match.group("ts")
        # Normalize second-only timestamps to microsecond width so ordering stays consistent.
        if len(ts) == 16:  # YYYYMMDDTHHMMSSZ
            ts = f"{ts[:-1]}000000Z"
        seq = int(match.group("seq") or 0)
        return (1, ts, seq, mtime_ns, path.name)
    return (0, "", 0, mtime_ns, path.name)


def list_bundle_backups(target_dir: str | Path) -> list[Path]:
    """Return sibling backup directories for ``target_dir``, ordered newest first."""
    target = _normalize_target_path(target_dir)
    if not target.parent.is_dir():
        return []
    prefix = f".{target.name}.bak."
    backups: list[Path] = []
    for entry in os.scandir(target.parent):
        if not entry.name.startswith(prefix):
            continue
        entry_path = Path(entry.path)
        try:
            st = os.lstat(entry_path)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            backups.append(entry_path)
    backups.sort(key=lambda p: _backup_sort_key(p, prefix), reverse=True)
    return backups


def _unique_sibling_path(parent: Path, base_name: str) -> Path:
    candidate = parent / base_name
    seq = 1
    while candidate.exists() or candidate.is_symlink():
        candidate = parent / f"{base_name}_{seq}"
        seq += 1
    return candidate


def _best_effort_cutoff(target: Path) -> str | None:
    manifest_path = target / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return None
    try:
        raw = _read_bounded_bytes(
            manifest_path, max_bytes=MAX_METADATA_BYTES, label="manifest.json"
        )
        doc = _loads_strict_json(raw, label="manifest.json")
    except PullWeightsError:
        return None
    if isinstance(doc, dict) and isinstance(doc.get("data_cutoff"), str):
        return doc["data_cutoff"]
    return None


def atomic_swap_bundle_dir(
    staging_dir: str | Path,
    target_dir: str | Path,
    *,
    keep_backups: int = 3,
    no_backup: bool = False,
    prev_cutoff: str | None = None,
    fsync: bool = True,
) -> Path | None:
    """Replace ``target_dir`` with sibling ``staging_dir``, keeping a timestamped backup.

    Callers must hold :func:`bundle_dir_lock` on ``target_dir`` and ensure ``staging_dir``
    resides on the same filesystem mount as ``target_dir``. Rolls back the displaced
    directory if moving ``staging_dir`` into place fails.

    Returns the created backup directory path, or ``None`` when no previous bundle existed
    or ``no_backup`` / ``keep_backups == 0`` applied.
    """
    if isinstance(keep_backups, bool) or not isinstance(keep_backups, int) or keep_backups < 0:
        raise PullWeightsError(f"keep_backups must be a non-negative integer, got {keep_backups!r}")
    staging = Path(staging_dir)
    if staging.is_symlink() or not staging.is_dir():
        raise PullWeightsError(f"staging path is not a directory: {staging}")
    target = _normalize_target_path(target_dir)
    if target.is_symlink():
        raise PullWeightsError(f"target model directory is a symbolic link: {target}")
    if target.exists() and not target.is_dir():
        raise PullWeightsError(f"target path exists and is not a directory: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)

    if fsync:
        _fsync_tree(staging)

    discard_previous = bool(no_backup) or keep_backups == 0
    displaced: Path | None = None
    if target.exists():
        ts = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S%fZ")
        pid = os.getpid()
        if discard_previous:
            base_name = f".{target.name}.old.{ts}_{pid}"
        else:
            cutoff_val = prev_cutoff if prev_cutoff is not None else _best_effort_cutoff(target)
            slug = _sanitize_cutoff_slug(cutoff_val)
            base_name = f".{target.name}.bak.{slug}.{ts}_{pid}"
        displaced = _unique_sibling_path(target.parent, base_name)
        os.rename(target, displaced)

    try:
        os.rename(staging, target)
    except BaseException:
        if displaced is not None and displaced.exists() and not target.exists():
            try:
                os.rename(displaced, target)
            except OSError:
                pass
        raise

    if fsync:
        _fsync_dir(target.parent)

    backup_path: Path | None
    if displaced is not None and discard_previous:
        shutil.rmtree(displaced)
        backup_path = None
    else:
        backup_path = displaced

    if not no_backup:
        for stale in list_bundle_backups(target)[keep_backups:]:
            if not stale.is_symlink():
                shutil.rmtree(stale)

    return backup_path


# ------------------------------------------------------------------ URL & HTTPS transport


def validate_release_url(
    url: str,
    *,
    allowed_hosts: AbstractSet[str] = ALLOWED_HOSTS,
) -> urllib.parse.SplitResult:
    """Validate that ``url`` is HTTPS, credential-free, and targets an allowlisted host."""
    if not isinstance(url, str) or not url:
        raise PullWeightsError("URL must be a non-empty string")
    if any(ch in url for ch in ("\x00", "\r", "\n", "\\")) or any(ch.isspace() for ch in url):
        raise PullWeightsError(f"URL contains forbidden whitespace or control character: {url!r}")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise PullWeightsError(f"only https:// URLs are allowed, got {parsed.scheme!r}: {url}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise PullWeightsError("URLs containing embedded credentials are not allowed")
    if not parsed.netloc or parsed.netloc.endswith(":"):
        raise PullWeightsError(f"URL is missing a valid host: {url}")
    try:
        port = parsed.port
    except ValueError as error:
        raise PullWeightsError(f"URL has an invalid port: {url}") from error
    if port is not None and port != 443:
        raise PullWeightsError(f"non-standard port {port} is not allowed: {url}")
    hostname = (parsed.hostname or "").lower()
    if not hostname or hostname not in allowed_hosts:
        raise PullWeightsError(
            f"host {hostname or parsed.netloc!r} is not in the allowlist {sorted(allowed_hosts)}"
        )
    return parsed


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler enforcing HTTPS, host allowlist, hop cap, and auth stripping."""

    def __init__(
        self,
        *,
        allowed_hosts: AbstractSet[str] = ALLOWED_HOSTS,
        max_redirects: int = MAX_REDIRECTS,
    ) -> None:
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts)
        self.max_redirects = int(max_redirects)
        self.max_redirections = int(max_redirects) + 1
        self.max_repeats = 2

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if code not in _ALLOWED_REDIRECT_CODES:
            raise PullWeightsError(f"unsupported HTTP redirect status {code}")
        hops = int(getattr(req, "_alcaraz_redirect_count", 0)) + 1
        if hops > self.max_redirects:
            raise PullWeightsError(f"too many redirects (limit {self.max_redirects})")
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        new_parsed = validate_release_url(resolved, allowed_hosts=self.allowed_hosts)
        old_host = (urllib.parse.urlsplit(req.full_url).hostname or "").lower()
        new_host = (new_parsed.hostname or "").lower()

        new_req = super().redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is None:
            raise PullWeightsError(f"redirect rejected for HTTP {code}")
        if new_host != "api.github.com" or new_host != old_host:
            for key, _ in list(new_req.header_items()):
                if key.lower() in _SENSITIVE_REDIRECT_HEADERS:
                    new_req.remove_header(key)
        new_req._alcaraz_redirect_count = hops  # type: ignore[attr-defined]
        return new_req


def build_safe_opener(
    *,
    allowed_hosts: AbstractSet[str] = ALLOWED_HOSTS,
    max_redirects: int = MAX_REDIRECTS,
    https_handler: urllib.request.BaseHandler | None = None,
) -> urllib.request.OpenerDirector:
    """Build a minimal :class:`urllib.request.OpenerDirector` without file/ftp/data handlers."""
    opener = urllib.request.OpenerDirector()
    opener.addheaders = []
    opener.add_handler(
        https_handler
        if https_handler is not None
        else urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    opener.add_handler(
        _SafeRedirectHandler(allowed_hosts=allowed_hosts, max_redirects=max_redirects)
    )
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(urllib.request.UnknownHandler())
    return opener


def _github_token() -> str | None:
    for env_name in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(env_name, "").strip()
        if value:
            if "\r" in value or "\n" in value:
                raise PullWeightsError(f"{env_name} contains an invalid newline character")
            return value
    return None


def _build_request(url: str, *, accept: str) -> urllib.request.Request:
    parsed = validate_release_url(url)
    host = (parsed.hostname or "").lower()
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Encoding": "identity",
    }
    if host == "api.github.com":
        headers["X-GitHub-Api-Version"] = "2022-11-28"
        token = _github_token()
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers, method="GET")


def _format_http_error(error: urllib.error.HTTPError, url: str) -> PullWeightsError:
    hint = ""
    if error.code in (403, 429) and "api.github.com" in url:
        hint = (
            " (GitHub API rate limit or access restriction; set GITHUB_TOKEN/GH_TOKEN, "
            "pass an explicit --tag models-v5-YYYY-MM-DD, or install offline with --from-file)"
        )
    return PullWeightsError(f"HTTP {error.code} fetching {url}{hint}")


def _check_content_length(response: Any, *, max_bytes: int, url: str) -> None:
    headers = getattr(response, "headers", None)
    if headers is None:
        return
    raw_len = headers.get("Content-Length")
    if raw_len is None:
        return
    try:
        declared = int(str(raw_len).strip())
    except ValueError:
        return
    if declared > max_bytes:
        raise PullWeightsError(
            f"response from {url} declares Content-Length {declared} "
            f"exceeding limit of {max_bytes} bytes"
        )


def _fetch_bytes(
    opener: Any,
    url: str,
    *,
    accept: str,
    max_bytes: int,
    timeout: float,
) -> bytes:
    request = _build_request(url, accept=accept)
    try:
        with opener.open(request, timeout=timeout) as response:
            geturl = getattr(response, "geturl", None)
            if callable(geturl):
                final_url = geturl()
                if final_url:
                    validate_release_url(str(final_url))
            _check_content_length(response, max_bytes=max_bytes, url=url)
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(COPY_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise PullWeightsError(
                        f"response from {url} exceeds limit of {max_bytes} bytes"
                    )
                chunks.append(chunk)
            return b"".join(chunks)
    except PullWeightsError:
        raise
    except urllib.error.HTTPError as error:
        raise _format_http_error(error, url) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise PullWeightsError(f"network error fetching {url}: {error}") from error


def _fetch_to_file(
    opener: Any,
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    timeout: float,
) -> tuple[str, int]:
    request = _build_request(url, accept="application/octet-stream")
    digest = hashlib.sha256()
    total = 0
    try:
        with opener.open(request, timeout=timeout) as response:
            geturl = getattr(response, "geturl", None)
            if callable(geturl):
                final_url = geturl()
                if final_url:
                    validate_release_url(str(final_url))
            _check_content_length(response, max_bytes=max_bytes, url=url)
            with dest.open("wb") as out:
                while True:
                    chunk = response.read(COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise PullWeightsError(
                            f"download from {url} exceeds limit of {max_bytes} bytes"
                        )
                    digest.update(chunk)
                    out.write(chunk)
    except PullWeightsError:
        dest.unlink(missing_ok=True)
        raise
    except urllib.error.HTTPError as error:
        dest.unlink(missing_ok=True)
        raise _format_http_error(error, url) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        dest.unlink(missing_ok=True)
        raise PullWeightsError(f"network error downloading {url}: {error}") from error
    os.chmod(dest, 0o644)
    return digest.hexdigest(), total


def _copy_local_tarball(src: Path, dest: Path, *, max_bytes: int) -> tuple[str, int]:
    if not src.exists():
        raise PullWeightsError(f"local tarball not found: {src}")
    if not src.is_file():
        raise PullWeightsError(f"local tarball is not a regular file: {src}")
    try:
        st_size = src.stat().st_size
    except OSError as error:
        raise PullWeightsError(f"cannot stat local tarball {src}: {error}") from error
    if st_size > max_bytes:
        raise PullWeightsError(
            f"local tarball size {st_size} exceeds limit of {max_bytes} bytes: {src}"
        )
    digest = hashlib.sha256()
    total = 0
    try:
        with src.open("rb") as inp, dest.open("wb") as out:
            while True:
                chunk = inp.read(COPY_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise PullWeightsError(
                        f"local tarball exceeds limit of {max_bytes} bytes: {src}"
                    )
                digest.update(chunk)
                out.write(chunk)
    except PullWeightsError:
        dest.unlink(missing_ok=True)
        raise
    except OSError as error:
        dest.unlink(missing_ok=True)
        raise PullWeightsError(f"cannot read local tarball {src}: {error}") from error
    os.chmod(dest, 0o644)
    return digest.hexdigest(), total


# ------------------------------------------------------------------ release resolution


def _validate_repo(repo: str) -> str:
    if not isinstance(repo, str) or REPO_RE.fullmatch(repo) is None:
        raise PullWeightsError(f"invalid GitHub repository {repo!r}; expected OWNER/NAME")
    owner, name = repo.split("/", 1)
    if owner in (".", "..") or name in (".", ".."):
        raise PullWeightsError(f"invalid GitHub repository {repo!r}; expected OWNER/NAME")
    return repo


def _validate_tag(tag: str) -> str:
    if not isinstance(tag, str) or TAG_RE.fullmatch(tag) is None or tag in (".", ".."):
        raise PullWeightsError(f"invalid release tag {tag!r}")
    return tag


def _extract_release_assets(
    release: Mapping[str, Any], *, repo: str, tag: str
) -> tuple[str, str, str]:
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise PullWeightsError(f"release {repo}@{tag}: missing assets list")
    tarballs: list[Mapping[str, Any]] = []
    checksum_assets: list[Mapping[str, Any]] = []
    for item in assets:
        if not isinstance(item, Mapping):
            continue
        name = item.get("name")
        if not isinstance(name, str):
            continue
        if name.endswith(".tar.gz"):
            tarballs.append(item)
        elif name == "SHA256SUMS":
            checksum_assets.append(item)
    if len(tarballs) != 1:
        raise PullWeightsError(
            f"release {repo}@{tag}: expected exactly 1 .tar.gz asset, found {len(tarballs)}"
        )
    if len(checksum_assets) != 1:
        raise PullWeightsError(
            f"release {repo}@{tag}: expected exactly 1 SHA256SUMS asset, found {len(checksum_assets)}"
        )
    tarball_name = _validate_rel_posix_path(
        tarballs[0].get("name"),
        allow_subpaths=False,
        label=f"release {repo}@{tag} tarball asset",
    )
    tarball_url = tarballs[0].get("browser_download_url")
    checksums_url = checksum_assets[0].get("browser_download_url")
    if not isinstance(tarball_url, str) or not isinstance(checksums_url, str):
        raise PullWeightsError(f"release {repo}@{tag}: asset missing browser_download_url")
    validate_release_url(tarball_url)
    validate_release_url(checksums_url)
    return tarball_name, tarball_url, checksums_url


def _resolve_release(
    opener: Any,
    *,
    repo: str,
    tag: str | None,
    timeout: float,
) -> tuple[str, str, str, str, str]:
    """Return ``(resolved_tag, tarball_name, tarball_url, checksums_url, resolution_mode)``."""
    if tag is not None and DIRECT_TAG_RE.fullmatch(tag) is not None:
        tarball_name = f"alcaraz-{tag.removeprefix('models-')}.tar.gz"
        base = f"https://github.com/{repo}/releases/download/{tag}"
        tarball_url = f"{base}/{tarball_name}"
        checksums_url = f"{base}/SHA256SUMS"
        validate_release_url(tarball_url)
        validate_release_url(checksums_url)
        return tag, tarball_name, tarball_url, checksums_url, "direct"

    if tag is None:
        api_url = f"https://api.github.com/repos/{repo}/releases?per_page=20"
        raw = _fetch_bytes(
            opener,
            api_url,
            accept="application/vnd.github+json",
            max_bytes=MAX_METADATA_BYTES,
            timeout=timeout,
        )
        payload = _loads_strict_json(raw, label="GitHub releases response")
        if not isinstance(payload, list):
            raise PullWeightsError("GitHub releases response must be a JSON array")
        candidates = [
            item
            for item in payload
            if isinstance(item, Mapping)
            and not item.get("draft")
            and not item.get("prerelease")
            and isinstance(item.get("tag_name"), str)
            and item["tag_name"].startswith(RELEASE_TAG_PREFIX)
        ]
        if not candidates:
            raise PullWeightsError(f"no published {RELEASE_TAG_PREFIX}* release found in {repo}")
        chosen = max(
            candidates,
            key=lambda item: (str(item.get("published_at") or ""), str(item["tag_name"])),
        )
        resolved_tag = _validate_tag(str(chosen["tag_name"]))
        tarball_name, tarball_url, checksums_url = _extract_release_assets(
            chosen, repo=repo, tag=resolved_tag
        )
        return resolved_tag, tarball_name, tarball_url, checksums_url, "api_latest"

    api_url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    raw = _fetch_bytes(
        opener,
        api_url,
        accept="application/vnd.github+json",
        max_bytes=MAX_METADATA_BYTES,
        timeout=timeout,
    )
    payload = _loads_strict_json(raw, label=f"GitHub release {tag}")
    if not isinstance(payload, Mapping):
        raise PullWeightsError(f"GitHub release response for {tag} must be a JSON object")
    reported_tag = payload.get("tag_name")
    if reported_tag is not None and reported_tag != tag:
        raise PullWeightsError(
            f"GitHub release tag mismatch: requested {tag!r}, got {reported_tag!r}"
        )
    tarball_name, tarball_url, checksums_url = _extract_release_assets(payload, repo=repo, tag=tag)
    return tag, tarball_name, tarball_url, checksums_url, "api_tag"


# ------------------------------------------------------------------ extraction & verification


def _normalize_tar_member_name(member: tarfile.TarInfo) -> str | None:
    """Validate and normalize a tar member path; return ``None`` for the root ``.`` dir."""
    raw = member.name
    if not isinstance(raw, str) or not raw:
        raise PullWeightsError("archive contains an empty member name")
    if "\x00" in raw or "\r" in raw or "\n" in raw:
        raise PullWeightsError(f"archive member contains control character: {raw!r}")
    if "\\" in raw:
        raise PullWeightsError(f"archive member contains backslash: {raw!r}")
    if raw.startswith("/") or PurePosixPath(raw).is_absolute():
        raise PullWeightsError(f"archive member has an absolute path: {raw!r}")
    if PureWindowsPath(raw).drive or ":" in raw.split("/", 1)[0]:
        raise PullWeightsError(f"archive member has a drive prefix: {raw!r}")

    if member.isdir() and raw in (".", "./"):
        return None
    normalized = raw[2:] if raw.startswith("./") else raw
    if member.isdir():
        normalized = normalized.rstrip("/")
        if not normalized or normalized == ".":
            return None
    return _validate_rel_posix_path(
        normalized,
        allow_subpaths=True,
        label="archive member",
        reject_forbidden_suffixes=not member.isdir(),
    )


def _mkdir_parents_safe(root: Path, parent_parts: tuple[str, ...]) -> None:
    current = root
    for part in parent_parts:
        current = current / part
        if current.is_symlink():
            raise PullWeightsError(f"staging directory contains symbolic link: {current}")
        if not current.exists():
            os.mkdir(current, 0o755)
        elif not current.is_dir():
            raise PullWeightsError(f"archive path collides with existing file: {current.name!r}")


def _safe_extract_tarball(
    tarball_path: Path,
    extract_dir: Path,
    *,
    max_members: int,
    max_uncompressed_bytes: int,
) -> int:
    extract_root = extract_dir.resolve()
    total_uncompressed = 0
    member_count = 0
    seen_files: set[str] = set()
    seen_dirs: set[str] = set()

    try:
        with tarfile.open(tarball_path, mode="r:gz") as archive:
            for member in archive:
                member_count += 1
                if member_count > max_members:
                    raise PullWeightsError(f"archive contains more than {max_members} members")
                if member.issym():
                    raise PullWeightsError(f"archive symlink member rejected: {member.name!r}")
                if member.islnk():
                    raise PullWeightsError(f"archive hardlink member rejected: {member.name!r}")
                if member.isfifo() or member.ischr() or member.isblk() or member.isdev():
                    raise PullWeightsError(f"archive special device rejected: {member.name!r}")
                if not (member.isreg() or member.isdir()):
                    raise PullWeightsError(
                        f"archive unsupported member type rejected: {member.name!r}"
                    )
                if member.linkname:
                    raise PullWeightsError(
                        f"archive member with link target rejected: {member.name!r}"
                    )

                rel_posix = _normalize_tar_member_name(member)
                try:
                    tarfile.data_filter(member, os.fspath(extract_dir))
                except tarfile.FilterError as error:
                    raise PullWeightsError(
                        f"archive member rejected by tarfile.data_filter ({member.name!r}): {error}"
                    ) from error

                if rel_posix is None:
                    continue
                if member.isdir():
                    if rel_posix in seen_files:
                        raise PullWeightsError(f"archive member path collision: {rel_posix!r}")
                    seen_dirs.add(rel_posix)
                    continue

                if rel_posix in seen_files or rel_posix in seen_dirs:
                    raise PullWeightsError(f"duplicate archive member: {rel_posix!r}")
                if member.size < 0:
                    raise PullWeightsError(f"archive member has negative size: {rel_posix!r}")
                if total_uncompressed + member.size > max_uncompressed_bytes:
                    raise PullWeightsError(
                        f"archive uncompressed size exceeds limit of {max_uncompressed_bytes} bytes"
                    )

                parts = tuple(rel_posix.split("/"))
                for depth in range(1, len(parts)):
                    prefix = "/".join(parts[:depth])
                    if prefix in seen_files:
                        raise PullWeightsError(f"archive member path collision: {rel_posix!r}")
                    seen_dirs.add(prefix)

                dest = extract_dir.joinpath(*parts)
                dest_resolved = dest.resolve()
                if dest_resolved == extract_root or not dest_resolved.is_relative_to(extract_root):
                    raise PullWeightsError(f"archive member escapes staging root: {rel_posix!r}")

                _mkdir_parents_safe(extract_dir, parts[:-1])
                src_stream = archive.extractfile(member)
                if src_stream is None:
                    raise PullWeightsError(f"cannot read archive member: {rel_posix!r}")
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW
                fd = os.open(dest, flags, 0o644)
                try:
                    with src_stream, os.fdopen(fd, "wb") as out:
                        fd = -1
                        while True:
                            chunk = src_stream.read(COPY_CHUNK_BYTES)
                            if not chunk:
                                break
                            total_uncompressed += len(chunk)
                            if total_uncompressed > max_uncompressed_bytes:
                                raise PullWeightsError(
                                    "archive uncompressed size exceeds limit of "
                                    f"{max_uncompressed_bytes} bytes"
                                )
                            out.write(chunk)
                finally:
                    if fd >= 0:
                        os.close(fd)
                os.chmod(dest, 0o644)
                seen_files.add(rel_posix)
    except PullWeightsError:
        raise
    except (tarfile.TarError, EOFError, OSError, zlib.error) as error:
        raise PullWeightsError(f"invalid or corrupted tar.gz archive: {error}") from error

    if member_count == 0 or not seen_files:
        raise PullWeightsError("archive contains no files")
    return total_uncompressed


def _require_safe_bundle_file(
    extract_dir: Path,
    value: Any,
    *,
    listed_checksums: Mapping[str, str],
    label: str,
) -> tuple[str, Path]:
    rel = _validate_rel_posix_path(
        value,
        allow_subpaths=True,
        label=label,
        reject_forbidden_suffixes=True,
    )
    if rel not in listed_checksums:
        raise PullWeightsError(
            f"{label}: referenced file is missing or not in SHA256SUMS.txt: {rel!r}"
        )
    path = extract_dir.joinpath(*rel.split("/"))
    st = _lstat_no_symlink(path, label=label)
    if not stat.S_ISREG(st.st_mode):
        raise PullWeightsError(f"{label}: referenced path is not a regular file: {rel!r}")
    if not path.resolve().is_relative_to(extract_dir.resolve()):
        raise PullWeightsError(f"{label}: referenced path escapes bundle root: {rel!r}")
    return rel, path


def _verify_bundle_manifest(
    extract_dir: Path,
    listed_checksums: Mapping[str, str],
) -> dict[str, Any]:
    _, manifest_path = _require_safe_bundle_file(
        extract_dir,
        "manifest.json",
        listed_checksums=listed_checksums,
        label="manifest.json",
    )
    raw = _read_bounded_bytes(manifest_path, max_bytes=MAX_METADATA_BYTES, label="manifest.json")
    manifest = _loads_strict_json(raw, label="manifest.json")
    if not isinstance(manifest, dict):
        raise PullWeightsError("manifest.json must be a JSON object")
    if manifest.get("schema") != BUNDLE_SCHEMA:
        raise PullWeightsError(
            f"unsupported bundle schema {manifest.get('schema')!r}; expected {BUNDLE_SCHEMA!r}"
        )

    files = manifest.get("files")
    if not isinstance(files, Mapping):
        raise PullWeightsError("manifest.json: 'files' must be a JSON object")
    for key in ("state", "hazard_state", "directory"):
        _require_safe_bundle_file(
            extract_dir,
            files.get(key),
            listed_checksums=listed_checksums,
            label=f"manifest.files.{key}",
        )
    for key in ("lr_file", "props_file", "hazard_head_file"):
        _require_safe_bundle_file(
            extract_dir,
            manifest.get(key),
            listed_checksums=listed_checksums,
            label=f"manifest.{key}",
        )

    cb_members = manifest.get("catboost_members", [])
    if not isinstance(cb_members, list):
        raise PullWeightsError("manifest.json: 'catboost_members' must be a JSON array")
    for idx, item in enumerate(cb_members):
        if not isinstance(item, Mapping):
            raise PullWeightsError(f"manifest.catboost_members[{idx}] must be a JSON object")
        rel, _ = _require_safe_bundle_file(
            extract_dir,
            item.get("file"),
            listed_checksums=listed_checksums,
            label=f"manifest.catboost_members[{idx}].file",
        )
        if not rel.lower().endswith(".cbm"):
            raise PullWeightsError(
                f"manifest.catboost_members[{idx}].file must end in .cbm, got {rel!r}"
            )

    hgb_members = manifest.get("hgb_members", [])
    if not isinstance(hgb_members, list):
        raise PullWeightsError("manifest.json: 'hgb_members' must be a JSON array")
    for idx, item in enumerate(hgb_members):
        if not isinstance(item, Mapping):
            raise PullWeightsError(f"manifest.hgb_members[{idx}] must be a JSON object")
        declared_fmt = item.get("format")
        if declared_fmt is not None and declared_fmt != HGB_JSON_FORMAT:
            raise PullWeightsError(
                f"manifest.hgb_members[{idx}].format must be {HGB_JSON_FORMAT!r}, "
                f"got {declared_fmt!r}"
            )
        rel, path = _require_safe_bundle_file(
            extract_dir,
            item.get("file"),
            listed_checksums=listed_checksums,
            label=f"manifest.hgb_members[{idx}].file",
        )
        rel_lower = rel.lower()
        if not rel_lower.endswith((".json", ".json.gz")):
            raise PullWeightsError(
                f"manifest.hgb_members[{idx}].file must end in .json or .json.gz, got {rel!r}"
            )
        hgb_raw = _read_bounded_bytes(
            path,
            max_bytes=MAX_HGB_JSON_BYTES,
            label=rel,
            decompress_gzip=rel_lower.endswith(".json.gz"),
        )
        hgb_doc = _loads_strict_json(hgb_raw, label=rel)
        if not isinstance(hgb_doc, Mapping) or hgb_doc.get("format") != HGB_JSON_FORMAT:
            got = hgb_doc.get("format") if isinstance(hgb_doc, Mapping) else type(hgb_doc).__name__
            raise PullWeightsError(
                f"HGB member {rel!r} must declare format {HGB_JSON_FORMAT!r}, got {got!r}"
            )

    return manifest


# ------------------------------------------------------------------ overwrite guard


def _is_target_up_to_date(target: Path, extracted_sums_bytes: bytes) -> bool:
    target_sums = target / "SHA256SUMS.txt"
    try:
        current_bytes = _read_bounded_bytes(
            target_sums, max_bytes=MAX_METADATA_BYTES, label="existing SHA256SUMS.txt"
        )
    except PullWeightsError:
        return False
    if not hmac.compare_digest(current_bytes, extracted_sums_bytes):
        return False
    try:
        verify_sha256sums_file(target, require_exact_set=True)
    except PullWeightsError:
        return False
    return True


def _is_newer_cutoff(existing_cutoff: str | None, new_cutoff: str | None) -> bool:
    old_s = (existing_cutoff or "").strip()
    new_s = (new_cutoff or "").strip()
    if not old_s or not new_s:
        return False
    try:
        return dt.date.fromisoformat(old_s) > dt.date.fromisoformat(new_s)
    except ValueError:
        return old_s > new_s


def _read_existing_manifest(target: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Return ``(manifest_or_none, parse_error_or_none)`` without following symlinks."""
    manifest_path = target / "manifest.json"
    if manifest_path.is_symlink():
        return None, f"existing manifest.json is a symbolic link: {manifest_path}"
    if not manifest_path.exists():
        return None, None
    try:
        raw = _read_bounded_bytes(
            manifest_path, max_bytes=MAX_METADATA_BYTES, label="existing manifest.json"
        )
        doc = _loads_strict_json(raw, label="existing manifest.json")
    except PullWeightsError as error:
        return None, str(error)
    if not isinstance(doc, dict):
        return None, "existing manifest.json is not a JSON object"
    return doc, None


# ------------------------------------------------------------------ main entry point


def _resolve_target_dir(model_dir: str | Path | None) -> Path:
    if model_dir is not None:
        return _normalize_target_path(model_dir)
    from tennislab.alltier.ensemble_v5 import resolve_bundle_dir

    return _normalize_target_path(resolve_bundle_dir(None, demo=False))


def _normalize_expected_sha256(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if HEX_SHA256_RE.fullmatch(cleaned) is None:
        raise PullWeightsError(
            f"--expected-sha256 must be a 64-character hexadecimal digest, got {value!r}"
        )
    return cleaned.lower()


def _verify_outer_sums_text(raw: bytes, *, tarball_name: str, label: str) -> str:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise PullWeightsError(f"{label}: invalid UTF-8: {error}") from error
    parsed = parse_sha256sums(text, allow_subpaths=False, source_label=label)
    if set(parsed) != {tarball_name}:
        found = ", ".join(sorted(parsed))
        raise PullWeightsError(
            f"{label}: expected single entry for {tarball_name!r}, found {found!r}"
        )
    return parsed[tarball_name]


@contextmanager
def _noop_context() -> Iterator[None]:
    yield None


def pull_weights(
    *,
    tag: str | None = None,
    repo: str = DEFAULT_REPO,
    model_dir: str | Path | None = None,
    expected_sha256: str | None = None,
    from_file: str | Path | None = None,
    checksums: str | Path | None = None,
    force: bool = False,
    keep_backups: int = 3,
    no_backup: bool = False,
    dry_run: bool = False,
    opener: Any = None,
    timeout: float = DEFAULT_TIMEOUT,
    max_tarball_bytes: int = MAX_TARBALL_BYTES,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
    max_members: int = MAX_MEMBERS,
) -> dict[str, Any]:
    """Download (or load locally), verify, and atomically install an Alcaraz 5.0 bundle."""
    if isinstance(keep_backups, bool) or not isinstance(keep_backups, int) or keep_backups < 0:
        raise PullWeightsError(f"keep_backups must be a non-negative integer, got {keep_backups!r}")
    if timeout <= 0:
        raise PullWeightsError(f"timeout must be positive, got {timeout!r}")

    pinned_sha256 = _normalize_expected_sha256(expected_sha256)
    validated_tag = _validate_tag(tag) if tag is not None else None
    is_local = from_file is not None
    if is_local:
        if checksums is None and pinned_sha256 is None:
            raise PullWeightsError(
                "--from-file requires --checksums and/or --expected-sha256 for verification"
            )
    else:
        if checksums is not None:
            raise PullWeightsError("--checksums can only be used together with --from-file")
        repo = _validate_repo(repo)

    model_dir_explicit = model_dir is not None
    target = _resolve_target_dir(model_dir)
    if target.is_symlink():
        raise PullWeightsError(f"target model directory is a symbolic link: {target}")
    if target.exists() and not target.is_dir():
        raise PullWeightsError(f"target path exists and is not a directory: {target}")

    active_opener = opener if opener is not None else (None if is_local else build_safe_opener())
    resolved_tag: str | None
    tarball_url: str | None = None
    checksums_url: str | None = None
    if is_local:
        src_tarball = Path(from_file)  # type: ignore[arg-type]
        tarball_name = src_tarball.name
        if not tarball_name or tarball_name in (".", ".."):
            raise PullWeightsError(f"invalid local tarball path: {src_tarball}")
        if not src_tarball.exists():
            raise PullWeightsError(f"local tarball not found: {src_tarball}")
        if not src_tarball.is_file():
            raise PullWeightsError(f"local tarball is not a regular file: {src_tarball}")
        if checksums is not None:
            sums_check = Path(checksums)
            if not sums_check.exists():
                raise PullWeightsError(f"checksums file not found: {sums_check}")
            if not sums_check.is_file():
                raise PullWeightsError(f"checksums path is not a regular file: {sums_check}")
        resolved_tag = validated_tag
        resolution_mode = "file"
    else:
        resolved_tag, tarball_name, tarball_url, checksums_url, resolution_mode = _resolve_release(
            active_opener, repo=repo, tag=validated_tag, timeout=timeout
        )

    lock_cm = _noop_context() if dry_run else bundle_dir_lock(target)
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)

    with lock_cm:
        staging_parent: Path | None = (
            target.parent if (not dry_run or target.parent.is_dir()) else None
        )
        staging_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}.staging.", dir=staging_parent))
        try:
            archive_path = staging_dir / "archive.tar.gz"
            extract_dir = staging_dir / "bundle"
            os.mkdir(extract_dir, 0o755)

            outer_expected: str | None = None
            if is_local:
                if checksums is not None:
                    sums_path = Path(checksums)
                    if not sums_path.exists():
                        raise PullWeightsError(f"checksums file not found: {sums_path}")
                    if not sums_path.is_file():
                        raise PullWeightsError(f"checksums path is not a regular file: {sums_path}")
                    try:
                        with sums_path.open("rb") as sums_handle:
                            sums_raw = sums_handle.read(MAX_METADATA_BYTES + 1)
                    except OSError as error:
                        raise PullWeightsError(
                            f"cannot read checksums file {sums_path}: {error}"
                        ) from error
                    if len(sums_raw) > MAX_METADATA_BYTES:
                        raise PullWeightsError(
                            f"checksums file exceeds limit of {MAX_METADATA_BYTES} bytes"
                        )
                    outer_expected = _verify_outer_sums_text(
                        sums_raw, tarball_name=tarball_name, label=str(sums_path.name)
                    )
                    if pinned_sha256 is not None and not hmac.compare_digest(
                        outer_expected, pinned_sha256
                    ):
                        raise PullWeightsError(
                            f"--expected-sha256 ({pinned_sha256}) does not match "
                            f"{sums_path.name} ({outer_expected})"
                        )
                tarball_sha256, tarball_bytes = _copy_local_tarball(
                    Path(from_file),  # type: ignore[arg-type]
                    archive_path,
                    max_bytes=max_tarball_bytes,
                )
            else:
                assert checksums_url is not None and tarball_url is not None
                sums_raw = _fetch_bytes(
                    active_opener,
                    checksums_url,
                    accept="text/plain, application/octet-stream",
                    max_bytes=MAX_METADATA_BYTES,
                    timeout=timeout,
                )
                outer_expected = _verify_outer_sums_text(
                    sums_raw, tarball_name=tarball_name, label="SHA256SUMS"
                )
                if pinned_sha256 is not None and not hmac.compare_digest(
                    outer_expected, pinned_sha256
                ):
                    raise PullWeightsError(
                        f"--expected-sha256 ({pinned_sha256}) does not match "
                        f"release SHA256SUMS ({outer_expected})"
                    )
                tarball_sha256, tarball_bytes = _fetch_to_file(
                    active_opener,
                    tarball_url,
                    archive_path,
                    max_bytes=max_tarball_bytes,
                    timeout=timeout,
                )

            if outer_expected is not None and not hmac.compare_digest(
                tarball_sha256, outer_expected
            ):
                raise PullWeightsError(
                    f"tarball SHA-256 mismatch for {tarball_name!r}: "
                    f"expected {outer_expected}, got {tarball_sha256}"
                )
            if pinned_sha256 is not None and not hmac.compare_digest(tarball_sha256, pinned_sha256):
                raise PullWeightsError(
                    f"tarball SHA-256 does not match --expected-sha256: "
                    f"expected {pinned_sha256}, got {tarball_sha256}"
                )

            _safe_extract_tarball(
                archive_path,
                extract_dir,
                max_members=max_members,
                max_uncompressed_bytes=max_uncompressed_bytes,
            )
            inner_sums = verify_sha256sums_file(extract_dir, require_exact_set=True)
            extracted_sums_bytes = (extract_dir / "SHA256SUMS.txt").read_bytes()
            manifest = _verify_bundle_manifest(extract_dir, inner_sums)

            data_cutoff = str(manifest.get("data_cutoff") or "")
            n_players = manifest.get("n_players")
            model_version = str(manifest.get("model_version") or "")

            def _summary(
                status: str,
                *,
                prev_cutoff: str | None,
                backup_path: Path | None,
            ) -> dict[str, Any]:
                return {
                    "status": status,
                    "source": "file" if is_local else "github",
                    "repo": None if is_local else repo,
                    "tag": resolved_tag,
                    "resolution": resolution_mode,
                    "tarball_name": tarball_name,
                    "tarball_bytes": tarball_bytes,
                    "tarball_sha256": tarball_sha256,
                    "expected_sha256": pinned_sha256,
                    "files_verified": len(inner_sums),
                    "model_version": model_version,
                    "schema": manifest["schema"],
                    "data_cutoff": data_cutoff,
                    "previous_data_cutoff": prev_cutoff,
                    "n_players": n_players,
                    "model_dir": str(target),
                    "backup_path": str(backup_path) if backup_path is not None else None,
                    "license": LICENSE_NAME,
                    "license_notice": LICENSE_NOTICE,
                    "dry_run": bool(dry_run),
                }

            if target.is_symlink():
                raise PullWeightsError(f"target model directory is a symbolic link: {target}")
            target_existed = target.exists()
            prev_cutoff: str | None = None
            if target_existed:
                if not target.is_dir():
                    raise PullWeightsError(f"target path exists and is not a directory: {target}")
                if not force and _is_target_up_to_date(target, extracted_sums_bytes):
                    return _summary("up_to_date", prev_cutoff=data_cutoff, backup_path=None)
                existing_manifest, manifest_err = _read_existing_manifest(target)
                if existing_manifest is not None and isinstance(
                    existing_manifest.get("data_cutoff"), str
                ):
                    prev_cutoff = existing_manifest["data_cutoff"]
                if not force:
                    if manifest_err is not None:
                        raise PullWeightsError(
                            f"cannot inspect existing bundle at {target} ({manifest_err}); "
                            "pass --force to overwrite"
                        )
                    if existing_manifest is not None:
                        if existing_manifest.get("is_demo") is True and not model_dir_explicit:
                            raise PullWeightsError(
                                f"refusing to overwrite demo bundle at {target}; "
                                "pass --force or an explicit --model-dir"
                            )
                        if existing_manifest.get("modified_from_release") or existing_manifest.get(
                            "update_history"
                        ):
                            raise PullWeightsError(
                                f"refusing to overwrite {target}: bundle contains local "
                                "update-v5 history (pass --force to overwrite)"
                            )
                        if _is_newer_cutoff(prev_cutoff, data_cutoff):
                            raise PullWeightsError(
                                f"refusing to overwrite {target}: existing data_cutoff "
                                f"({prev_cutoff}) is newer than {data_cutoff} "
                                "(pass --force to overwrite)"
                            )

            if dry_run:
                return _summary("dry_run", prev_cutoff=prev_cutoff, backup_path=None)

            backup_path = atomic_swap_bundle_dir(
                extract_dir,
                target,
                keep_backups=keep_backups,
                no_backup=no_backup,
                prev_cutoff=prev_cutoff,
            )
            status = "updated" if target_existed else "installed"
            return _summary(status, prev_cutoff=prev_cutoff, backup_path=backup_path)
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)


# ------------------------------------------------------------------ CLI


def add_pull_weights_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """Register the ``pull-weights`` subcommand on an argparse subparsers action."""
    parser = subparsers.add_parser(
        "pull-weights",
        help="download, verify, and install a published Alcaraz 5.0 model bundle",
        description=(
            "Download (or install from a local archive), verify SHA-256 checksums and "
            "pickle-free manifest contents, and atomically swap an Alcaraz 5.0 model bundle."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="release tag (default: latest published models-v5-* release)",
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_REPO,
        help=f"GitHub repository OWNER/NAME (default: {DEFAULT_REPO})",
    )
    parser.add_argument(
        "--model-dir",
        "--output",
        dest="model_dir",
        default=None,
        help=(
            f"target bundle directory (default: TENNISLAB_MODEL_DIR or {DEFAULT_MODEL_DIR.as_posix()})"
        ),
    )
    parser.add_argument(
        "--expected-sha256",
        default=None,
        help="optional out-of-band 64-hex SHA-256 pin for the .tar.gz archive",
    )
    parser.add_argument(
        "--from-file",
        default=None,
        help="install from a local .tar.gz archive instead of downloading (requires --checksums or --expected-sha256)",
    )
    parser.add_argument(
        "--checksums",
        default=None,
        help="local SHA256SUMS file corresponding to --from-file",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="reinstall even if up to date, overwriting local update-v5 history, newer cutoffs, or demo bundles",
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
        help="remove the previous bundle immediately after swap instead of keeping a backup",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="resolve, download/verify, and run overwrite checks without modifying the target directory",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="emit strict RFC 8259 JSON summary",
    )
    return parser


def run_pull_weights_cli(args: argparse.Namespace) -> int:
    """Execute the parsed ``pull-weights`` CLI arguments and return an exit status."""
    try:
        summary = pull_weights(
            tag=args.tag,
            repo=args.repo,
            model_dir=args.model_dir,
            expected_sha256=args.expected_sha256,
            from_file=args.from_file,
            checksums=args.checksums,
            force=bool(args.force),
            keep_backups=args.keep_backups,
            no_backup=bool(args.no_backup),
            dry_run=bool(args.dry_run),
        )
    except (PullWeightsError, ChainError, ValueError, OSError) as error:
        print(f"alcaraz pull-weights: {error}", file=sys.stderr)
        return 2

    if getattr(args, "as_json", False):
        print(json.dumps(summary, indent=2, sort_keys=True, allow_nan=False))
        return 0

    tag_label = summary["tag"] if summary["tag"] is not None else "local"
    players_label = "unknown" if summary["n_players"] is None else str(summary["n_players"])
    cutoff_label = summary["data_cutoff"] or "unknown"
    lines = [
        f"Status:         {summary['status']}",
        f"Tag:            {tag_label}",
        f"Data cutoff:    {cutoff_label}",
        f"Players:        {players_label}",
        f"Tarball SHA256: {summary['tarball_sha256']}",
        f"Model dir:      {summary['model_dir']}",
    ]
    if summary["backup_path"] is not None:
        lines.append(f"Backup:         {summary['backup_path']}")
    lines.append(f"License:        {summary['license_notice']}")
    print("\n".join(lines))
    return 0
