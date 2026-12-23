"""End-to-end measured evaluation: baselines, guarantee check and leakage ablation."""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import asdict, replace

import numpy as np
from sklearn.metrics import accuracy_score, f1_score

from . import HUMAN, QUEUES, rules
from .data import GenConfig, chronological_thread_split, generate, openers, random_row_split
from .model import Router, build_pipeline
from .selective import (
    apply_threshold,
    aurc,
    clopper_pearson_upper,
    ltt_threshold,
    naive_threshold,
)


def _labels(rows, key="label"):
    return np.asarray([r[key] for r in rows])


def _texts(rows):
    return [r["text"] for r in rows]


def fit_router(train, cal, alpha, delta, seed=0) -> tuple[Router, dict]:
    """Train on every training ticket; calibrate the threshold on calibration *openers*."""
    pipe = build_pipeline(seed).fit(_texts(train), _labels(train))
    router = Router(pipe, None, alpha, delta)
    cal = openers(cal)
    pred, conf = router.scores(_texts(cal))
    correct = (pred == _labels(cal)).astype(int)
    choice = ltt_threshold(conf, correct, alpha, delta)
    router.tau = choice.tau
    return router, {"ltt": choice, "naive": naive_threshold(conf, correct, alpha, delta)}


def _selective_summary(name, conf, correct, tau, delta, chosen_on_cal=None):
    res = apply_threshold(conf, correct, tau)
    ub = clopper_pearson_upper(res["errors"], res["n_selected"], delta) if res["n_selected"] else None
    out = {"method": name, "tau": tau, **res, "test_risk_upper_bound": ub}
    if chosen_on_cal is not None:
        out["cal_coverage"] = chosen_on_cal.coverage
        out["cal_risk"] = chosen_on_cal.empirical_risk
        out["cal_risk_upper_bound"] = chosen_on_cal.risk_upper_bound
    return out


def held_out_fresh_sample(cfg: GenConfig, cutoff_iso: str, n_threads: int) -> list[dict]:
    """Large independent sample from the same generator and period as the held-out data."""
    fresh = generate(replace(cfg, seed=cfg.seed + 1000, n_threads=n_threads))
    return [r for r in openers(fresh) if r["created_at"] >= cutoff_iso]


def guarantee_check(router_pipe, pool, fresh, alpha, delta, n_resamples, seed) -> dict:
    """Re-split the held-out openers into cal/test many times and check whether
    the threshold picked on cal has true risk <= alpha, using a large fresh sample as truth."""
    classes = np.asarray(router_pipe.classes_)
    def score(rows):
        p = router_pipe.predict_proba(_texts(rows))
        return classes[p.argmax(1)], p.max(1)
    pool_pred, pool_conf = score(pool)
    pool_correct = (pool_pred == _labels(pool)).astype(int)
    fresh_pred, fresh_conf = score(fresh)
    fresh_correct = (fresh_pred == _labels(fresh)).astype(int)

    if any(not r["id"].endswith("-0") for r in pool):
        raise ValueError("guarantee_check expects one opening ticket per thread")
    ids = list(range(len(pool)))
    rng = random.Random(seed)
    stats = {m: {"violations": 0, "coverage": [], "true_risk": [], "empty": 0} for m in ("ltt", "naive")}
    for _ in range(n_resamples):
        rng.shuffle(ids)
        idx = np.asarray(ids[: len(ids) // 2])
        for m, fn in (("ltt", ltt_threshold), ("naive", naive_threshold)):
            ch = fn(pool_conf[idx], pool_correct[idx], alpha, delta)
            if ch.tau is None:
                stats[m]["empty"] += 1
                stats[m]["coverage"].append(0.0)
                continue
            res = apply_threshold(fresh_conf, fresh_correct, ch.tau)
            stats[m]["coverage"].append(res["coverage"])
            stats[m]["true_risk"].append(res["selective_risk"])
            if res["selective_risk"] is not None and res["selective_risk"] > alpha:
                stats[m]["violations"] += 1
    out = {"n_resamples": n_resamples, "fresh_tickets": len(fresh), "alpha": alpha, "delta": delta}
    for m, s in stats.items():
        out[m] = {
            "violation_rate": s["violations"] / n_resamples,
            "mean_true_coverage": float(np.mean(s["coverage"])),
            "mean_true_risk": float(np.mean(s["true_risk"])) if s["true_risk"] else None,
            "max_true_risk": float(np.max(s["true_risk"])) if s["true_risk"] else None,
            "no_threshold": s["empty"],
        }
    return out


def leakage_ablation(rows, seed) -> dict:
    """Same model, same 80/20 size: leaky random-ticket split vs chronological thread split."""
    tr, te = random_row_split(rows, 0.2, seed)
    leaky = accuracy_score(_labels(te), build_pipeline(seed).fit(_texts(tr), _labels(tr)).predict(_texts(te)))
    a, b, c = chronological_thread_split(rows, (0.6, 0.2, 0.2))
    tr2 = a + b
    honest = accuracy_score(_labels(c), build_pipeline(seed).fit(_texts(tr2), _labels(tr2)).predict(_texts(c)))
    seen = {r["text"] for r in tr}
    exact_dupes = sum(r["text"] in seen for r in te)
    seen_threads = {r["thread_id"] for r in tr}
    shared = sum(r["thread_id"] in seen_threads for r in te)
    return {
        "random_ticket_split_accuracy": leaky,
        "chronological_thread_split_accuracy": honest,
        "random_split_test_tickets_whose_thread_is_in_train": shared / len(te),
        "random_split_test_tickets_with_exact_text_in_train": exact_dupes / len(te),
    }


def run(cfg: GenConfig = GenConfig(), alpha=0.05, delta=0.1, n_resamples=200, fresh_threads=20000, seed=0) -> tuple[Router, dict]:
    rows = generate(cfg)
    train, cal, test = chronological_thread_split(rows)
    router, choices = fit_router(train, cal, alpha, delta, seed)
    test_all = test
    test = openers(test)  # routing decisions are made once per thread

    y_test = _labels(test)
    pred, conf = router.scores(_texts(test))
    correct = (pred == y_test).astype(int)

    majority = Counter(_labels(train)).most_common(1)[0][0]
    rule_pred = np.asarray([rules.route(t) for t in _texts(test)])
    rule_sel = rule_pred != HUMAN
    rule_err = int((rule_pred[rule_sel] != y_test[rule_sel]).sum())

    report = {
        "config": {**{k: v for k, v in asdict(cfg).items() if k != "start"}, "alpha": alpha, "delta": delta, "seed": seed},
        "data": {
            "tickets": len(rows),
            "threads": len({r["thread_id"] for r in rows}),
            "train_tickets": len(train), "cal_tickets": len(cal), "test_tickets": len(test_all),
            "cal_openers": len(openers(cal)), "test_openers": len(test),
            "train_period": [train[0]["created_at"], max(r["created_at"] for r in train)],
            "cal_first_open": min(r["created_at"] for r in cal),
            "test_first_open": min(r["created_at"] for r in test),
            "recorded_label_noise_rate": float(np.mean(_labels(rows) != _labels(rows, "true_label"))),
            "test_label_counts": dict(Counter(y_test.tolist())),
        },
        "full_coverage": {
            "majority_class": {"label": majority, "accuracy": float(np.mean(y_test == majority)),
                                "macro_f1": float(f1_score(y_test, np.full(len(y_test), majority), labels=list(QUEUES), average="macro", zero_division=0))},
            "model": {"accuracy": float(correct.mean()),
                      "macro_f1": float(f1_score(y_test, pred, labels=list(QUEUES), average="macro")),
                      "aurc": aurc(conf, correct),
                      "accuracy_vs_true_label": float(np.mean(pred == _labels(test, "true_label")))},
        },
        "selective": [
            {"method": "keyword_rules", "tau": None, "coverage": float(rule_sel.mean()),
             "n_selected": int(rule_sel.sum()), "errors": rule_err,
             "selective_risk": rule_err / int(rule_sel.sum()) if rule_sel.any() else None,
             "test_risk_upper_bound": clopper_pearson_upper(rule_err, int(rule_sel.sum()), delta)},
            _selective_summary("model+naive_threshold", conf, correct, choices["naive"].tau, delta, choices["naive"]),
            _selective_summary("model+ltt_threshold", conf, correct, choices["ltt"].tau, delta, choices["ltt"]),
        ],
    }
    # Oracle-free reference: coverage the model could reach at alpha if test labels were known.
    order = np.argsort(-conf, kind="mergesort")
    cum_risk = np.cumsum(1 - correct[order]) / np.arange(1, len(order) + 1)
    ok = np.nonzero(cum_risk <= alpha)[0]
    report["selective_reference"] = {"test_hindsight_max_coverage_at_alpha": float((ok.max() + 1) / len(order)) if ok.size else 0.0}

    # "True" risk of each chosen threshold: a large fresh sample from the test period.
    fresh_test = held_out_fresh_sample(cfg, min(r["created_at"] for r in test), fresh_threads)
    f_pred, f_conf = router.scores(_texts(fresh_test))
    f_correct = (f_pred == _labels(fresh_test)).astype(int)
    report["data"]["fresh_test_period_openers"] = len(fresh_test)
    for s in report["selective"]:
        if s["method"].startswith("model+"):
            res = apply_threshold(f_conf, f_correct, s["tau"])
            s["fresh_coverage"], s["fresh_risk"] = res["coverage"], res["selective_risk"]
        else:
            rp = np.asarray([rules.route(t) for t in _texts(fresh_test)])
            sel = rp != HUMAN
            s["fresh_coverage"] = float(sel.mean())
            s["fresh_risk"] = float(np.mean(rp[sel] != _labels(fresh_test)[sel]))

    if n_resamples > 0:
        cutoff = min(r["created_at"] for r in cal)
        fresh = held_out_fresh_sample(cfg, cutoff, fresh_threads)
        report["guarantee_check"] = guarantee_check(router.pipeline, openers(cal) + test, fresh, alpha, delta, n_resamples, seed)
    report["leakage_ablation"] = leakage_ablation(rows, seed)
    return router, report


def format_report(rep: dict) -> str:
    d, fc = rep["data"], rep["full_coverage"]
    a, dl = rep["config"]["alpha"], rep["config"]["delta"]
    lines = [
        "# deferroute evaluation report",
        "",
        f"Synthetic data: {d['tickets']} tickets in {d['threads']} threads; train {d['train_tickets']}, "
        f"calibration {d['cal_tickets']}, test {d['test_tickets']} (chronological by thread opening time). "
        f"The model trains on all training tickets; calibration and test use thread openers only "
        f"({d['cal_openers']} and {d['test_openers']}), because routing happens once per thread.",
        f"Recorded-label noise rate (vs generator truth): {d['recorded_label_noise_rate']:.3f}. "
        f"Target: misroute rate <= {a} among auto-routed tickets, with confidence {1 - dl:.0%}.",
        "",
        "## Full coverage (route every ticket), test openers",
        "",
        "| method | accuracy | macro-F1 |",
        "|---|---|---|",
        f"| majority class ({fc['majority_class']['label']}) | {fc['majority_class']['accuracy']:.3f} | {fc['majority_class']['macro_f1']:.3f} |",
        f"| TF-IDF + logistic regression | {fc['model']['accuracy']:.3f} | {fc['model']['macro_f1']:.3f} |",
        "",
        f"Model AURC (area under risk-coverage curve, lower is better): {fc['model']['aurc']:.4f}. "
        f"Accuracy against generator truth instead of recorded labels: {fc['model']['accuracy_vs_true_label']:.3f}.",
        "",
        "## Selective routing, test openers",
        "",
        "| method | tau | cal coverage | cal risk | test coverage | test misroute rate | fresh-sample coverage | fresh-sample misroute rate |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in rep["selective"]:
        tau = "-" if s["tau"] is None else f"{s['tau']:.3f}"
        risk = "-" if s["selective_risk"] is None else f"{s['selective_risk']:.4f}"
        cc = f"{s['cal_coverage']:.3f}" if "cal_coverage" in s else "-"
        cr = f"{s['cal_risk']:.4f}" if "cal_risk" in s else "-"
        fr = "-" if s["fresh_risk"] is None else f"{s['fresh_risk']:.4f}"
        lines.append(f"| {s['method']} | {tau} | {cc} | {cr} | {s['coverage']:.3f} | {risk} | {s['fresh_coverage']:.3f} | {fr} |")
    lines += ["", f"Fresh sample: {d['fresh_test_period_openers']} independently generated openers from the test period, "
              "a close stand-in for each threshold's true coverage and risk. The test set has only "
              f"{d['test_openers']} openers, so its misroute rate has a standard error of roughly 0.007 near 5%.",
              "", f"Hindsight reference (test labels known): max coverage at risk <= {a} is "
              f"{rep['selective_reference']['test_hindsight_max_coverage_at_alpha']:.3f}."]
    if "guarantee_check" in rep:
        g = rep["guarantee_check"]
        lines += [
            "",
            "## Does the guarantee hold? (re-split held-out pool, truth from a fresh sample)",
            "",
            f"{g['n_resamples']} random 50/50 re-splits of calibration+test openers; each chosen threshold is scored on "
            f"{g['fresh_tickets']} fresh tickets from the same period. A violation is true risk > {a}; "
            f"the method promises a violation rate <= {dl}.",
            "",
            "| method | violation rate | mean coverage | mean true risk | max true risk | no threshold |",
            "|---|---|---|---|---|---|",
        ]
        for m in ("naive", "ltt"):
            s = g[m]
            mr = "-" if s["mean_true_risk"] is None else f"{s['mean_true_risk']:.4f}"
            xr = "-" if s["max_true_risk"] is None else f"{s['max_true_risk']:.4f}"
            lines.append(f"| {m} | {s['violation_rate']:.3f} | {s['mean_true_coverage']:.3f} | {mr} | {xr} | {s['no_threshold']} |")
    la = rep["leakage_ablation"]
    lines += [
        "",
        "## Leakage ablation (80/20, same model)",
        "",
        f"- random ticket split accuracy: {la['random_ticket_split_accuracy']:.3f} "
        f"({la['random_split_test_tickets_whose_thread_is_in_train']:.1%} of test tickets have their thread in train, "
        f"{la['random_split_test_tickets_with_exact_text_in_train']:.1%} have identical text in train)",
        f"- chronological thread split accuracy: {la['chronological_thread_split_accuracy']:.3f}",
        "",
    ]
    return "\n".join(lines)
