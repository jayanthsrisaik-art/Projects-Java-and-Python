"""Command line: simulate, ingest, train, triage, flaky, benchmark, serve."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import model as M
from .features import build_features
from .junit import JUnitError, parse_junit
from .simulate import WorldConfig, load_truth, simulate_world
from .store import IngestConflict, connect, flaky_tests, ingest, load_repo, repos


def _xml_files(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        out.extend(sorted(p.rglob("*.xml")) if p.is_dir() else [p])
    return out


def cmd_simulate(a) -> int:
    cfg = WorldConfig(n_repos=a.repos, n_commits=a.commits)
    truth = simulate_world(cfg, a.seed, a.out)
    print(json.dumps({"out": a.out, "truth": str(truth), "repos": a.repos, "commits": a.commits}))
    return 0


def cmd_ingest(a) -> int:
    conn = connect(a.db)
    new = dup = bad = 0
    for path in _xml_files(a.paths):
        try:
            if ingest(conn, parse_junit(path.read_bytes())):
                new += 1
            else:
                dup += 1
        except (JUnitError, IngestConflict) as exc:
            bad += 1
            print(f"rejected {path}: {exc}", file=sys.stderr)
    print(json.dumps({"ingested": new, "duplicates": dup, "rejected": bad}))
    return 1 if bad else 0


def cmd_train(a) -> int:
    conn = connect(a.db)
    names = repos(conn)
    if len(names) <= a.val_repos:
        print("need more repos than --val-repos", file=sys.stderr)
        return 2
    train_names, val_names = names[:-a.val_repos], names[-a.val_repos:]
    rows = {n: build_features(load_repo(conn, n)) for n in names}
    train = [r for n in train_names for r in rows[n]]
    val = [r for n in val_names for r in rows[n]]
    if a.truth:
        truth = load_truth(a.truth)
        y_tr, y_va = M.truth_labels(train, truth), M.truth_labels(val, truth)
        source = "ground truth"
    else:
        y_tr, y_va = M.retry_proxy_labels(train), M.retry_proxy_labels(val)
        source = "retry outcomes (no --truth given)"
    tm = M.train_with_threshold(a.kind, train, y_tr, val, y_va, a.target_recall, a.seed)
    tm.save(a.model)
    pv = M.predict_proba(tm.model, val)
    print(json.dumps({
        "model": a.model, "kind": a.kind, "labels": source,
        "train_repos": train_names, "val_repos": val_names,
        "train_failures": len(train), "val_failures": len(val),
        "validation": {**M.score_metrics(y_va, pv), **M.operating_point(y_va, pv, tm.threshold)},
    }, indent=2))
    return 0


def cmd_triage(a) -> int:
    from .service import UnknownRun, triage_run

    conn = connect(a.db)
    tm = M.TrainedModel.load(a.model)
    run_id = a.run_id
    if a.xml:
        run = parse_junit(Path(a.xml).read_bytes())
        ingest(conn, run)
        run_id = run.run_id
    if not run_id:
        print("give --run-id or --xml", file=sys.stderr)
        return 2
    try:
        print(json.dumps(triage_run(conn, tm, run_id), indent=2))
    except UnknownRun:
        print(f"unknown run {run_id}", file=sys.stderr)
        return 1
    return 0


def cmd_features(a) -> int:
    from .service import failure_rows_for_run

    conn = connect(a.db)
    rows = failure_rows_for_run(conn, a.run_id)
    print(json.dumps([
        {"test_id": r.test_id, "features": {k: round(v, 6) for k, v in r.features.items()},
         "evidence": r.evidence} for r in rows
    ], indent=2))
    return 0


def cmd_flaky(a) -> int:
    print(json.dumps(flaky_tests(connect(a.db), a.repo, a.limit), indent=2))
    return 0


def cmd_benchmark(a) -> int:
    from .benchmark import run_benchmark

    cfg = WorldConfig(n_repos=a.repos, n_commits=a.commits)
    run_benchmark(a.seeds, a.out, cfg, a.target_recall)
    print((Path(a.out) / "benchmark.md").read_text())
    return 0


def cmd_serve(a) -> int:
    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(a.db, a.model), host=a.host, port=a.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="flaketriage", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate", help="write synthetic JUnit history + truth.csv")
    s.add_argument("--out", required=True)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--repos", type=int, default=10)
    s.add_argument("--commits", type=int, default=300)
    s.set_defaults(fn=cmd_simulate)

    s = sub.add_parser("ingest", help="load JUnit XML files/directories into SQLite")
    s.add_argument("--db", required=True)
    s.add_argument("paths", nargs="+")
    s.set_defaults(fn=cmd_ingest)

    s = sub.add_parser("train", help="train on all repos but the last --val-repos")
    s.add_argument("--db", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--truth", help="truth.csv; without it, retry outcomes are the labels")
    s.add_argument("--kind", choices=("logreg", "hgb"), default="logreg")
    s.add_argument("--val-repos", type=int, default=2)
    s.add_argument("--target-recall", type=float, default=0.95)
    s.add_argument("--seed", type=int, default=0)
    s.set_defaults(fn=cmd_train)

    s = sub.add_parser("triage", help="verdict for each failure in a run")
    s.add_argument("--db", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--run-id")
    s.add_argument("--xml", help="ingest this report first, then triage it")
    s.set_defaults(fn=cmd_triage)

    s = sub.add_parser("features", help="print point-in-time features for a run's failures")
    s.add_argument("--db", required=True)
    s.add_argument("--run-id", required=True)
    s.set_defaults(fn=cmd_features)

    s = sub.add_parser("flaky", help="tests that passed on retry, most often first")
    s.add_argument("--db", required=True)
    s.add_argument("--repo", required=True)
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_flaky)

    s = sub.add_parser("benchmark", help="simulate, train and compare against baselines")
    s.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    s.add_argument("--out", default="reports")
    s.add_argument("--repos", type=int, default=10)
    s.add_argument("--commits", type=int, default=300)
    s.add_argument("--target-recall", type=float, default=0.95)
    s.set_defaults(fn=cmd_benchmark)

    s = sub.add_parser("serve", help="run the HTTP API")
    s.add_argument("--db", required=True)
    s.add_argument("--model")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(fn=cmd_serve)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
