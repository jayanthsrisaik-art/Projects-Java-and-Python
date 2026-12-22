"""Span parsing, validation and trace assembly.

Times are integer microseconds. Every span carries the clock of the service
that recorded it, so timestamps from different services are not directly
comparable until skew is corrected (see ``skew.py``).
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

KINDS = ("server", "client", "internal", "producer", "consumer")
REQUIRED = ("trace_id", "span_id", "service", "name", "kind", "start_us", "end_us")


class SpanError(ValueError):
    """A span record is malformed."""


@dataclass(frozen=True)
class Span:
    trace_id: str
    span_id: str
    parent_id: str | None
    service: str
    name: str
    kind: str
    start: int
    end: int

    @property
    def op(self) -> str:
        return f"{self.service}:{self.name}"

    @property
    def duration(self) -> int:
        return self.end - self.start

    def to_dict(self) -> dict:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_id,
            "service": self.service,
            "name": self.name,
            "kind": self.kind,
            "start_us": self.start,
            "end_us": self.end,
        }


def parse_span(record: dict) -> Span:
    if not isinstance(record, dict):
        raise SpanError("span record must be a JSON object")
    missing = [k for k in REQUIRED if k not in record]
    if missing:
        raise SpanError(f"missing field(s): {', '.join(missing)}")
    for key in ("trace_id", "span_id", "service", "name"):
        if not isinstance(record[key], str) or not record[key]:
            raise SpanError(f"{key} must be a non-empty string")
    parent = record.get("parent_span_id")
    if parent in ("", None):
        parent = None
    elif not isinstance(parent, str):
        raise SpanError("parent_span_id must be a string or null")
    if parent == record["span_id"]:
        raise SpanError("span is its own parent")
    kind = record["kind"]
    if kind not in KINDS:
        raise SpanError(f"kind must be one of {KINDS}, got {kind!r}")
    start, end = record["start_us"], record["end_us"]
    for key, val in (("start_us", start), ("end_us", end)):
        if isinstance(val, bool) or not isinstance(val, int):
            raise SpanError(f"{key} must be an integer (microseconds)")
    if end < start:
        raise SpanError(f"end_us {end} is before start_us {start}")
    return Span(record["trace_id"], record["span_id"], parent, record["service"],
                record["name"], kind, start, end)


@dataclass
class Problem:
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


def load_jsonl(path: str) -> tuple[list[Span], list[Problem]]:
    spans: list[Span] = []
    problems: list[Problem] = []
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                spans.append(parse_span(json.loads(line)))
            except (json.JSONDecodeError, SpanError) as exc:
                problems.append(Problem(f"line {lineno}", str(exc)))
    return spans, problems


def write_jsonl(path: str, spans: Iterable[Span]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for s in spans:
            fh.write(json.dumps(s.to_dict(), separators=(",", ":")) + "\n")


@dataclass
class Trace:
    trace_id: str
    spans: dict[str, Span]
    root: str
    children: dict[str, list[str]] = field(default_factory=dict)
    unreachable: list[str] = field(default_factory=list)

    @property
    def root_span(self) -> Span:
        return self.spans[self.root]

    @property
    def latency(self) -> int:
        return self.root_span.duration

    def walk(self) -> list[str]:
        """Span ids reachable from the root, parents before children."""
        order, stack = [], [self.root]
        while stack:
            sid = stack.pop()
            order.append(sid)
            stack.extend(reversed(self.children.get(sid, [])))
        return order


def build_traces(spans: Iterable[Span]) -> tuple[list[Trace], list[Problem]]:
    """Group spans into traces.

    A trace needs exactly one root (a span without a parent) and unique span ids.
    Spans whose parent is missing (dropped by sampling, or a parent cycle) are
    reported and left out of the analysis together with their subtree.
    """
    by_trace: dict[str, list[Span]] = defaultdict(list)
    for s in spans:
        by_trace[s.trace_id].append(s)
    traces: list[Trace] = []
    problems: list[Problem] = []
    for tid in sorted(by_trace):
        group = by_trace[tid]
        ids: dict[str, Span] = {}
        dup = False
        for s in group:
            if s.span_id in ids:
                problems.append(Problem(f"trace {tid}", f"duplicate span_id {s.span_id}; trace skipped"))
                dup = True
                break
            ids[s.span_id] = s
        if dup:
            continue
        roots = [s.span_id for s in group if s.parent_id is None]
        if len(roots) != 1:
            problems.append(Problem(f"trace {tid}", f"expected exactly 1 root span, found {len(roots)}; trace skipped"))
            continue
        children: dict[str, list[str]] = defaultdict(list)
        for s in group:
            if s.parent_id is not None and s.parent_id in ids:
                children[s.parent_id].append(s.span_id)
        for kids in children.values():
            kids.sort(key=lambda c: (ids[c].start, c))
        trace = Trace(tid, ids, roots[0], dict(children))
        reachable = set(trace.walk())
        trace.unreachable = sorted(set(ids) - reachable)
        if trace.unreachable:
            problems.append(Problem(
                f"trace {tid}",
                f"{len(trace.unreachable)} span(s) not connected to the root (missing parent or cycle); excluded"))
        traces.append(trace)
    return traces, problems
