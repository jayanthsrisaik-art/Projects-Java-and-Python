"""Run every strategy on every scenario over several seeds and summarise."""

from __future__ import annotations

import csv
import os
from statistics import mean

from .sim import SCENARIOS, STRATEGIES, simulate

FIELDS = [
    "scenario", "strategy", "seed", "acked", "final_value", "lost_updates",
    "rejected_reads", "rejected_writes", "client_aborts", "expired_writes",
    "acquisitions", "pauses", "sim_seconds", "throughput",
]


def run_bench(seeds: list[int], duration: float | None = None) -> list[dict]:
    rows = []
    for scen_name, cfg in SCENARIOS.items():
        if duration is not None:
            from dataclasses import replace

            cfg = replace(cfg, duration=duration)
        for strat in STRATEGIES:
            for seed in seeds:
                d = simulate(strat, cfg, seed, scen_name).as_dict()
                rows.append({k: d[k] for k in FIELDS})
    return rows


def summarise(rows: list[dict]) -> list[dict]:
    out = []
    keys = []
    for r in rows:
        k = (r["scenario"], r["strategy"])
        if k not in keys:
            keys.append(k)
    for scen, strat in keys:
        rs = [r for r in rows if r["scenario"] == scen and r["strategy"] == strat]
        acked = sum(r["acked"] for r in rs)
        lost = sum(r["lost_updates"] for r in rs)
        out.append({
            "scenario": scen,
            "strategy": strat,
            "runs": len(rs),
            "runs_with_loss": sum(1 for r in rs if r["lost_updates"] > 0),
            "lost_updates": lost,
            "lost_pct": round(100.0 * lost / acked, 2) if acked else 0.0,
            "acked_per_s": round(mean(r["throughput"] for r in rs), 2),
            "rejected": sum(r["rejected_reads"] + r["rejected_writes"] for r in rs),
            "client_aborts": sum(r["client_aborts"] for r in rs),
            "expired_writes": sum(r["expired_writes"] for r in rs),
        })
    return out


def to_markdown(summary: list[dict]) -> str:
    cols = ["scenario", "strategy", "runs_with_loss", "lost_updates", "lost_pct",
            "acked_per_s", "rejected", "client_aborts", "expired_writes"]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for s in summary:
        lines.append("| " + " | ".join(str(s[c]) for c in cols) + " |")
    return "\n".join(lines)


def write_csv(rows: list[dict], path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
