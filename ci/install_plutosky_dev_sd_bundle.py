#!/usr/bin/env python3
"""Copy a prepared PlutoSky development bundle onto an already mounted FAT SD.

The installer never partitions or formats media, never deletes card files, and
refuses to replace differing files unless --backup-and-overwrite is explicit.
It verifies the mount source is a removable card with the caller-supplied model
and serial, and checks the bundle SHA256SUMS before touching the mount.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys


class InstallError(RuntimeError):
    pass


def run(args: list[str]) -> str:
    result = subprocess.run(args, check=True, text=True, capture_output=True)
    return result.stdout.strip()


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_bundle(bundle: Path) -> list[tuple[str, Path, str]]:
    sums = bundle / "SHA256SUMS"
    if not sums.is_file():
        raise InstallError(f"bundle has no SHA256SUMS: {sums}")
    rows = []
    seen = set()
    for line in sums.read_text(encoding="ascii").splitlines():
        parts = line.split("  ", 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise InstallError(f"malformed checksum entry: {line!r}")
        expected, name = parts
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts or "\\" in name or ":" in name:
            raise InstallError(f"unsafe bundle path: {name!r}")
        if name.casefold() in seen:
            raise InstallError(f"duplicate path in checksums: {name}")
        seen.add(name.casefold())
        source = bundle.joinpath(*rel.parts)
        if not source.is_file() or source.is_symlink():
            raise InstallError(f"bundle file missing or symlinked: {name}")
        actual = digest(source)
        if actual != expected:
            raise InstallError(f"bundle checksum mismatch for {name}")
        rows.append((name, source, expected))
    if not rows:
        raise InstallError("empty bundle checksum manifest")
    # The manifest cannot contain its own hash, but install it after validating
    # every payload file so the card can run sha256sum -c from its root.
    rows.append(("SHA256SUMS", sums, digest(sums)))
    return rows


def verify_target(mount: Path, expected_model: str, expected_serial: str) -> dict:
    try:
        doc = json.loads(run([
            "findmnt", "--json", "--target", str(mount),
            "--output", "SOURCE,FSTYPE,OPTIONS,TARGET",
        ]))
        fs = doc["filesystems"][0]
        source = fs["source"]
        fstype = fs["fstype"]
        options = set(fs["options"].split(","))
    except (subprocess.CalledProcessError, KeyError, IndexError, json.JSONDecodeError) as exc:
        raise InstallError(f"mount point could not be verified: {mount}") from exc
    if Path(fs.get("target", "")).resolve() != mount.resolve():
        raise InstallError("findmnt resolved a different mount point than requested")
    if fstype.lower() not in ("vfat", "fat", "msdos"):
        raise InstallError(f"expected a FAT filesystem, found {fstype!r}")
    if "rw" not in options or "ro" in options:
        raise InstallError("target card is not mounted read-write")
    partition = source.split("[", 1)[0]
    parent_name = run(["lsblk", "--noheadings", "--nodeps", "--output", "PKNAME", partition])
    if not parent_name:
        raise InstallError(f"mount source is not a partition: {partition}")
    disk = f"/dev/{parent_name}"
    properties = {}
    for line in run(["udevadm", "info", "--query=property", f"--name={disk}"]).splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            properties[key] = value
    model = properties.get("ID_MODEL", "")
    serial = properties.get("ID_SERIAL_SHORT", "")
    removable = run(["lsblk", "--noheadings", "--nodeps", "--output", "RM", disk])
    size_bytes = int(run([
        "lsblk", "--bytes", "--noheadings", "--nodeps", "--output", "SIZE", disk
    ]))
    if removable != "1":
        raise InstallError(f"refusing non-removable target {disk}")
    if model != expected_model or serial != expected_serial:
        raise InstallError(
            f"card identity mismatch: model={model!r}, serial={serial!r}; "
            f"expected model={expected_model!r}, serial={expected_serial!r}"
        )
    gib = size_bytes / (1024 ** 3)
    if not 28 <= gib <= 34:
        raise InstallError(f"refusing unexpected card capacity {gib:.2f} GiB")
    return {
        "partition": partition,
        "disk": disk,
        "model": model,
        "serial": serial,
        "size_bytes": size_bytes,
        "fstype": fstype,
        "mount": str(mount.resolve()),
    }


def casefold_existing(path: Path) -> Path | None:
    if not path.parent.exists():
        return None
    for candidate in path.parent.iterdir():
        if candidate.name.casefold() == path.name.casefold():
            return candidate
    return None


def install(bundle: Path, mount: Path, rows: list[tuple[str, Path, str]],
            backup_and_overwrite: bool, dry_run: bool,
            allow_unvalidated_development: bool = False) -> None:
    manifest_path = bundle / "frs" / "development-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(f"cannot verify development bundle readiness manifest: {manifest_path}") from exc
    ready = manifest.get("deployment_ready") is True and manifest.get("hardware_validation_performed") is True
    if not ready and not allow_unvalidated_development:
        raise InstallError(
            "refusing to install an FRS image not marked deployment_ready and hardware-validated; "
            "use --allow-unvalidated-development only for deliberate supervised bring-up"
        )

    conflicts = []
    copies = []
    for name, source, expected in rows:
        destination = mount.joinpath(*PurePosixPath(name).parts)
        existing = casefold_existing(destination)
        if existing and existing.is_file() and digest(existing) == expected:
            continue
        if existing:
            if not backup_and_overwrite:
                conflicts.append(name)
            else:
                copies.append((name, source, expected, existing))
        else:
            copies.append((name, source, expected, None))
    if conflicts:
        raise InstallError(
            "refusing to overwrite different card files; rerun with "
            "--backup-and-overwrite to preserve prior copies: " + ", ".join(conflicts)
        )
    required_bytes = 0
    for _, source, _, existing in copies:
        required_bytes += source.stat().st_size
        if existing:
            required_bytes += existing.stat().st_size
    stats = os.statvfs(mount)
    free_bytes = stats.f_bavail * stats.f_frsize
    if required_bytes > free_bytes:
        raise InstallError(
            f"insufficient free space: need {required_bytes} bytes, have {free_bytes}"
        )
    if dry_run:
        for name, _, _, existing in copies:
            suffix = f" (backup old file {existing})" if existing else ""
            print(f"would copy {name}{suffix}")
        print(f"verified {len(rows)} bundle files; no files copied")
        return

    backup_root = mount / ".frs-dev-card-backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for name, source, expected, existing in copies:
        destination = mount.joinpath(*PurePosixPath(name).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if existing:
            relative = existing.relative_to(mount)
            backup_path = backup_root / relative
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(existing, backup_path)
            if digest(backup_path) != digest(existing):
                raise InstallError(f"failed to preserve replaced file: {existing}")
        temporary = destination.with_name(f".{destination.name}.frs-tmp-{os.getpid()}")
        shutil.copyfile(source, temporary)
        if digest(temporary) != expected:
            temporary.unlink(missing_ok=True)
            raise InstallError(f"copy verification failed for {name}")
        os.replace(temporary, destination)

    # Re-read every installed path, ensuring the card contains precisely these
    # bundle bytes while leaving unrelated media untouched.
    for name, _, expected in rows:
        installed = mount.joinpath(*PurePosixPath(name).parts)
        if digest(installed) != expected:
            raise InstallError(f"post-copy verification failed for {name}")
    print(f"installed and SHA-256 verified {len(rows)} bundle files")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--mount-point", required=True, type=Path)
    parser.add_argument("--expected-model", required=True)
    parser.add_argument("--expected-serial", required=True)
    parser.add_argument("--backup-and-overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--allow-unvalidated-development", action="store_true",
        help="explicitly allow installing a bundle not marked hardware-validated (supervised bring-up only)",
    )
    args = parser.parse_args()
    try:
        bundle = args.bundle.resolve()
        mount = args.mount_point.resolve()
        rows = read_bundle(bundle)
        identity = verify_target(mount, args.expected_model, args.expected_serial)
        print(json.dumps(identity, indent=2, sort_keys=True))
        install(bundle, mount, rows, args.backup_and_overwrite, args.dry_run,
                args.allow_unvalidated_development)
    except (InstallError, OSError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"SD install refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
