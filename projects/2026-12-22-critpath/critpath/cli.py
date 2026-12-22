"""Command-line interface: analyze, trace, skew, synth, bench."""
from __future__ import annotations

import argparse
import json
import sys

from . import bench
from .model import build_traces, load_jsonl, write_jsonl
from .report import analyze, format_report, format_waterfall
from .skew import METHODS, estimate_offsets, times_for
from .synth import PARTIAL, checkout_topology, random_offsets, simulate


def _load(path: str, quiet: bool = False):
    spans, problems = load_jsonl(path)
    traces, more = build_traces(spans)
    problems += more
    if problems and not quiet:
        for p in problems[:20]:
            print(f"warning: {p}", file=sys.stderr)
        if len(problems) > 20:
            print(f"warning: ... {len(problems) - 20} more", file=sys.stderr)
    return traces, problems


def cmd_analyze(a) -> int:
    traces, problems = _load(a.input)
    if not traces:
        print("error: no usable traces", file=sys.stderr)
        return 2
    rep = analyze(traces, a.skew, a.slow_quantile)
    rep["problems"] = [str(p) for p in problems]
    if a.json:
        print(json.dumps(rep, indent=2, sort_keys=True))
    else:
        print(format_report(rep, a.top))
    return 1 if (a.strict and problems) else 0


def cmd_trace(a) -> int:
    traces, _ = _load(a.input)
    idx = {t.trace_id: i for i, t in enumerate(traces)}
    if a.trace_id not in idx:
        print(f"error: trace {a.trace_id!r} not found", file=sys.stderr)
        return 2
    # batch correction uses every trace in the file, then shows one
    times = times_for(traces, a.skew)[idx[a.trace_id]] if a.skew == "batch" else \
        times_for([traces[idx[a.trace_id]]], a.skew)[0]
    print(format_waterfall(traces[idx[a.trace_id]], times))
    return 0


def cmd_skew(a) -> int:
    traces, _ = _load(a.input)
    model = estimate_offsets(traces)
    if a.json:
        print(json.dumps({
            "reference": model.reference,
            "offsets_ms": {k: v / 1000 for k, v in sorted(model.offsets.items())},
            "unanchored": model.unanchored,
            "edges": [{"a": e.a, "b": e.b, "rpc_pairs": e.rpc_pairs, "msg_pairs": e.msg_pairs,
                       "lo_ms": None if e.lo == float("-inf") else e.lo / 1000,
                       "hi_ms": None if e.hi == float("inf") else e.hi / 1000,
                       "consistent": e.consistent} for e in model.edges],
        }, indent=2))
        return 0
    print(f"reference service: {model.reference} (offset 0)")
    print(f"{'service':<14}{'offset ms':>11}")
    for svc, off in sorted(model.offsets.items()):
        print(f"{svc:<14}{off / 1000:>11.3f}")
    print()
    print(f"{'edge':<26}{'rpc':>6}{'msg':>6}{'bound ms':>24}  note")
    for e in model.edges:
        lo = "-inf" if e.lo == float("-inf") else f"{e.lo / 1000:.3f}"
        hi = "+inf" if e.hi == float("inf") else f"{e.hi / 1000:.3f}"
        note = "" if e.consistent else "INCONSISTENT (median of pair midpoints used)"
        if e.rpc_pairs == 0:
            note = "messaging only: upper bound used"
        print(f"{e.a + ' -> ' + e.b:<26}{e.rpc_pairs:>6}{e.msg_pairs:>6}{'[' + lo + ', ' + hi + ']':>24}  {note}")
    for svc in model.unanchored:
        print(f"warning: {svc} has no edge to the reference service; offset assumed 0")
    return 0


def cmd_synth(a) -> int:
    root = checkout_topology(PARTIAL if a.partial else ())
    offs = random_offsets(root, a.skew_ms, a.seed)
    sts = simulate(root, a.traces, a.seed, offsets=offs)
    write_jsonl(a.output, [s for t in sts for s in t.spans])
    if a.truth:
        with open(a.truth, "w", encoding="utf-8") as fh:
            json.dump({"clock_offsets_us": offs,
                       "traces": {t.trace_id: {"latency_us": t.latency, "critical_us": t.truth} for t in sts}},
                      fh, indent=1, sort_keys=True)
    print(f"wrote {sum(len(t.spans) for t in sts)} spans in {len(sts)} traces to {a.output}")
    return 0


def cmd_bench(a) -> int:
    seeds = tuple(range(1, a.seeds + 1))
    print(bench.run(seeds, a.traces, a.out_md, a.out_json))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="critpath", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="aggregate critical-path report for a span file")
    p.add_argument("input")
    p.add_argument("--skew", choices=METHODS, default="batch")
    p.add_argument("--slow-quantile", type=float, default=0.9)
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--json", action="store_true")
    p.add_argument("--strict", action="store_true", help="exit 1 if any span or trace was rejected")
    p.set_defaults(fn=cmd_analyze)

    p = sub.add_parser("trace", help="waterfall of one trace with its critical path")
    p.add_argument("input")
    p.add_argument("trace_id")
    p.add_argument("--skew", choices=METHODS, default="batch")
    p.set_defaults(fn=cmd_trace)

    p = sub.add_parser("skew", help="estimated per-service clock offsets")
    p.add_argument("input")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_skew)

    p = sub.add_parser("synth", help="generate synthetic checkout traces")
    p.add_argument("output")
    p.add_argument("--traces", type=int, default=200)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--skew-ms", type=float, default=25.0)
    p.add_argument("--partial", action="store_true",
                   help="calls to inventory, recs and tax get no client span (uninstrumented caller)")
    p.add_argument("--truth", help="also write ground truth JSON here")
    p.set_defaults(fn=cmd_synth)

    p = sub.add_parser("bench", help="ground-truth benchmark")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--traces", type=int, default=400)
    p.add_argument("--out-md")
    p.add_argument("--out-json")
    p.set_defaults(fn=cmd_bench)

    a = ap.parse_args(argv)
    if getattr(a, "slow_quantile", 0.5) is not None and not 0 < getattr(a, "slow_quantile", 0.5) <= 1:
        ap.error("--slow-quantile must be in (0, 1]")
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
