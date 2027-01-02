"""Command line: run, compare, regrade, simulate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import simulate as sim
from .backends import default_backend, load_variant, make_backend
from .compare import compare, gate_failed, render_text
from .io import load_cases, load_records, write_records
from .runner import regrade, run_variant


def _cmd_run(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    variant = load_variant(args.variant)
    backend = make_backend(args.backend, case_seed=args.case_seed)
    records = run_variant(variant, cases, backend, samples=args.samples)
    write_records(args.out, records)
    passed = sum(r.passed for r in records)
    errors = sum(r.error is not None for r in records)
    print(f"{variant.name}: {passed}/{len(records)} samples passed over {len(cases)} cases"
          f" ({errors} errors) -> {args.out}")
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    ra, rb = load_records(args.run_a), load_records(args.run_b)
    if args.regrade:
        ra, rb = regrade(ra, cases), regrade(rb, cases)
    report = compare(cases, ra, rb, alpha=args.alpha, margin=args.margin, mde=args.mde,
                     n_boot=args.n_boot, seed=args.seed)
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(render_text(report))
    if args.gate and gate_failed(report):
        print("GATE: FAIL", file=sys.stderr)
        return 1
    return 0


def _cmd_regrade(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    before = load_records(args.run)
    after = regrade(before, cases)
    changed = sum(a.passed != b.passed for a, b in zip(before, after))
    write_records(args.out or args.run, after)
    print(f"regraded {len(after)} samples, {changed} changed")
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    configs = [(60, 5), (60, 1), (30, 10)] if args.full else [(args.cases_n, args.k)]
    results = []
    for n, k in configs:
        for sc in sim.SCENARIOS:
            r = sim.run(sc, n, k, args.trials, alpha=args.alpha, n_boot=args.n_boot, seed=args.seed)
            results.append(r)
            print(f"{sc:<11} n={n:<3} k={k:<2} naive={r.rate(r.reject_naive):.3f} "
                  f"boot={r.rate(r.reject_boot):.3f} signflip={r.rate(r.reject_signflip):.3f} "
                  f"verdict={r.rate(r.reject_verdict):.3f} "
                  f"cover naive={r.rate(r.cover_naive):.3f} boot={r.rate(r.cover_boot):.3f} ({r.seconds:.1f}s)")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(sim.render_markdown(results, args.alpha, args.seed), encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="evalpair", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run one variant over the cases and grade outputs")
    r.add_argument("--cases", required=True)
    r.add_argument("--variant", required=True, help="variant JSON file")
    r.add_argument("--samples", type=int, default=1, help="samples per case (k)")
    r.add_argument("--backend", default=default_backend(), choices=["mock", "anthropic"])
    r.add_argument("--case-seed", type=int, default=0, help="mock: seed for shared case difficulty")
    r.add_argument("--out", required=True)
    r.set_defaults(func=_cmd_run)

    c = sub.add_parser("compare", help="compare two run files (A = baseline, B = candidate)")
    c.add_argument("--cases", required=True)
    c.add_argument("run_a")
    c.add_argument("run_b")
    c.add_argument("--alpha", type=float, default=0.05)
    c.add_argument("--margin", type=float, default=None, help="non-inferiority margin, e.g. 0.03")
    c.add_argument("--mde", type=float, default=0.05, help="effect size for the cases-needed estimate")
    c.add_argument("--n-boot", type=int, default=5000)
    c.add_argument("--seed", type=int, default=0)
    c.add_argument("--regrade", action="store_true", help="re-apply graders to stored outputs first")
    c.add_argument("--json", help="also write the full report as JSON")
    c.add_argument("--gate", action="store_true", help="exit 1 if B is worse or fails the margin")
    c.set_defaults(func=_cmd_compare)

    g = sub.add_parser("regrade", help="re-apply current graders to a stored run")
    g.add_argument("--cases", required=True)
    g.add_argument("run")
    g.add_argument("--out")
    g.set_defaults(func=_cmd_regrade)

    s = sub.add_parser("simulate", help="measure false-positive rate and power of the tests")
    s.add_argument("--trials", type=int, default=300)
    s.add_argument("--cases-n", type=int, default=60)
    s.add_argument("--k", type=int, default=5)
    s.add_argument("--full", action="store_true", help="run the three configurations used in the README")
    s.add_argument("--alpha", type=float, default=0.05)
    s.add_argument("--n-boot", type=int, default=1000)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--out")
    s.set_defaults(func=_cmd_simulate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
