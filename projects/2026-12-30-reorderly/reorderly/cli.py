"""Command line: simulate, evaluate, train, predict."""

from __future__ import annotations

import argparse
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .evaluate import N_TRAIN_TARGETS, run, split_users
from .features import ALL_FEATURES, build_examples, candidate_features, item_stats, load_histories, strip_targets
from .model import baskets_from_scores, fit_model, frequent_top_k, tune_threshold
from .simulate import SimConfig, simulate, write_tables


def _read_tables(data_dir):
    d = Path(data_dir)
    return pd.read_csv(d / "orders.csv"), pd.read_csv(d / "order_items.csv")


def cmd_simulate(a):
    tables = simulate(SimConfig(n_users=a.users, seed=a.seed))
    write_tables(tables, a.out)
    print(f"wrote {len(tables['orders'])} orders, {len(tables['order_items'])} order lines to {a.out}")


def cmd_evaluate(a):
    results = run(a.seeds, a.users, a.out)
    print((Path(a.out) / "results.md").read_text())
    return results


def cmd_train(a):
    orders, order_items = _read_tables(a.data)
    hist = load_histories(orders, order_items)
    fit_u, val_u, _ = split_users(hist, a.seed, test_frac=0.0)
    stats = item_stats(strip_targets(hist, fit_u + val_u, N_TRAIN_TARGETS))
    fit_df, _ = build_examples(hist, fit_u, stats, n_targets=N_TRAIN_TARGETS)
    val_df, val_truth = build_examples(hist, val_u, stats, n_targets=1)
    model = fit_model(fit_df, "gbm", ALL_FEATURES, a.seed)
    model.threshold = tune_threshold(val_df, model.predict_proba(val_df), val_truth)
    # at prediction time every user's whole history may be used for item stats
    full_stats = item_stats(hist)
    with open(a.out, "wb") as fh:
        pickle.dump({"model": model, "stats": full_stats, "version": 1}, fh)
    print(f"trained on {len(fit_df)} candidate rows from {len(fit_u)} users; threshold {model.threshold:.2f}; saved {a.out}")


def predict_frame(bundle, hist, next_orders: pd.DataFrame, method: str) -> pd.DataFrame:
    model, stats = bundle["model"], bundle["stats"]
    frames, rows = [], []
    for r in next_orders.itertuples(index=False):
        u = int(r.user_id)
        if u not in hist:
            raise SystemExit(f"user {u} has no order history")
        df = candidate_features(hist[u], int(r.day), stats)
        df.insert(0, "order_number", len(hist[u]) + 1)
        df.insert(0, "user_id", u)
        frames.append(df)
    cand = pd.concat(frames, ignore_index=True)
    probs = model.predict_proba(cand)
    baskets = baskets_from_scores(cand, probs, method, model.threshold)
    for r in next_orders.itertuples(index=False):
        u = int(r.user_id)
        key = (u, len(hist[u]) + 1)
        items = baskets[key]
        rows.append(
            {
                "user_id": u,
                "day": int(r.day),
                "method": method,
                "predicted_items": " ".join(map(str, items)),
                "n_items": len(items),
                "frequent_top_k": " ".join(map(str, frequent_top_k(hist[u]))),
            }
        )
    return pd.DataFrame(rows)


def cmd_predict(a):
    with open(a.model, "rb") as fh:  # only load model files you created yourself
        bundle = pickle.load(fh)
    orders, order_items = _read_tables(a.data)
    hist = load_histories(orders, order_items)
    out = predict_frame(bundle, hist, pd.read_csv(a.next), a.method)
    if a.out:
        out.to_csv(a.out, index=False)
    print(out.to_string(index=False))


def main(argv=None):
    p = argparse.ArgumentParser(prog="reorderly", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate", help="write synthetic items/orders/order_items CSVs")
    s.add_argument("--users", type=int, default=2000)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_simulate)

    e = sub.add_parser("evaluate", help="run the benchmark and write reports/")
    e.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    e.add_argument("--users", type=int, default=2000)
    e.add_argument("--out", default="reports")
    e.set_defaults(func=cmd_evaluate)

    t = sub.add_parser("train", help="train the GBM on an orders folder")
    t.add_argument("--data", required=True)
    t.add_argument("--seed", type=int, default=0)
    t.add_argument("--out", required=True)
    t.set_defaults(func=cmd_train)

    q = sub.add_parser("predict", help="predict the next basket for listed users")
    q.add_argument("--model", required=True)
    q.add_argument("--data", required=True, help="folder with the users' orders.csv and order_items.csv")
    q.add_argument("--next", required=True, help="CSV with user_id,day of the upcoming order")
    q.add_argument("--method", choices=["expected_f1", "threshold"], default="expected_f1")
    q.add_argument("--out")
    q.set_defaults(func=cmd_predict)

    a = p.parse_args(argv)
    a.func(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
