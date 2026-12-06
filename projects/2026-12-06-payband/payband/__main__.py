"""Command line: python -m payband <command> ..."""

from __future__ import annotations

import argparse
import json
import sys

from . import evaluate, generate
from .model import SalaryModel, jobs_frame
from .salary_parse import parse_salary
from .store import build, connect, ingest_jsonl


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="payband")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic posting feed + ground truth")
    g.add_argument("--out", default="data")
    g.add_argument("--jobs", type=int, default=2000)
    g.add_argument("--seed", type=int, default=7)

    i = sub.add_parser("ingest", help="load a JSONL feed into SQLite (idempotent)")
    i.add_argument("path")
    i.add_argument("--db", default="data/payband.db")

    b = sub.add_parser("build", help="parse salaries, cluster reposts, resolve one salary per job")
    b.add_argument("--db", default="data/payband.db")
    b.add_argument("--threshold", type=float, default=0.8)

    t = sub.add_parser("train", help="fit the estimator on jobs with disclosed pay")
    t.add_argument("--db", default="data/payband.db")
    t.add_argument("--model", default="models/payband.pkl")

    p = sub.add_parser("parse", help="parse one salary string")
    p.add_argument("text")
    p.add_argument("--country")

    e = sub.add_parser("evaluate", help="run the benchmark on held-out synthetic seeds")
    e.add_argument("--out", default="reports")
    e.add_argument("--jobs", type=int, default=2000)
    e.add_argument("--seeds", default=",".join(map(str, evaluate.EVAL_SEEDS)))

    s = sub.add_parser("serve", help="run the API")
    s.add_argument("--db", default="data/payband.db")
    s.add_argument("--model", default="models/payband.pkl")
    s.add_argument("--port", type=int, default=8000)

    a = ap.parse_args(argv)
    if a.cmd == "generate":
        pp, tp = generate.write(a.out, n_jobs=a.jobs, seed=a.seed)
        print(json.dumps({"postings": str(pp), "truth": str(tp)}))
    elif a.cmd == "ingest":
        print(json.dumps(ingest_jsonl(connect(a.db), a.path)))
    elif a.cmd == "build":
        print(json.dumps(build(connect(a.db), threshold=a.threshold)))
    elif a.cmd == "train":
        df = jobs_frame(connect(a.db))
        m = SalaryModel().fit(df)
        m.save(a.model)
        print(json.dumps({"model": a.model, "alpha": m.alpha, "n_fit": m.n_train, "n_calibration": m.n_calib,
                          "interval_log_offsets": [round(m.q_lo, 4), round(m.q_hi, 4)]}))
    elif a.cmd == "parse":
        print(json.dumps(parse_salary(a.text, a.country).to_dict(), ensure_ascii=False))
    elif a.cmd == "evaluate":
        seeds = tuple(int(x) for x in a.seeds.split(","))
        evaluate.run(seeds=seeds, n_jobs=a.jobs, out_dir=a.out)
        print(open(f"{a.out}/benchmark.md").read())
    elif a.cmd == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(a.db, a.model), host="127.0.0.1", port=a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
