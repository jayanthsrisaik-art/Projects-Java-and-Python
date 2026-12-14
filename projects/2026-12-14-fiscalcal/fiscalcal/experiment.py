"""Benchmark: how wrong is reported comp growth under each convention?

For every seed we generate synthetic chain sales with a known like-for-like
trend, load them through the real warehouse path (CSV -> validation -> SQLite
-> windows.sql -> comps.sql) and compare each reported growth with the true
trend growth over the same windows. Errors are in percentage points.
"""

from __future__ import annotations

import csv
import json
import statistics
import tempfile
from datetime import date, timedelta
from pathlib import Path

from . import synth, warehouse
from .calendar import CalendarConfig, fiscal_year
from .holidays import easter_sunday, nth_weekday

ARMS = [
    ("calendar_month", False),
    ("fiscal_unrestated", False),
    ("fiscal_restated", False),
    ("fiscal_restated", True),  # all stores, no comp-store rule
    ("fiscal_year_unrestated", False),
    ("fiscal_year_restated", False),
]


def arm_name(method: str, all_stores: bool) -> str:
    return method + ("+all_stores" if all_stores else "")


def _count(a: str, b: str, days: list[date]) -> int:
    return sum(a <= d.isoformat() <= b for d in days)


def _event_days(years: range) -> dict[str, list[date]]:
    """Trading days whose effect moves between windows when the holiday moves."""
    easter, thanksgiving, year_end = [], [], []
    for y in years:
        e = easter_sunday(y)
        easter += [e - timedelta(days=k) for k in range(4)]            # Thu..Sun
        t = nth_weekday(y, 11, 3, 4)
        thanksgiving += [t + timedelta(days=k) for k in range(-1, 4)]  # Wed..Sun
        year_end += [date(y, 12, 24), date(y, 12, 25), date(y, 12, 26), date(y, 1, 1)]
    return {"easter_shift": easter, "thanksgiving_shift": thanksgiving, "year_end_shift": year_end}


def tags_for(cfg: CalendarConfig, r: dict) -> list[str]:
    """Explain a window: which known calendar effects differ between its two halves."""
    years = range(int(r["prev_start"][:4]) - 1, int(r["cur_end"][:4]) + 2)
    tags = []
    for tag, days in _event_days(years).items():
        if _count(r["cur_start"], r["cur_end"], days) != _count(r["prev_start"], r["prev_end"], days):
            tags.append(tag)
    if r["method"].startswith("fiscal"):
        y = int(r["year"])
        if fiscal_year(cfg, y).weeks == 53 or fiscal_year(cfg, y - 1).weeks == 53:
            tags.append("week53_year")
    return tags


def run_seed(cfg: CalendarConfig, seed: int, start: date, end: date, n_stores: int,
             noise: float, workdir: Path) -> list[dict]:
    data = synth.generate(start, end, n_stores=n_stores, seed=seed, noise=noise)
    synth.write(data, workdir)
    con = warehouse.connect(":memory:")
    warehouse.load(con, cfg, workdir / "stores.csv", workdir / "sales.csv")
    out = []
    for method, all_stores in ARMS:
        for r in warehouse.comps(con, method, all_stores=all_stores):
            truth = synth.true_growth(
                data.trend,
                (date.fromisoformat(r["cur_start"]), date.fromisoformat(r["cur_end"])),
                (date.fromisoformat(r["prev_start"]), date.fromisoformat(r["prev_end"])))
            out.append({
                "seed": seed, "noise": noise, "arm": arm_name(method, all_stores),
                "label": r["label"], "cur_start": r["cur_start"], "cur_end": r["cur_end"],
                "prev_start": r["prev_start"], "prev_end": r["prev_end"], "stores": r["stores"],
                "reported_pct": round(100 * r["growth"], 4), "true_pct": round(100 * truth, 4),
                "error_pp": round(100 * (r["growth"] - truth), 4),
                "tags": "|".join(tags_for(cfg, r)),
            })
    con.close()
    return out


def _stats(errors: list[float]) -> dict:
    if not errors:
        return {"n": 0}
    a = sorted(abs(e) for e in errors)
    p90 = a[min(len(a) - 1, int(round(0.9 * (len(a) - 1))))]
    return {"n": len(a), "mae_pp": round(statistics.fmean(a), 3), "p90_pp": round(p90, 3),
            "max_pp": round(a[-1], 3), "bias_pp": round(statistics.fmean(errors), 3)}


def summarize(rows: list[dict]) -> dict:
    summary: dict = {}
    for noise in sorted({r["noise"] for r in rows}):
        block = {}
        for method, all_stores in ARMS:
            arm = arm_name(method, all_stores)
            sel = [r for r in rows if r["arm"] == arm and r["noise"] == noise]
            entry = {"all": _stats([r["error_pp"] for r in sel])}
            for tag in ("easter_shift", "thanksgiving_shift", "year_end_shift", "week53_year"):
                tagged = [r["error_pp"] for r in sel if tag in r["tags"].split("|")]
                if tagged:
                    entry[tag] = _stats(tagged)
            clean = [r["error_pp"] for r in sel if not r["tags"]]
            entry["no_tags"] = _stats(clean)
            block[arm] = entry
        summary[f"noise={noise}"] = block
    return summary


def run(cfg: CalendarConfig, seeds: list[int], n_stores: int = 20,
        start: date = date(2015, 2, 1), end: date = date(2026, 1, 31),
        noises: tuple[float, ...] = (0.05, 0.0)) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        for noise in noises:
            for seed in seeds:
                rows += run_seed(cfg, seed, start, end, n_stores, noise, Path(tmp))
    return rows, summarize(rows)


def write_report(rows: list[dict], summary: dict, out_dir: str | Path, meta: dict) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "bench_windows.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (out / "bench_summary.json").write_text(json.dumps({"meta": meta, "summary": summary}, indent=2) + "\n")
    lines = ["# fiscalcal benchmark (generated by `python -m fiscalcal bench`)", "",
             f"Calendar: {meta['calendar']}, seeds {meta['seeds']}, {meta['stores']} stores, "
             f"sales {meta['start']}..{meta['end']}.",
             "Error = reported comp growth - true like-for-like growth, in percentage points.",
             "Column tags are not exclusive; 'no holiday moved' = none of Easter, Thanksgiving, "
             "Christmas/New Year or a 53-week year differs between the two windows.", ""]
    for noise_key, block in summary.items():
        lines += [f"## {noise_key}", "",
                  "| arm | windows | MAE pp | P90 pp | max pp | bias pp | MAE easter moved | MAE Christmas/New Year moved "
                  "| MAE 53-week years | MAE no holiday moved |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for arm, e in block.items():
            a = e["all"]
            def m(key: str) -> str:
                return f"{e[key]['mae_pp']} (n={e[key]['n']})" if key in e and e[key]["n"] else "-"
            lines.append(f"| {arm} | {a['n']} | {a['mae_pp']} | {a['p90_pp']} | {a['max_pp']} | {a['bias_pp']} "
                         f"| {m('easter_shift')} | {m('year_end_shift')} | {m('week53_year')} | {m('no_tags')} |")
        lines.append("")
    (out / "benchmark.md").write_text("\n".join(lines))
