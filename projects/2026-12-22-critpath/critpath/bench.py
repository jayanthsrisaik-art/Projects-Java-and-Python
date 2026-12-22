"""Benchmark on synthetic traces with known ground truth.

1. Attribution accuracy: per skew level and correction method, how far the
   extracted critical path is from the true one (total-variation distance of
   per-span critical time, as a share of latency) and how often the top
   critical operation is right.
2. Speed-up targeting: halve one operation's own work, replay the same
   requests, and measure the true latency gain. Compare with the operation each
   ranking (inclusive time, self time, critical-path time) would pick.
"""
from __future__ import annotations

import json
from collections import defaultdict
from statistics import mean

from .model import build_traces
from .path import critical_path
from .report import analyze
from .skew import METHODS, corrected_times, estimate_offsets, times_for
from .synth import PARTIAL, checkout_topology, random_offsets, server_ops, simulate

SKEWS_MS = (0, 2, 10, 25)
TOPOLOGIES = {"full": (), "partial": PARTIAL}


def _traces(sts):
    traces, problems = build_traces([s for t in sts for s in t.spans])
    assert not problems, problems
    order = {t.trace_id: t for t in traces}
    return [order[s.trace_id] for s in sts]


def attribution(seeds, n) -> list[dict]:
    rows = []
    for topo, bare in TOPOLOGIES.items():
      root = checkout_topology(bare)
      for skew_ms in SKEWS_MS:
          for method in METHODS:
              tv, tv_op, top_ok, off_err = [], [], [], []
              for seed in seeds:
                  offs = random_offsets(root, skew_ms, seed)
                  sts = simulate(root, n, seed, offsets=offs)
                  traces = _traces(sts)
                  for tr, tm, st in zip(traces, times_for(traces, method), sts):
                      res = critical_path(tr, tm)
                      ids = set(res.per_span) | set(st.truth)
                      diff = sum(abs(res.per_span.get(i, 0.0) - st.truth.get(i, 0)) for i in ids)
                      tv.append(0.5 * diff / st.latency)
                      est_op, true_op = defaultdict(float), defaultdict(float)
                      for i, v in res.per_span.items():
                          est_op[tr.spans[i].op] += v
                      for i, v in st.truth.items():
                          true_op[tr.spans[i].op] += v
                      ops = set(est_op) | set(true_op)
                      tv_op.append(0.5 * sum(abs(est_op[o] - true_op[o]) for o in ops) / st.latency)
                      top_ok.append(max(est_op, key=est_op.get) == max(true_op, key=true_op.get))
                  if method in ("batch", "trace"):
                      models = [estimate_offsets(traces)] if method == "batch" else [estimate_offsets([t]) for t in traces]
                      ref = offs.get("gateway", 0)
                      for m in models:
                          for svc, est in m.offsets.items():
                              if svc not in ("gateway", "email"):  # email is messaging-only (one-sided bound)
                                  off_err.append(abs(est - (offs[svc] - ref)))
              rows.append({
                  "topology": topo, "skew_ms": skew_ms, "method": method,
                  "op_tv_pct": 100 * mean(tv_op),
                  "op_tv_p95_pct": 100 * sorted(tv_op)[int(0.95 * len(tv_op)) - 1],
                  "span_tv_pct": 100 * mean(tv),
                  "top_op_pct": 100 * mean(top_ok),
                  "offset_mae_ms": (mean(off_err) / 1000) if off_err else None,
              })
    return rows


def _op_error(tr, res, st) -> float:
    err = defaultdict(float)
    for i, v in res.per_span.items():
        err[tr.spans[i].op] += v
    for i, v in st.truth.items():
        err[tr.spans[i].op] -= v
    return 0.5 * sum(abs(x) for x in err.values()) / st.latency


def ablation(seeds, n) -> list[dict]:
    """Offset point estimate inside the feasible interval: midpoint vs smallest shift."""
    root = checkout_topology(PARTIAL)
    rows = []
    for skew_ms in SKEWS_MS:
        row = {"skew_ms": skew_ms}
        for policy in ("midpoint", "minshift"):
            errs = []
            for seed in seeds:
                sts = simulate(root, n, seed, offsets=random_offsets(root, skew_ms, seed))
                traces = _traces(sts)
                model = estimate_offsets(traces, policy)
                for tr, st in zip(traces, sts):
                    errs.append(_op_error(tr, critical_path(tr, corrected_times(tr, model)), st))
            row[policy] = 100 * mean(errs)
        rows.append(row)
    return rows


def speedup(seeds, n, skew_ms=10, factor=0.5) -> dict:
    root = checkout_topology(PARTIAL)
    ops = server_ops(root)
    gain = defaultdict(list)
    methods = ("inclusive", "self", "critical_none", "critical_jaeger", "critical_batch")
    scores = {m: defaultdict(list) for m in methods}
    for seed in seeds:
        offs = random_offsets(root, skew_ms, seed)
        base = simulate(root, n, seed, offsets=offs)
        base_lat = mean(t.latency for t in base)
        traces = _traces(base)
        rep = {o["op"]: o for o in analyze(traces, "batch")["ops"]}
        raw = {o["op"]: o for o in analyze(traces, "none")["ops"]}
        jag = {o["op"]: o for o in analyze(traces, "jaeger")["ops"]}
        for op in ops:
            fast = simulate(root, n, seed, offsets=offs, speedup={op: factor})
            gain[op].append((base_lat - mean(t.latency for t in fast)) / 1000)
            scores["inclusive"][op].append(rep[op]["inclusive_ms_per_trace"])
            scores["self"][op].append(rep[op]["self_ms_per_trace"])
            scores["critical_batch"][op].append(rep[op]["cp_ms_per_trace"])
            scores["critical_jaeger"][op].append(jag[op]["cp_ms_per_trace"])
            scores["critical_none"][op].append(raw[op]["cp_ms_per_trace"])
    true_gain = {op: mean(v) for op, v in gain.items()}
    best = max(true_gain, key=true_gain.get)
    picks = {}
    for m, sc in scores.items():
        avg = {op: mean(v) for op, v in sc.items()}
        pick = max(avg, key=avg.get)
        ranked = sorted(ops, key=lambda o: -avg[o])
        picks[m] = {"pick": pick, "true_gain_ms": true_gain[pick],
                    "regret_ms": true_gain[best] - true_gain[pick],
                    "rank_of_best": ranked.index(best) + 1}
    table = [{"op": op, "true_gain_ms": true_gain[op],
              "critical_ms": mean(scores["critical_batch"][op]),
              "critical_x_factor_ms": (1 - factor) * mean(scores["critical_batch"][op]),
              "critical_none_ms": mean(scores["critical_none"][op]),
              "inclusive_ms": mean(scores["inclusive"][op]),
              "self_ms": mean(scores["self"][op])}
             for op in sorted(ops, key=lambda o: -true_gain[o])]
    return {"skew_ms": skew_ms, "factor": factor, "best": best, "picks": picks, "table": table}


def to_markdown(attr: list[dict], sp: dict, seeds, n, abl: list[dict] | None = None) -> str:
    out = [f"# critpath benchmark", "",
           f"Synthetic checkout traces, seeds {list(seeds)}, {n} traces per seed "
           f"(regenerate with `python -m critpath bench`).", "",
           "## Critical-path attribution vs ground truth", "",
           "Operation error = share of latency credited to the wrong operation (total-variation distance "
           "between true and extracted critical time per operation; 0 is perfect). Span error is the same "
           "per individual span, which also counts swaps between identical parallel calls.", "",
           "Topology `full`: every RPC has a client span. `partial`: calls to inventory, recs and tax "
           "have no client span (uninstrumented HTTP client), so sibling spans from different hosts are compared directly.", "",
           "| topology | clock skew | correction | operation error (mean) | operation error (p95) | span error (mean) | top operation correct | offset MAE (ms) |",
           "|---|---:|---|---:|---:|---:|---:|---:|"]
    for r in attr:
        mae = "–" if r["offset_mae_ms"] is None else f"{r['offset_mae_ms']:.3f}"
        out.append(f"| {r['topology']} | ±{r['skew_ms']} ms | {r['method']} | {r['op_tv_pct']:.2f}% | {r['op_tv_p95_pct']:.2f}% | {r['span_tv_pct']:.2f}% | "
                   f"{r['top_op_pct']:.1f}% | {mae} |")
    if abl:
        out += ["", "### Ablation: offset point estimate (partial topology, batch, mean operation error)", "",
                "| clock skew | midpoint of feasible interval | smallest shift that fits |", "|---:|---:|---:|"]
        for r in abl:
            out.append(f"| ±{r['skew_ms']} ms | {r['midpoint']:.2f}% | {r['minshift']:.2f}% |")
    out += ["", f"## Which operation to speed up? (own work × {sp['factor']}, partial topology, ±{sp['skew_ms']} ms skew)", "",
            "True gain = mean latency drop when the same requests are replayed with that operation's own work scaled. "
            "Critical columns use batch correction unless marked.", "",
            "| operation | true gain ms | critical ms/trace | critical × (1−factor) | critical, no correction | inclusive ms/trace | self ms/trace |",
            "|---|---:|---:|---:|---:|---:|---:|"]
    for r in sp["table"]:
        out.append(f"| {r['op']} | {r['true_gain_ms']:.2f} | {r['critical_ms']:.2f} | "
                   f"{r['critical_x_factor_ms']:.2f} | {r['critical_none_ms']:.2f} | {r['inclusive_ms']:.2f} | {r['self_ms']:.2f} |")
    out += ["", f"Best target (measured): **{sp['best']}**", "",
            "| ranking | picks | true gain ms | regret ms | rank given to best |", "|---|---|---:|---:|---:|"]
    for m, p in sp["picks"].items():
        out.append(f"| {m} | {p['pick']} | {p['true_gain_ms']:.2f} | {p['regret_ms']:.2f} | {p['rank_of_best']} |")
    return "\n".join(out) + "\n"


def run(seeds=(1, 2, 3, 4, 5), n=400, out_md=None, out_json=None) -> str:
    attr = attribution(seeds, n)
    abl = ablation(seeds, n)
    sp = speedup(seeds, n)
    md = to_markdown(attr, sp, seeds, n, abl)
    if out_md:
        with open(out_md, "w", encoding="utf-8") as fh:
            fh.write(md)
    if out_json:
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump({"seeds": list(seeds), "traces_per_seed": n, "attribution": attr,
                       "ablation": abl, "speedup": sp},
                      fh, indent=2)
    return md
