"""Command line: run the pipeline, generate synthetic punches, evaluate."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .model import Policy


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="punchclock", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="punch CSV -> SQLite + CSV timesheets")
    r.add_argument("punches")
    r.add_argument("--db", default="punchclock.db")
    r.add_argument("--out", default="out")
    r.add_argument("--attribution", choices=["shift_start", "split_midnight"], default="shift_start")
    r.add_argument("--week-start", type=int, default=0, help="0=Monday .. 6=Sunday")
    r.add_argument("--fail-on-review", action="store_true",
                   help="exit 2 if any employee-week needs review (for scheduled payroll jobs)")

    s = sub.add_parser("synth", help="write a synthetic punch CSV (with ground truth JSON)")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--season", choices=["fall", "spring"], default="fall")
    s.add_argument("--employees", type=int, default=60)
    s.add_argument("--out", default="synth_punches.csv")

    e = sub.add_parser("eval", help="ground-truth evaluation vs baselines and ablations")
    e.add_argument("--seeds", default="11-20", help="e.g. 1-3 or 1,2,5")
    e.add_argument("--employees", type=int, default=60)
    e.add_argument("--json", default=None)
    e.add_argument("--md", default=None)

    a = ap.parse_args(argv)
    if a.cmd == "run":
        from .pipeline import run
        policy = Policy(attribution=a.attribution, week_start=a.week_start)
        summary = run(a.punches, a.db, a.out, policy)
        print(json.dumps(summary, indent=2))
        return 2 if (a.fail_on_review and summary["weeks_needing_review"]) else 0
    if a.cmd == "synth":
        from .synth import generate, write_csv
        data = generate(a.seed, a.season, a.employees)
        write_csv(data, a.out)
        truth = [{"employee_id": t.employee_id, "site_tz": t.site_tz, "work_date": t.work_date.isoformat(),
                  "broken": t.broken, "segments": [[x.isoformat(), y.isoformat()] for x, y in t.segments]}
                 for t in data.truth]
        Path(a.out).with_suffix(".truth.json").write_text(json.dumps(truth, indent=1))
        print(f"wrote {len(data.rows)} punches, {len(truth)} true shifts")
        return 0
    if a.cmd == "eval":
        from .evaluate import evaluate, to_markdown
        report = evaluate(seeds=_seeds(a.seeds), n_employees=a.employees)
        md = to_markdown(report)
        print(md)
        if a.json:
            Path(a.json).write_text(json.dumps(report, indent=1, default=str))
        if a.md:
            Path(a.md).write_text(md)
        return 0
    return 1


def _seeds(text: str) -> tuple[int, ...]:
    if "-" in text:
        lo, hi = text.split("-")
        return tuple(range(int(lo), int(hi) + 1))
    return tuple(int(x) for x in text.split(","))


if __name__ == "__main__":
    sys.exit(main())
