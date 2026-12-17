"""Command line: build, check, rollup, path, rejects."""
from __future__ import annotations

import argparse
import csv
import json
import sys

from . import warehouse as wh


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hierbridge", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="validate inputs and rebuild the warehouse")
    b.add_argument("changes"); b.add_argument("postings"); b.add_argument("--db", required=True)

    c = sub.add_parser("check", help="re-run invariants and the recursive-CTE cross-check")
    c.add_argument("--db", required=True)

    r = sub.add_parser("rollup", help="per-node totals as CSV")
    r.add_argument("--db", required=True)
    r.add_argument("--mode", choices=["as-was", "as-is"], default="as-was")
    r.add_argument("--from", dest="date_from", required=True)
    r.add_argument("--to", dest="date_to", required=True)
    r.add_argument("--report-date", help="hierarchy date for --mode as-is")
    r.add_argument("--max-level", type=int, default=None)

    p = sub.add_parser("path", help="ancestor path of a node on a date")
    p.add_argument("--db", required=True); p.add_argument("--node", required=True)
    p.add_argument("--date", required=True)

    j = sub.add_parser("rejects", help="list rejected rows as CSV")
    j.add_argument("--db", required=True)

    args = ap.parse_args(argv)
    if args.cmd == "build":
        try:
            summary = wh.build(args.changes, args.postings, args.db)
        except (ValueError, RuntimeError) as exc:
            print(f"build failed: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    con = wh.connect(args.db)
    if args.cmd == "check":
        problems = wh.check(con)
        for prob in problems:
            print("FAIL", prob)
        print("OK" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    if args.cmd == "rollup":
        rows = wh.rollup(con, args.mode, args.date_from, args.date_to, args.report_date)
        rec = wh.reconcile(con, rows, args.date_from, args.date_to)
        w = csv.writer(sys.stdout, lineterminator="\n")
        w.writerow(["path", "node_id", "name", "level", "direct", "rolled", "postings"])
        for row in rows:
            if args.max_level is not None and row["level"] > args.max_level:
                continue
            w.writerow([row["path"], row["node_id"], row["name"], row["level"],
                        _money(row["direct_cents"]), _money(row["rolled_cents"]), row["postings"]])
        print(f"# reconciled={rec['ok']} postings_total={_money(rec['postings_cents'])} "
              f"sum_direct={_money(rec['sum_direct_cents'])}", file=sys.stderr)
        return 0 if rec["ok"] else 1
    if args.cmd == "path":
        chain = wh.path_at(con, args.node, args.date)
        if not chain:
            print(f"{args.node} is not active on {args.date}", file=sys.stderr)
            return 1
        print(" > ".join(f"{c['name']} ({c['node_id']})" for c in chain))
        return 0
    if args.cmd == "rejects":
        w = csv.writer(sys.stdout, lineterminator="\n")
        w.writerow(["source", "row_ref", "line_no", "reason", "detail"])
        w.writerows(con.execute("SELECT * FROM rejects ORDER BY source, line_no"))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
