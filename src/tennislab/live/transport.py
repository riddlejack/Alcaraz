"""HTTP transport behind one small interface, with a replay transport for rehearsal.

The live transport is plain ``urllib``: serial requests, a minimum spacing per host, an
honest user agent, no credential, no redirect off the declared host. The replay transport
serves retained or synthetic responses from a directory so every command can rehearse
without a network (design §3). Both return the same :class:`Response`, so the acquisition
code path is identical.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tennislab.live.common import LiveError, iso_utc, safe_slug, utc_now

DEFAULT_MAX_BYTES = 32 * 1024 * 1024
_MAX_REDIRECTS = 5


class RateLimitOrBackoffError(LiveError):
    """Raised when a source hits a rate-limit, slow-response, STOP, or active cooldown barrier."""


def _read_bounded(handle: Any, max_bytes: int, *, label: str) -> bytes:
    if max_bytes < 1:
        raise LiveError("max_bytes must be positive")
    chunks: list[bytes] = []
    total = 0
    while total <= max_bytes:
        chunk = handle.read(max_bytes + 1 - total)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    if total > max_bytes:
        raise LiveError(f"{label} exceeded maximum size of {max_bytes} bytes")
    return b"".join(chunks)


def decode_response_body(
    body: bytes, headers: Mapping[str, str], max_bytes: int = DEFAULT_MAX_BYTES
) -> bytes:
    """Transparently decompress gzip bytes; leave callers free to hash exact raw wire bytes."""
    if max_bytes < 1:
        raise LiveError("max_bytes must be positive")
    if not body:
        return body
    encoding = next(
        (
            str(value).strip().lower()
            for key, value in headers.items()
            if str(key).lower() == "content-encoding"
        ),
        "",
    )
    has_gzip_header = any(part.strip() == "gzip" for part in encoding.split(","))
    if has_gzip_header or body[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                return _read_bounded(stream, max_bytes, label="decompressed gzip response body")
        except (EOFError, OSError, zlib.error) as error:
            raise LiveError(f"failed to decompress gzip response body: {error}") from error
    if len(body) > max_bytes:
        raise LiveError(f"response body exceeded maximum size of {max_bytes} bytes")
    return body


@dataclass(frozen=True)
class Response:
    url: str
    status: int | None
    headers: dict[str, str]
    body: bytes
    requested_at_utc: str
    received_at_utc: str
    error_class: str | None = None
    note: str = ""
    elapsed_seconds: float | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


class Transport:
    """One method: fetch a URL and return a :class:`Response`; never raise on HTTP status."""

    name = "abstract"

    def get(self, url: str) -> Response:  # pragma: no cover - interface
        raise NotImplementedError


def _validate_https_url(url: str, allowed_hosts: set[str]) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise LiveError(f"URL must use https: {url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise LiveError(f"URL must not contain userinfo: {url!r}")
    if parsed.netloc not in allowed_hosts:
        raise LiveError(
            f"host {parsed.netloc!r} is not in the declared allow list {sorted(allowed_hosts)}"
        )
    return parsed


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = _MAX_REDIRECTS

    def __init__(self, allowed_hosts: set[str], *, max_redirects: int = _MAX_REDIRECTS) -> None:
        self.allowed_hosts = allowed_hosts
        self.max_redirects = max_redirects
        self.max_redirections = max_redirects

    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
    ) -> Any:
        location = next(
            (
                str(value).strip()
                for key, value in headers.items()
                if str(key).lower() in {"location", "uri"}
            ),
            None,
        )
        if not location:
            return None
        count = int(getattr(req, "_redirect_count", 0)) + 1
        if count > self.max_redirects:
            fp.close()
            raise LiveError(f"too many redirects (exceeded {self.max_redirects})")
        raw_parts = urllib.parse.urlsplit(location)
        if raw_parts.scheme and raw_parts.scheme != "https":
            fp.close()
            raise LiveError(f"redirect target must use https: {location!r}")
        resolved = urllib.parse.urljoin(req.full_url, location.replace(" ", "%20"))
        try:
            target_parts = _validate_https_url(resolved, self.allowed_hosts)
        except LiveError:
            fp.close()
            raise
        new_req = self.redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is None:
            return None
        source_host = urllib.parse.urlsplit(req.full_url).netloc
        if target_parts.netloc != source_host:
            for hdr_map in (new_req.headers, new_req.unredirected_hdrs):
                for key in list(hdr_map):
                    if key.lower() == "authorization":
                        del hdr_map[key]
        new_req._redirect_count = count  # type: ignore[attr-defined]
        fp.close()
        if hasattr(req, "timeout"):
            return self.parent.open(new_req, timeout=req.timeout)
        return self.parent.open(new_req)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _build_opener(allowed_hosts: set[str]) -> urllib.request.OpenerDirector:
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        _SafeRedirectHandler(allowed_hosts),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


class UrllibTransport(Transport):
    name = "urllib"

    def __init__(
        self,
        *,
        user_agent: str,
        min_interval_seconds: float,
        allowed_hosts: set[str],
        accept: str = "application/json",
        extra_headers: Mapping[str, str] | None = None,
        timeout: float = 60.0,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ):
        if not user_agent.strip():
            raise LiveError("a descriptive user agent is required")
        if max_bytes < 1:
            raise LiveError("max_bytes must be positive")
        self.user_agent = user_agent
        self.min_interval = float(min_interval_seconds)
        self.allowed_hosts = set(allowed_hosts)
        self.accept = accept
        self.extra_headers = dict(extra_headers or {})
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self._last: dict[str, float] = {}
        self._opener = _build_opener(self.allowed_hosts)

    def get(self, url: str) -> Response:
        host = _validate_https_url(url, self.allowed_hosts).netloc
        previous = self._last.get(host)
        if previous is not None:
            wait = self.min_interval - (time.monotonic() - previous)
            if wait > 0:
                time.sleep(wait)
        self._last[host] = time.monotonic()
        headers = {**self.extra_headers, "User-Agent": self.user_agent, "Accept": self.accept}
        request = urllib.request.Request(url, headers=headers)
        requested = iso_utc(utc_now())
        started = time.monotonic()
        try:
            with self._opener.open(request, timeout=self.timeout) as handle:
                body = _read_bounded(handle, self.max_bytes, label="HTTP response body")
                elapsed = time.monotonic() - started
                return Response(
                    url,
                    handle.status,
                    {k.lower(): v for k, v in handle.headers.items()},
                    body,
                    requested,
                    iso_utc(utc_now()),
                    elapsed_seconds=elapsed,
                )
        except urllib.error.HTTPError as error:
            with error:
                body = _read_bounded(error, self.max_bytes, label="HTTP error response body")
                error_headers = (
                    {k.lower(): v for k, v in error.headers.items()} if error.headers else {}
                )
                code = error.code
            elapsed = time.monotonic() - started
            return Response(
                url,
                code,
                error_headers,
                body,
                requested,
                iso_utc(utc_now()),
                error_class="HTTPError",
                elapsed_seconds=elapsed,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            elapsed = time.monotonic() - started
            return Response(
                url,
                None,
                {},
                b"",
                requested,
                iso_utc(utc_now()),
                error_class=type(error).__name__,
                elapsed_seconds=elapsed,
            )


def replay_key(url: str) -> str:
    raw = urllib.parse.unquote(url).replace("https://", "").replace("http://", "")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_")
    if len(cleaned) > 107:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
        return f"{cleaned[:107]}_{digest}"
    return safe_slug(raw)


@dataclass
class ReplayTransport(Transport):
    """Serve responses from ``<dir>/<replay_key(url)>.json`` files.

    Each file is ``{"status": 200, "headers": {...}, "body": "<text>"}`` or carries
    ``"body_base64"``. A missing file is a ``ReplayMiss`` error class response, never a
    fabricated success. ``fail_after`` raises after that many requests to rehearse an
    interruption.
    """

    directory: Path
    fail_after: int | None = None
    served: list[str] = field(default_factory=list)
    name: str = "replay"

    def get(self, url: str) -> Response:
        if self.fail_after is not None and len(self.served) >= self.fail_after:
            raise ConnectionError("replay transport interrupted on purpose")
        self.served.append(url)
        requested = iso_utc(utc_now())
        path = self.directory / f"{replay_key(url)}.json"
        if not path.is_file():
            return Response(url, None, {}, b"", requested, requested, error_class="ReplayMiss")
        document = json.loads(path.read_text(encoding="utf-8"))
        if "body_base64" in document:
            body = base64.b64decode(document["body_base64"])
        else:
            body = str(document.get("body", "")).encode("utf-8")
        headers = {str(k).lower(): str(v) for k, v in dict(document.get("headers", {})).items()}
        raw_elapsed = document.get("elapsed_seconds")
        elapsed_seconds = None if raw_elapsed is None else float(raw_elapsed)
        return Response(
            url,
            int(document.get("status", 200)),
            headers,
            body,
            requested,
            iso_utc(utc_now()),
            elapsed_seconds=elapsed_seconds,
        )


def write_replay_response(
    directory: Path,
    url: str,
    *,
    status: int,
    body: str = "",
    headers: dict[str, str] | None = None,
    elapsed_seconds: float | None = None,
    body_bytes: bytes | None = None,
) -> Path:
    """Helper for tests and for retaining a live response as a future replay fixture."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{replay_key(url)}.json"
    payload: dict[str, object] = {"status": status, "headers": headers or {}}
    if body_bytes is not None:
        if body:
            raise LiveError("write_replay_response: pass either body or body_bytes, not both")
        payload["body_base64"] = base64.b64encode(body_bytes).decode("ascii")
    else:
        payload["body"] = body
    if elapsed_seconds is not None:
        payload["elapsed_seconds"] = float(elapsed_seconds)
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    return path
