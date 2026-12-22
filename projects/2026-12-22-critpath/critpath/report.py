"""Aggregate critical-path reports and single-trace waterfalls."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

from .model import Trace
from .path import PathResult, critical_path
from .skew import times_for


def quantile(values: list[float], q: float) -> float:
    """Nearest-rank quantile (q in (0, 1])."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


@dataclass
class OpRow:
    op: str
    spans: int
    cp_us: float
    slow_cp_us: float
    inclusive_us: float
    self_us: float


def analyze(traces: list[Trace], method: str = "batch", slow_quantile: float = 0.9) -> dict:
    times = times_for(traces, method)
    results: list[PathResult] = [critical_path(t, tm) for t, tm in zip(traces, times)]
    latencies = [r.latency for r in results]
    threshold = quantile(latencies, slow_quantile)
    rows: dict[str, OpRow] = {}
    total_cp = sum(latencies)
    slow_total = sum(lat for lat in latencies if lat >= threshold)
    async_spans = 0
    async_tail = 0.0
    for tr, tm, res in zip(traces, times, results):
        slow = res.latency >= threshold
        root_end = tm[tr.root][1]
        for sid in tr.walk():
            s = tr.spans[sid]
            row = rows.setdefault(s.op, OpRow(s.op, 0, 0.0, 0.0, 0.0, 0.0))
            row.spans += 1
            row.inclusive_us += s.duration
            row.self_us += res.self_time.get(sid, 0.0)
            cp = res.per_span.get(sid, 0.0)
            row.cp_us += cp
            if slow:
                row.slow_cp_us += cp
        async_spans += len(res.detached)
        for d in res.detached:
            async_tail += max(0.0, max(tm[x][1] for x in _subtree(tr, d)) - root_end)
    ordered = sorted(rows.values(), key=lambda r: (-r.cp_us, r.op))
    n = len(traces)
    return {
        "skew_method": method,
        "traces": n,
        "latency_ms": {
            "p50": quantile(latencies, 0.5) / 1000,
            "p90": quantile(latencies, 0.9) / 1000,
            "max": max(latencies, default=0) / 1000,
        },
        "slow_quantile": slow_quantile,
        "slow_traces": sum(1 for lat in latencies if lat >= threshold),
        "detached_spans": async_spans,
        "async_tail_ms_per_trace": (async_tail / n / 1000) if n else 0.0,
        "ops": [
            {
                "op": r.op,
                "spans": r.spans,
                "cp_ms_per_trace": r.cp_us / n / 1000,
                "cp_share": r.cp_us / total_cp if total_cp else 0.0,
                "slow_cp_share": r.slow_cp_us / slow_total if slow_total else 0.0,
                "inclusive_ms_per_trace": r.inclusive_us / n / 1000,
                "self_ms_per_trace": r.self_us / n / 1000,
            }
            for r in ordered
        ],
    }


def _subtree(tr: Trace, sid: str) -> list[str]:
    out, stack = [], [sid]
    while stack:
        x = stack.pop()
        out.append(x)
        stack.extend(tr.children.get(x, []))
    return out


def format_report(rep: dict, top: int = 10) -> str:
    lat = rep["latency_ms"]
    lines = [
        f"traces: {rep['traces']}   skew correction: {rep['skew_method']}",
        f"latency ms: p50 {lat['p50']:.2f}  p90 {lat['p90']:.2f}  max {lat['max']:.2f}",
        f"slow traces (>= p{round(rep['slow_quantile'] * 100)}): {rep['slow_traces']}   "
        f"detached async spans: {rep['detached_spans']} "
        f"(run {rep['async_tail_ms_per_trace']:.2f} ms/trace past the response)",
        "",
        f"{'operation':<28}{'spans':>6}{'crit ms/tr':>11}{'crit %':>8}{'slow crit %':>12}"
        f"{'incl ms/tr':>11}{'self ms/tr':>11}",
    ]
    for o in rep["ops"][:top]:
        lines.append(
            f"{o['op'][:27]:<28}{o['spans']:>6}{o['cp_ms_per_trace']:>11.2f}{o['cp_share'] * 100:>7.1f}%"
            f"{o['slow_cp_share'] * 100:>11.1f}%{o['inclusive_ms_per_trace']:>11.2f}{o['self_ms_per_trace']:>11.2f}")
    if len(rep["ops"]) > top:
        lines.append(f"... {len(rep['ops']) - top} more operation(s)")
    return "\n".join(lines)


def format_waterfall(tr: Trace, times: dict[str, tuple[float, float]], width: int = 48) -> str:
    res = critical_path(tr, times)
    t0 = times[tr.root][0]
    t_end = max(max(e for _, e in times.values()), times[tr.root][1])
    span_total = max(t_end - t0, 1)
    scale = width / span_total
    depth = {tr.root: 0}
    for sid in tr.walk():
        for c in tr.children.get(sid, []):
            depth[c] = depth[sid] + 1
    cp_cells: dict[str, set[int]] = defaultdict(set)
    for sid, a, b in res.segments:
        for i in range(int((a - t0) * scale), max(int((a - t0) * scale) + 1, int(round((b - t0) * scale)))):
            cp_cells[sid].add(min(width - 1, i))
    detached = set()
    for d in res.detached:
        detached.update(_subtree(tr, d))
    lines = [f"trace {tr.trace_id}  latency {res.latency / 1000:.2f} ms  "
             f"('#' = on critical path, '=' = waiting/overlapped, '~' = detached async)"]
    for sid in tr.walk():
        s = tr.spans[sid]
        a, b = times[sid]
        lo = int((a - t0) * scale)
        hi = max(lo + 1, int(round((b - t0) * scale)))
        bar = [" "] * width
        for i in range(max(0, lo), min(width, hi)):
            bar[i] = "~" if sid in detached else ("#" if i in cp_cells[sid] else "=")
        label = ("  " * depth[sid] + s.op)[:34]
        cp = res.per_span.get(sid, 0.0)
        lines.append(f"{label:<35}|{''.join(bar)}| {s.duration / 1000:7.2f} ms  crit {cp / 1000:6.2f}")
    return "\n".join(lines)
