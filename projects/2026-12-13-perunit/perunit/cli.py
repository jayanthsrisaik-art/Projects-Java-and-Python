"""Command line: generate | train | evaluate | parse | ingest | compare | review."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import store
from .model import RoleModel

DEFAULT_MODEL = Path("models/role_model.pkl")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="perunit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic listings CSV")
    g.add_argument("out", type=Path)
    g.add_argument("-n", type=int, default=200)
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--truth", action="store_true", help="include true_dim/true_total columns")
    g.add_argument("--observed-at", default="2026-12-13")

    t = sub.add_parser("train", help="train the role model (same split as evaluate) and save it")
    t.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    t.add_argument("-n", type=int, default=8000)
    t.add_argument("--seed", type=int, default=7)

    e = sub.add_parser("evaluate", help="run the full evaluation and write a JSON report")
    e.add_argument("--out", type=Path, default=Path("results/metrics.json"))
    e.add_argument("--dev", type=Path, default=Path("samples/challenge_dev.csv"))
    e.add_argument("--challenge", type=Path, default=Path("samples/challenge_test.csv"))
    e.add_argument("-n", type=int, default=8000)
    e.add_argument("--seed", type=int, default=7)
    e.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="also save the trained model here")

    p = sub.add_parser("parse", help="parse titles (arguments or stdin, one per line)")
    p.add_argument("titles", nargs="*")
    p.add_argument("--price", type=float)
    p.add_argument("--model", type=Path, default=DEFAULT_MODEL)

    i = sub.add_parser("ingest", help="load listing CSVs into SQLite and parse them")
    i.add_argument("csv", nargs="+", type=Path)
    i.add_argument("--db", type=Path, default=Path("perunit.db"))
    i.add_argument("--model", type=Path, default=DEFAULT_MODEL)

    c = sub.add_parser("compare", help="rank one product group by unit price")
    c.add_argument("group")
    c.add_argument("--db", type=Path, default=Path("perunit.db"))

    r = sub.add_parser("review", help="list listings that need a human look")
    r.add_argument("--db", type=Path, default=Path("perunit.db"))
    r.add_argument("--limit", type=int, default=50)

    a = ap.parse_args(argv)

    if a.cmd == "generate":
        from .synth import generate, write_csv

        a.out.parent.mkdir(parents=True, exist_ok=True)
        write_csv(generate(a.n, seed=a.seed), a.out, a.observed_at, truth=a.truth)
        print(f"wrote {a.n} listings to {a.out}")
    elif a.cmd in ("train", "evaluate"):
        from .evaluate import run

        kw = {"n": a.n, "seed": a.seed, "verbose": a.cmd == "evaluate"}
        if a.cmd == "evaluate":
            kw |= {"dev": a.dev if a.dev.exists() else None, "challenge": a.challenge if a.challenge.exists() else None}
        res = run(**kw)
        model = res.pop("_model")
        model.save(a.model)
        print(f"saved model {model.fingerprint()} (review threshold {model.threshold}) to {a.model}", file=sys.stderr)
        if a.cmd == "evaluate":
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(json.dumps(res, indent=2) + "\n")
            print(f"wrote {a.out}", file=sys.stderr)
    elif a.cmd == "parse":
        model = RoleModel.load(a.model)
        titles = a.titles or [line.strip() for line in sys.stdin if line.strip()]
        for title in titles:
            p = model.parse(title)
            out = p.as_dict(a.price)
            out["needs_review"] = p.quantity is None or p.confidence < model.threshold
            print(json.dumps(out))
    elif a.cmd == "ingest":
        model = RoleModel.load(a.model)
        con = store.connect(a.db)
        for path in a.csv:
            print(json.dumps({"file": str(path)} | store.ingest_csv(con, path, model).as_dict()))
    elif a.cmd == "compare":
        print(json.dumps(store.compare(store.connect(a.db), a.group), indent=2))
    elif a.cmd == "review":
        for row in store.review_queue(store.connect(a.db), a.limit):
            print(json.dumps(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
