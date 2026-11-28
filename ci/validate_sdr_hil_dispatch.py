#!/usr/bin/env python3
"""Fail closed before SDR hardware access unless dispatch is explicitly approved."""

from __future__ import annotations

import os
import re
import sys


def validate_dispatch(values: dict[str, str]) -> None:
    ref = values.get("SDR_HIL_REF", "")
    ref_type = values.get("SDR_HIL_REF_TYPE", "")
    default_branch = values.get("SDR_HIL_DEFAULT_BRANCH", "")
    ref_protected = values.get("SDR_HIL_REF_PROTECTED", "").lower()
    sha = values.get("SDR_HIL_SHA", "")
    confirm_sha = values.get("SDR_HIL_CONFIRM_SHA", "")

    if values.get("SDR_HIL_PROBE_BOARD", "").lower() != "true":
        raise ValueError("probe_board must be explicitly enabled")
    if values.get("SDR_HIL_CONFIRM_BOARD_ACCESS", "").lower() != "true":
        raise ValueError("confirm_board_access must be explicitly enabled")
    if not default_branch:
        raise ValueError("GitHub did not provide the repository default branch")
    if ref_protected != "true":
        raise ValueError("the selected default branch must have GitHub branch protection")
    if ref_type != "branch" or ref != f"refs/heads/{default_branch}":
        raise ValueError("board access is allowed only from the repository default branch")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise ValueError("workflow commit SHA is missing or malformed")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", confirm_sha):
        raise ValueError("type the full 40-character workflow commit SHA to confirm board access")
    if confirm_sha.lower() != sha.lower():
        raise ValueError("typed SHA does not match the workflow commit")


def main() -> int:
    try:
        validate_dispatch(dict(os.environ))
    except ValueError as exc:
        print(f"SDR HIL dispatch refused: {exc}", file=sys.stderr)
        return 1
    print("SDR HIL confirmation passed for the protected default-branch commit.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
