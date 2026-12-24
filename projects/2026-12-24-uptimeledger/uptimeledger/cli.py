"""Command line: ``python -m uptimeledger {generate,build}``."""

from __future__ import annotations

import argparse
import sys

from .config import Config, ConfigError
from .pipeline import build, export
from .synth import write_sample
from .timeparse import fmt_ts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="uptimeledger", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="write the synthetic sample inputs")
    g.add_argument("--out", default="samples")
    g.add_argument("--seed", type=int, default=7)
    b = sub.add_parser("build", help="build the ledger and export reports")
    b.add_argument("--probes", required=True)
    b.add_argument("--maintenance")
    b.add_argument("--config", required=True)
    b.add_argument("--db", default="out/uptime.db")
    b.add_argument("--out", default="out")
    args = ap.parse_args(argv)

    if args.cmd == "generate":
        for p in write_sample(args.out, args.seed):
            print(f"wrote {p}")
        return 0
    try:
        cfg = Config.load(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    res = build(args.probes, args.maintenance, cfg, args.db)
    files = export(args.db, args.out)
    q = res["quality"]
    print(f"probes accepted={q['probe_rows_accepted']} quarantined={q['probe_rows_quarantined']} "
          f"duplicates={q['duplicate_rows_collapsed']} conflicts={q['conflicting_duplicate_instants']}")
    for row in res["sla"]:
        a = "n/a" if row["availability"] is None else f"{row['availability'] * 100:.4f}%"
        flag = "BREACH" if row["breached"] else "ok"
        print(f"{row['service']:<10} {row['month']}  availability={a:<10} target={row['target'] * 100:.2f}%  "
              f"downtime={row['downtime_s']}s budget_left={row['budget_remaining_s']:.0f}s  {flag}")
    for inc in res["incidents"]:
        print(f"incident {inc['service']}: {fmt_ts(inc['start_ts'])} -> {fmt_ts(inc['end_ts'])} "
              f"downtime={inc['downtime_s']}s regions={','.join(inc['regions_affected'])}")
    for f in files:
        print(f"wrote {f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
