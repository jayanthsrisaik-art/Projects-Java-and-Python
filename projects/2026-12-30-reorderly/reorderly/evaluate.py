"""Benchmark: baselines vs classifiers, threshold vs expected-F1 selection.

Split (per simulator seed), by user so that no test user's orders are seen in
training in any form:

* test users (30%): predict their final order from all orders before it;
* validation users (14%): final order, used only to tune the global threshold;
* fit users (56%): each of their last 3 orders becomes a training target.

Item-level statistics come from fit + validation users with their last 3
orders removed, so no target order of any split feeds a feature.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, log_loss, roc_auc_score

from .features import ALL_FEATURES, COUNT_FEATURES, build_examples, item_stats, load_histories, strip_targets
from .model import (
    baskets_from_scores,
    f1,
    fit_model,
    frequent_top_k,
    last_basket,
    precision_recall,
    tune_threshold,
)
from .simulate import SimConfig, simulate

N_TRAIN_TARGETS = 3


def split_users(users, seed: int, test_frac: float = 0.30, val_frac: float = 0.20):
    users = np.array(sorted(users))
    rng = np.random.default_rng(10_000 + seed)
    rng.shuffle(users)
    n_test = int(round(len(users) * test_frac))
    test, rest = users[:n_test], users[n_test:]
    n_val = int(round(len(rest) * val_frac))
    val, fit = rest[:n_val], rest[n_val:]
    return [int(u) for u in fit], [int(u) for u in val], [int(u) for u in test]


def score_baskets(baskets, truth) -> dict:
    keys = sorted(truth)
    f1s = [f1(baskets[k], truth[k]) for k in keys]
    pr = [precision_recall(baskets[k], truth[k]) for k in keys]
    return {
        "f1": float(np.mean(f1s)),
        "precision": float(np.mean([p for p, _ in pr])),
        "recall": float(np.mean([r for _, r in pr])),
        "mean_basket": float(np.mean([len(baskets[k]) for k in keys])),
        "per_order_f1": f1s,
    }


def run_seed(seed: int, n_users: int) -> dict:
    t0 = time.time()
    tables = simulate(SimConfig(n_users=n_users, seed=seed))
    hist = load_histories(tables["orders"], tables["order_items"])
    fit_u, val_u, test_u = split_users(hist, seed)

    stats = item_stats(strip_targets(hist, fit_u + val_u, N_TRAIN_TARGETS))
    fit_df, _ = build_examples(hist, fit_u, stats, n_targets=N_TRAIN_TARGETS)
    val_df, val_truth = build_examples(hist, val_u, stats, n_targets=1)
    test_df, test_truth = build_examples(hist, test_u, stats, n_targets=1)

    # target-order -> history, for the history-only baselines
    test_hist = {}
    for (u, num) in test_truth:
        test_hist[(u, num)] = [o for o in hist[u] if o.order_number < num]

    methods: dict[str, dict] = {}
    methods["last_basket"] = score_baskets({k: last_basket(h) for k, h in test_hist.items()}, test_truth)
    methods["frequent_top_k"] = score_baskets({k: frequent_top_k(h) for k, h in test_hist.items()}, test_truth)
    # ceiling: perfect prediction among previously bought items
    oracle = {}
    for k, g in test_df.groupby(["user_id", "order_number"]):
        oracle[k] = sorted(g.loc[g["label"] == 1, "item_id"])
    methods["oracle_repeat_items"] = score_baskets(oracle, test_truth)

    classifier: dict[str, dict] = {}
    specs = [
        ("logreg", "logreg", ALL_FEATURES),
        ("gbm_no_cycle", "gbm", COUNT_FEATURES),
        ("gbm", "gbm", ALL_FEATURES),
    ]
    for name, kind, feats in specs:
        model = fit_model(fit_df, kind, feats, seed)
        p_val = model.predict_proba(val_df)
        thr = tune_threshold(val_df, p_val, val_truth)
        p_test = model.predict_proba(test_df)
        y = test_df["label"].to_numpy()
        classifier[name] = {
            "roc_auc": float(roc_auc_score(y, p_test)),
            "average_precision": float(average_precision_score(y, p_test)),
            "log_loss": float(log_loss(y, np.clip(p_test, 1e-6, 1 - 1e-6))),
            "tuned_threshold": thr,
        }
        methods[f"{name}+threshold"] = score_baskets(
            baskets_from_scores(test_df, p_test, "threshold", thr), test_truth
        )
        methods[f"{name}+expected_f1"] = score_baskets(
            baskets_from_scores(test_df, p_test, "expected_f1"), test_truth
        )

    # paired bootstrap of the headline difference (gbm+expected_f1 - frequent_top_k)
    a = np.array(methods["gbm+expected_f1"]["per_order_f1"])
    b = np.array(methods["frequent_top_k"]["per_order_f1"])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(a), size=(2000, len(a)))
    diffs = (a[idx] - b[idx]).mean(axis=1)

    for m in methods.values():
        m.pop("per_order_f1")
    return {
        "seed": seed,
        "n_users": n_users,
        "split_users": {"fit": len(fit_u), "val": len(val_u), "test": len(test_u)},
        "rows": {"fit": len(fit_df), "val": len(val_df), "test": len(test_df)},
        "test_positive_rate": float(test_df["label"].mean()),
        "test_mean_true_basket": float(np.mean([len(v) for v in test_truth.values()])),
        "methods": methods,
        "classifier": classifier,
        "gbm_ef1_minus_frequent": {
            "mean": float((a - b).mean()),
            "ci95": [float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))],
        },
        "seconds": round(time.time() - t0, 1),
    }


def to_markdown(results: list[dict]) -> str:
    names = list(results[0]["methods"])
    lines = [
        "# reorderly benchmark (measured)",
        "",
        f"Seeds: {', '.join(str(r['seed']) for r in results)}; {results[0]['n_users']} synthetic users per seed; "
        f"test = final order of {results[0]['split_users']['test']} held-out users per seed.",
        "",
        "## Basket F1 on test orders (mean over orders, then mean ± sd over seeds)",
        "",
        "| method | F1 | precision | recall | items predicted |",
        "|---|---|---|---|---|",
    ]
    for n in names:
        vals = {k: [r["methods"][n][k] for r in results] for k in ["f1", "precision", "recall", "mean_basket"]}
        lines.append(
            f"| {n} | {np.mean(vals['f1']):.4f} ± {np.std(vals['f1']):.4f} | {np.mean(vals['precision']):.4f} "
            f"| {np.mean(vals['recall']):.4f} | {np.mean(vals['mean_basket']):.2f} |"
        )
    lines += [
        "",
        "## Candidate classifier (test rows)",
        "",
        "| model | ROC AUC | average precision | log loss | tuned threshold |",
        "|---|---|---|---|---|",
    ]
    for n in results[0]["classifier"]:
        c = [r["classifier"][n] for r in results]
        lines.append(
            f"| {n} | {np.mean([x['roc_auc'] for x in c]):.4f} | {np.mean([x['average_precision'] for x in c]):.4f} "
            f"| {np.mean([x['log_loss'] for x in c]):.4f} | {', '.join(f'{x['tuned_threshold']:.2f}' for x in c)} |"
        )
    lines += ["", "## Per seed: gbm+expected_f1 minus frequent_top_k (paired bootstrap, 2000 resamples)", ""]
    for r in results:
        d = r["gbm_ef1_minus_frequent"]
        lines.append(
            f"- seed {r['seed']}: {d['mean']:+.4f} F1 (95% CI {d['ci95'][0]:+.4f} to {d['ci95'][1]:+.4f}); "
            f"test positive rate {r['test_positive_rate']:.3f}, mean true basket {r['test_mean_true_basket']:.2f}, "
            f"{r['seconds']} s"
        )
    return "\n".join(lines) + "\n"


def run(seeds, n_users: int, out_dir) -> list[dict]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = [run_seed(s, n_users) for s in seeds]
    (out / "results.json").write_text(json.dumps(results, indent=2))
    (out / "results.md").write_text(to_markdown(results))
    return results
