"""Clock-skew estimation and correction.

Each service records timestamps with its own clock. For a cross-service
parent -> child edge we know causal facts that must hold in *true* time:

* RPC (client span -> server span): the server span lies inside the client span.
  With d = offset(child service) - offset(parent service) this gives
      child.end - parent.end  <=  d  <=  child.start - parent.start
* messaging (producer -> consumer): the consumer starts after the producer
  starts, which only gives the upper bound  d <= child.start - parent.start.

Intersecting these intervals over every pair between the same two services
(within one trace, or across a whole batch of traces because clock offsets
change slowly) bounds the relative offset. We take the midpoint, then fix
every service's offset relative to the root service along a spanning tree
that prefers the narrowest intervals.

``jaeger_adjust`` is a baseline modelled on the per-span heuristic used by
common trace viewers: only when a server span falls outside its client span
is it shifted to sit in the middle of it.
"""
from __future__ import annotations

import heapq
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median

from .model import Trace

INF = math.inf


@dataclass
class Edge:
    a: str  # parent-side service
    b: str  # child-side service
    lo: float = -INF  # bounds on offset(b) - offset(a)
    hi: float = INF
    rpc_pairs: int = 0
    msg_pairs: int = 0
    mids: list[float] = field(default_factory=list)

    @property
    def consistent(self) -> bool:
        return self.lo <= self.hi

    @property
    def width(self) -> float:
        if self.rpc_pairs == 0:
            return INF
        if not self.consistent:
            return 1e18  # usable, but only as a last resort
        return self.hi - self.lo

    def estimate(self, policy: str = "midpoint") -> float:
        if self.rpc_pairs == 0:
            return self.hi  # messaging only: assume the minimum queue delay is ~0
        if not self.consistent:
            return median(self.mids)
        if policy == "minshift":
            # trust the clocks unless the evidence says otherwise: smallest |d| that fits
            return min(max(0.0, self.lo), self.hi)
        return (self.lo + self.hi) / 2


@dataclass
class SkewModel:
    reference: str | None
    offsets: dict[str, float]
    edges: list[Edge]
    unanchored: list[str]

    def offset(self, service: str) -> float:
        return self.offsets.get(service, 0.0)


def collect_edges(traces: list[Trace]) -> dict[tuple[str, str], Edge]:
    edges: dict[tuple[str, str], Edge] = {}
    for tr in traces:
        for sid in tr.walk():
            s = tr.spans[sid]
            if s.parent_id is None:
                continue
            p = tr.spans[s.parent_id]
            if p.service == s.service:
                continue
            # normalise orientation so (a, b) and (b, a) share one edge
            if (p.service, s.service) in edges or (s.service, p.service) not in edges:
                key, sign = (p.service, s.service), 1
            else:
                key, sign = (s.service, p.service), -1
            e = edges.setdefault(key, Edge(*key))
            upper = s.start - p.start  # d <= upper (child cannot start before parent)
            if s.kind == "consumer" or p.kind == "producer":
                e.msg_pairs += 1
                if sign == 1:
                    e.hi = min(e.hi, upper)
                else:
                    e.lo = max(e.lo, -upper)
                continue
            lower = s.end - p.end  # d >= lower (child cannot end after parent)
            e.rpc_pairs += 1
            if sign == 1:
                e.lo, e.hi = max(e.lo, lower), min(e.hi, upper)
                e.mids.append((lower + upper) / 2)
            else:
                e.lo, e.hi = max(e.lo, -upper), min(e.hi, -lower)
                e.mids.append(-(lower + upper) / 2)
    return edges


def estimate_offsets(traces: list[Trace], policy: str = "midpoint") -> SkewModel:
    edges = collect_edges(traces)
    roots = Counter(tr.root_span.service for tr in traces)
    services = {s.service for tr in traces for s in tr.spans.values()}
    if not roots:
        return SkewModel(None, {}, [], [])
    reference = sorted(roots.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    adj: dict[str, list[tuple[Edge, str, int]]] = defaultdict(list)
    for e in edges.values():
        adj[e.a].append((e, e.b, 1))
        adj[e.b].append((e, e.a, -1))
    offsets = {reference: 0.0}
    heap: list[tuple[float, int, str, str, float]] = []
    counter = 0

    def push(src: str) -> None:
        nonlocal counter
        for e, dst, sign in adj[src]:
            if dst not in offsets:
                counter += 1
                heapq.heappush(heap, (e.width, counter, src, dst, sign * e.estimate(policy)))

    push(reference)
    while heap:
        _, _, src, dst, delta = heapq.heappop(heap)
        if dst in offsets:
            continue
        offsets[dst] = offsets[src] + delta
        push(dst)
    unanchored = sorted(services - set(offsets))
    return SkewModel(reference, offsets, sorted(edges.values(), key=lambda e: (e.a, e.b)), unanchored)


def corrected_times(trace: Trace, model: SkewModel) -> dict[str, tuple[float, float]]:
    out = {}
    for sid, s in trace.spans.items():
        off = model.offset(s.service)
        out[sid] = (s.start - off, s.end - off)
    return out


def raw_times(trace: Trace) -> dict[str, tuple[float, float]]:
    return {sid: (float(s.start), float(s.end)) for sid, s in trace.spans.items()}


def jaeger_adjust(trace: Trace) -> dict[str, tuple[float, float]]:
    """Per-span baseline: shift a cross-service child only if it leaks outside its parent."""
    times = raw_times(trace)
    shift: dict[str, float] = {trace.root: 0.0}
    for sid in trace.walk():
        s = trace.spans[sid]
        if s.parent_id is None:
            continue
        p = trace.spans[s.parent_id]
        if p.service == s.service:
            shift[sid] = shift[s.parent_id]
        else:
            shift[sid] = 0.0
            if s.kind != "consumer" and p.kind != "producer":
                ps, pe = times[s.parent_id]
                ps, pe = ps + shift[s.parent_id], pe + shift[s.parent_id]
                cs, ce = times[sid]
                if cs < ps or ce > pe:
                    # centre the child in its parent (latency split evenly)
                    shift[sid] = (ps + (pe - ps - (ce - cs)) / 2) - cs if ce - cs <= pe - ps else ps - cs
    return {sid: (times[sid][0] + shift.get(sid, 0.0), times[sid][1] + shift.get(sid, 0.0))
            for sid in trace.spans}


METHODS = ("batch", "trace", "jaeger", "none")


def times_for(traces: list[Trace], method: str) -> list[dict[str, tuple[float, float]]]:
    if method == "none":
        return [raw_times(t) for t in traces]
    if method == "jaeger":
        return [jaeger_adjust(t) for t in traces]
    if method == "trace":
        return [corrected_times(t, estimate_offsets([t])) for t in traces]
    if method == "batch":
        model = estimate_offsets(traces)
        return [corrected_times(t, model) for t in traces]
    raise ValueError(f"unknown skew method {method!r}; choose from {METHODS}")
