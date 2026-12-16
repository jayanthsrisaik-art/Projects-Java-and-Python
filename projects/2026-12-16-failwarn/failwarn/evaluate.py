"""End-to-end benchmark on synthetic fleets (several seeds)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

from failwarn.alerts import choose_threshold, evaluate_alerts, raise_alerts
from failwarn.features import FEATURES, build_features
from failwarn.labels import make_labels
from failwarn.models import CalendarRule, GBMModel, LogisticModel, VibrationRule
from failwarn.simulate import START, simulate
from failwarn.split import machine_time_split

HORIZON = 7
COOLDOWN = 7
BUDGET_MULTIPLIER = 2.0


def prepare(fleet, horizon: int = HORIZON, center: bool = False) -> pd.DataFrame:
    X = build_features(
        fleet.telemetry, fleet.failures, fleet.maintenance, fleet.machines, center=center
    )
    end = fleet.telemetry["date"].max()
    L = make_labels(fleet.telemetry, fleet.failures, horizon, observed_until=end)
    return X.assign(y=L["y"], days_to_failure=L["days_to_failure"])


def failure_rate(failures, telemetry, machines, until) -> float:
    """Failures per 1,000 machine-days among ``machines`` up to ``until``."""
    f = failures[failures["machine_id"].isin(machines) & (failures["date"] <= until)]
    t = telemetry[telemetry["machine_id"].isin(machines) & (telemetry["date"] <= until)]
    return 1000.0 * len(f) / max(1, len(t))


def _row_metrics(y: np.ndarray, s: np.ndarray) -> dict:
    s = np.where(np.isfinite(s), s, np.nanmin(s[np.isfinite(s)]) - 1)
    return {"pr_auc": float(average_precision_score(y, s)), "roc_auc": float(roc_auc_score(y, s))}


def run_seed(seed: int, n_machines: int = 400, n_days: int = 730) -> dict:
    fleet = simulate(n_machines, n_days, seed)
    frame = prepare(fleet)
    end = fleet.telemetry["date"].max()
    cutoff = START + pd.Timedelta(days=int(n_days * 0.65))
    sp = machine_time_split(frame, cutoff, HORIZON, seed=seed)
    train_machines = sorted(set(frame["machine_id"]) - set(sp.test_machines))
    base_rate = failure_rate(fleet.failures, fleet.telemetry, train_machines, sp.val_start)
    budget = BUDGET_MULTIPLIER * base_rate

    fit_rows = frame[sp.fit & frame["y"].notna().to_numpy()]
    val_rows = frame[sp.val]
    test_rows = frame[sp.test]
    test_lab = test_rows["y"].notna().to_numpy()

    truth = fleet.truth.set_index(["machine_id", "date"])["wear"]

    class Oracle:
        name = "oracle: true hidden wear (not deployable)"

        def fit(self, X, y):
            return self

        def score(self, X):
            return truth.reindex(pd.MultiIndex.from_frame(X[["machine_id", "date"]])).to_numpy()

    scorers = [CalendarRule(), VibrationRule(), LogisticModel(), GBMModel(seed=seed), Oracle()]
    results = {}
    for sc in scorers:
        sc.fit(fit_rows, fit_rows["y"].to_numpy())
        thr = choose_threshold(val_rows, sc.score(val_rows), budget, COOLDOWN)
        s_test = sc.score(test_rows)
        alerts = raise_alerts(test_rows, s_test, thr, COOLDOWN)
        res = evaluate_alerts(alerts, fleet.failures, test_rows, HORIZON, cutoff, end)
        res.update(_row_metrics(test_rows["y"].to_numpy()[test_lab], s_test[test_lab]))
        res["threshold"] = thr
        results[sc.name] = res

    # --- leakage demonstrations (gradient boosting only) ---
    leaks = {}
    labelled = frame[frame["y"].notna()]
    rng = np.random.default_rng(seed)
    in_test = rng.random(len(labelled)) < 0.3
    gbm = GBMModel(seed=seed).fit(labelled[~in_test], labelled["y"][~in_test].to_numpy())
    leaks["random row split"] = _row_metrics(
        labelled["y"][in_test].to_numpy(), gbm.score(labelled[in_test])
    )
    leaky = prepare(fleet, center=True)
    lf = leaky[sp.fit & leaky["y"].notna().to_numpy()]
    lv, lt = leaky[sp.val], leaky[sp.test]
    gbm_c = GBMModel(seed=seed).fit(lf, lf["y"].to_numpy())
    thr = choose_threshold(lv, gbm_c.score(lv), budget, COOLDOWN)
    s_lt = gbm_c.score(lt)
    alerts = raise_alerts(lt, s_lt, thr, COOLDOWN)
    res = evaluate_alerts(alerts, fleet.failures, lt, HORIZON, cutoff, end)
    lab = lt["y"].notna().to_numpy()
    res.update(_row_metrics(lt["y"].to_numpy()[lab], s_lt[lab]))
    leaks["centred rolling windows (sees ~3 future days)"] = res
    # training with end-of-window rows mislabelled as negative
    naive_y = frame["y"].fillna(0.0)
    nf_mask = sp.fit | (
        (~frame["machine_id"].isin(sp.test_machines)).to_numpy()
        & (frame["date"] <= sp.val_start).to_numpy()
    )
    leaks["no purge gap at val start (label windows cross into validation)"] = {
        "extra_training_rows": int(nf_mask.sum() - sp.fit.sum()),
        "positives_in_extra_rows": int(naive_y[nf_mask & ~sp.fit].sum()),
    }

    return {
        "seed": seed,
        "rows": int(len(frame)),
        "machines": n_machines,
        "test_machines": len(sp.test_machines),
        "failures": int(len(fleet.failures)),
        "positive_rate_fit": float(fit_rows["y"].mean()),
        "fit_rows": int(len(fit_rows)),
        "val_rows": int(len(val_rows)),
        "test_rows": int(len(test_rows)),
        "test_rows_labelled": int(test_lab.sum()),
        "base_failure_rate_per_1000": base_rate,
        "budget_per_1000": budget,
        "models": results,
        "leakage": leaks,
    }


def _fmt(vals, digits=3, pct=False):
    vals = np.array([v for v in vals if v == v], dtype=float)
    if vals.size == 0:
        return "–"
    if pct:
        return f"{100 * vals.mean():.1f}% ± {100 * vals.std():.1f}"
    return f"{vals.mean():.{digits}f} ± {vals.std():.{digits}f}"


def report(runs: list[dict]) -> str:
    names = list(runs[0]["models"])
    lines = [
        "# failwarn benchmark",
        "",
        f"Seeds: {[r['seed'] for r in runs]}. Each seed: {runs[0]['machines']} machines x "
        f"730 days, {runs[0]['test_machines']} held-out machines evaluated after the cutoff "
        "(day 474). Horizon H = 7 days, cooldown 7 days.",
        "Alert budget per seed = 2 x the training failure rate "
        f"(mean {np.mean([r['budget_per_1000'] for r in runs]):.2f} alerts per 1,000 machine-days); "
        "each scorer's threshold is the lowest one that stays within the budget on the "
        "validation window (training machines, last 120 days before the cutoff).",
        "Mean ± std across seeds.",
        "",
        "## Data per seed",
        "",
        "| seed | rows | failures | fit rows | fit positive rate | val rows | test rows (labelled) "
        "| test events |",
        "|---|---|---|---|---|---|---|---|",
    ]
    first = names[0]
    for r in runs:
        lines.append(
            f"| {r['seed']} | {r['rows']:,} | {r['failures']} | {r['fit_rows']:,} | "
            f"{100 * r['positive_rate_fit']:.2f}% | {r['val_rows']:,} | {r['test_rows']:,} "
            f"({r['test_rows_labelled']:,}) | {r['models'][first]['events']} |"
        )
    lines += [
        "",
        "## Held-out machines, after the cutoff",
        "",
        "| scorer | PR-AUC | ROC-AUC | event recall | recall (wear) | recall (sudden) | "
        "median lead (days) | alert precision | alerts / 1,000 machine-days |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for n in names:
        m = [r["models"][n] for r in runs]
        lines.append(
            f"| {n} | {_fmt([x['pr_auc'] for x in m])} | {_fmt([x['roc_auc'] for x in m])} | "
            f"{_fmt([x['event_recall'] for x in m], pct=True)} | "
            f"{_fmt([x.get('recall_wear', np.nan) for x in m], pct=True)} | "
            f"{_fmt([x.get('recall_sudden', np.nan) for x in m], pct=True)} | "
            f"{_fmt([x['median_lead_days'] for x in m], 1)} | "
            f"{_fmt([x['alert_precision'] for x in m], pct=True)} | "
            f"{_fmt([x['alerts_per_1000_machine_days'] for x in m], 2)} |"
        )
    gb = "gradient boosting"
    proper = [r["models"][gb]["pr_auc"] for r in runs]
    rnd = [r["leakage"]["random row split"]["pr_auc"] for r in runs]
    cen_key = "centred rolling windows (sees ~3 future days)"
    cen = [r["leakage"][cen_key] for r in runs]
    purge = [r["leakage"]["no purge gap at val start (label windows cross into validation)"]
             for r in runs]
    lines += [
        "",
        "## Leakage demonstrations (gradient boosting)",
        "",
        "| setup | PR-AUC | event recall | alert precision |",
        "|---|---|---|---|",
        f"| proper: held-out machines, future period, past-only features | {_fmt(proper)} | "
        f"{_fmt([r['models'][gb]['event_recall'] for r in runs], pct=True)} | "
        f"{_fmt([r['models'][gb]['alert_precision'] for r in runs], pct=True)} |",
        f"| random 70/30 row split (same machines and days on both sides) | {_fmt(rnd)} | – | – |",
        f"| centred rolling windows, proper split | {_fmt([c['pr_auc'] for c in cen])} | "
        f"{_fmt([c['event_recall'] for c in cen], pct=True)} | "
        f"{_fmt([c['alert_precision'] for c in cen], pct=True)} |",
        "",
        "Purge gap: without it, the training set would gain "
        f"{np.mean([p['extra_training_rows'] for p in purge]):.0f} rows per seed whose label "
        "windows reach into the validation period, "
        f"{np.mean([p['positives_in_extra_rows'] for p in purge]):.1f} of them positive "
        "(labelled with failures that happen after the training cut).",
        "",
    ]
    return "\n".join(lines)


def benchmark(seeds, out_dir: str | Path, n_machines: int = 400, n_days: int = 730) -> list[dict]:
    runs = [run_seed(s, n_machines, n_days) for s in seeds]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps(runs, indent=2, default=float))
    (out / "benchmark.md").write_text(report(runs))
    return runs
