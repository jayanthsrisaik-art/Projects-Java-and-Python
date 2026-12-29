"""Baseline prefilter: the longest required literal.

A common simple approach: take the top-level concatenation, find the longest
run of plain literal characters and require its trigrams.  Top-level
alternation, classes and optional pieces give up (scan everything).  It is
sound but weaker than the full planner; the benchmark compares the two.
"""

from __future__ import annotations

from .parse import Unsupported, parse
from .query import ALL, Query, string_query


def literal_query(pattern: str, ignorecase: bool = False) -> Query:
    try:
        node = parse(pattern, ignorecase)
    except Unsupported:
        return ALL
    items = node.kids if node.kind == "cat" else (node,)
    best = cur = ""
    for item in items:
        if item.kind == "chars" and len(item.chars) == 1:
            cur += next(iter(item.chars))
            best = max(best, cur, key=len)
        else:
            cur = ""
    return string_query(best) if len(best) >= 3 else ALL
