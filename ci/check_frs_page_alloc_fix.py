#!/usr/bin/env python3
"""Fail closed unless the reviewed Linux 5.15 __free_pages fix is present once."""

from __future__ import annotations

import re
import sys
from pathlib import Path


FIX_MARKER = "int head = PageHead(page);"
OLD_RACY_CHECK = "else if (!PageHead(page))"
FIXED_CHECK = "else if (!head)"


def check_source(source: str) -> None:
    """Validate only the __free_pages body, rejecting drift and duplicates."""
    starts = list(re.finditer(
        r"(?m)^void __free_pages\(struct page \*page, unsigned int order\)\s*\{",
        source,
    ))
    if len(starts) != 1:
        raise ValueError(f"expected one __free_pages definition, found {len(starts)}")

    start = starts[0].start()
    end_marker = "EXPORT_SYMBOL(__free_pages);"
    end = source.find(end_marker, starts[0].end())
    if end < 0:
        raise ValueError("__free_pages export marker not found")
    body = source[start:end]

    marker_count = body.count(FIX_MARKER)
    if marker_count != 1:
        raise ValueError(f"expected PageHead snapshot exactly once in __free_pages, found {marker_count}")
    pagehead_calls = len(re.findall(r"\bPageHead\s*\(", body))
    if pagehead_calls != 1:
        raise ValueError(f"expected one PageHead call in __free_pages, found {pagehead_calls}")
    if OLD_RACY_CHECK in body:
        raise ValueError("racy post-put_page_testzero PageHead check is still present")
    if body.count(FIXED_CHECK) != 1:
        raise ValueError("fixed saved-head check is absent or duplicated")
    if body.index(FIX_MARKER) > body.index("if (put_page_testzero(page))"):
        raise ValueError("PageHead snapshot must precede put_page_testzero")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {Path(sys.argv[0]).name} path/to/mm/page_alloc.c", file=sys.stderr)
        return 2
    source_path = Path(sys.argv[1])
    try:
        check_source(source_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"page-allocator fix verification failed: {exc}", file=sys.stderr)
        return 1
    print("verified: __free_pages snapshots PageHead before dropping the ref, exactly once")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
