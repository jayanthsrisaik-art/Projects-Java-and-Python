"""Measure punchclock against ground truth on synthetic fleets, next to baselines and ablations."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta

from . import ingest
from .baseline import naive_days
from .core import process
from .model import Policy, Punch
from .oracle import pay_by_minute
from .synth import SEASONS, dst_dates, generate, to_csv_text
from .timesheet import compute_pay, day_seconds, week_start, weekly

METHODS = ["punchclock", "naive_pairs", "ablation_wall_clock", "ablation_no_debounce", "ablation_ignore_kinds"]


def truth_pay(truth, policy: Policy):
    days = defaultdict(int)
    for ts in truth:
        days[(ts.employee_id, ts.work_date)] += ts.worked_seconds
    pay = compute_pay(dict(days), policy)
    oracle = pay_by_minute(dict(days), policy)
    for dp in pay:  # every evaluation run cross-checks the pay engine against the oracle
        assert oracle[(dp.employee_id, dp.work_date)] == (dp.regular, dp.overtime, dp.doubletime)
    return _weekly_from_days(pay)


def _weekly_from_days(day_pay):
    out = defaultdict(lambda: [0, 0, 0])
    for dp in day_pay:
        w = out[(dp.employee_id, dp.week_start)]
        w[0] += dp.regular
        w[1] += dp.overtime
        w[2] += dp.doubletime
    return {k: tuple(v) for k, v in out.items()}


def run_method(method: str, punches: list[Punch], policy: Policy):
    """Return ({(emp, week): (reg, ot, dt)}, {(emp, week) flagged for review})."""
    if method == "naive_pairs":
        days, flagged = naive_days(punches, policy)
        return _weekly_from_days(compute_pay(days, policy)), flagged
    use_debounce = True
    if method == "ablation_wall_clock":  # every site treated as UTC, device offsets dropped
        punches = [replace(p, site_tz="UTC", utc_offset_seconds=None) for p in punches]
    elif method == "ablation_ignore_kinds":
        punches = [replace(p, kind=None) for p in punches]
    elif method == "ablation_no_debounce":
        use_debounce = False
    core = process(punches, policy, use_debounce=use_debounce)
    pay = compute_pay(day_seconds(core.shifts, policy), policy)
    rows = weekly(pay, core, policy)
    flagged = {(r["employee_id"], r["week_start"]) for r in rows if r["needs_review"]}
    return _weekly_from_days(pay), flagged


def premium_hours(t) -> float:
    reg, ot, dt = t
    return (reg + 1.5 * ot + 2 * dt) / 3600


def score(truth_weeks, broken_weeks, dst_weeks, pred_weeks, flagged) -> dict:
    keys = set(truth_weeks) | set(pred_weeks)
    zero = (0, 0, 0)
    clean = [k for k in keys if k not in broken_weeks]
    auto = [k for k in keys if k not in flagged]
    auto_wrong = [k for k in auto if pred_weeks.get(k, zero) != truth_weeks.get(k, zero)]
    over = sum(max(premium_hours(pred_weeks.get(k, zero)) - premium_hours(truth_weeks.get(k, zero)), 0) for k in auto)
    under = sum(max(premium_hours(truth_weeks.get(k, zero)) - premium_hours(pred_weeks.get(k, zero)), 0)
                for k in auto)
    clean_dst = [k for k in clean if k in dst_weeks]
    return {
        "weeks": len(keys),
        "broken_weeks": len(broken_weeks),
        "clean_exact_rate": _rate(sum(pred_weeks.get(k, zero) == truth_weeks.get(k, zero) for k in clean),
                                  len(clean)),
        "clean_dst_weeks": len(clean_dst),
        "clean_dst_exact_rate": _rate(sum(pred_weeks.get(k, zero) == truth_weeks.get(k, zero) for k in clean_dst),
                                      len(clean_dst)),
        "broken_recall": _rate(sum(k in flagged for k in broken_weeks), len(broken_weeks)),
        "clean_review_rate": _rate(sum(k in flagged for k in clean), len(clean)),
        "auto_approved": len(auto),
        "auto_approved_wrong_rate": _rate(len(auto_wrong), len(auto)),
        "auto_overpaid_premium_hours": round(over, 2),
        "auto_underpaid_premium_hours": round(under, 2),
    }


def _rate(n, d):
    return round(n / d, 4) if d else None


def evaluate(seeds=(1, 2, 3, 4, 5), seasons=("fall", "spring"), n_employees=60, policy: Policy | None = None) -> dict:
    policy = policy or Policy()
    results = []
    for season in seasons:
        start, n_weeks = SEASONS[season]
        for seed in seeds:
            data = generate(seed, season, n_employees)
            punches, rejects = ingest.parse_rows(to_csv_text(data))
            assert not rejects
            # exact duplicate rows collapse at load time (punch_key), as they do in the SQLite path
            punches = list({p.punch_key: p for p in punches}.values())
            truth_weeks = truth_pay(data.truth, policy)
            broken = {(t.employee_id, week_start(t.work_date, policy)) for t in data.truth if t.broken}
            dst = set()
            for t in data.truth:
                for d in dst_dates(t.site_tz, start, 7 * n_weeks):
                    dst.add((t.employee_id, week_start(d, policy)))
            dst &= set(truth_weeks)
            for method in METHODS:
                pred, flagged = run_method(method, punches, policy)
                results.append({"season": season, "seed": seed, "method": method,
                                **score(truth_weeks, broken, dst, pred, flagged)})
    return {"policy": policy.__dict__, "seeds": list(seeds), "seasons": list(seasons), "employees": n_employees,
            "runs": results, "summary": summarize(results)}


def summarize(results: list[dict]) -> dict:
    out = {}
    for method in METHODS:
        rs = [r for r in results if r["method"] == method]
        agg = {}
        for key in ("clean_exact_rate", "clean_dst_exact_rate", "broken_recall", "clean_review_rate",
                    "auto_approved_wrong_rate", "auto_overpaid_premium_hours", "auto_underpaid_premium_hours"):
            vals = [r[key] for r in rs if r[key] is not None]
            agg[key] = {"mean": round(sum(vals) / len(vals), 4), "min": min(vals), "max": max(vals)} if vals else None
        out[method] = agg
    return out


def to_markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        f"Seeds {report['seeds']} × seasons {report['seasons']}, {report['employees']} employees each "
        f"({len(report['runs']) // len(METHODS)} runs per method). Mean (min–max) over runs.",
        "",
        "| method | clean weeks exact | clean DST weeks exact | broken weeks flagged | clean weeks flagged "
        "| auto-approved weeks wrong | overpaid premium h / run | underpaid premium h / run |",
        "|---|---|---|---|---|---|---|---|",
    ]

    def f(m, k, pct=True):
        v = s[m][k]
        if v is None:
            return "n/a"
        if pct:
            return f"{100 * v['mean']:.1f}% ({100 * v['min']:.1f}–{100 * v['max']:.1f})"
        return f"{v['mean']:.1f} ({v['min']:.1f}–{v['max']:.1f})"

    for m in METHODS:
        lines.append(f"| {m} | {f(m, 'clean_exact_rate')} | {f(m, 'clean_dst_exact_rate')} | {f(m, 'broken_recall')} "
                     f"| {f(m, 'clean_review_rate')} | {f(m, 'auto_approved_wrong_rate')} "
                     f"| {f(m, 'auto_overpaid_premium_hours', False)} | {f(m, 'auto_underpaid_premium_hours', False)} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(json.dumps(evaluate(seeds=(1,), seasons=("fall",))["summary"], indent=1))
