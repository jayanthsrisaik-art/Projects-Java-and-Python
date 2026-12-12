"""Command line: check feasibility or run a seeded draw on a JSON file.

    python -m giftdraw check samples/family.json
    python -m giftdraw check samples/impossible.json --json
    python -m giftdraw draw samples/family.json --seed 7
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from . import core


def load(path: str | Path) -> tuple[core.Problem, str]:
    spec = json.loads(Path(path).read_text())
    people = spec["participants"]
    names = [p["name"] for p in people]
    households = [p.get("household") or None for p in people]
    exclusions = [tuple(e) for e in spec.get("exclusions", [])]
    problem = core.build_problem(names, households, exclusions)
    return problem, spec.get("mode", "any")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="giftdraw")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="is a draw possible? why not?")
    c.add_argument("file")
    c.add_argument("--mode", choices=core.MODES)
    c.add_argument("--json", action="store_true", help="print the report as JSON (for scripts and CI)")
    d = sub.add_parser("draw", help="run a draw and print every pair (local use only)")
    d.add_argument("file")
    d.add_argument("--mode", choices=core.MODES)
    d.add_argument("--seed", type=int, default=None)
    args = ap.parse_args(argv)

    problem, mode = load(args.file)
    mode = args.mode or mode
    if args.cmd == "check":
        report = core.check(problem, mode)
        if args.json:
            print(json.dumps({"participants": problem.n, "mode": mode, **report}, indent=2, sort_keys=True))
            return 0 if report["feasible"] else 1
        print(f"participants: {problem.n}  mode: {mode}")
        if report["feasible"]:
            count = report.get("count")
            print("feasible: yes" + (f" ({count} possible draws)" if count is not None else ""))
            return 0
        print(f"feasible: no ({report['reason']})")
        print(report["message"])
        return 1
    try:
        assignment, method = core.sample(problem, mode, random.Random(args.seed))
    except core.Infeasible as exc:
        print(f"cannot draw: {exc.explanation['message']}", file=sys.stderr)
        return 1
    print(f"method: {method}")
    for g, r in enumerate(assignment):
        print(f"{problem.names[g]} -> {problem.names[r]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
