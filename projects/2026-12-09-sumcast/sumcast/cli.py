"""Command line interface: generate | forecast | backtest | benchmark."""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from .backtest import backtest, benchmark, render_markdown, write_reports
from .base import make_base
from .data import generate
from .hierarchy import DataError, SalesPanel, load_csv
from .reconcile import METHODS, Reconciler, coherence_gap


def forecast_frame(
    panel: SalesPanel,
    horizon: int = 14,
    base_name: str = "ridge",
    method: str = "mint_shrink",
    origin: str | None = None,
    nonnegative: bool = True,
) -> tuple[pd.DataFrame, dict]:
    """Fit on all days before `origin` (default: after the last day) and forecast `horizon` days."""
    hier = panel.hierarchy
    y = panel.all_series
    if origin is None:
        o = len(panel.dates)
    else:
        ts = pd.Timestamp(origin)
        if ts <= panel.dates[0] or ts > panel.dates[-1] + pd.Timedelta(days=1):
            raise DataError(f"origin must be within ({panel.dates[0].date()}, {panel.dates[-1].date()} + 1 day]")
        o = int((ts - panel.dates[0]).days)
    hist = y[:o]
    base = make_base(base_name).fit(hist, horizon)
    rec = Reconciler(hier, method).fit(base.residuals_, panel.bottom[:o])
    base_fc = base.predict(hist, horizon)
    final = rec.apply(base_fc, nonnegative=nonnegative and method != "base")
    dates = pd.date_range(panel.dates[0] + pd.Timedelta(days=o), periods=horizon, freq="D")
    rows = []
    for i, node in enumerate(hier.nodes):
        for h in range(horizon):
            rows.append(
                {
                    "date": dates[h].strftime("%Y-%m-%d"),
                    "level": hier.levels[i],
                    "node": node,
                    "parent": hier.parents[i] or "",
                    "base_forecast": round(float(base_fc[h, i]), 3),
                    "forecast": round(float(final[h, i]), 3),
                }
            )
    info = {
        "origin": dates[0].strftime("%Y-%m-%d"),
        "training_days": o,
        "base": base_name,
        "method": method,
        "mint_lambda": rec.lambda_,
        "base_coherence_gap": coherence_gap(base_fc, hier),
        "reconciled_coherence_gap": coherence_gap(final, hier),
        "filled_zero_rows": panel.filled_zero_rows,
    }
    return pd.DataFrame(rows), info


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sumcast", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic store-sales CSV")
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--days", type=int, default=1096)
    g.add_argument("--stores", default="6,5,5,4", help="stores per region, comma separated")
    g.add_argument("--no-opener", action="store_true", help="no store opening mid-history")
    g.add_argument("--out", required=True)

    f = sub.add_parser("forecast", help="coherent forecasts for every node")
    f.add_argument("--input", required=True)
    f.add_argument("--horizon", type=int, default=14)
    f.add_argument("--base", choices=("ridge", "snaive"), default="ridge")
    f.add_argument("--method", choices=METHODS, default="mint_shrink")
    f.add_argument("--origin", help="first forecast date YYYY-MM-DD (default: day after the data)")
    f.add_argument("--allow-negative", action="store_true")
    f.add_argument("--out", required=True)

    b = sub.add_parser("backtest", help="rolling-origin evaluation on your own CSV")
    b.add_argument("--input", required=True)
    b.add_argument("--base", choices=("ridge", "snaive"), default="ridge")
    b.add_argument("--test-days", type=int, default=112)
    b.add_argument("--horizon", type=int, default=14)
    b.add_argument("--step", type=int, default=7)
    b.add_argument("--json", help="also write results as JSON")

    m = sub.add_parser("benchmark", help="multi-seed synthetic benchmark")
    m.add_argument("--seeds", default="0,1,2,3,4,5,6,7,8,9")
    m.add_argument("--out-md", default="reports/benchmark.md")
    m.add_argument("--out-json", default="reports/benchmark.json")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "generate":
            stores = tuple(int(x) for x in args.stores.split(","))
            df = generate(seed=args.seed, n_days=args.days, stores_per_region=stores,
                          open_day=None if args.no_opener else min(700, args.days // 2))
            df.to_csv(args.out, index=False)
            print(f"wrote {len(df)} rows ({sum(stores)} stores, {args.days} days) to {args.out}")
        elif args.cmd == "forecast":
            panel = load_csv(args.input)
            df, info = forecast_frame(panel, args.horizon, args.base, args.method, args.origin,
                                      nonnegative=not args.allow_negative)
            df.to_csv(args.out, index=False)
            print(json.dumps(info, indent=2))
            print(f"wrote {len(df)} rows to {args.out}")
        elif args.cmd == "backtest":
            panel = load_csv(args.input)
            res = backtest(panel, args.base, test_days=args.test_days, horizon=args.horizon, step=args.step)
            print(f"base={res.base} origins={len(res.origins)}  RMSSE by level (lower is better)")
            print(f"{'method':<12} {'total':>7} {'region':>7} {'store':>7} {'all':>7} {'gap':>9}")
            for m, lv in res.level_rmsse.items():
                print(f"{m:<12} {lv['total']:7.3f} {lv['region']:7.3f} {lv['store']:7.3f} "
                      f"{lv['all']:7.3f} {res.max_coherence_gap[m]:9.1e}")
            for m, why in res.skipped.items():
                print(f"{m:<12} skipped ({why})")
            if args.json:
                with open(args.json, "w") as fh:
                    json.dump(res.to_dict(), fh, indent=2)
        elif args.cmd == "benchmark":
            seeds = tuple(int(x) for x in args.seeds.split(","))
            bench = benchmark(seeds=seeds)
            write_reports(bench, args.out_md, args.out_json)
            print(render_markdown(bench))
    except (DataError, ValueError, np.linalg.LinAlgError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0
