#!/usr/bin/env python3
"""Fetch the complete ADI Linux source pinned by Pluto firmware v0.38.

Kernel sources stay in the ignored work/cache directory and are copied into a
fresh disposable build tree.  The tracked repository contains only this
fetcher, a source URL/commit/hash pin, and the small FRS driver patch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import shutil
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen


ADI_LINUX_COMMIT = "e14e351533f934047ba0473e836e561682ec67fe"
ADI_FW_COMMIT = "0359a0b9a474567ab658619f3edf53ac65594f5a"
ARCHIVE_SHA256 = "c8389fd5fa3eb0bb8dcd98c05fd6678fb26f1d3169807ddfd794fc938af86f4f"
ARCHIVE_URL = (
    "https://codeload.github.com/analogdevicesinc/linux/tar.gz/"
    f"{ADI_LINUX_COMMIT}"
)
ARCHIVE_ROOT = f"linux-{ADI_LINUX_COMMIT}"


@dataclass(frozen=True)
class SourcePin:
    commit: str = ADI_LINUX_COMMIT
    firmware_commit: str = ADI_FW_COMMIT
    archive_sha256: str = ARCHIVE_SHA256
    archive_url: str = ARCHIVE_URL
    archive_root: str = ARCHIVE_ROOT


ADI_V038 = SourcePin()


class SourceError(RuntimeError):
    """The downloaded or extracted source does not match its pin."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cached_archive(cache_root: Path, pin: SourcePin = ADI_V038) -> Path:
    """Return the hash-checked archive, downloading it atomically if needed."""
    cache_root.mkdir(parents=True, exist_ok=True)
    archive = cache_root / f"adi-linux-{pin.commit}.tar.gz"
    if archive.exists():
        if not archive.is_file() or sha256(archive) != pin.archive_sha256:
            raise SourceError(f"cached ADI Linux archive hash mismatch: {archive}")
        return archive

    fd, temporary_name = tempfile.mkstemp(prefix=".adi-linux-download-", dir=cache_root)
    temporary = Path(temporary_name)
    try:
        request = Request(pin.archive_url, headers={"User-Agent": "frs-monitor-build/1"})
        with os.fdopen(fd, "wb") as output, urlopen(request, timeout=120) as response:
            shutil.copyfileobj(response, output)
        actual = sha256(temporary)
        if actual != pin.archive_sha256:
            raise SourceError(
                f"downloaded ADI Linux archive hash mismatch: {actual} != {pin.archive_sha256}"
            )
        os.replace(temporary, archive)
    finally:
        temporary.unlink(missing_ok=True)
    return archive


def _safe_members(archive: tarfile.TarFile, pin: SourcePin) -> list[tarfile.TarInfo]:
    """Reject path traversal and links escaping the pinned top-level folder."""
    prefix = PurePosixPath(pin.archive_root)
    members = archive.getmembers()
    if not members:
        raise SourceError("ADI Linux archive is empty")

    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != prefix.name:
            raise SourceError(f"unsafe path in ADI Linux archive: {member.name!r}")
        if member.issym() or member.islnk():
            link = PurePosixPath(member.linkname)
            if link.is_absolute():
                raise SourceError(f"unsafe link in ADI Linux archive: {member.name!r}")
            if member.issym():
                resolved = posixpath.normpath(
                    posixpath.join(posixpath.dirname(member.name), member.linkname)
                )
            else:
                # tar hard-link names are archive-root-relative.
                resolved = posixpath.normpath(member.linkname)
            if resolved != prefix.name and not resolved.startswith(prefix.name + "/"):
                raise SourceError(f"unsafe link in ADI Linux archive: {member.name!r}")
    return members


def prepare_source(
    cache_root: Path,
    destination: Path,
    manifest: Path,
    *,
    pin: SourcePin = ADI_V038,
) -> dict[str, object]:
    """Extract the pinned Linux tree to a new disposable build directory."""
    if destination.exists():
        raise SourceError(f"refusing to overwrite existing Linux source: {destination}")
    archive_path = cached_archive(cache_root, pin)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".adi-linux-extract-", dir=destination.parent))
    try:
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members = _safe_members(archive, pin)
            archive.extractall(staging, members=members, filter="data")
        extracted = staging / pin.archive_root
        if not extracted.is_dir():
            raise SourceError(f"expected source folder is absent: {extracted}")
        makefile = extracted / "Makefile"
        if not makefile.is_file():
            raise SourceError("ADI Linux archive has no top-level Makefile")
        version = {}
        for line in makefile.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                if key.strip() in {"VERSION", "PATCHLEVEL", "SUBLEVEL"}:
                    version[key.strip()] = value.strip()
        if version != {"VERSION": "5", "PATCHLEVEL": "15", "SUBLEVEL": "0"}:
            raise SourceError(f"unexpected kernel version in pinned source: {version}")

        os.replace(extracted, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    else:
        shutil.rmtree(staging, ignore_errors=True)

    provenance: dict[str, object] = {
        "source_repository": "https://github.com/analogdevicesinc/linux",
        "source_commit": pin.commit,
        "firmware_repository": "https://github.com/analogdevicesinc/plutosdr-fw",
        "firmware_commit": pin.firmware_commit,
        "kernel_version": "5.15.0",
        "archive_url": pin.archive_url,
        "archive_sha256": pin.archive_sha256,
        "archive_path": str(archive_path),
        "source_directory": str(destination),
        "deployment_source_match": "not proven; board reports a downstream dirty build",
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return provenance


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    try:
        provenance = prepare_source(args.cache_root, args.source_dir, args.manifest)
    except (OSError, SourceError, tarfile.TarError) as exc:
        parser.error(str(exc))
    print(
        f"Prepared Linux {provenance['kernel_version']} from ADI commit "
        f"{provenance['source_commit']} (archive sha256={provenance['archive_sha256']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
