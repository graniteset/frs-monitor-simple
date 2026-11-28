#!/usr/bin/env python3
"""Bind routed timing reports and the post-hold-fix DCP to one Vivado run."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys


class EvidenceError(ValueError):
    pass


ARTIFACTS = {
    "constraints": "constraints.xdc",
    "early_rx_clock_xdc": "inputs/clg400_rx_clock_early.xdc",
    "candidate_xpr": "inputs/candidate_project.xpr",
    "cleaned_board_xdc": "inputs/cleaned_system_constr.xdc",
    "checkpoint": "frs_impl_hold_fixed.dcp",
    "timing": "reports/frs_impl_timing.rpt",
    "drc": "reports/frs_impl_drc.rpt",
    "methodology": "reports/frs_impl_methodology.rpt",
    "utilization": "reports/frs_impl_utilization.rpt",
    "power": "reports/frs_impl_power.rpt",
    "cdc": "reports/frs_cdc_details.rpt",
    "clock_interaction": "reports/frs_clock_interaction.rpt",
    "bus_skew": "reports/frs_impl_bus_skew.rpt",
}


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def profile_for_mode(test_mode: int) -> str:
    if test_mode not in (0, 1):
        raise EvidenceError("FRS_TEST_MODE must be 0 (live-rx) or 1 (synthetic-iq)")
    return "live-rx" if test_mode == 0 else "synthetic-iq"


SOURCE_INPUT_ARTIFACTS = {"constraints", "early_rx_clock_xdc"}


def _artifact_info(root: Path, relative: str, build_started_ns: int | None) -> dict:
    path = root / relative
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise EvidenceError(f"required route evidence is missing, empty, or a symlink: {relative}")
    resolved_root = root.resolve()
    resolved_path = path.resolve()
    if not resolved_path.is_relative_to(resolved_root):
        raise EvidenceError(f"route evidence escapes its profile directory: {relative}")
    stat = path.stat()
    if build_started_ns is not None and relative not in {
        ARTIFACTS[key] for key in SOURCE_INPUT_ARTIFACTS
    }:
        if stat.st_mtime_ns < build_started_ns:
            raise EvidenceError(f"stale route evidence predates this run: {relative}")
    return {
        "path": relative,
        "size_bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": digest(path),
    }


def create_manifest(
    root: Path,
    *,
    run_id: str,
    run_attempt: str,
    source_sha: str,
    test_mode: int,
    build_started_ns: int,
    vendor_input_sha256: str,
    adi_input_sha256: str,
) -> dict:
    if not re.fullmatch(r"[0-9]+", run_id) or not re.fullmatch(r"[0-9]+", run_attempt):
        raise EvidenceError("run ID and attempt must be decimal integers")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", source_sha):
        raise EvidenceError("source SHA must be a full 40-character commit ID")
    for label, value in (
        ("vendor input SHA-256", vendor_input_sha256),
        ("ADI input SHA-256", adi_input_sha256),
    ):
        if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            raise EvidenceError(f"{label} must be a full 64-character digest")
    if build_started_ns <= 0:
        raise EvidenceError("build-start timestamp must be a positive epoch nanosecond value")
    profile = profile_for_mode(test_mode)
    root = root.resolve(strict=True)
    artifacts = {
        key: _artifact_info(root, relative, build_started_ns)
        for key, relative in ARTIFACTS.items()
    }
    return {
        "schema_version": 1,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "source_sha": source_sha.lower(),
        "frs_test_mode": test_mode,
        "profile": profile,
        "build_started_ns": build_started_ns,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "external_inputs": {
            "vendor_tree_sha256": vendor_input_sha256.lower(),
            "adi_ip_tree_sha256": adi_input_sha256.lower(),
        },
        "profile_xdc_sha256": {
            "early_rx_clock": artifacts["early_rx_clock_xdc"]["sha256"],
            "late_profile_io": artifacts["constraints"]["sha256"],
        },
        "artifacts": artifacts,
    }


def verify_manifest(
    manifest_path: Path,
    *,
    run_id: str,
    run_attempt: str,
    source_sha: str,
    test_mode: int,
    profile: str,
    build_started_ns: int,
    vendor_input_sha256: str,
    adi_input_sha256: str,
    timing: Path,
    drc: Path,
    methodology: Path,
    constraints: Path,
    checkpoint: Path,
    check_mtime: bool = True,
) -> dict:
    if manifest_path.is_symlink():
        raise EvidenceError("route evidence manifest must not be a symlink")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read route evidence manifest: {manifest_path}") from exc
    expected_profile = profile_for_mode(test_mode)
    expected = {
        "schema_version": 1,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "source_sha": source_sha.lower(),
        "frs_test_mode": test_mode,
        "profile": expected_profile,
        "build_started_ns": build_started_ns,
        "external_inputs": {
            "vendor_tree_sha256": vendor_input_sha256.lower(),
            "adi_ip_tree_sha256": adi_input_sha256.lower(),
        },
    }
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise EvidenceError(
                f"route evidence identity mismatch for {key}: "
                f"expected {value!r}, got {manifest.get(key)!r}"
            )
    if profile != expected_profile:
        raise EvidenceError(f"profile {profile!r} does not match mode {test_mode}")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise EvidenceError("route evidence manifest has no artifact map")
    root = manifest_path.parent.resolve(strict=True)
    requested_paths = {
        "timing": timing,
        "drc": drc,
        "methodology": methodology,
        "constraints": constraints,
        "checkpoint": checkpoint,
    }
    if set(artifacts) != set(ARTIFACTS):
        raise EvidenceError("route evidence manifest has a missing or unexpected artifact")
    for key, expected_relative in ARTIFACTS.items():
        entry = artifacts.get(key)
        if not isinstance(entry, dict) or entry.get("path") != expected_relative:
            raise EvidenceError(f"route evidence manifest has an unexpected {key} path")
        requested = requested_paths.get(key)
        actual_path = requested.resolve(strict=True) if requested else (root / expected_relative).resolve(strict=True)
        if actual_path != (root / expected_relative).resolve(strict=True):
            raise EvidenceError(f"{key} path is not the artifact named by the route manifest")
        actual = _artifact_info(root, expected_relative, None)
        if not isinstance(entry.get("mtime_ns"), int) or entry["mtime_ns"] <= 0:
            raise EvidenceError(f"route evidence {key} has no valid timestamp")
        if key != "constraints" and entry["mtime_ns"] < build_started_ns:
            raise EvidenceError(f"route evidence {key} predates this run")
        for field in ("size_bytes", "sha256"):
            if entry.get(field) != actual[field]:
                raise EvidenceError(f"route evidence {key} {field} mismatch")
        if check_mtime and entry.get("mtime_ns") != actual["mtime_ns"]:
            raise EvidenceError(f"route evidence {key} timestamp mismatch")
    expected_xdc_hashes = {
        "early_rx_clock": artifacts["early_rx_clock_xdc"]["sha256"],
        "late_profile_io": artifacts["constraints"]["sha256"],
    }
    if manifest.get("profile_xdc_sha256") != expected_xdc_hashes:
        raise EvidenceError("route evidence profile XDC hashes do not match its artifact map")
    return manifest


def _main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create")
    create.add_argument("--root", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--run-id", required=True)
    create.add_argument("--run-attempt", required=True)
    create.add_argument("--source-sha", required=True)
    create.add_argument("--test-mode", type=int, required=True)
    create.add_argument("--build-started-ns", type=int, required=True)
    create.add_argument("--vendor-input-sha256", required=True)
    create.add_argument("--adi-input-sha256", required=True)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("--run-id", required=True)
    verify.add_argument("--run-attempt", required=True)
    verify.add_argument("--source-sha", required=True)
    verify.add_argument("--test-mode", type=int, required=True)
    verify.add_argument("--profile", required=True)
    verify.add_argument("--build-started-ns", type=int, required=True)
    verify.add_argument("--vendor-input-sha256", required=True)
    verify.add_argument("--adi-input-sha256", required=True)
    verify.add_argument("--timing", type=Path, required=True)
    verify.add_argument("--drc", type=Path, required=True)
    verify.add_argument("--methodology", type=Path, required=True)
    verify.add_argument("--constraints", type=Path, required=True)
    verify.add_argument("--checkpoint", type=Path, required=True)
    verify.add_argument("--allow-relocated-mtime", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "create":
            manifest = create_manifest(
                args.root,
                run_id=args.run_id,
                run_attempt=args.run_attempt,
                source_sha=args.source_sha,
                test_mode=args.test_mode,
                build_started_ns=args.build_started_ns,
                vendor_input_sha256=args.vendor_input_sha256,
                adi_input_sha256=args.adi_input_sha256,
            )
            args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            print(f"Wrote route evidence manifest: {args.output}")
        else:
            manifest = verify_manifest(
                args.manifest,
                run_id=args.run_id,
                run_attempt=args.run_attempt,
                source_sha=args.source_sha,
                test_mode=args.test_mode,
                profile=args.profile,
                build_started_ns=args.build_started_ns,
                vendor_input_sha256=args.vendor_input_sha256,
                adi_input_sha256=args.adi_input_sha256,
                timing=args.timing,
                drc=args.drc,
                methodology=args.methodology,
                constraints=args.constraints,
                checkpoint=args.checkpoint,
                check_mtime=not args.allow_relocated_mtime,
            )
            print(
                f"Verified {manifest['profile']} route evidence from run "
                f"{manifest['run_id']}.{manifest['run_attempt']} "
                f"({manifest['source_sha']})."
            )
    except (EvidenceError, OSError) as exc:
        print(f"Route evidence rejected: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
