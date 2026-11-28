#!/usr/bin/env python3
"""Allow only known clang-vs-GCC Kconfig deltas for experimental builds."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ALLOWED_OPTIONS = {
    # Tool/compiler identity and capability probes rewritten by olddefconfig.
    "CONFIG_AS_IS_GNU",
    "CONFIG_AS_IS_LLVM",
    "CONFIG_AS_VERSION",
    "CONFIG_CC_CAN_LINK",
    "CONFIG_CC_CAN_LINK_STATIC",
    "CONFIG_CC_HAS_ASM_GOTO_OUTPUT",
    "CONFIG_CC_HAS_ASM_INLINE",
    "CONFIG_CC_HAS_AUTO_VAR_INIT_PATTERN",
    "CONFIG_CC_HAS_WORKING_NOSANITIZE_ADDRESS",
    "CONFIG_CC_IS_CLANG",
    "CONFIG_CC_IS_GCC",
    "CONFIG_CC_VERSION_TEXT",
    "CONFIG_CLANG_VERSION",
    "CONFIG_GCC_VERSION",
    "CONFIG_LD_IS_BFD",
    "CONFIG_LD_IS_LLD",
    "CONFIG_LD_VERSION",
    "CONFIG_LLD_VERSION",
    "CONFIG_PAHOLE_HAS_SPLIT_BTF",
    "CONFIG_TOOLS_SUPPORT_RELR",
    "CONFIG_HAVE_FUNCTION_GRAPH_TRACER",
    # Clang cannot load GCC plugins: per-task canary randomization is lost.
    "CONFIG_GCC_PLUGINS",
    "CONFIG_GCC_PLUGIN_ARM_SSP_PER_TASK",
    "CONFIG_STACKPROTECTOR_PER_TASK",
}

# Intentional, narrow addition required by the dual-DMA FRS image. This is
# reported in the build manifest and is not treated as arbitrary stock drift.
EXPECTED_FRS_IMAGE_OPTIONS = {"CONFIG_FRS_AUDIO_IIO"}


def parse(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^(?:# )?(CONFIG_[A-Z0-9_]+)(?:=(.*)| is not set)$", line)
        if match:
            result[match.group(1)] = match.group(2) if match.group(2) is not None else "n"
    return result


def changed_options(stock_path: Path, built_path: Path) -> list[str]:
    stock, built = parse(stock_path), parse(built_path)
    return sorted(
        key
        for key in stock.keys() | built.keys()
        if stock.get(key, "n") != built.get(key, "n")
    )


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} STOCK_CONFIG BUILT_CONFIG", file=sys.stderr)
        return 2
    changed = changed_options(Path(sys.argv[1]), Path(sys.argv[2]))
    unexpected = sorted(set(changed) - ALLOWED_OPTIONS - EXPECTED_FRS_IMAGE_OPTIONS)
    if unexpected:
        print("Unexpected kernel config drift: " + ", ".join(unexpected), file=sys.stderr)
        return 1
    print("\n".join(changed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
