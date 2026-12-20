"""End-to-end benchmark: simulate -> JUnit XML -> SQLite -> features -> models.

Repos are split into train / validation / test groups, so the same test
never appears on both sides and the model cannot memorise test names.
Thresholds are picked on validation repos for a target regression recall
and then applied unchanged to the test repos.
"""

from __future__ import annotations

import json
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

import numpy as np

from . import model as M
from .features import FEATURE_GROUPS, FEATURES, build_features, feature_matrix
from .junit import parse_junit
from .simulate import WorldConfig, load_truth, simulate_world
from .store import connect, ingest, load_repo, repos


def ingest_dir(conn, root: str | Path) -> int:
    n = 0
    for path in sorted(Path(root).rglob("*.xml")):
        n += ingest(conn, parse_junit(path.read_bytes()))
    return n


def split_repos(names: list[str], n_train: int, n_val: int):
    names = sorted(names)
    return names[:n_train], names[n_train:n_train + n_val], names[n_train + n_val:]


def run_seed(seed: int, cfg: WorldConfig, target_recall: float, n_train=6, n_val=2) -> dict:
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        truth_path = simulate_world(cfg, seed, Path(tmp) / "ci")
        conn = connect(Path(tmp) / "ci.db")
        n_reports = ingest_dir(conn, Path(tmp) / "ci")
        truth = load_truth(truth_path)
        rows_by_repo = {r: build_features(load_repo(conn, r)) for r in repos(conn)}
        conn.close()
    t_data = time.perf_counter() - t0

    tr, va, te = split_repos(list(rows_by_repo), n_train, n_val)
    pick = lambda names: [row for n in names for row in rows_by_repo[n]]  # noqa: E731
    train, val, test = pick(tr), pick(va), pick(te)
    y_tr, y_va, y_te = (M.truth_labels(x, truth) for x in (train, val, test))
    proxy_tr, proxy_va = M.retry_proxy_labels(train), M.retry_proxy_labels(val)

    causes = Counter(truth[(r.run_id, r.test_id)] for r in train + val + test)
    out = {
        "seed": seed,
        "reports_ingested": n_reports,
        "failures": {"train": len(train), "val": len(val), "test": len(test)},
        "causes": dict(sorted(causes.items())),
        "test_regression_share": round(float(y_te.mean()), 4),
        "proxy_label_error_rate_train": round(float(np.mean(proxy_tr != y_tr)), 4),
        "data_seconds": round(t_data, 2),
        "methods": {},
    }

    new_te = np.array([not r.evidence["failed_on_previous_run"] for r in test])
    out["test_new_failures"] = int(new_te.sum())
    out["test_new_failure_regression_share"] = round(float(y_te[new_te].mean()), 4)

    def record(name, val_scores, test_scores, threshold=None, label_val=y_va):
        thr = threshold if threshold is not None else M.threshold_for_recall(
            label_val, val_scores, target_recall)
        out["methods"][name] = {
            **M.score_metrics(y_te, test_scores),
            **M.operating_point(y_te, test_scores, thr),
            "new_failures": {
                **M.score_metrics(y_te[new_te], test_scores[new_te]),
                **M.operating_point(y_te[new_te], test_scores[new_te], thr),
            },
        }
        return thr

    for name, fn in M.BASELINES.items():
        # binary rules are judged at their own cutoff; only fail_rate has a tunable threshold
        record(name, fn(val), fn(test), threshold=None if name == "fail_rate" else 0.5)

    thresholds = {}
    for kind in ("logreg", "hgb"):
        mdl = M.fit(kind, train, y_tr, seed)
        pv, pt = M.predict_proba(mdl, val), M.predict_proba(mdl, test)
        thresholds[kind] = record(f"{kind}_truth_labels", pv, pt)
        cold = np.array([r.evidence["prior_runs"] < 10 for r in test])
        out[f"cold_start_{kind}"] = {
            "failures": int(cold.sum()),
            "regressions": int(y_te[cold].sum()),
            **M.operating_point(y_te[cold], pt[cold], thresholds[kind]),
        }
        if kind == "hgb":
            hgb_val, hgb_test = pv, pt
    # retry-derived training labels (what a team can collect without hand labelling)
    mdl = M.fit("hgb", train, proxy_tr, seed)
    pv, pt = M.predict_proba(mdl, val), M.predict_proba(mdl, test)
    record("hgb_retry_labels", pv, pt)                                  # threshold: labelled val
    record("hgb_retry_labels_retry_threshold", pv, pt, label_val=proxy_va)  # no hand labels at all
    # policy: model verdict 'rerun' really triggers a rerun; a failed rerun escalates.
    # The threshold is the hgb model's own (picked on validation), not re-tuned.
    t = thresholds["hgb"]
    flag_test = np.where(hgb_test >= t, 1.0, M.baseline_rerun_once(test))
    flag_val = np.where(hgb_val >= t, 1.0, M.baseline_rerun_once(val))
    record("hgb_then_rerun", flag_val, flag_test, threshold=0.5)
    out["reruns_per_failure"] = {
        "rerun_once": 1.0,
        "hgb_then_rerun": round(float(np.mean(hgb_test < t)), 4),
    }
    # ablation: drop one signal group at a time from the logistic model
    X_tr, X_te = np.asarray(feature_matrix(train)), np.asarray(feature_matrix(test))
    out["ablation_logreg"] = {}
    for group, names in (("none", ()), *FEATURE_GROUPS.items()):
        keep = [i for i, f in enumerate(FEATURES) if f not in names]
        mdl = M.make_model("logreg", seed).fit(X_tr[:, keep], y_tr)
        pt = mdl.predict_proba(X_te[:, keep])[:, 1]
        out["ablation_logreg"][f"without_{group}"] = {
            "average_precision": M.score_metrics(y_te, pt)["average_precision"],
            "new_failures_average_precision": M.score_metrics(y_te[new_te], pt[new_te])[
                "average_precision"],
        }
    out["seconds_total"] = round(time.perf_counter() - t0, 2)
    return out


def summarise(results: list[dict]) -> dict:
    methods = results[0]["methods"].keys()
    keys = ("average_precision", "roc_auc", "regression_recall", "investigate_precision",
            "missed_regressions", "flakes_sent_to_rerun", "flakes_escalated")
    summary = {}
    for m in methods:
        summary[m] = {}
        for k in keys:
            vals = [r["methods"][m][k] for r in results if r["methods"][m][k] is not None]
            if vals:
                summary[m][k] = {"mean": round(statistics.mean(vals), 4),
                                 "min": min(vals), "max": max(vals)}
            vals = [r["methods"][m]["new_failures"][k] for r in results
                    if r["methods"][m]["new_failures"][k] is not None]
            if vals:
                summary[m]["new." + k] = {"mean": round(statistics.mean(vals), 4),
                                          "min": min(vals), "max": max(vals)}
    return summary


def to_markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# flaketriage benchmark",
        "",
        f"Seeds: {report['seeds']} | target regression recall on validation repos: "
        f"{report['target_recall']} | config: {json.dumps(report['config'])}",
        "",
        "Test-repo results, mean over seeds with [min, max]. Positive class = regression.",
        "",
        "| method | avg precision | ROC AUC | regression recall | missed regressions | "
        "flakes sent to rerun | flakes escalated | investigate precision |",
        "|---|---|---|---|---|---|---|---|",
    ]

    def cell(m, k, fmt="{:.3f}"):
        v = s[m].get(k)
        if v is None:
            return "n/a"
        return f"{fmt.format(v['mean'])} [{fmt.format(v['min'])}, {fmt.format(v['max'])}]"

    for m in s:
        lines.append(
            f"| {m} | {cell(m, 'average_precision')} | {cell(m, 'roc_auc')} | "
            f"{cell(m, 'regression_recall')} | {cell(m, 'missed_regressions', '{:.1f}')} | "
            f"{cell(m, 'flakes_sent_to_rerun')} | {cell(m, 'flakes_escalated', '{:.1f}')} | "
            f"{cell(m, 'investigate_precision')} |"
        )
    lines += [
        "",
        "New failures only (the test passed on the previous commit's run): the case where "
        "triage matters most. Same thresholds as above.",
        "",
        "| method | avg precision | regression recall | missed regressions | "
        "flakes sent to rerun | flakes escalated |",
        "|---|---|---|---|---|---|",
    ]
    for m in s:
        lines.append(
            f"| {m} | {cell(m, 'new.average_precision')} | {cell(m, 'new.regression_recall')} | "
            f"{cell(m, 'new.missed_regressions', '{:.1f}')} | "
            f"{cell(m, 'new.flakes_sent_to_rerun')} | {cell(m, 'new.flakes_escalated', '{:.1f}')} |"
        )
    lines += [
        "",
        "Ablation (logistic regression retrained without one signal group; test average "
        "precision, mean over seeds):",
        "",
        "| removed group | all failures | new failures |",
        "|---|---|---|",
    ]
    for g in report["per_seed"][0]["ablation_logreg"]:
        a = [r["ablation_logreg"][g]["average_precision"] for r in report["per_seed"]]
        n = [r["ablation_logreg"][g]["new_failures_average_precision"] for r in report["per_seed"]]
        lines.append(f"| {g.removeprefix('without_')} | {statistics.mean(a):.3f} | "
                     f"{statistics.mean(n):.3f} |")
    lines += ["", "Per seed:", ""]
    for r in report["per_seed"]:
        lines.append(
            f"- seed {r['seed']}: {r['reports_ingested']} reports, failures {r['failures']}, "
            f"causes {r['causes']}, test regression share {r['test_regression_share']}, "
            f"retry-label error rate (train) {r['proxy_label_error_rate_train']}, "
            f"new failures in test {r['test_new_failures']} "
            f"(regression share {r['test_new_failure_regression_share']}), "
            f"reruns per failure {r['reruns_per_failure']}, "
            f"cold start (<10 prior runs, logreg) {r['cold_start_logreg']}, "
            f"{r['seconds_total']} s"
        )
    return "\n".join(lines) + "\n"


def run_benchmark(seeds, out_dir, cfg: WorldConfig | None = None, target_recall=0.95) -> dict:
    cfg = cfg or WorldConfig()
    results = [run_seed(s, cfg, target_recall) for s in seeds]
    report = {
        "seeds": list(seeds),
        "target_recall": target_recall,
        "config": cfg.__dict__,
        "summary": summarise(results),
        "per_seed": results,
    }
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / "benchmark.md").write_text(to_markdown(report))
    return report
