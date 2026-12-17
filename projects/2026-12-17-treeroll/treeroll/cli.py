"""treeroll command line: simulate | validate | build | rollup | verify | bench."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from treeroll import store, verify
from treeroll.closure import build_closure
from treeroll.events import InputError, read_events, read_facts, write_events, write_facts
from treeroll.simulate import simulate


def _print_issues(issues, limit: int = 50) -> None:
    for i in issues[:limit]:
        tag = "ERROR" if i.is_error else "warn "
        where = f" (line {i.line})" if i.line else ""
        print(f"{tag} {i.date} {i.node:<8} {i.kind:<22} {i.detail}{where}")
    if len(issues) > limit:
        print(f"... {len(issues) - limit} more")


def cmd_simulate(a) -> int:
    events, facts = simulate(a.nodes, a.days, a.seed, dirty=a.dirty)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write_events(out / "hierarchy_events.csv", events)
    write_facts(out / "facts.csv", facts)
    print(f"wrote {len(events)} events and {len(facts)} facts to {out}")
    return 0


def cmd_validate(a) -> int:
    res = build_closure(read_events(a.events))
    _print_issues(res.issues)
    errors = [i for i in res.issues if i.is_error]
    print(f"{len(errors)} errors, {len(res.issues) - len(errors)} warnings; "
          f"{len(res.rejected_days)} of {res.change_days} change days would be rejected")
    return 1 if errors else 0


def cmd_build(a) -> int:
    events, facts = read_events(a.events), read_facts(a.facts)
    res = build_closure(events)
    errors = [i for i in res.issues if i.is_error]
    if errors and not a.skip_bad_days:
        _print_issues(res.issues)
        print(f"refusing to build: {len(errors)} errors on {len(res.rejected_days)} days "
              "(fix the feed, or pass --skip-bad-days to drop those days' batches)")
        return 1
    if errors:
        _print_issues(res.issues)
        print(f"skipped {len(res.rejected_days)} rejected days: {', '.join(res.rejected_days)}")
    conn = store.connect(a.db)
    store.load(conn, res.rows, facts, events, res.rejected_days)
    quarantined = store.quarantined_facts(conn)
    conn.close()
    if a.closure_csv:
        with open(a.closure_csv, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["ancestor", "descendant", "depth", "valid_from", "valid_to"])
            for r in res.rows:
                w.writerow([r.ancestor, r.descendant, r.depth, r.valid_from, r.valid_to])
    if a.quarantine_csv:
        with open(a.quarantine_csv, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["fact_id", "node_id", "date", "amount_cents"])
            w.writerows(quarantined)
    print(f"built {a.db}: {len(res.rows)} closure rows from {len(events)} events on "
          f"{res.change_days} change days; {len(facts)} facts, {len(quarantined)} quarantined "
          "(node not active on the fact date)")
    return 0


def cmd_rollup(a) -> int:
    import sqlite3

    conn = sqlite3.connect(a.db)
    rows = store.rollup(conn, a.mode, a.as_of, a.grain)
    if a.node:
        rows = [r for r in rows if r[0] in a.node]
    out = open(a.out, "w", newline="") if a.out else sys.stdout
    w = csv.writer(out)
    w.writerow(["node_id", "period", "amount_cents"])
    w.writerows(rows)
    if a.out:
        out.close()
        print(f"wrote {len(rows)} rows to {a.out}")
    return 0


def cmd_verify(a) -> int:
    events, facts = read_events(a.events), read_facts(a.facts)
    res = build_closure(events)
    if res.rejected_days:
        print("feed has rejected days; run validate first")
        return 1
    conn = store.connect()
    store.load(conn, res.rows, facts, events)
    checks = verify.run_all(conn, res.rows, events, facts)
    for k, v in checks.items():
        print(f"{k:<48} {v}")
    failed = any(v for k, v in checks.items() if k != "dates_checked")
    print("FAIL" if failed else "all checks passed")
    return 1 if failed else 0


def cmd_bench(a) -> int:
    from treeroll.bench import benchmark

    benchmark(a.seeds, a.out)
    print((Path(a.out) / "benchmark.md").read_text())
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="treeroll", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("simulate")
    s.add_argument("--nodes", type=int, default=1500)
    s.add_argument("--days", type=int, default=1096)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--dirty", action="store_true", help="inject broken events and facts")
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_simulate)
    s = sub.add_parser("validate")
    s.add_argument("--events", required=True)
    s.set_defaults(func=cmd_validate)
    s = sub.add_parser("build")
    s.add_argument("--events", required=True)
    s.add_argument("--facts", required=True)
    s.add_argument("--db", required=True)
    s.add_argument("--closure-csv")
    s.add_argument("--quarantine-csv")
    s.add_argument("--skip-bad-days", action="store_true")
    s.set_defaults(func=cmd_build)
    s = sub.add_parser("rollup")
    s.add_argument("--db", required=True)
    s.add_argument("--mode", choices=["was", "is"], default="was")
    s.add_argument("--as-of")
    s.add_argument("--grain", choices=["day", "month", "year", "all"], default="month")
    s.add_argument("--node", nargs="+")
    s.add_argument("--out")
    s.set_defaults(func=cmd_rollup)
    s = sub.add_parser("verify")
    s.add_argument("--events", required=True)
    s.add_argument("--facts", required=True)
    s.set_defaults(func=cmd_verify)
    s = sub.add_parser("bench")
    s.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    s.add_argument("--out", default="reports")
    s.set_defaults(func=cmd_bench)
    a = p.parse_args(argv)
    try:
        return a.func(a)
    except InputError as e:
        print(f"input error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
