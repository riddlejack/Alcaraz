"""Offline unit tests for :mod:`tennislab.alltier.pull_weights` (zero live network)."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import tarfile
import urllib.request
import urllib.response
from collections.abc import Callable, Mapping
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from tennislab.alltier import pull_weights as pw
from tennislab.alltier.pull_weights import (
    BUNDLE_SCHEMA,
    HGB_JSON_FORMAT,
    PullWeightsError,
    add_pull_weights_subparser,
    atomic_swap_bundle_dir,
    build_safe_opener,
    bundle_dir_lock,
    list_bundle_backups,
    parse_sha256sums,
    pull_weights,
    run_pull_weights_cli,
    validate_release_url,
    verify_sha256sums_file,
    write_sha256sums_file,
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_manifest(
    *,
    data_cutoff: str = "2026-12-15",
    n_players: int = 123,
    is_demo: bool = False,
    schema: str = BUNDLE_SCHEMA,
    hgb_file: str = "models/hgb_w8_0.json.gz",
    cb_file: str = "models/cb_w8_0.cbm",
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": schema,
        "model_version": "alcaraz-5.0",
        "is_demo": is_demo,
        "data_cutoff": data_cutoff,
        "n_players": n_players,
        "files": {
            "state": "state.json.gz",
            "hazard_state": "hazard_state.json.gz",
            "directory": "directory.json.gz",
        },
        "lr_file": "models/tour_lr_v2.json",
        "props_file": "props.json",
        "hazard_head_file": "hazard_head.json",
        "catboost_members": [{"file": cb_file, "s_bo3": 1.0, "s_bo5": 1.0, "window_seasons": 8}],
        "hgb_members": [{"file": hgb_file, "format": HGB_JSON_FORMAT, "window_seasons": 8}],
    }
    if extra:
        doc.update(extra)
    return doc


def _build_bundle_files(
    *,
    data_cutoff: str = "2026-12-15",
    n_players: int = 123,
    is_demo: bool = False,
    schema: str = BUNDLE_SCHEMA,
    hgb_payload: bytes | None = None,
    hgb_uncompressed: bool = False,
    cb_file: str = "models/cb_w8_0.cbm",
    manifest_raw: bytes | None = None,
    manifest_extra: Mapping[str, Any] | None = None,
    extra_files: Mapping[str, bytes] | None = None,
    salt: str = "",
) -> dict[str, bytes]:
    hgb_name = "models/hgb_w8_0.json" if hgb_uncompressed else "models/hgb_w8_0.json.gz"
    if hgb_payload is None:
        raw = json.dumps({"format": HGB_JSON_FORMAT, "baseline": 0.0, "trees": []}).encode("utf-8")
        hgb_payload = raw if hgb_uncompressed else gzip.compress(raw, mtime=0)
    manifest = _make_manifest(
        data_cutoff=data_cutoff,
        n_players=n_players,
        is_demo=is_demo,
        schema=schema,
        hgb_file=hgb_name,
        cb_file=cb_file,
        extra=manifest_extra,
    )
    files: dict[str, bytes] = {
        "manifest.json": manifest_raw
        if manifest_raw is not None
        else (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        "state.json.gz": gzip.compress(
            json.dumps({"cutoff": data_cutoff, "salt": salt}).encode("utf-8"), mtime=0
        ),
        "hazard_state.json.gz": gzip.compress(b"{}", mtime=0),
        "directory.json.gz": gzip.compress(b"{}", mtime=0),
        "models/tour_lr_v2.json": b"[]\n",
        "props.json": b"{}\n",
        "hazard_head.json": b"{}\n",
        cb_file: b"CBM-STUB-" + salt.encode("utf-8"),
        hgb_name: hgb_payload,
        "NOTICE.txt": b"CC BY-NC-SA 4.0\n",
    }
    if extra_files:
        files.update(extra_files)
    return files


def _build_tarball(
    tmp_path: Path,
    *,
    filename: str = "alcaraz-v5-2026-12-15.tar.gz",
    files: dict[str, bytes] | None = None,
    include_inner_sums: bool = True,
    inner_sums_override: bytes | None = None,
    extra_tar_members: list[tuple[tarfile.TarInfo, bytes | None]] | None = None,
    prefix_dot_slash: bool = False,
    include_dir_entries: bool = True,
    outer_marker: str = " ",
    outer_sums_override: bytes | None = None,
) -> tuple[Path, Path, str]:
    payloads = dict(files) if files is not None else _build_bundle_files()
    if include_inner_sums:
        if inner_sums_override is not None:
            payloads["SHA256SUMS.txt"] = inner_sums_override
        else:
            lines = [
                f"{_sha256(data)}  {rel}\n"
                for rel, data in sorted(payloads.items())
                if rel != "SHA256SUMS.txt"
            ]
            payloads["SHA256SUMS.txt"] = "".join(lines).encode("utf-8")

    tar_path = tmp_path / filename
    with tarfile.open(tar_path, mode="w:gz") as archive:
        if include_dir_entries and prefix_dot_slash:
            root_info = tarfile.TarInfo(name=".")
            root_info.type = tarfile.DIRTYPE
            root_info.mode = 0o755
            archive.addfile(root_info)
        seen_dirs: set[str] = set()
        for rel, data in sorted(payloads.items()):
            if include_dir_entries and "/" in rel:
                parent = rel.rsplit("/", 1)[0]
                if parent not in seen_dirs:
                    dinfo = tarfile.TarInfo(
                        name=f"./{parent}/" if prefix_dot_slash else f"{parent}/"
                    )
                    dinfo.type = tarfile.DIRTYPE
                    dinfo.mode = 0o755
                    archive.addfile(dinfo)
                    seen_dirs.add(parent)
            member_name = f"./{rel}" if prefix_dot_slash else rel
            info = tarfile.TarInfo(name=member_name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
        for info, raw in extra_tar_members or []:
            archive.addfile(info, io.BytesIO(raw) if raw is not None else None)

    digest = _sha256(tar_path.read_bytes())
    sums_path = tmp_path / f"{filename}.SHA256SUMS"
    sums_bytes = (
        outer_sums_override
        if outer_sums_override is not None
        else f"{digest} {outer_marker}{filename}\n".encode()
    )
    sums_path.write_bytes(sums_bytes)
    return tar_path, sums_path, digest


class _FakeHTTPSHandler(urllib.request.BaseHandler):
    """In-memory HTTPS handler plugged into :func:`build_safe_opener` (no sockets)."""

    def __init__(
        self,
        responder: Callable[[urllib.request.Request], tuple[int, Mapping[str, str], bytes]],
    ) -> None:
        self._responder = responder
        self.requests: list[tuple[str, dict[str, str]]] = []

    def https_open(self, req: urllib.request.Request) -> urllib.response.addinfourl:
        hdrs_seen = {k.lower(): v for k, v in req.header_items()}
        self.requests.append((req.full_url, hdrs_seen))
        status, raw_headers, body = self._responder(req)
        msg = Message()
        for key, value in raw_headers.items():
            msg[key] = value
        resp = urllib.response.addinfourl(io.BytesIO(body), msg, req.full_url, code=status)
        resp.msg = "Found" if status in (301, 302, 303, 307, 308) else "OK"  # type: ignore[attr-defined]
        return resp


def _staging_entries(parent: Path, name: str) -> list[Path]:
    if not parent.is_dir():
        return []
    return [p for p in parent.iterdir() if p.name.startswith(f".{name}.staging.")]


# ------------------------------------------------------------------ offline install & CLI


def test_from_file_success_idempotent_and_force(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    tar_path, sums_path, digest = _build_tarball(src_dir, prefix_dot_slash=True, outer_marker="*")
    target = tmp_path / "models" / "v5"

    first = pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target)
    assert first["status"] == "installed"
    assert first["source"] == "file"
    assert first["tag"] is None
    assert first["data_cutoff"] == "2026-12-15"
    assert first["n_players"] == 123
    assert first["tarball_sha256"] == digest
    assert first["backup_path"] is None
    assert first["license"] == "CC BY-NC-SA 4.0"
    assert (target / "manifest.json").is_file()
    assert (target / "models" / "hgb_w8_0.json.gz").is_file()
    assert not _staging_entries(target.parent, target.name)
    assert list_bundle_backups(target) == []

    second = pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target)
    assert second["status"] == "up_to_date"
    assert second["backup_path"] is None
    assert list_bundle_backups(target) == []

    forced = pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target, force=True)
    assert forced["status"] == "updated"
    assert forced["backup_path"] is not None
    assert Path(forced["backup_path"]).is_dir()
    assert len(list_bundle_backups(target)) == 1


def test_up_to_date_detects_tampered_target_file(tmp_path: Path) -> None:
    tar_path, sums_path, _ = _build_tarball(tmp_path)
    target = tmp_path / "v5"
    pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target)

    (target / "NOTICE.txt").write_bytes(b"TAMPERED\n")
    repaired = pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target)
    assert repaired["status"] == "updated"
    assert (target / "NOTICE.txt").read_bytes() == b"CC BY-NC-SA 4.0\n"


def test_from_file_expected_sha256_and_missing_verifier(tmp_path: Path) -> None:
    tar_path, sums_path, digest = _build_tarball(tmp_path)
    target = tmp_path / "v5"

    with pytest.raises(PullWeightsError, match="--checksums"):
        pull_weights(from_file=tar_path, model_dir=target)
    assert not target.exists()

    with pytest.raises(PullWeightsError, match="only be used together"):
        pull_weights(checksums=sums_path, model_dir=target)

    with pytest.raises(PullWeightsError, match="64-character"):
        pull_weights(from_file=tar_path, expected_sha256="not-hex", model_dir=target)

    result = pull_weights(from_file=tar_path, expected_sha256=digest.upper(), model_dir=target)
    assert result["status"] == "installed"
    assert result["expected_sha256"] == digest


def test_dry_run_does_not_modify_target_or_create_missing_parent(tmp_path: Path) -> None:
    tar_path, sums_path, _ = _build_tarball(tmp_path)
    missing_parent = tmp_path / "nested" / "models"
    target = missing_parent / "v5"

    result = pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target, dry_run=True)
    assert result["status"] == "dry_run"
    assert result["dry_run"] is True
    assert result["backup_path"] is None
    assert not target.exists()
    assert not missing_parent.exists()


def test_cli_text_json_output_alias_and_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tar_path, sums_path, digest = _build_tarball(tmp_path)
    parser = argparse.ArgumentParser(prog="alcaraz")
    sub = parser.add_subparsers(dest="command", required=True)
    add_pull_weights_subparser(sub)

    target_text = tmp_path / "out_text"
    args = parser.parse_args(
        [
            "pull-weights",
            "--from-file",
            str(tar_path),
            "--checksums",
            str(sums_path),
            "--output",
            str(target_text),
        ]
    )
    assert run_pull_weights_cli(args) == 0
    captured = capsys.readouterr()
    assert "installed" in captured.out
    assert "local" in captured.out
    assert "2026-12-15" in captured.out
    assert "123" in captured.out
    assert digest in captured.out
    assert "CC BY-NC-SA 4.0" in captured.out

    target_json = tmp_path / "out_json"
    args_json = parser.parse_args(
        [
            "pull-weights",
            "--from-file",
            str(tar_path),
            "--checksums",
            str(sums_path),
            "--model-dir",
            str(target_json),
            "--json",
        ]
    )
    assert run_pull_weights_cli(args_json) == 0
    parsed_json = json.loads(capsys.readouterr().out)
    assert parsed_json["status"] == "installed"
    assert parsed_json["tarball_sha256"] == digest

    bad_args = parser.parse_args(
        ["pull-weights", "--from-file", str(tar_path), "--model-dir", str(tmp_path / "bad")]
    )
    assert run_pull_weights_cli(bad_args) == 2
    assert "alcaraz pull-weights:" in capsys.readouterr().err


# ------------------------------------------------------------------ outer & inner checksum failures


@pytest.mark.parametrize(
    ("label", "outer_override"),
    [
        ("bad_digest", ("0" * 64 + "  alcaraz-v5-2026-12-15.tar.gz\n").encode("utf-8")),
        ("wrong_name", ("a" * 64 + "  other.tar.gz\n").encode("utf-8")),
        ("malformed", b"not a valid checksum line\n"),
        ("empty", b"\n\n"),
        ("slash", ("a" * 64 + "  dir/alcaraz-v5-2026-12-15.tar.gz\n").encode("utf-8")),
        (
            "duplicate",
            ("a" * 64 + "  alcaraz-v5-2026-12-15.tar.gz\n").encode("utf-8") * 2,
        ),
        ("single_space", ("a" * 64 + " alcaraz-v5-2026-12-15.tar.gz\n").encode("utf-8")),
    ],
)
def test_bad_outer_checksums_rejected(tmp_path: Path, label: str, outer_override: bytes) -> None:
    sub = tmp_path / label
    sub.mkdir()
    tar_path, sums_path, _ = _build_tarball(sub, outer_sums_override=outer_override)
    target = sub / "v5"
    with pytest.raises(PullWeightsError):
        pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target)
    assert not target.exists()


def test_expected_sha256_mismatch_rejected(tmp_path: Path) -> None:
    tar_path, sums_path, _ = _build_tarball(tmp_path)
    wrong = "f" * 64
    with pytest.raises(PullWeightsError, match="expected-sha256"):
        pull_weights(
            from_file=tar_path,
            checksums=sums_path,
            expected_sha256=wrong,
            model_dir=tmp_path / "v5a",
        )
    with pytest.raises(PullWeightsError, match="expected-sha256"):
        pull_weights(from_file=tar_path, expected_sha256=wrong, model_dir=tmp_path / "v5b")


def test_unlisted_stray_file_and_bad_inner_digest_rejected(tmp_path: Path) -> None:
    files = _build_bundle_files()
    inner_lines = [f"{_sha256(data)}  {rel}\n" for rel, data in sorted(files.items())]
    inner_bytes = "".join(inner_lines).encode("utf-8")
    files_with_stray = {**files, "stray.txt": b"unexpected"}
    tar_stray, sums_stray, _ = _build_tarball(
        tmp_path,
        filename="stray.tar.gz",
        files=files_with_stray,
        inner_sums_override=inner_bytes,
    )
    with pytest.raises(PullWeightsError, match="unlisted stray"):
        pull_weights(from_file=tar_stray, checksums=sums_stray, model_dir=tmp_path / "v5_stray")

    bad_inner = inner_lines[:]
    bad_inner[0] = "0" * 64 + bad_inner[0][64:]
    tar_bad, sums_bad, _ = _build_tarball(
        tmp_path,
        filename="bad_inner.tar.gz",
        files=files,
        inner_sums_override="".join(bad_inner).encode("utf-8"),
    )
    with pytest.raises(PullWeightsError, match="digest mismatch"):
        pull_weights(from_file=tar_bad, checksums=sums_bad, model_dir=tmp_path / "v5_bad")

    tar_nosums, sums_nosums, _ = _build_tarball(
        tmp_path, filename="nosums.tar.gz", include_inner_sums=False
    )
    with pytest.raises(PullWeightsError, match="SHA256SUMS.txt"):
        pull_weights(from_file=tar_nosums, checksums=sums_nosums, model_dir=tmp_path / "v5_no")

    self_listing = inner_bytes + f"{'0' * 64}  SHA256SUMS.txt\n".encode()
    tar_self, sums_self, _ = _build_tarball(
        tmp_path, filename="self.tar.gz", files=files, inner_sums_override=self_listing
    )
    with pytest.raises(PullWeightsError, match="must not list itself"):
        pull_weights(from_file=tar_self, checksums=sums_self, model_dir=tmp_path / "v5_self")


# ------------------------------------------------------------------ archive safety


def _tar_info_file(name: str, data: bytes = b"x") -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = 0o644
    return info, data


def _tar_info_special(
    name: str, kind: bytes, *, linkname: str = ""
) -> tuple[tarfile.TarInfo, None]:
    info = tarfile.TarInfo(name=name)
    info.type = kind
    info.linkname = linkname
    info.size = 0
    return info, None


@pytest.mark.parametrize(
    ("case", "member"),
    [
        ("traversal", _tar_info_file("../escape.txt")),
        ("dot_slash_traversal", _tar_info_file("./../escape.txt")),
        ("nested_traversal", _tar_info_file("models/../../escape.txt")),
        ("absolute", _tar_info_file("/etc/passwd")),
        ("null_byte", _tar_info_file("models/bad\x00.txt")),
        ("backslash", _tar_info_file("models" + chr(92) + "bad.txt")),
        ("drive_slash", _tar_info_file("D:/evil.txt")),
        ("drive_backslash", _tar_info_file("D:" + chr(92) + "evil.txt")),
        ("leading_colon", _tar_info_file("foo:bar/evil.txt")),
        (
            "symlink",
            _tar_info_special("models/link.txt", tarfile.SYMTYPE, linkname="manifest.json"),
        ),
        (
            "hardlink",
            _tar_info_special("models/hlink.txt", tarfile.LNKTYPE, linkname="manifest.json"),
        ),
        ("fifo", _tar_info_special("models/pipe", tarfile.FIFOTYPE)),
        ("joblib", _tar_info_file("models/evil.joblib")),
        ("pkl_upper", _tar_info_file("models/evil.PKL")),
        ("pickle", _tar_info_file("models/evil.pickle")),
        ("pt", _tar_info_file("models/evil.pt")),
        ("pth", _tar_info_file("models/evil.pth")),
        ("joblib_gz", _tar_info_file("models/evil.joblib.gz")),
        ("duplicate", _tar_info_file("NOTICE.txt", b"dup")),
    ],
)
def test_unsafe_tar_members_rejected(
    tmp_path: Path,
    case: str,
    member: tuple[tarfile.TarInfo, bytes | None],
) -> None:
    sub = tmp_path / case
    sub.mkdir()
    tar_path, sums_path, _ = _build_tarball(sub, extra_tar_members=[member])
    target = sub / "v5"
    with pytest.raises(PullWeightsError):
        pull_weights(from_file=tar_path, checksums=sums_path, model_dir=target)
    assert not target.exists()
    assert not _staging_entries(sub, "v5")


def test_archive_member_count_and_uncompressed_caps(tmp_path: Path) -> None:
    tar_path, sums_path, _ = _build_tarball(tmp_path)
    with pytest.raises(PullWeightsError, match="more than 3 members"):
        pull_weights(
            from_file=tar_path, checksums=sums_path, model_dir=tmp_path / "m", max_members=3
        )

    big_files = _build_bundle_files(extra_files={"blob.txt": b"A" * 200_000})
    tar_big, sums_big, _ = _build_tarball(tmp_path, filename="big.tar.gz", files=big_files)
    assert tar_big.stat().st_size < 10_000
    with pytest.raises(PullWeightsError, match="uncompressed size"):
        pull_weights(
            from_file=tar_big,
            checksums=sums_big,
            model_dir=tmp_path / "u",
            max_uncompressed_bytes=50_000,
        )


# ------------------------------------------------------------------ manifest & HGB validation


def test_manifest_and_hgb_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad_schema = _build_bundle_files(schema="v4-legacy")
    t1, s1, _ = _build_tarball(tmp_path, filename="schema.tar.gz", files=bad_schema)
    with pytest.raises(PullWeightsError, match="schema"):
        pull_weights(from_file=t1, checksums=s1, model_dir=tmp_path / "v1")

    nan_manifest = _build_bundle_files(manifest_raw=b'{"schema": "v5-bundle-1", "x": NaN}')
    t2, s2, _ = _build_tarball(tmp_path, filename="nan.tar.gz", files=nan_manifest)
    with pytest.raises(PullWeightsError, match="non-standard JSON"):
        pull_weights(from_file=t2, checksums=s2, model_dir=tmp_path / "v2")

    bad_hgb_fmt = gzip.compress(json.dumps({"format": "wrong-1"}).encode("utf-8"), mtime=0)
    t3, s3, _ = _build_tarball(
        tmp_path, filename="hgb_fmt.tar.gz", files=_build_bundle_files(hgb_payload=bad_hgb_fmt)
    )
    with pytest.raises(PullWeightsError, match="hgb-json-1"):
        pull_weights(from_file=t3, checksums=s3, model_dir=tmp_path / "v3")

    nan_hgb = gzip.compress(b'{"format": "hgb-json-1", "baseline": Infinity}', mtime=0)
    t4, s4, _ = _build_tarball(
        tmp_path, filename="hgb_nan.tar.gz", files=_build_bundle_files(hgb_payload=nan_hgb)
    )
    with pytest.raises(PullWeightsError, match="non-standard JSON"):
        pull_weights(from_file=t4, checksums=s4, model_dir=tmp_path / "v4")

    bad_cb = _build_bundle_files(cb_file="models/cb_w8_0.bin")
    t5, s5, _ = _build_tarball(tmp_path, filename="cb_ext.tar.gz", files=bad_cb)
    with pytest.raises(PullWeightsError, match=r"\.cbm"):
        pull_weights(from_file=t5, checksums=s5, model_dir=tmp_path / "v5")

    missing_ref = _build_bundle_files()
    del missing_ref["props.json"]
    t6, s6, _ = _build_tarball(tmp_path, filename="missing_ref.tar.gz", files=missing_ref)
    with pytest.raises(PullWeightsError, match="props_file"):
        pull_weights(from_file=t6, checksums=s6, model_dir=tmp_path / "v6")

    # Uncompressed .json HGB member is allowed.
    ok_plain = _build_bundle_files(hgb_uncompressed=True)
    t7, s7, _ = _build_tarball(tmp_path, filename="plain_hgb.tar.gz", files=ok_plain)
    assert (
        pull_weights(from_file=t7, checksums=s7, model_dir=tmp_path / "v7")["status"] == "installed"
    )

    # HGB gzip size cap triggers on oversized decompressed payload.
    huge_hgb = gzip.compress(b'{"format":"hgb-json-1","pad":"' + (b"x" * 200_000) + b'"}', mtime=0)
    t8, s8, _ = _build_tarball(
        tmp_path, filename="huge_hgb.tar.gz", files=_build_bundle_files(hgb_payload=huge_hgb)
    )
    monkeypatch.setattr(pw, "MAX_HGB_JSON_BYTES", 10_000)
    with pytest.raises(PullWeightsError, match="uncompressed size"):
        pull_weights(from_file=t8, checksums=s8, model_dir=tmp_path / "v8")


# ------------------------------------------------------------------ overwrite guards


def test_overwrite_guards_history_modified_cutoff_demo_and_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _install_with_manifest(
        dest: Path, extra: Mapping[str, Any], *, cutoff: str = "2026-12-10"
    ) -> None:
        sub = tmp_path / f"seed_{dest.name}"
        sub.mkdir()
        t, s, _ = _build_tarball(
            sub, files=_build_bundle_files(data_cutoff=cutoff, manifest_extra=extra, salt=dest.name)
        )
        pull_weights(from_file=t, checksums=s, model_dir=dest)

    new_tar, new_sums, _ = _build_tarball(
        tmp_path, filename="new.tar.gz", files=_build_bundle_files(data_cutoff="2026-12-12")
    )

    hist_dir = tmp_path / "hist"
    _install_with_manifest(hist_dir, {"update_history": [{"cutoff": "2026-12-10"}]})
    with pytest.raises(PullWeightsError, match="update-v5 history"):
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=hist_dir)
    with pytest.raises(PullWeightsError, match="update-v5 history"):
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=hist_dir, dry_run=True)
    assert (
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=hist_dir, force=True)[
            "status"
        ]
        == "updated"
    )

    mod_dir = tmp_path / "mod"
    _install_with_manifest(mod_dir, {"modified_from_release": True})
    with pytest.raises(PullWeightsError, match="update-v5 history"):
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=mod_dir)

    newer_dir = tmp_path / "newer"
    _install_with_manifest(newer_dir, {}, cutoff="2026-12-20")
    with pytest.raises(PullWeightsError, match="newer"):
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=newer_dir)
    assert (
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=newer_dir, force=True)[
            "status"
        ]
        == "updated"
    )

    demo_dir = tmp_path / "demo"
    _install_with_manifest(demo_dir, {"is_demo": True}, cutoff="2024-12-30")
    monkeypatch.setenv("TENNISLAB_MODEL_DIR", str(demo_dir))
    with pytest.raises(PullWeightsError, match="demo bundle"):
        pull_weights(from_file=new_tar, checksums=new_sums)
    assert pull_weights(from_file=new_tar, checksums=new_sums, force=True)["status"] == "updated"

    real_dir = tmp_path / "real_target"
    real_dir.mkdir()
    link_target = tmp_path / "link_target"
    link_target.symlink_to(real_dir)
    with pytest.raises(PullWeightsError, match="symbolic link"):
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=link_target, force=True)

    file_target = tmp_path / "file_target"
    file_target.write_bytes(b"not a dir")
    with pytest.raises(PullWeightsError, match="not a directory"):
        pull_weights(from_file=new_tar, checksums=new_sums, model_dir=file_target, force=True)


# ------------------------------------------------------------------ backups, pruning & rollback


def test_backup_creation_pruning_and_no_backup(tmp_path: Path) -> None:
    target = tmp_path / "v5"
    cutoffs = ["2026-10-01", "2026-11-01", "2026-11-15", "2026-12-01", "2026-12-15"]
    for idx, cutoff in enumerate(cutoffs):
        sub = tmp_path / f"r{idx}"
        sub.mkdir()
        t, s, _ = _build_tarball(sub, files=_build_bundle_files(data_cutoff=cutoff, salt=str(idx)))
        res = pull_weights(from_file=t, checksums=s, model_dir=target, keep_backups=2)
        assert res["status"] == ("installed" if idx == 0 else "updated")

    backups = list_bundle_backups(target)
    assert len(backups) == 2
    assert ".v5.bak.2026-12-01." in backups[0].name
    assert ".v5.bak.2026-11-15." in backups[1].name

    sub_nb = tmp_path / "r_nb"
    sub_nb.mkdir()
    t_nb, s_nb, _ = _build_tarball(
        sub_nb, files=_build_bundle_files(data_cutoff="2026-12-20", salt="nb")
    )
    res_nb = pull_weights(from_file=t_nb, checksums=s_nb, model_dir=target, no_backup=True)
    assert res_nb["backup_path"] is None
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".v5.old.")]
    assert len(list_bundle_backups(target)) == 2


def test_atomic_swap_rollback_and_checksum_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "bundle"
    target.mkdir()
    (target / "a.txt").write_bytes(b"original")
    write_sha256sums_file(target)
    verified = verify_sha256sums_file(target)
    assert verified == {"a.txt": _sha256(b"original")}
    assert parse_sha256sums(f"{_sha256(b'original')}  a.txt\n") == verified

    staging = tmp_path / ".bundle.staging.1"
    staging.mkdir()
    (staging / "a.txt").write_bytes(b"replacement")

    real_rename = os.rename
    calls = 0

    def _flaky_rename(src: Any, dst: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated rename failure")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", _flaky_rename)
    with bundle_dir_lock(target), pytest.raises(OSError, match="simulated rename failure"):
        atomic_swap_bundle_dir(staging, target, prev_cutoff="2026-12-01")

    assert (target / "a.txt").read_bytes() == b"original"
    assert list_bundle_backups(target) == []


# ------------------------------------------------------------------ release resolution & transport


def test_release_resolution_skips_draft_prerelease_and_code_tags(tmp_path: Path) -> None:
    tar_path, _, digest = _build_tarball(tmp_path, filename="alcaraz-v5-2026-12-15.tar.gz")
    tar_bytes = tar_path.read_bytes()
    sums_bytes = f"{digest}  alcaraz-v5-2026-12-15.tar.gz\n".encode()

    releases = [
        {
            "tag_name": "v5.0.2",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-20T00:00:00Z",
            "assets": [],
        },
        {
            "tag_name": "models-v5-2026-12-19",
            "draft": True,
            "prerelease": False,
            "published_at": "2026-12-19T00:00:00Z",
            "assets": [],
        },
        {
            "tag_name": "models-v5-2026-12-18",
            "draft": False,
            "prerelease": True,
            "published_at": "2026-12-18T00:00:00Z",
            "assets": [],
        },
        {
            "tag_name": "models-v5-2026-11-01",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-11-01T00:00:00Z",
            "assets": [],
        },
        {
            "tag_name": "models-v5-2026-12-15",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-15T12:00:00Z",
            "assets": [
                {
                    "name": "SHA256SUMS",
                    "browser_download_url": "https://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15/SHA256SUMS",
                },
                {
                    "name": "alcaraz-v5-2026-12-15.tar.gz",
                    "browser_download_url": "https://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15/alcaraz-v5-2026-12-15.tar.gz",
                },
            ],
        },
    ]

    def _respond(req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        if req.full_url == "https://api.github.com/repos/riddlejack/Alcaraz/releases?per_page=20":
            return 200, {"Content-Type": "application/json"}, json.dumps(releases).encode("utf-8")
        if req.full_url == "https://objects.githubusercontent.com/dl/SHA256SUMS":
            return 200, {}, sums_bytes
        if req.full_url.endswith("/SHA256SUMS"):
            return (
                302,
                {"Location": "https://objects.githubusercontent.com/dl/SHA256SUMS"},
                b"",
            )
        if req.full_url == "https://release-assets.githubusercontent.com/dl/bundle.tar.gz":
            return 200, {"Content-Length": str(len(tar_bytes))}, tar_bytes
        if req.full_url.endswith(".tar.gz"):
            return (
                302,
                {"Location": "https://release-assets.githubusercontent.com/dl/bundle.tar.gz"},
                b"",
            )
        return 404, {}, b"not found"

    handler = _FakeHTTPSHandler(_respond)
    opener = build_safe_opener(https_handler=handler)
    target = tmp_path / "v5"
    result = pull_weights(model_dir=target, opener=opener)
    assert result["status"] == "installed"
    assert result["tag"] == "models-v5-2026-12-15"
    assert result["resolution"] == "api_latest"
    assert not any("/releases/latest" in url for url, _ in handler.requests)
    assert all(hdrs["user-agent"] == pw.USER_AGENT for _, hdrs in handler.requests)


def test_direct_tag_skips_api_and_non_direct_uses_tags_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token-value")
    tar_path, _, digest = _build_tarball(tmp_path, filename="alcaraz-v5-2026-12-15-r2.tar.gz")
    tar_bytes = tar_path.read_bytes()
    sums_bytes = f"{digest}  alcaraz-v5-2026-12-15-r2.tar.gz\n".encode()

    def _direct_respond(req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        if req.full_url.endswith("/SHA256SUMS"):
            return 200, {}, sums_bytes
        if req.full_url.endswith("/alcaraz-v5-2026-12-15-r2.tar.gz"):
            return 200, {}, tar_bytes
        return 404, {}, b""

    direct_handler = _FakeHTTPSHandler(_direct_respond)
    res = pull_weights(
        tag="models-v5-2026-12-15-r2",
        model_dir=tmp_path / "direct",
        opener=build_safe_opener(https_handler=direct_handler),
    )
    assert res["resolution"] == "direct"
    assert all("api.github.com" not in url for url, _ in direct_handler.requests)
    assert all("authorization" not in hdrs for _, hdrs in direct_handler.requests)

    def _tag_respond(req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        if (
            req.full_url
            == "https://api.github.com/repos/riddlejack/Alcaraz/releases/tags/models-v5-custom"
        ):
            body = {
                "tag_name": "models-v5-custom",
                "assets": [
                    {
                        "name": "SHA256SUMS",
                        "browser_download_url": "https://api.github.com/repos/riddlejack/Alcaraz/releases/assets/1",
                    },
                    {
                        "name": "alcaraz-v5-2026-12-15-r2.tar.gz",
                        "browser_download_url": "https://github.com/riddlejack/Alcaraz/releases/download/models-v5-custom/alcaraz-v5-2026-12-15-r2.tar.gz",
                    },
                ],
            }
            return 200, {}, json.dumps(body).encode("utf-8")
        if req.full_url == "https://api.github.com/repos/riddlejack/Alcaraz/releases/assets/1":
            return (
                302,
                {"Location": "https://api.github.com/repos/riddlejack/Alcaraz/releases/assets/2"},
                b"",
            )
        if req.full_url == "https://api.github.com/repos/riddlejack/Alcaraz/releases/assets/2":
            return 302, {"Location": "https://objects.githubusercontent.com/assets/1"}, b""
        if req.full_url == "https://objects.githubusercontent.com/assets/1":
            return 200, {}, sums_bytes
        if req.full_url.endswith(".tar.gz"):
            return 200, {}, tar_bytes
        return 404, {}, b""

    tag_handler = _FakeHTTPSHandler(_tag_respond)
    res2 = pull_weights(
        tag="models-v5-custom",
        model_dir=tmp_path / "custom",
        opener=build_safe_opener(https_handler=tag_handler),
    )
    assert res2["resolution"] == "api_tag"
    by_url = dict(tag_handler.requests)
    assert (
        by_url["https://api.github.com/repos/riddlejack/Alcaraz/releases/tags/models-v5-custom"][
            "authorization"
        ]
        == "Bearer secret-token-value"
    )
    assert (
        by_url["https://api.github.com/repos/riddlejack/Alcaraz/releases/assets/2"]["authorization"]
        == "Bearer secret-token-value"
    )
    assert "authorization" not in by_url["https://objects.githubusercontent.com/assets/1"]
    assert (
        "authorization"
        not in by_url[
            "https://github.com/riddlejack/Alcaraz/releases/download/models-v5-custom/alcaraz-v5-2026-12-15-r2.tar.gz"
        ]
    )


def test_url_validation_and_opener_handlers() -> None:
    opener = build_safe_opener()
    handler_types = {type(h) for h in opener.handlers}
    assert urllib.request.FileHandler not in handler_types
    assert urllib.request.FTPHandler not in handler_types
    assert urllib.request.DataHandler not in handler_types
    assert urllib.request.HTTPHandler not in handler_types

    validate_release_url("https://API.GITHUB.COM:443/repos/riddlejack/Alcaraz/releases")
    for bad_url in (
        "http://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15/SHA256SUMS",
        "file:///etc/passwd",
        "ftp://github.com/x",
        "data:text/plain,abc",
        "https://user:pass@github.com/x",
        "https://github.com:8443/x",
        "https://evil.example.com/x",
        "https://github.com.evil.example/x",
        "https://github.com./x",
        "https://github.com/x\nInjected: 1",
    ):
        with pytest.raises(PullWeightsError):
            validate_release_url(bad_url)

    for bad_repo in ("not-a-repo", "a/b/c", "../repo", "owner/..", "owner/repo\n"):
        with pytest.raises(PullWeightsError):
            pull_weights(repo=bad_repo, model_dir=Path("unused"))
    for bad_tag in ("bad/tag", "..", ".", "tag with space", "models-v5-2026-12-15\n"):
        with pytest.raises(PullWeightsError):
            pull_weights(tag=bad_tag, model_dir=Path("unused"))


@pytest.mark.parametrize(
    "redirect_location",
    [
        "https://evil.example.com/SHA256SUMS",
        "http://github.com/riddlejack/Alcaraz/releases/download/models-v5-2026-12-15/SHA256SUMS",
        "https://objects.githubusercontent.com:9443/SHA256SUMS",
        "file:///etc/passwd",
    ],
)
def test_disallowed_redirects_rejected(tmp_path: Path, redirect_location: str) -> None:
    def _respond(_req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        return 302, {"Location": redirect_location}, b""

    handler = _FakeHTTPSHandler(_respond)
    with pytest.raises(PullWeightsError):
        pull_weights(
            tag="models-v5-2026-12-15",
            model_dir=tmp_path / "v5",
            opener=build_safe_opener(https_handler=handler),
        )
    assert len(handler.requests) == 1


def test_excessive_redirects_and_oversized_downloads_rejected(tmp_path: Path) -> None:
    def _loop(req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        hop = len(req.full_url.rsplit("?", 1)[-1]) if "?" in req.full_url else 0
        return (
            302,
            {"Location": f"https://objects.githubusercontent.com/hop?{'a' * (hop + 1)}"},
            b"",
        )

    loop_handler = _FakeHTTPSHandler(_loop)
    with pytest.raises(PullWeightsError, match="too many redirects"):
        pull_weights(
            tag="models-v5-2026-12-15",
            model_dir=tmp_path / "loop",
            opener=build_safe_opener(https_handler=loop_handler),
        )
    assert len(loop_handler.requests) == pw.MAX_REDIRECTS + 1

    sums_line = f"{'a' * 64}  alcaraz-v5-2026-12-15.tar.gz\n".encode()

    def _huge_header(req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        if req.full_url.endswith("/SHA256SUMS"):
            return 200, {}, sums_line
        return 200, {"Content-Length": str(pw.MAX_TARBALL_BYTES + 1)}, b"tiny"

    with pytest.raises(PullWeightsError, match="Content-Length"):
        pull_weights(
            tag="models-v5-2026-12-15",
            model_dir=tmp_path / "hdr",
            opener=build_safe_opener(https_handler=_FakeHTTPSHandler(_huge_header)),
        )

    def _huge_stream(req: urllib.request.Request) -> tuple[int, Mapping[str, str], bytes]:
        if req.full_url.endswith("/SHA256SUMS"):
            return 200, {}, sums_line
        return 200, {}, b"Z" * 10_000

    with pytest.raises(PullWeightsError, match="exceeds limit"):
        pull_weights(
            tag="models-v5-2026-12-15",
            model_dir=tmp_path / "stream",
            opener=build_safe_opener(https_handler=_FakeHTTPSHandler(_huge_stream)),
            max_tarball_bytes=4096,
        )
    assert not _staging_entries(tmp_path, "stream")


def test_release_edge_cases_and_keep_backups_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No published models-v5-* releases
    only_code = [{"tag_name": "v5.0.2", "draft": False, "prerelease": False, "assets": []}]
    h_none = _FakeHTTPSHandler(lambda _r: (200, {}, json.dumps(only_code).encode()))
    with pytest.raises(PullWeightsError, match="no published models-v5-"):
        pull_weights(model_dir=tmp_path / "none", opener=build_safe_opener(https_handler=h_none))

    # Ambiguous (2) tarballs in a release
    two_tars = [
        {
            "tag_name": "models-v5-2026-12-15",
            "draft": False,
            "prerelease": False,
            "assets": [
                {"name": "a.tar.gz", "browser_download_url": "https://github.com/a.tar.gz"},
                {"name": "b.tar.gz", "browser_download_url": "https://github.com/b.tar.gz"},
                {"name": "SHA256SUMS", "browser_download_url": "https://github.com/SHA256SUMS"},
            ],
        }
    ]
    h_two = _FakeHTTPSHandler(lambda _r: (200, {}, json.dumps(two_tars).encode()))
    with pytest.raises(PullWeightsError, match=r"exactly 1 \.tar\.gz"):
        pull_weights(model_dir=tmp_path / "two", opener=build_safe_opener(https_handler=h_two))

    # HTTP 403 rate limit hint does not leak token
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GH_TOKEN", "ghp-super-secret")
    h_403 = _FakeHTTPSHandler(lambda _r: (403, {}, b"rate limit exceeded"))
    with pytest.raises(PullWeightsError, match="rate limit") as exc_info:
        pull_weights(model_dir=tmp_path / "rl", opener=build_safe_opener(https_handler=h_403))
    assert "ghp-super-secret" not in str(exc_info.value)
    assert h_403.requests[0][1]["authorization"] == "Bearer ghp-super-secret"

    # keep_backups=0 returns backup_path=None and prunes existing backups
    target = tmp_path / "kb0"
    for idx, cutoff in enumerate(("2026-12-01", "2026-12-10")):
        sub = tmp_path / f"kb_{idx}"
        sub.mkdir()
        t, s, _ = _build_tarball(sub, files=_build_bundle_files(data_cutoff=cutoff, salt=str(idx)))
        pull_weights(from_file=t, checksums=s, model_dir=target, keep_backups=2)
    assert len(list_bundle_backups(target)) == 1
    sub2 = tmp_path / "kb_2"
    sub2.mkdir()
    t2, s2, _ = _build_tarball(sub2, files=_build_bundle_files(data_cutoff="2026-12-15", salt="2"))
    res0 = pull_weights(from_file=t2, checksums=s2, model_dir=target, keep_backups=0)
    assert res0["backup_path"] is None
    assert list_bundle_backups(target) == []
