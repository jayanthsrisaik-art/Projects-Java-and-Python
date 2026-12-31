"""Command line: ``python -m mrrbridge run|restate|synth``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .loaders import ConfigError, read_events, read_fx, read_plans
from .reference import run_reference
from .report import check_invariants, dollars, format_bridge, restatement, write_outputs
from .sql_engine import run_sql


def _load(args):
    return (
        read_events(Path(args.events)),
        read_plans(Path(args.plans)),
        read_fx(Path(args.fx) if args.fx else None),
    )


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--events", required=True)
    p.add_argument("--plans", required=True)
    p.add_argument("--fx", help="month,currency,usd_per_unit (not needed if all plans are USD)")
    p.add_argument("--start", required=True, help="first bridge month, YYYY-MM")
    p.add_argument("--end", required=True, help="last bridge month, YYYY-MM")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mrrbridge", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="build the bridge and write CSVs")
    _common(run)
    run.add_argument("--out", required=True)
    run.add_argument("--as-of", default="9999-12-31T23:59:59",
                     help="only use events ingested at or before this UTC time")
    run.add_argument("--db", default=":memory:", help="keep the SQLite stages in this file")
    run.add_argument("--engine", choices=["sql", "reference"], default="sql")
    run.add_argument("--cross-check", action="store_true",
                     help="also run the reference engine and fail on any difference")

    rs = sub.add_parser("restate", help="what changed since the bridge was published")
    _common(rs)
    rs.add_argument("--published-as-of", required=True,
                    help="ingestion cut-off of the published bridge, e.g. 2026-04-03T00:00:00")

    syn = sub.add_parser("synth", help="write a synthetic event log")
    syn.add_argument("--out", required=True)
    syn.add_argument("--customers", type=int, default=300)
    syn.add_argument("--seed", type=int, default=7)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "synth":
            from .synth import write_synthetic

            n = write_synthetic(Path(args.out), args.customers, args.seed)
            print(f"wrote {n} events to {args.out}")
            return 0
        events, plans, rates = _load(args)
        if args.cmd == "run":
            if args.engine == "sql":
                res = run_sql(events, plans, rates, args.start, args.end, args.as_of, args.db)
            else:
                res = run_reference(events, plans, rates, args.start, args.end, args.as_of)
            if args.cross_check:
                other = run_reference(events, plans, rates, args.start, args.end, args.as_of)
                if (other.bridge, other.movements, other.rejects) != (
                    res.bridge, res.movements, res.rejects):
                    print("cross-check FAILED: engines disagree", file=sys.stderr)
                    return 3
            problems = check_invariants(res)
            write_outputs(res, Path(args.out))
            print(format_bridge(res))
            print(f"\naccepted events: {res.accepted_events}, rejected rows: {len(res.rejects)}")
            if args.cross_check:
                print("cross-check: SQL and reference engines agree")
            if problems:
                print("INVARIANT FAILURES:\n  " + "\n  ".join(problems), file=sys.stderr)
                return 2
            print("invariants: all hold")
            return 0
        # restate
        pub = run_sql(events, plans, rates, args.start, args.end, args.published_as_of)
        cur = run_sql(events, plans, rates, args.start, args.end)
        diffs = restatement(pub, cur)
        if not diffs:
            print("no restatement: late events did not change the published bridge")
        for month, col, a, b in diffs:
            fmt = str if col.startswith("customers_") else dollars
            print(f"{month}  {col:<15} {fmt(a):>12} -> {fmt(b):>12}")
        return 0
    except (ConfigError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
