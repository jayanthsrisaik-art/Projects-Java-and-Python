"""Run every policy against every scenario over several seeds and write a report."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any, Iterable

from .sim import PolicySpec, Scenario, simulate

BARS = " ▁▂▃▄▅▆▇█"


def sparkline(series: list[float | None], bucket: int = 5) -> str:
    out = []
    for i in range(0, len(series), bucket):
        vals = [v for v in series[i : i + bucket] if v is not None]
        if not vals:
            out.append("·")
            continue
        v = sum(vals) / len(vals)
        out.append(BARS[min(len(BARS) - 1, int(round(v * (len(BARS) - 1))))])
    return "".join(out)


def _mean(xs: list[float | None]) -> float | None:
    xs = [x for x in xs if x is not None]
    return None if not xs else round(statistics.fmean(xs), 4)


def aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    keys = ["success_rate", "goodput_rps", "amplification", "wasted_work_share", "latency_p99_ms",
            "success_during", "success_after"]
    agg: dict[str, Any] = {"seeds": len(runs)}
    for k in keys:
        if k in runs[0]:
            vals = [r[k] for r in runs]
            agg[k] = _mean(vals)
            present = [v for v in vals if v is not None]
            agg[k + "_range"] = [min(present), max(present)] if present else None
    if "recovery_s" in runs[0]:
        rec = [r["recovery_s"] for r in runs]
        ok = [x for x in rec if x is not None]
        agg["recovered"] = f"{len(ok)}/{len(rec)}"
        agg["recovery_s_median"] = None if not ok else statistics.median(ok)
        agg["recovery_s_all"] = rec
    n = len(runs[0]["series"])
    mean_series = []
    for i in range(n):
        vals = [r["series"][i] for r in runs if r["series"][i] is not None]
        mean_series.append(None if not vals else sum(vals) / len(vals))
    agg["timeline"] = sparkline(mean_series)
    outcomes: dict[str, int] = {}
    for r in runs:
        for k, v in r["outcomes"].items():
            outcomes[k] = outcomes.get(k, 0) + v
    agg["outcomes_total"] = dict(sorted(outcomes.items()))
    return agg


def compare(scenarios: Iterable[Scenario], policies: list[PolicySpec], seeds: list[int]) -> dict[str, Any]:
    result: dict[str, Any] = {"seeds": seeds, "scenarios": {}}
    for sc in scenarios:
        rows = {}
        for p in policies:
            runs = [simulate(sc, p, s) for s in seeds]
            rows[p.name] = aggregate(runs)
        result["scenarios"][sc.name] = {
            "description": sc.description,
            "capacity_rps": sc.capacity,
            "arrival_rate": sc.arrival_rate,
            "incidents": [vars(i) for i in sc.incidents],
            "policies": rows,
        }
    return result


def _fmt(v: Any, pct: bool = False) -> str:
    if v is None:
        return "–"
    if pct:
        return f"{v * 100:.1f}%"
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def to_markdown(result: dict[str, Any], policies: list[PolicySpec]) -> str:
    lines = ["# retrystorm comparison", "",
             f"Seeds: {', '.join(map(str, result['seeds']))}. Values are means over seeds; "
             "timeline = success share of calls by arrival time, one character per 5 s.", ""]
    for name, block in result["scenarios"].items():
        lines += [f"## {name}", "", block["description"], "",
                  f"Capacity {block['capacity_rps']:g} req/s, offered {block['arrival_rate']:g} calls/s.", ""]
        has_inc = bool(block["incidents"])
        hdr = "| policy | success | amplification | wasted work | p99 ms |"
        sep = "|---|---:|---:|---:|---:|"
        if has_inc:
            hdr += " during | after | recovered | recovery s (median) |"
            sep += "---:|---:|---:|---:|"
        hdr += " timeline |"
        sep += "---|"
        lines += [hdr, sep]
        for p in policies:
            a = block["policies"][p.name]
            row = (f"| {p.name} | {_fmt(a['success_rate'], True)} | {_fmt(a['amplification'])} | "
                   f"{_fmt(a['wasted_work_share'], True)} | {_fmt(a['latency_p99_ms'])} |")
            if has_inc:
                row += (f" {_fmt(a['success_during'], True)} | {_fmt(a['success_after'], True)} | "
                        f"{a['recovered']} | {_fmt(a['recovery_s_median'])} |")
            row += f" `{a['timeline']}` |"
            lines.append(row)
        lines.append("")
    lines += ["## Policies", ""]
    for p in policies:
        lines.append(f"- **{p.name}** – {p.description}")
    lines.append("")
    return "\n".join(lines)


def write_report(result: dict[str, Any], policies: list[PolicySpec], out_dir: str | Path) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    j = out / "report.json"
    m = out / "report.md"
    j.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    m.write_text(to_markdown(result, policies))
    return j, m


def sweep_incident_length(scenario: Scenario, policies: list[PolicySpec], lengths: list[float],
                          seeds: list[int]) -> dict[str, Any]:
    """Re-run ``scenario`` with its first incident shortened/lengthened to each length."""
    if not scenario.incidents:
        raise ValueError("sweep needs a scenario with an incident")
    import dataclasses

    inc0 = scenario.incidents[0]
    rows: dict[str, dict[str, Any]] = {}
    for length in lengths:
        if length <= 0:
            raise ValueError("lengths must be positive")
        inc = dataclasses.replace(inc0, end=inc0.start + length)
        sc = dataclasses.replace(scenario, incidents=[inc] + scenario.incidents[1:])
        sc.validate()
        for p in policies:
            runs = [simulate(sc, p, s) for s in seeds]
            rec = [r["recovery_s"] for r in runs]
            ok = [x for x in rec if x is not None]
            rows.setdefault(p.name, {})[f"{length:g}"] = {
                "recovered": f"{len(ok)}/{len(rec)}",
                "recovery_s_median": None if not ok else statistics.median(ok),
                "success_rate": _mean([r["success_rate"] for r in runs]),
            }
    return {"scenario": scenario.name, "seeds": seeds, "lengths": lengths, "policies": rows}


def sweep_markdown(sw: dict[str, Any]) -> str:
    lens = [f"{x:g}" for x in sw["lengths"]]
    lines = [f"## Incident-length sweep on `{sw['scenario']}`", "",
             f"Cells: runs that re-stabilised / seeds (median recovery s). Seeds: {', '.join(map(str, sw['seeds']))}.", "",
             "| policy | " + " | ".join(f"{x} s" for x in lens) + " |",
             "|---|" + "---:|" * len(lens)]
    for name, cells in sw["policies"].items():
        parts = []
        for x in lens:
            c = cells[x]
            med = "–" if c["recovery_s_median"] is None else f"{c['recovery_s_median']:g}"
            parts.append(f"{c['recovered']} ({med})")
        lines.append(f"| {name} | " + " | ".join(parts) + " |")
    lines.append("")
    return "\n".join(lines)
