"""Command line: gen | plan | explain | run | bench."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import bench
from .data import SCENARIOS
from .execute import HashRouter, PlanRouter, run_join
from .oracle import sqlite_join
from .plan import Plan, build_plan, profile_pair
from .table import Table, read_csv, write_csv


def _join_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--left", required=True)
    p.add_argument("--left-key", required=True)
    p.add_argument("--right", required=True)
    p.add_argument("--right-key", required=True)


def cmd_gen(a) -> int:
    left, lk, right, rk, jt = SCENARIOS[a.scenario](a.seed)
    out = Path(a.out)
    write_csv(left, out / f"{left.name}.csv")
    write_csv(right, out / f"{right.name}.csv")
    print(json.dumps({"left": str(out / f"{left.name}.csv"), "left_key": lk,
                      "right": str(out / f"{right.name}.csv"), "right_key": rk, "join": jt}))
    return 0


def cmd_plan(a) -> int:
    left, right = read_csv(a.left), read_csv(a.right)
    lp, rp = profile_pair(left, a.left_key, right, a.right_key, a.sample_rate, a.seed)
    plan = build_plan(lp, rp, a.partitions, a.join, a.output_weight)
    text = plan.to_json()
    if a.out:
        Path(a.out).write_text(text + "\n")
    else:
        print(text)
    print(explain(plan), file=sys.stderr)
    return 0


def explain(plan: Plan) -> str:
    lines = [f"{plan.join_type.upper()} join over {plan.partitions} partitions; fair share "
             f"{plan.target:,.0f} work units; est. slowest partition {plan.est_max_work:,.0f} "
             f"({plan.est_max_work / plan.target if plan.target else 1:.2f}x fair share)"]
    if plan.est_null_left:
        lines.append(f"{plan.est_null_left:,} NULL-key left rows sprayed round-robin")
    if not plan.hot:
        lines.append("no hot keys: plain hash shuffle")
    for h in sorted(plan.hot.values(), key=lambda h: -h.est_work):
        other = "right" if h.split_side == "left" else "left"
        lines.append(f"hot {h.key!r}: left~{h.est_left:,.0f} right~{h.est_right:,.0f} work~{h.est_work:,.0f} "
                     f"-> split {h.split_side} into {h.fragments} on partitions {h.partitions}, "
                     f"replicate {other} (+{h.extra_rows:,.0f} rows)")
    lines += plan.notes
    return "\n".join(lines)


def cmd_explain(a) -> int:
    print(explain(Plan.from_json(Path(a.plan).read_text())))
    return 0


def cmd_run(a) -> int:
    left, right = read_csv(a.left), read_csv(a.right)
    plan = None
    if a.plan and a.auto:
        print("error: use either --plan or --auto, not both", file=sys.stderr)
        return 2
    if a.plan:
        plan = Plan.from_json(Path(a.plan).read_text())
        if a.join and a.join != plan.join_type:
            print(f"error: plan is for a {plan.join_type} join", file=sys.stderr)
            return 2
        drift = plan.check_inputs(len(left), a.left_key, len(right), a.right_key)
        for msg in drift:
            print(f"warning: stale plan: {msg}", file=sys.stderr)
        if drift and a.strict:
            print("error: --strict and the plan does not match these inputs; re-run `plan`",
                  file=sys.stderr)
            return 3
    elif a.auto:
        lp, rp = profile_pair(left, a.left_key, right, a.right_key, a.sample_rate, a.seed)
        plan = build_plan(lp, rp, a.partitions, a.join or "inner")
        print(explain(plan), file=sys.stderr)
    router = PlanRouter(plan) if plan else HashRouter(a.partitions, a.join or "inner")
    res = run_join(left, a.left_key, right, a.right_key, router, materialize=bool(a.out))
    summary = {"strategy": res.strategy, "join": router.join_type, "partitions": router.partitions,
               "output_rows": res.output_rows, "shuffled_rows": res.shuffled_rows,
               "imbalance": round(res.imbalance(), 4), "max_partition_work": res.max_work(),
               "partition_work": [s.work() for s in res.stats]}
    if plan:
        summary["hot_keys"] = len(plan.hot)
        summary["est_max_partition_work"] = round(plan.est_max_work, 1)
        summary["estimate_error"] = round(plan.est_max_work / res.max_work() - 1, 4) if res.max_work() else 0.0
    if a.verify:
        count, digest, _ = sqlite_join(left, a.left_key, right, a.right_key, router.join_type)
        summary["verified_against_sqlite"] = count == res.output_rows and digest == res.digest
    if a.out:
        rows = sorted(res.rows, key=lambda r: tuple("" if v is None else v for v in r))
        write_csv(Table("joined", res.header, rows), a.out)
    print(json.dumps(summary, indent=2))
    return 0 if summary.get("verified_against_sqlite", True) else 1


def cmd_bench(a) -> int:
    report = bench.run(seeds=tuple(range(a.seeds)), scenarios=a.scenario or None, out_dir=a.out)
    print(bench.to_markdown(report))
    return 0 if all(s["all_correct"] for s in report["summary"]) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="skewjoin", description="Skew-aware shuffle join planner")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gen", help="write a synthetic scenario as CSVs")
    g.add_argument("scenario", choices=sorted(SCENARIOS))
    g.add_argument("--out", required=True)
    g.add_argument("--seed", type=int, default=0)
    g.set_defaults(fn=cmd_gen)

    p = sub.add_parser("plan", help="profile both inputs and write a join plan (JSON)")
    _join_args(p)
    p.add_argument("--join", choices=("inner", "left"), default="inner")
    p.add_argument("--partitions", type=int, default=16)
    p.add_argument("--sample-rate", type=float, default=0.1)
    p.add_argument("--output-weight", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--out")
    p.set_defaults(fn=cmd_plan)

    e = sub.add_parser("explain", help="print a plan in words")
    e.add_argument("plan")
    e.set_defaults(fn=cmd_explain)

    r = sub.add_parser("run", help="execute a join (with a plan, or plain hash)")
    _join_args(r)
    r.add_argument("--plan", help="plan JSON from `skewjoin plan`")
    r.add_argument("--auto", action="store_true", help="profile and plan in memory, then run")
    r.add_argument("--strict", action="store_true",
                   help="fail (exit 3) if the inputs differ from what the plan was built on")
    r.add_argument("--join", choices=("inner", "left"))
    r.add_argument("--partitions", type=int, default=16, help="ignored with --plan")
    r.add_argument("--sample-rate", type=float, default=0.1, help="with --auto")
    r.add_argument("--seed", type=int, default=0, help="with --auto")
    r.add_argument("--out", help="write joined rows (sorted) to CSV")
    r.add_argument("--verify", action="store_true", help="compare with a SQLite reference join")
    r.set_defaults(fn=cmd_run)

    b = sub.add_parser("bench", help="run the benchmark")
    b.add_argument("--seeds", type=int, default=3)
    b.add_argument("--scenario", action="append", choices=sorted(SCENARIOS))
    b.add_argument("--out", default="reports")
    b.set_defaults(fn=cmd_bench)

    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc.strerror or exc}: {exc.filename or ''}".rstrip(": "), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
