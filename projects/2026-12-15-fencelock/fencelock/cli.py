"""Command line: ``python -m fencelock {sim,bench,live,serve}``."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace

from .sim import SCENARIOS, STRATEGIES, config_from_dict, simulate


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fencelock")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sim", help="run one simulation and print metrics as JSON")
    s.add_argument("--strategy", choices=list(STRATEGIES), default="fence-rw")
    s.add_argument("--scenario", choices=list(SCENARIOS), default="gc-pauses")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--duration", type=float, default=None)
    s.add_argument("--input", help="JSON file with strategy/scenario/seed/overrides (overrides flags)")

    b = sub.add_parser("bench", help="all strategies x scenarios x seeds")
    b.add_argument("--seeds", type=int, default=5)
    b.add_argument("--duration", type=float, default=None)
    b.add_argument("--csv", default="reports/bench_runs.csv")
    b.add_argument("--md", default="reports/bench_summary.md")

    lv = sub.add_parser("live", help="real threads, real sleeps, SQLite files")
    lv.add_argument("--repeat", type=int, default=3)

    sv = sub.add_parser("serve", help="run the HTTP API with uvicorn")
    sv.add_argument("--lock-db", default="locks.sqlite")
    sv.add_argument("--store-db", default="store.sqlite")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)

    a = p.parse_args(argv)

    if a.cmd == "sim":
        if a.input:
            with open(a.input) as f:
                spec = json.load(f)
            cfg = config_from_dict(spec)
            m = simulate(spec["strategy"], cfg, spec["seed"], spec.get("scenario", "custom"))
        else:
            cfg = SCENARIOS[a.scenario]
            if a.duration is not None:
                cfg = replace(cfg, duration=a.duration)
            m = simulate(a.strategy, cfg, a.seed, a.scenario)
        print(json.dumps(m.as_dict(), indent=2, sort_keys=True))
        return 0

    if a.cmd == "bench":
        from .bench import run_bench, summarise, to_markdown, write_csv

        rows = run_bench(list(range(a.seeds)), a.duration)
        write_csv(rows, a.csv)
        md = to_markdown(summarise(rows))
        with open(a.md, "w") as f:
            f.write(md + "\n")
        print(md)
        return 0

    if a.cmd == "live":
        from .live import run_live

        for i in range(a.repeat):
            for strat in ("lease", "fence-rw"):
                print(json.dumps({"run": i, **run_live(strat)}))
        return 0

    if a.cmd == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(a.lock_db, a.store_db), host=a.host, port=a.port)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
