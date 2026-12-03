"""Command line: generate | run | evaluate."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .evaluate import evaluate, markdown, write
from .generate import PROFILES, generate, write_dataset
from .load import load
from .match import reconcile
from .report import save, summary, write_outputs


def cmd_generate(a) -> int:
    kw = {k: v for k, v in (("days", a.days), ("orders_per_day", a.orders_per_day)) if v}
    write_dataset(generate(seed=a.seed, profile=a.profile, **kw), Path(a.out))
    print(f"wrote {a.profile} dataset (seed {a.seed}) to {a.out}")
    return 0


def cmd_run(a) -> int:
    data = Path(a.data)
    cfg = json.loads((data / "config.json").read_text())
    if a.as_of:
        cfg["as_of"] = a.as_of
    conn = sqlite3.connect(a.db)
    try:
        counts = load(data, conn)
        res = reconcile(conn, cfg)
        save(conn, res)
        summ = summary(conn, res, counts)
    finally:
        conn.close()
    write_outputs(Path(a.out), summ, res)
    w = summ["waterfall_cents"]
    print(f"orders linked: {summ['orders_linked']}  payouts: {summ['payouts_by_status']}")
    print(f"exceptions: {summ['exceptions_by_type']}")
    print(f"waterfall checks: {w['checks']}")
    print(f"outputs in {a.out}")
    ok = all(w["checks"].values())
    if a.fail_on_exceptions and res.exceptions:
        return 2
    return 0 if ok else 3


def cmd_evaluate(a) -> int:
    seeds = list(range(a.seed_start, a.seed_start + a.seeds))
    for profile in a.profile:
        ev = evaluate(seeds, profile=profile)
        write(ev, Path(a.out) / profile)
        sys.stdout.write(f"## profile: {profile}\n\n" + markdown(ev) + "\n")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="payoutrec", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="write a synthetic dataset with ground truth")
    g.add_argument("--seed", type=int, default=1)
    g.add_argument("--profile", choices=sorted(PROFILES), default="standard")
    g.add_argument("--days", type=int, help="override the profile's period length")
    g.add_argument("--orders-per-day", type=int, help="override the profile's order volume")
    g.add_argument("--out", required=True)
    g.set_defaults(fn=cmd_generate)
    r = sub.add_parser("run", help="load CSVs, reconcile, write outputs")
    r.add_argument("--data", required=True, help="folder with the 4 CSVs and config.json")
    r.add_argument("--db", default=":memory:", help="SQLite file to keep staging + results")
    r.add_argument("--out", required=True)
    r.add_argument("--as-of", help="override config as_of date (YYYY-MM-DD)")
    r.add_argument("--fail-on-exceptions", action="store_true", help="exit 2 if any exception")
    r.set_defaults(fn=cmd_run)
    e = sub.add_parser("evaluate", help="score matcher vs baseline on synthetic seeds")
    e.add_argument("--seeds", type=int, default=10)
    e.add_argument("--seed-start", type=int, default=101)
    e.add_argument("--profile", nargs="+", choices=sorted(PROFILES), default=["standard", "stress"])
    e.add_argument("--out", default="results")
    e.set_defaults(fn=cmd_evaluate)
    a = p.parse_args(argv)
    return a.fn(a)
