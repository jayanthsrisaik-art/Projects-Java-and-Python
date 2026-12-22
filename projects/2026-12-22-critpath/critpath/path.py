"""Critical-path extraction and time attribution.

The critical path of a trace is the chain of work that determines the root
span's latency. Walking backwards from the end of a span, the child that
finished last (before the cursor) was what the span was waiting for; the time
between that child's end and the cursor was the span's own work. The cursor
then jumps to that child's start and the walk repeats. Each chosen child is
explored recursively, limited to the part of it that overlaps the cursor.

Children that do not block their parent are *detached* and left off the path:
consumer spans (messaging), children of producer spans, and children that
start at or after their parent ended (fire-and-forget work). Remaining
children are clamped into their parent's interval, which absorbs any
residual clock skew.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .model import Trace

Times = dict[str, tuple[float, float]]


def is_detached(trace: Trace, times: Times, child: str) -> bool:
    c = trace.spans[child]
    p = trace.spans[c.parent_id]  # type: ignore[index]
    if c.kind == "consumer" or p.kind == "producer":
        return True
    return times[child][0] >= times[c.parent_id][1]  # type: ignore[index]


@dataclass
class PathResult:
    trace_id: str
    latency: float
    per_span: dict[str, float]                 # critical-path time owned by each span
    segments: list[tuple[str, float, float]]   # (span_id, start, end) in corrected time
    self_time: dict[str, float] = field(default_factory=dict)
    detached: list[str] = field(default_factory=list)

    def by_op(self, trace: Trace) -> dict[str, float]:
        out: dict[str, float] = defaultdict(float)
        for sid, t in self.per_span.items():
            out[trace.spans[sid].op] += t
        return dict(out)


def _union_length(intervals: list[tuple[float, float]]) -> float:
    total, cur_s, cur_e = 0.0, None, None
    for s, e in sorted(intervals):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += cur_e - cur_s
    return total


def critical_path(trace: Trace, times: Times) -> PathResult:
    root = trace.root
    rs, re_ = times[root]
    eff: dict[str, tuple[float, float]] = {root: (rs, re_)}
    sync_kids: dict[str, list[str]] = {}
    detached: list[str] = []
    self_time: dict[str, float] = {}

    # effective (clamped) intervals, top-down
    for sid in trace.walk():
        if sid not in eff:  # inside a detached subtree: keep own times
            eff[sid] = times[sid]
        ps, pe = eff[sid]
        kids = []
        for c in trace.children.get(sid, []):
            if is_detached(trace, times, c):
                detached.append(c)
                eff[c] = times[c]
                continue
            cs, ce = max(times[c][0], ps), min(times[c][1], pe)
            if ce < cs:
                ce = cs
            eff[c] = (cs, ce)
            kids.append(c)
        sync_kids[sid] = kids
        self_time[sid] = (pe - ps) - _union_length([eff[c] for c in kids if eff[c][1] > eff[c][0]])

    per_span: dict[str, float] = defaultdict(float)
    segments: list[tuple[str, float, float]] = []
    stack = [(root, re_)]
    while stack:
        sid, limit = stack.pop()
        start, end = eff[sid]
        cursor = min(end, limit)
        candidates = [c for c in sync_kids[sid] if eff[c][1] > eff[c][0]]
        while True:
            best, best_key = None, None
            for c in candidates:
                cs, ce = eff[c]
                if cs >= cursor:
                    continue
                key = (min(ce, cursor), cs, c)
                if best_key is None or key > best_key:
                    best, best_key = c, key
            if best is None:
                break
            child_end = best_key[0]
            if cursor > child_end:
                segments.append((sid, child_end, cursor))
                per_span[sid] += cursor - child_end
            stack.append((best, child_end))
            cursor = eff[best][0]
            candidates.remove(best)
        if cursor > start:
            segments.append((sid, start, cursor))
            per_span[sid] += cursor - start
    segments.sort(key=lambda seg: (seg[1], seg[2]))
    return PathResult(trace.trace_id, re_ - rs, dict(per_span), segments, self_time, detached)
