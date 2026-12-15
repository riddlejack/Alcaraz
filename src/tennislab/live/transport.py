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
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tennislab.live.common import LiveError, iso_utc, safe_slug, utc_now


class RateLimitOrBackoffError(LiveError):
    """Raised when a source hits a rate-limit, slow-response, STOP, or active cooldown barrier."""


def decode_response_body(body: bytes, headers: Mapping[str, str]) -> bytes:
    """Transparently decompress gzip bytes; leave callers free to hash exact raw wire bytes."""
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
            return gzip.decompress(body)
        except (EOFError, OSError, zlib.error) as error:
            raise LiveError(f"failed to decompress gzip response body: {error}") from error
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
    ):
        if not user_agent.strip():
            raise LiveError("a descriptive user agent is required")
        self.user_agent = user_agent
        self.min_interval = float(min_interval_seconds)
        self.allowed_hosts = set(allowed_hosts)
        self.accept = accept
        self.extra_headers = dict(extra_headers or {})
        self.timeout = float(timeout)
        self._last: dict[str, float] = {}

    def get(self, url: str) -> Response:
        host = urllib.parse.urlsplit(url).netloc
        if host not in self.allowed_hosts:
            raise LiveError(
                f"host {host!r} is not in the declared allow list {sorted(self.allowed_hosts)}"
            )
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
            with urllib.request.urlopen(request, timeout=self.timeout) as handle:  # noqa: S310
                body = handle.read()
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
            body = error.read() or b""
            elapsed = time.monotonic() - started
            return Response(
                url,
                error.code,
                {k.lower(): v for k, v in error.headers.items()},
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
    return safe_slug(urllib.parse.unquote(url).replace("https://", "").replace("http://", ""))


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
