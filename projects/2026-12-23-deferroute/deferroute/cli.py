"""Command line: generate | evaluate | train | route."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .data import GenConfig, chronological_thread_split, generate, read_jsonl, write_jsonl
from .experiment import fit_router, format_report, run
from .model import Router


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="deferroute", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic ticket JSONL file")
    g.add_argument("--out", required=True)
    g.add_argument("--threads", type=int, default=GenConfig.n_threads)
    g.add_argument("--seed", type=int, default=GenConfig.seed)

    for name, hlp in (("train", "fit model + calibrated threshold, save it"), ("evaluate", "full measured report")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("--data", help="ticket JSONL with text/label/thread_id/created_at (default: synthetic)")
        s.add_argument("--threads", type=int, default=GenConfig.n_threads)
        s.add_argument("--seed", type=int, default=GenConfig.seed)
        s.add_argument("--alpha", type=float, default=0.05, help="max misroute rate among auto-routed tickets")
        s.add_argument("--delta", type=float, default=0.1, help="allowed probability that the bound fails")
        if name == "train":
            s.add_argument("--model", required=True)
        else:
            s.add_argument("--resamples", type=int, default=200)
            s.add_argument("--json", help="write raw report JSON here")
            s.add_argument("--md", help="write markdown report here")

    r = sub.add_parser("route", help="route tickets with a saved model")
    r.add_argument("--model", required=True)
    r.add_argument("--input", required=True)
    r.add_argument("--out", help="output JSONL (default stdout)")

    a = p.parse_args(argv)
    if a.cmd == "generate":
        rows = generate(GenConfig(n_threads=a.threads, seed=a.seed))
        write_jsonl(rows, a.out)
        print(f"wrote {len(rows)} tickets to {a.out}", file=sys.stderr)
    elif a.cmd == "train":
        rows = read_jsonl(a.data) if a.data else generate(GenConfig(n_threads=a.threads, seed=a.seed))
        train, cal, _test = chronological_thread_split(rows)
        router, choices = fit_router(train, cal, a.alpha, a.delta)
        router.save(a.model)
        c = choices["ltt"]
        print(json.dumps({"tau": c.tau, "cal_coverage": round(c.coverage, 4), "cal_risk": round(c.empirical_risk, 4),
                          "cal_risk_upper_bound": round(c.risk_upper_bound, 4)}), file=sys.stderr)
    elif a.cmd == "evaluate":
        if a.data:
            print("evaluate uses the synthetic generator (it needs generator truth and fresh samples); "
                  "use `train` for your own data", file=sys.stderr)
            return 2
        _router, rep = run(GenConfig(n_threads=a.threads, seed=a.seed), a.alpha, a.delta, a.resamples)
        text = format_report(rep)
        if a.json:
            Path(a.json).parent.mkdir(parents=True, exist_ok=True)
            Path(a.json).write_text(json.dumps(rep, indent=2, default=str) + "\n")
        if a.md:
            Path(a.md).parent.mkdir(parents=True, exist_ok=True)
            Path(a.md).write_text(text)
        print(text)
    elif a.cmd == "route":
        router = Router.load(a.model)
        out = router.route(read_jsonl(a.input))
        if a.out:
            write_jsonl(out, a.out)
        else:
            for o in out:
                print(json.dumps(o))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
