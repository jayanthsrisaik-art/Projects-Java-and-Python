"""Out-of-time benchmark: discrimination, calibration, monotonicity and reason-code quality.

For each seed: generate applications, split by month (train 1-18, test 19-24), fit every
model on train only, and measure on test. Nothing in the test window touches fitting,
binning, cutoffs or the probe grids (grids come from training quantiles).
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score, roc_curve

from monoscore.contract import FEATURE_NAMES, TARGET, feature_frame, monotonic_cst
from monoscore.data import generate, time_split, true_penalties
from monoscore.models import all_models, best_values, counterfactual_penalties

TOL = 1e-9
MATERIAL = 0.005  # a wrong-way PD move of half a percentage point is visible to a customer


def ks_stat(y, p) -> float:
    fpr, tpr, _ = roc_curve(y, p)
    return float(np.max(tpr - fpr))


def bad_rate_at_approval(y, p, rate: float = 0.70) -> float:
    """Default rate among the `rate` share of applicants with the lowest PD."""
    k = int(round(rate * len(p)))
    order = np.argsort(p, kind="stable")[:k]
    return float(np.asarray(y)[order].mean())


def discrimination(y, p) -> dict:
    y = np.asarray(y)
    return {
        "auc": float(roc_auc_score(y, p)),
        "ks": ks_stat(y, p),
        "brier": float(brier_score_loss(y, p)),
        "log_loss": float(log_loss(y, np.clip(p, 1e-12, 1 - 1e-12))),
        "mean_pd": float(np.mean(p)),
        "observed_rate": float(y.mean()),
        "bad_rate_at_70pct_approval": bad_rate_at_approval(y, p),
    }


def probe_grid(train: pd.DataFrame, n_points: int = 25) -> dict[str, np.ndarray]:
    X = feature_frame(train)
    return {n: np.unique(np.nanquantile(X[n], np.linspace(0.01, 0.99, n_points))) for n in FEATURE_NAMES}


def monotonicity(model, rows: pd.DataFrame, grids: dict[str, np.ndarray]) -> dict:
    """Sweep each feature over its grid with the other features held at the row's values.

    A curve violates when PD moves against the contract direction by more than TOL at any
    step (and "materially" when by more than MATERIAL). Returns the share of violating
    (row, feature) curves overall and per feature, and
    the mean size of the largest wrong-way move among violating curves.
    """
    per_feature, worst = {}, []
    total_bad = total_material = total = 0
    for n, d in zip(FEATURE_NAMES, monotonic_cst()):
        g = grids[n]
        big = rows.loc[rows.index.repeat(len(g))].copy()
        big[n] = np.tile(g, len(rows))
        p = model.predict_pd(big).reshape(len(rows), len(g))
        wrong = -d * np.diff(p, axis=1)  # > 0 means PD moved the wrong way
        bad = (wrong > TOL).any(axis=1)
        per_feature[n] = float(bad.mean())
        worst.extend(wrong.max(axis=1)[bad].tolist())
        total_bad += int(bad.sum())
        total_material += int((wrong > MATERIAL).any(axis=1).sum())
        total += len(rows)
    return {
        "violating_curves": total_bad / total,
        "material_violating_curves": total_material / total,
        "by_feature": per_feature,
        "mean_worst_wrong_move": float(np.mean(worst)) if worst else 0.0,
    }


def reason_quality(pen: pd.DataFrame, truth: pd.DataFrame, k: int = 3) -> dict:
    """Compare a model's per-feature penalties with the true ones on the same rows.

    top1_in_true_top2: the first reason is one of the two features truly costing most.
    precision_at_3: overlap of the model's top-3 and the true top-3.
    incoherent: share of (row, feature) penalties < 0, i.e. moving the feature to its best
    value would *raise* the predicted PD — a reason that can't be explained to anyone.
    """
    P, T = pen[list(FEATURE_NAMES)].to_numpy(), truth[list(FEATURE_NAMES)].to_numpy()
    ptop = np.argsort(-P, axis=1, kind="stable")
    ttop = np.argsort(-T, axis=1, kind="stable")
    top1 = np.mean([ptop[i, 0] in ttop[i, :2] for i in range(len(P))])
    prec = np.mean([len(set(ptop[i, :k]) & set(ttop[i, :k])) / k for i in range(len(P))])
    return {
        "top1_in_true_top2": float(top1),
        "precision_at_3": float(prec),
        "incoherent": float((P < -TOL).mean()),
    }


def run_seed(seed: int, rows: int = 30_000, probe_rows: int = 300, reason_rows: int = 1000) -> dict:
    df = generate(rows, seed)
    train, test = time_split(df)
    assert train["application_month"].max() < test["application_month"].min()
    rng = np.random.default_rng(seed + 10_000)
    probe = test.iloc[rng.choice(len(test), size=min(probe_rows, len(test)), replace=False)]
    grids = probe_grid(train)
    best = best_values(train)

    out = {"seed": seed, "n_train": len(train), "n_test": len(test), "models": {}}
    fitted = {}
    for m in all_models(seed):
        m.fit(train, train[TARGET])
        fitted[m.name] = m
        res = discrimination(test[TARGET], m.predict_pd(test))
        if m.name != "gbm_leaky":
            res["monotonicity"] = monotonicity(m, probe, grids)
        out["models"][m.name] = res

    sc = fitted["scorecard"].sc
    declined = test[sc.score(test) < sc.cutoff]
    declined = declined.iloc[
        rng.choice(len(declined), size=min(reason_rows, len(declined)), replace=False)
    ]
    truth = true_penalties(declined)
    lost = sc.points_lost(declined).reindex(columns=list(FEATURE_NAMES), fill_value=0.0)
    reasons = {"scorecard_points_lost": reason_quality(lost, truth)}
    for name in ("raw_logit", "gbm", "gbm_monotone"):
        pen = counterfactual_penalties(fitted[name], declined, best)
        reasons[f"{name}_counterfactual"] = reason_quality(pen, truth)
    out["reasons"] = reasons
    out["n_reason_rows"] = len(declined)
    out["scorecard_dropped"] = sc.dropped
    out["test_approval_rate_at_train_cutoff"] = float((sc.score(test) >= sc.cutoff).mean())
    return out


def _flatten(d, prefix=""):
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[key] = v
    return out


def benchmark(seeds, rows: int = 30_000) -> dict:
    runs = [run_seed(s, rows) for s in seeds]
    flat = [_flatten({"models": r["models"], "reasons": r["reasons"]}) for r in runs]
    keys = sorted(set().union(*flat))
    summary = {
        k: {"mean": float(np.mean([f[k] for f in flat if k in f])), "std": float(np.std([f[k] for f in flat if k in f]))}
        for k in keys
    }
    return {"seeds": list(seeds), "rows": rows, "runs": runs, "summary": summary}


def to_markdown(result: dict) -> str:
    s = result["summary"]
    models = list(result["runs"][0]["models"])

    def cell(key, fmt="{:.3f}"):
        if key not in s:
            return "—"
        return (fmt + " ± " + fmt).format(s[key]["mean"], s[key]["std"])

    lines = [
        f"# monoscore benchmark ({len(result['seeds'])} seeds × {result['rows']:,} applications)",
        "",
        "Train months 1–18, out-of-time test months 19–24. Mean ± std across seeds "
        f"{result['seeds']}.",
        "",
        "## Discrimination and calibration (test)",
        "",
        "| model | AUC | KS | Brier | mean PD | observed | bad rate @70% approval | violating curves | curves with a move > 0.5 pp |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m in models:
        p = f"models.{m}."
        lines.append(
            f"| {m} | {cell(p+'auc')} | {cell(p+'ks')} | {cell(p+'brier', '{:.4f}')} | "
            f"{cell(p+'mean_pd')} | {cell(p+'observed_rate')} | {cell(p+'bad_rate_at_70pct_approval')} | "
            f"{cell(p+'monotonicity.violating_curves')} | {cell(p+'monotonicity.material_violating_curves')} |"
        )
    lines += [
        "",
        "`gbm_leaky` additionally sees `collections_calls_90d`, which is recorded after the loan is",
        "booked. Its score shows what leakage looks like; it is not a deployable model.",
        "",
        "## Monotonicity violations by feature (share of probed curves)",
        "",
        "| feature | " + " | ".join(m for m in models if m != "gbm_leaky") + " |",
        "|---|" + "---|" * (len(models) - 1),
    ]
    for f in FEATURE_NAMES:
        row = [cell(f"models.{m}.monotonicity.by_feature.{f}") for m in models if m != "gbm_leaky"]
        lines.append(f"| {f} | " + " | ".join(row) + " |")
    lines += [
        "",
        "## Reason codes on declined test applicants vs the true penalties",
        "",
        "| method | top-1 in true top-2 | precision@3 | incoherent penalties |",
        "|---|---|---|---|",
    ]
    for r in result["runs"][0]["reasons"]:
        p = f"reasons.{r}."
        lines.append(
            f"| {r} | {cell(p+'top1_in_true_top2')} | {cell(p+'precision_at_3')} | {cell(p+'incoherent', '{:.4f}')} |"
        )
    lines.append("")
    return "\n".join(lines)


def save(result: dict, json_path, md_path) -> None:
    with open(json_path, "w") as fh:
        json.dump(result, fh, indent=1)
        fh.write("\n")
    with open(md_path, "w") as fh:
        fh.write(to_markdown(result))
