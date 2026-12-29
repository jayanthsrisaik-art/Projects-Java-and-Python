"""Search = plan -> candidate docs from posting lists -> verify with ``re``.

Results are never wrong because of the index:

* the plan is a necessary condition, so filtering cannot drop a match;
* every candidate is verified by ``re`` on the file's current bytes;
* files changed, added or deleted since indexing are detected with a stat walk
  (size + mtime) and scanned directly or skipped, so a stale index costs time,
  not correctness.  ``trust_index=True`` skips the walk for speed.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .index import Index, read_text, walk
from .plan import Plan, plan
from .query import Query


@dataclass
class Hit:
    path: str
    line_no: int
    line: str


@dataclass
class SearchResult:
    plan: Plan
    hits: list[Hit]
    matched_files: list[str]
    stats: dict = field(default_factory=dict)


def candidate_ids(index: Index, q: Query) -> set[int]:
    if q.op == "all":
        return set(range(len(index.docs)))
    if q.op == "none":
        return set()
    if q.op == "tri":
        return set(index.doc_ids_with(q.tri))
    if q.op == "and":
        # Most selective first: cheap intersections, early exit on empty.
        parts = sorted(q.args, key=lambda a: _estimate(index, a))
        acc = candidate_ids(index, parts[0])
        for a in parts[1:]:
            if not acc:
                break
            acc &= candidate_ids(index, a)
        return acc
    out: set[int] = set()
    for a in q.args:
        out |= candidate_ids(index, a)
    return out


def _estimate(index: Index, q: Query) -> int:
    if q.op == "tri":
        return len(index.doc_ids_with(q.tri))
    if q.op == "and":
        return min(_estimate(index, a) for a in q.args)
    if q.op == "or":
        return sum(_estimate(index, a) for a in q.args)
    return len(index.docs) if q.op == "all" else 0


def compile_pattern(pattern: str, ignorecase: bool) -> re.Pattern:
    flags = re.MULTILINE | (re.IGNORECASE if ignorecase else 0)
    return re.compile(pattern, flags)


def match_lines(rx: re.Pattern, text: str, path: str, max_hits: int | None = None) -> list[Hit]:
    hits: list[Hit] = []
    last_line = -1
    line_starts = None
    for m in rx.finditer(text):
        if line_starts is None:
            line_starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]
        ln = _bisect_right(line_starts, m.start())
        if ln != last_line:
            last_line = ln
            start = line_starts[ln - 1]
            end = text.find("\n", start)
            hits.append(Hit(path, ln, text[start : end if end >= 0 else len(text)]))
            if max_hits is not None and len(hits) >= max_hits:
                break
    return hits


def _bisect_right(a: list[int], x: int) -> int:
    lo, hi = 0, len(a)
    while lo < hi:
        mid = (lo + hi) // 2
        if a[mid] <= x:
            lo = mid + 1
        else:
            hi = mid
    return lo


def search(
    index: Index,
    pattern: str,
    ignorecase: bool = False,
    trust_index: bool = False,
    query: Query | None = None,
    exclude: set[Path] | None = None,
    max_hits_per_file: int | None = None,
    files_only: bool = False,
) -> SearchResult:
    t0 = time.perf_counter()
    rx = compile_pattern(pattern, ignorecase)  # raises re.error for bad patterns
    p = plan(pattern, ignorecase)
    q = p.query if query is None else query
    t1 = time.perf_counter()
    cand = candidate_ids(index, q)
    t2 = time.perf_counter()
    root = Path(index.root)

    to_scan: dict[str, Path] = {}
    stale_scanned = deleted = 0
    if trust_index:
        for i in sorted(cand):
            d = index.docs[i]
            to_scan[d.path] = root / d.path
    else:
        by_path = {d.path: (i, d) for i, d in enumerate(index.docs)}
        for rel, path, st in walk(root, exclude):
            entry = by_path.pop(rel, None)
            if entry is None and index.skipped_files.get(rel, (None, None))[:2] == (st.st_size, st.st_mtime_ns):
                continue  # known binary/too-large file, unchanged
            if entry is None or entry[1].size != st.st_size or entry[1].mtime_ns != st.st_mtime_ns:
                to_scan[rel] = path  # new or modified since indexing: check directly
                stale_scanned += 1
            elif entry[0] in cand:
                to_scan[rel] = path
        deleted = len(by_path)
    t3 = time.perf_counter()

    hits: list[Hit] = []
    matched: list[str] = []
    for rel in sorted(to_scan):
        text, _ = read_text(to_scan[rel], index.max_bytes)
        if text is None:
            continue
        if files_only:
            if rx.search(text):
                matched.append(rel)
            continue
        file_hits = match_lines(rx, text, rel, max_hits_per_file)
        if file_hits:
            matched.append(rel)
            hits.extend(file_hits)
    t4 = time.perf_counter()
    stats = {
        "docs": len(index.docs),
        "candidates": len(cand),
        "verified": len(to_scan),
        "matched": len(matched),
        "stale_scanned": stale_scanned,
        "deleted": deleted,
        "ms_plan": round((t1 - t0) * 1000, 3),
        "ms_postings": round((t2 - t1) * 1000, 3),
        "ms_walk": round((t3 - t2) * 1000, 3),
        "ms_verify": round((t4 - t3) * 1000, 3),
    }
    return SearchResult(p, hits, matched, stats)


def full_scan(root: str | Path, pattern: str, ignorecase: bool = False, max_bytes: int = 1 << 20,
              exclude: set[Path] | None = None) -> list[str]:
    """Reference implementation: run ``re`` over every file. Returns matched paths."""
    rx = compile_pattern(pattern, ignorecase)
    out = []
    for rel, path, _ in walk(Path(root).resolve(), exclude):
        text, _ = read_text(path, max_bytes)
        if text is not None and rx.search(text):
            out.append(rel)
    return out
