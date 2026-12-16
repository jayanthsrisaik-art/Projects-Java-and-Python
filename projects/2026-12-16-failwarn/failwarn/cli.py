"""Command line: simulate | train | score | benchmark."""

from __future__ import annotations

import argparse
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn

from failwarn import data
from failwarn.alerts import choose_threshold, raise_alerts
from failwarn.evaluate import BUDGET_MULTIPLIER, COOLDOWN, HORIZON, benchmark, failure_rate
from failwarn.features import FEATURES, build_features
from failwarn.labels import make_labels
from failwarn.models import GBMModel
from failwarn.simulate import simulate


def cmd_simulate(a) -> int:
    fleet = simulate(a.machines, a.days, a.seed)
    data.save(fleet, a.out)
    print(
        f"wrote {len(fleet.telemetry):,} telemetry rows, {len(fleet.failures)} failures, "
        f"{len(fleet.maintenance)} maintenance records for {a.machines} machines to {a.out}"
    )
    return 0


def train_model(t: data.Tables, horizon: int, val_days: int, budget: float | None,
                seed: int = 0) -> dict:
    """Fit on everything except the last ``val_days`` of labelled history, which picks the
    alert threshold. Rows whose label windows would cross into the validation period are
    purged."""
    feats = build_features(t.telemetry, t.failures, t.maintenance, t.machines)
    end = t.telemetry["date"].max()
    labels = make_labels(t.telemetry, t.failures, horizon, observed_until=end)
    frame = feats.assign(y=labels["y"])
    h = pd.Timedelta(days=horizon)
    last_labelled = end - h
    val_start = last_labelled - pd.Timedelta(days=val_days)
    fit = frame[(frame["date"] + h <= val_start) & frame["y"].notna()]
    val = frame[(frame["date"] > val_start) & (frame["date"] <= last_labelled)]
    if fit["y"].sum() < 5:
        raise SystemExit(f"only {int(fit['y'].sum())} positive training rows; need more history")
    base = failure_rate(t.failures, t.telemetry, set(t.machines["machine_id"]), val_start)
    if budget is None:
        budget = BUDGET_MULTIPLIER * base
    model = GBMModel(seed=seed).fit(fit, fit["y"].to_numpy())
    threshold = choose_threshold(val, model.score(val), budget, COOLDOWN)
    return {
        "model": model,
        "threshold": threshold,
        "horizon": horizon,
        "cooldown": COOLDOWN,
        "budget_per_1000": budget,
        "features": FEATURES,
        "trained_until": str(val_start.date()),
        "sklearn_version": sklearn.__version__,
        "fit_rows": int(len(fit)),
        "fit_positives": int(fit["y"].sum()),
    }


def score_tables(bundle: dict, t: data.Tables, as_of: pd.Timestamp | None = None):
    feats = build_features(t.telemetry, t.failures, t.maintenance, t.machines)
    if as_of is not None:
        feats = feats[feats["date"] <= as_of]
    risk = bundle["model"].score(feats)
    alerts = raise_alerts(feats, risk, bundle["threshold"], bundle["cooldown"])
    feats = feats.assign(risk=risk)
    latest = feats.sort_values("date").groupby("machine_id").tail(1).copy()
    last_alert = alerts.groupby("machine_id")["date"].max()
    latest["last_alert_date"] = latest["machine_id"].map(last_alert)
    latest["alert_today"] = latest["last_alert_date"].eq(latest["date"])
    latest["above_threshold"] = latest["risk"] >= bundle["threshold"]
    cols = ["machine_id", "date", "risk", "above_threshold", "alert_today", "last_alert_date",
            "days_since_service", "vib_ratio_ref", "temp_vs_ref"]
    latest = latest[cols].sort_values(["risk", "machine_id"], ascending=[False, True])
    return latest.reset_index(drop=True), alerts.reset_index(drop=True)


def _write_csv(df: pd.DataFrame, path: str) -> None:
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime("%Y-%m-%d")
    out.to_csv(path, index=False, float_format="%.6f")


def cmd_train(a) -> int:
    t = data.load(a.data)
    bundle = train_model(t, a.horizon, a.val_days, a.budget, a.seed)
    Path(a.model).parent.mkdir(parents=True, exist_ok=True)
    with open(a.model, "wb") as fh:
        pickle.dump(bundle, fh)
    print(
        f"trained on {bundle['fit_rows']:,} rows ({bundle['fit_positives']} positive) until "
        f"{bundle['trained_until']}; alert threshold {bundle['threshold']:.4f} for a budget of "
        f"{bundle['budget_per_1000']:.2f} alerts per 1,000 machine-days -> {a.model}"
    )
    return 0


def cmd_score(a) -> int:
    with open(a.model, "rb") as fh:  # only load model files you created yourself
        bundle = pickle.load(fh)
    t = data.load(a.data)
    as_of = pd.Timestamp(a.as_of) if a.as_of else None
    latest, alerts = score_tables(bundle, t, as_of)
    _write_csv(latest, a.out)
    if a.alerts_out:
        _write_csv(alerts.rename(columns={"score": "risk"}), a.alerts_out)
    n_hot = int(latest["above_threshold"].sum())
    print(f"scored {len(latest)} machines as of {latest['date'].max().date()}: "
          f"{n_hot} above threshold, {int(latest['alert_today'].sum())} new alerts -> {a.out}")
    print(latest.head(a.top).to_string(index=False))
    return 0


def cmd_benchmark(a) -> int:
    runs = benchmark(a.seeds, a.out, a.machines, a.days)
    print((Path(a.out) / "benchmark.md").read_text())
    print(f"{len(runs)} seeds -> {a.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="failwarn", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate", help="write a synthetic fleet as CSV files")
    s.add_argument("--machines", type=int, default=400)
    s.add_argument("--days", type=int, default=730)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_simulate)

    s = sub.add_parser("train", help="train the gradient boosting warning model")
    s.add_argument("--data", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--horizon", type=int, default=HORIZON)
    s.add_argument("--val-days", type=int, default=90)
    s.add_argument("--budget", type=float, default=None,
                   help="alerts per 1,000 machine-days (default: 2x observed failure rate)")
    s.add_argument("--seed", type=int, default=0)
    s.set_defaults(func=cmd_train)

    s = sub.add_parser("score", help="score the latest day per machine and list alerts")
    s.add_argument("--data", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--alerts-out")
    s.add_argument("--as-of")
    s.add_argument("--top", type=int, default=10)
    s.set_defaults(func=cmd_score)

    s = sub.add_parser("benchmark", help="multi-seed benchmark vs baselines + leakage demos")
    s.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2, 3, 4])
    s.add_argument("--machines", type=int, default=400)
    s.add_argument("--days", type=int, default=730)
    s.add_argument("--out", default="reports")
    s.set_defaults(func=cmd_benchmark)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
