"""Command line: generate | train | score | table | benchmark."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from monoscore.contract import BY_NAME, TARGET, TIME_COLUMN, ContractError
from monoscore.scorecard import Scorecard


def cmd_generate(a) -> int:
    from monoscore.data import generate

    df = generate(a.rows, a.seed)
    df.to_csv(a.out, index=False)
    print(f"wrote {len(df):,} applications ({df[TARGET].mean():.1%} defaults) to {a.out}")
    return 0


def cmd_train(a) -> int:
    from sklearn.metrics import roc_auc_score

    df = pd.read_csv(a.data)
    if TARGET not in df.columns:
        print(f"error: training data needs a {TARGET!r} column", file=sys.stderr)
        return 2
    if TIME_COLUMN in df.columns and a.train_months:
        train = df[df[TIME_COLUMN] <= a.train_months]
        test = df[df[TIME_COLUMN] > a.train_months]
    else:
        train, test = df, df.iloc[0:0]
    sc = Scorecard(approval_rate=a.approval_rate).fit(train, train[TARGET])
    sc.save(a.out)
    print(f"trained on {len(train):,} rows; features: {', '.join(sc.features)}")
    for n, why in sc.dropped.items():
        print(f"  dropped {n}: {why}")
    print(f"cutoff score {sc.cutoff:.1f} (approves {a.approval_rate:.0%} of training applicants)")
    if len(test) and test[TARGET].nunique() == 2:
        auc = roc_auc_score(test[TARGET], sc.predict_pd(test))
        print(f"out-of-time AUC on {len(test):,} later rows: {auc:.3f}")
    print(f"saved {a.out}")
    return 0


def score_frame(sc: Scorecard, df: pd.DataFrame, k: int = 4) -> pd.DataFrame:
    score = sc.score(df)
    pd_ = sc.predict_pd(df)
    decline = score < sc.cutoff
    reasons = sc.reasons(df, k=k)
    out = pd.DataFrame(index=df.index)
    if "application_id" in df.columns:
        out["application_id"] = df["application_id"].astype(str)
    out["score"] = np.round(score, 1)
    out["pd"] = np.round(pd_, 4)
    out["decision"] = np.where(decline, "decline", "approve")
    out["reason_codes"] = [";".join(BY_NAME[n].code for n in r) if d else "" for r, d in zip(reasons, decline)]
    out["reasons"] = [" | ".join(BY_NAME[n].reason for n in r) if d else "" for r, d in zip(reasons, decline)]
    return out


def cmd_score(a) -> int:
    sc = Scorecard.load(a.model)
    df = pd.read_csv(a.input, dtype=str, keep_default_na=False)
    try:
        out = score_frame(sc, df, a.reasons)
    except ContractError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.out:
        out.to_csv(a.out, index=False)
        n_dec = int((out["decision"] == "decline").sum())
        print(f"scored {len(out)} applications ({n_dec} declined) -> {a.out}")
    else:
        print(out.to_csv(index=False), end="")
    return 0


def cmd_table(a) -> int:
    sc = Scorecard.load(a.model)
    t = sc.table()
    t["bad_rate"] = t["bad_rate"].round(3)
    t["woe"] = t["woe"].round(3)
    t["points"] = t["points"].round(1)
    print(t.to_string(index=False))
    print(f"\ncutoff {sc.cutoff:.1f}; base {sc.base_score:g} points at {sc.base_odds:g}:1 good:bad, PDO {sc.pdo:g}")
    for n, why in sc.dropped.items():
        print(f"dropped {n}: {why}")
    return 0


def cmd_benchmark(a) -> int:
    from monoscore.evaluate import benchmark, save, to_markdown

    res = benchmark(a.seeds, a.rows)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    save(res, out / "benchmark.json", out / "benchmark.md")
    print(to_markdown(res))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="monoscore", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write synthetic applications")
    g.add_argument("--rows", type=int, default=30_000)
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--out", required=True)
    g.set_defaults(fn=cmd_generate)

    t = sub.add_parser("train", help="fit a scorecard and save it as JSON")
    t.add_argument("--data", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--train-months", type=int, default=18, help="0 = train on every row")
    t.add_argument("--approval-rate", type=float, default=0.70)
    t.set_defaults(fn=cmd_train)

    s = sub.add_parser("score", help="score applications with reasons for declines")
    s.add_argument("--model", required=True)
    s.add_argument("--input", required=True)
    s.add_argument("--out")
    s.add_argument("--reasons", type=int, default=4)
    s.set_defaults(fn=cmd_score)

    tb = sub.add_parser("table", help="print the points table")
    tb.add_argument("--model", required=True)
    tb.set_defaults(fn=cmd_table)

    b = sub.add_parser("benchmark", help="out-of-time comparison against baselines")
    b.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    b.add_argument("--rows", type=int, default=30_000)
    b.add_argument("--out-dir", default="reports")
    b.set_defaults(fn=cmd_benchmark)
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    return a.fn(a)
