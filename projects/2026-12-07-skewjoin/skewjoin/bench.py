"""Benchmark: skewjoin vs plain hash, blanket salting and broadcast.

Every run is checked against the SQLite reference join (row count + an
order-independent digest of all output rows).  Load numbers are measured from
the actual shuffle; seconds are measured per partition with perf_counter while
joining partitions one after another in a single process, so "max partition
seconds" is a straggler proxy, not a cluster wall-clock.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from .data import SCENARIOS
from .execute import BlanketSaltRouter, BroadcastRouter, HashRouter, PlanRouter, run_join
from .oracle import sqlite_join
from .plan import build_plan, profile_pair

PARTITIONS = 16
SEEDS = (0, 1, 2)
METRICS = ("correct", "imbalance", "max_work", "shuffled_rows", "max_seconds",
           "total_seconds", "plan_seconds", "hot_keys", "est_max_error")


def _strategies(left, lk, right, rk, jt, seed):
    yield "hash", HashRouter(PARTITIONS, jt), {}
    yield "blanket-salt x8", BlanketSaltRouter(PARTITIONS, jt, 8), {}
    yield "broadcast right", BroadcastRouter(PARTITIONS, jt), {}
    for label, rate, exact in (("skewjoin 10% sample, no exact pass", 0.10, False),
                               ("skewjoin 1% sample", 0.01, True),
                               ("skewjoin 10% sample", 0.10, True),
                               ("skewjoin exact counts", 1.0, True)):
        t0 = time.perf_counter()
        lp, rp = profile_pair(left, lk, right, rk, rate, seed=100 + seed, exact_pass=exact)
        plan = build_plan(lp, rp, PARTITIONS, jt)
        secs = time.perf_counter() - t0
        yield label, PlanRouter(plan), {"plan_seconds": secs, "hot_keys": len(plan.hot),
                                        "est_max_work": plan.est_max_work}


def run(seeds=SEEDS, scenarios=None, out_dir: str | Path | None = None, log=print) -> dict:
    scenarios = scenarios or list(SCENARIOS)
    raw = []
    for sc in scenarios:
        for seed in seeds:
            left, lk, right, rk, jt = SCENARIOS[sc](seed)
            ref_count, ref_digest, _ = sqlite_join(left, lk, right, rk, jt)
            for label, router, extra in _strategies(left, lk, right, rk, jt, seed):
                res = run_join(left, lk, right, rk, router)
                row = {
                    "scenario": sc, "seed": seed, "join": jt, "strategy": label,
                    "left_rows": len(left), "right_rows": len(right), "output_rows": res.output_rows,
                    "correct": res.output_rows == ref_count and res.digest == ref_digest,
                    "imbalance": res.imbalance(), "max_work": res.max_work(),
                    "shuffled_rows": res.shuffled_rows, "max_seconds": res.max_seconds,
                    "total_seconds": res.total_seconds,
                    "plan_seconds": extra.get("plan_seconds", 0.0),
                    "hot_keys": extra.get("hot_keys", 0),
                }
                if "est_max_work" in extra:
                    row["est_max_error"] = extra["est_max_work"] / res.max_work() - 1
                raw.append(row)
                log(f"{sc:9s} seed={seed} {label:36s} ok={row['correct']} "
                    f"imb={row['imbalance']:.2f} max_work={row['max_work']:.0f} "
                    f"shuffled={row['shuffled_rows']} max_s={row['max_seconds']:.4f}")
    summary = summarize(raw)
    report = {"partitions": PARTITIONS, "seeds": list(seeds), "summary": summary, "runs": raw}
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "benchmark.json").write_text(json.dumps(report, indent=2))
        (out / "benchmark.md").write_text(to_markdown(report))
    return report


def summarize(raw: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in raw:
        groups.setdefault((r["scenario"], r["strategy"]), []).append(r)
    out = []
    for (sc, strat), rows in groups.items():
        s = {"scenario": sc, "strategy": strat, "runs": len(rows),
             "all_correct": all(r["correct"] for r in rows)}
        for m in ("imbalance", "max_work", "shuffled_rows", "max_seconds", "total_seconds",
                  "plan_seconds", "hot_keys"):
            s[m] = statistics.mean(r[m] for r in rows)
        if all("est_max_error" in r for r in rows):
            s["est_max_abs_error"] = statistics.mean(abs(r["est_max_error"]) for r in rows)
        out.append(s)
    return out


def to_markdown(report: dict) -> str:
    lines = [f"# skewjoin benchmark ({report['partitions']} partitions, seeds {report['seeds']})", "",
             "Means over seeds. `imbalance` = slowest partition work / mean partition work "
             "(1.00 is perfect). Work = input rows + output rows per partition. Seconds are "
             "measured per partition on one process (straggler proxy).", ""]
    by_sc: dict[str, list[dict]] = {}
    for s in report["summary"]:
        by_sc.setdefault(s["scenario"], []).append(s)
    for sc, rows in by_sc.items():
        r0 = next(r for r in report["runs"] if r["scenario"] == sc)
        lines += [f"## {sc} ({r0['join'].upper()} join, {r0['left_rows']:,} x {r0['right_rows']:,} rows)", "",
                  "| strategy | correct | imbalance | max partition work | shuffled rows | "
                  "max partition s | total join s | plan s | hot keys | est. max error |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for s in rows:
            err = f"{s['est_max_abs_error']:.1%}" if "est_max_abs_error" in s else "–"
            lines.append(
                f"| {s['strategy']} | {'yes' if s['all_correct'] else 'NO'} | {s['imbalance']:.2f} | "
                f"{s['max_work']:,.0f} | {s['shuffled_rows']:,.0f} | {s['max_seconds']:.4f} | "
                f"{s['total_seconds']:.3f} | {s['plan_seconds']:.3f} | {s['hot_keys']:.1f} | {err} |")
        lines.append("")
    return "\n".join(lines)
