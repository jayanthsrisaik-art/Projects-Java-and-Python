"""Command line: ``python -m retrystorm {run,compare,demo}``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .report import compare, sparkline, sweep_incident_length, sweep_markdown, to_markdown, write_report
from .sim import load_policies, load_scenario, simulate


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="retrystorm", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="simulate one policy against one scenario")
    r.add_argument("--scenario", required=True)
    r.add_argument("--policies", default="samples/policies.json")
    r.add_argument("--policy", required=True, help="policy name from the policies file")
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--series", action="store_true", help="include the per-second success series")

    c = sub.add_parser("compare", help="all policies x scenarios x seeds -> report")
    c.add_argument("--scenarios", nargs="+", required=True)
    c.add_argument("--policies", default="samples/policies.json")
    c.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    c.add_argument("--out", default=None, help="directory for report.json/report.md (default: print markdown)")

    w = sub.add_parser("sweep", help="vary the first incident's length; who re-stabilises?")
    w.add_argument("--scenario", required=True)
    w.add_argument("--policies", default="samples/policies.json")
    w.add_argument("--only", nargs="*", help="policy names to include (default: all)")
    w.add_argument("--lengths", type=float, nargs="+", default=[0.5, 1, 1.5, 2, 3, 5, 10])
    w.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    w.add_argument("--out", default=None, help="directory for sweep.json/sweep.md (default: print markdown)")

    a = ap.parse_args(argv)
    try:
        policies = load_policies(a.policies)
        if a.cmd == "run":
            by_name = {p.name: p for p in policies}
            if a.policy not in by_name:
                print(f"unknown policy {a.policy!r}; choose from {sorted(by_name)}", file=sys.stderr)
                return 2
            res = simulate(load_scenario(a.scenario), by_name[a.policy], a.seed)
            series = res.pop("series")
            res["timeline"] = sparkline(series)
            if a.series:
                res["series"] = series
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if a.cmd == "sweep":
            if a.only:
                unknown = set(a.only) - {p.name for p in policies}
                if unknown:
                    print(f"unknown policy {sorted(unknown)}", file=sys.stderr)
                    return 2
                policies = [p for p in policies if p.name in a.only]
            sw = sweep_incident_length(load_scenario(a.scenario), policies, a.lengths, a.seeds)
            md = sweep_markdown(sw)
            if a.out:
                out = Path(a.out)
                out.mkdir(parents=True, exist_ok=True)
                (out / "sweep.json").write_text(json.dumps(sw, indent=2, ensure_ascii=False) + "\n")
                (out / "sweep.md").write_text(md)
                print(f"wrote {out / 'sweep.json'} and {out / 'sweep.md'}")
            else:
                print(md)
            return 0
        scenarios = [load_scenario(s) for s in a.scenarios]
        result = compare(scenarios, policies, a.seeds)
        if a.out:
            j, m = write_report(result, policies, a.out)
            print(f"wrote {j} and {m}")
        else:
            print(to_markdown(result, policies))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
