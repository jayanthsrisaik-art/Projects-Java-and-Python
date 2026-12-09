"""Rolling-origin backtest and multi-seed benchmark.

Split: the last ``test_days`` days are the test period. Base models, residual covariances,
top-down proportions and RMSSE scales are all estimated on the training period only. Inside
the test period, forecasts are issued every ``step`` days for ``horizon`` days ahead, each
from the history up to its origin; models are not refitted between origins.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from .base import make_base
from .data import generate
from .hierarchy import SalesPanel, panel_from_frame
from .metrics import rmsse, seasonal_scale, wape
from .reconcile import METHODS, Reconciler, coherence_gap

LEVELS = ("total", "region", "store")
TIE = 1e-9  # smaller RMSSE differences are floating-point noise, not wins


@dataclass
class BacktestResult:
    base: str
    origins: list[int]
    per_series: dict[str, np.ndarray]  # method -> RMSSE per node
    level_rmsse: dict[str, dict[str, float]]  # method -> level -> mean RMSSE
    total_wape: dict[str, float]
    max_coherence_gap: dict[str, float]
    mint_lambda: float | None
    skipped: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "base": self.base,
            "n_origins": len(self.origins),
            "level_rmsse": self.level_rmsse,
            "total_wape": self.total_wape,
            "max_coherence_gap": self.max_coherence_gap,
            "mint_lambda": self.mint_lambda,
            "skipped": self.skipped,
        }


def backtest(
    panel: SalesPanel,
    base_name: str = "ridge",
    methods: tuple[str, ...] = METHODS,
    test_days: int = 112,
    horizon: int = 14,
    step: int = 7,
    nonnegative: bool = True,
) -> BacktestResult:
    hier = panel.hierarchy
    y = panel.all_series
    n_days = y.shape[0]
    train_end = n_days - test_days
    if train_end <= 0:
        raise ValueError("test period is longer than the data")
    if test_days < horizon:
        raise ValueError("test period must be at least one horizon long")

    train = y[:train_end]
    base = make_base(base_name).fit(train, horizon)
    scale = seasonal_scale(train)

    recs: dict[str, Reconciler] = {}
    skipped: dict[str, str] = {}
    for m in methods:
        try:
            recs[m] = Reconciler(hier, m).fit(base.residuals_, panel.bottom[:train_end])
        except (np.linalg.LinAlgError, ValueError) as exc:
            skipped[m] = f"{type(exc).__name__}: {exc}"

    origins = list(range(train_end, n_days - horizon + 1, step))
    fc = {m: [] for m in recs}
    actual = []
    for o in origins:
        base_fc = base.predict(y[:o], horizon)
        actual.append(y[o : o + horizon])
        for m, rec in recs.items():
            fc[m].append(rec.apply(base_fc, nonnegative=nonnegative and m != "base"))
    act = np.concatenate(actual)

    per_series, level_rmsse, total_wape, gaps = {}, {}, {}, {}
    for m in recs:
        f = np.concatenate(fc[m])
        r = rmsse(act, f, scale)
        per_series[m] = r
        level_rmsse[m] = {lv: float(r[hier.level_index(lv)].mean()) for lv in LEVELS}
        level_rmsse[m]["all"] = float(r.mean())
        total_wape[m] = float(wape(act[:, :1], f[:, :1])[0])
        gaps[m] = coherence_gap(f, hier)
    lam = recs["mint_shrink"].lambda_ if "mint_shrink" in recs else None
    return BacktestResult(base_name, origins, per_series, level_rmsse, total_wape, gaps, lam, skipped)


def benchmark(
    seeds: tuple[int, ...] = (0, 1, 2, 3, 4),
    bases: tuple[str, ...] = ("snaive", "ridge"),
    methods: tuple[str, ...] = METHODS,
    **kwargs,
) -> dict:
    """Run backtests on several synthetic datasets and collect the results."""
    runs = []
    for seed in seeds:
        panel = panel_from_frame(generate(seed=seed))
        for b in bases:
            res = backtest(panel, base_name=b, methods=methods, **kwargs)
            runs.append({"seed": seed, **res.to_dict()})
    return {"seeds": list(seeds), "bases": list(bases), "methods": list(methods), "runs": runs}


def summarize(bench: dict) -> list[dict]:
    """Mean/std over seeds of RMSSE per level, plus win counts against the base forecasts."""
    rows = []
    for b in bench["bases"]:
        runs = [r for r in bench["runs"] if r["base"] == b]
        for m in bench["methods"]:
            ok = [r for r in runs if m in r["level_rmsse"]]
            if not ok:
                rows.append({"base": b, "method": m, "skipped": runs[0]["skipped"].get(m, "n/a")})
                continue
            row = {"base": b, "method": m, "n_seeds": len(ok)}
            for lv in (*LEVELS, "all"):
                vals = np.array([r["level_rmsse"][m][lv] for r in ok])
                row[f"{lv}_mean"] = float(vals.mean())
                row[f"{lv}_std"] = float(vals.std(ddof=1)) if len(vals) > 1 else 0.0
            row["total_wape"] = float(np.mean([r["total_wape"][m] for r in ok]))
            row["max_gap"] = float(max(r["max_coherence_gap"][m] for r in ok))
            for ref in ("base", "bottom_up"):
                row[f"wins_vs_{ref}"] = int(
                    sum(
                        r["level_rmsse"][m]["all"] < r["level_rmsse"][ref]["all"] - TIE
                        for r in ok
                        if ref in r["level_rmsse"]
                    )
                )
            rows.append(row)
    return rows


def render_markdown(bench: dict) -> str:
    rows = summarize(bench)
    lines = [
        "# sumcast benchmark",
        "",
        f"Synthetic seeds: {bench['seeds']}. 20 stores in 4 regions, 1,096 days; last 112 days are the",
        "test period, 15 weekly origins x 14-day horizon. RMSSE is averaged over the series of each level",
        "(lower is better; 1.0 = as bad as the in-sample one-step seasonal naive). Mean ± std over seeds.",
        "`wins vs base` / `wins vs BU` = seeds where the method's all-series RMSSE is lower than the same",
        "base model's unreconciled / bottom-up forecasts.",
        "`gap` = largest relative parent-vs-sum-of-children mismatch seen in any forecast.",
        "",
    ]
    for b in bench["bases"]:
        lines += [
            f"## base model: {b}",
            "",
            "| method | total | region | store | all series | total WAPE | wins vs base | wins vs BU | gap |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            if r["base"] != b:
                continue
            if "skipped" in r:
                lines.append(f"| {r['method']} | skipped: {r['skipped']} | | | | | | | |")
                continue
            cells = [f"{r[f'{lv}_mean']:.3f} ± {r[f'{lv}_std']:.3f}" for lv in (*LEVELS, "all")]
            lines.append(
                f"| {r['method']} | {' | '.join(cells)} | {r['total_wape']:.3f} | "
                f"{r['wins_vs_base']}/{r['n_seeds']} | {r['wins_vs_bottom_up']}/{r['n_seeds']} | "
                f"{r['max_gap']:.1e} |"
            )
        lines.append("")
    lams = [r["mint_lambda"] for r in bench["runs"] if r["mint_lambda"] is not None]
    if lams:
        lines.append(f"MinT shrinkage intensity λ ranged {min(lams):.3f}–{max(lams):.3f}.")
        lines.append("")
    return "\n".join(lines)


def write_reports(bench: dict, md_path: str, json_path: str | None = None) -> None:
    with open(md_path, "w") as fh:
        fh.write(render_markdown(bench))
    if json_path:
        with open(json_path, "w") as fh:
            json.dump(bench, fh, indent=2)
