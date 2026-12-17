"""Benchmark on synthetic organisations: build cost, storage, query time, correctness, and
what the two common mistakes (naive join, wrong rollup mode) do to the numbers."""

from __future__ import annotations

import datetime as dt
import json
import statistics
import time
from pathlib import Path

from treeroll import store, verify
from treeroll.closure import build_closure
from treeroll.events import OPEN_END
from treeroll.simulate import simulate


def _timed(fn, repeat: int = 3):
    times, out = [], None
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t)
    return out, statistics.median(times)


def snapshot_rows(rows, last_day: str) -> int:
    """Rows a daily-snapshot bridge table would hold (one copy of every pair per day)."""
    end = dt.date.fromisoformat(last_day) + dt.timedelta(days=1)
    total = 0
    for r in rows:
        a = dt.date.fromisoformat(r.valid_from)
        b = end if r.valid_to == OPEN_END else min(end, dt.date.fromisoformat(r.valid_to))
        total += max(0, (b - a).days)
    return total


def run_seed(seed: int, n_nodes: int = 1500, days: int = 1096) -> dict:
    events, facts = simulate(n_nodes=n_nodes, days=days, seed=seed)
    last_day = (dt.date(2024, 1, 1) + dt.timedelta(days=days - 1)).isoformat()
    inc, t_inc = _timed(lambda: build_closure(events))
    full, t_full = _timed(lambda: build_closure(events, full=True))
    assert sorted(inc.rows) == sorted(full.rows)
    conn = store.connect()
    store.load(conn, inc.rows, facts, events, inc.rejected_days)
    _, t_was = _timed(lambda: store.rollup(conn, "was", grain="month"))
    _, t_is = _timed(lambda: store.rollup(conn, "is", as_of=last_day, grain="month"))
    checks = verify.run_all(conn, inc.rows, events, facts)

    total = sum(f.amount_cents for f in facts)
    naive = dict(((n, p), v) for n, p, v in store.naive_rollup(conn))
    root = "N0000"
    naive_root = naive.get((root, "all"), 0)
    naive_cells = store.naive_rollup(conn)
    true_all = {n: v for n, _, v in store.rollup(conn, "was", grain="all")}
    inflated_nodes = sum(1 for n, _, v in naive_cells if v != true_all.get(n))
    naive_sum = sum(v for _, _, v in naive_cells)
    worst = max(v / true_all[n] for n, _, v in naive_cells if true_all.get(n))

    # as-was vs as-is at division level (children of the root on the last day)
    divisions = sorted(d for a, d, depth in
                       {(r.ancestor, r.descendant, r.depth) for r in inc.rows
                        if r.valid_from <= last_day < r.valid_to}
                       if a == root and depth == 1)
    was = {(n, p): v for n, p, v in store.rollup(conn, "was", grain="month") if n in divisions}
    is_ = {(n, p): v for n, p, v in store.rollup(conn, "is", as_of=last_day, grain="month")
           if n in divisions}
    cells = was.keys() | is_.keys()
    differ = sum(1 for k in cells if was.get(k, 0) != is_.get(k, 0))
    moved = sum(abs(was.get(k, 0) - is_.get(k, 0)) for k in cells) / 2
    unmapped = sum(v for n, _, v in store.rollup(conn, "is", as_of=last_day, grain="all")
                   if n == store.UNMAPPED)
    return {
        "seed": seed,
        "events": len(events),
        "change_days": inc.change_days,
        "facts": len(facts),
        "nodes_ever": len({e.node for e in events}),
        "closure_rows": len(inc.rows),
        "daily_snapshot_rows": snapshot_rows(inc.rows, last_day),
        "build_incremental_s": t_inc,
        "build_full_s": t_full,
        "chains_incremental": inc.recomputed_chains,
        "chains_full": full.recomputed_chains,
        "rollup_was_month_s": t_was,
        "rollup_is_month_s": t_is,
        "checks": checks,
        "naive_root_inflation": naive_root / total,
        "naive_nodes_wrong_share": inflated_nodes / len(true_all),
        "naive_all_nodes_inflation": naive_sum / sum(true_all.values()),
        "naive_worst_node_ratio": worst,
        "divisions": len(divisions),
        "division_month_cells": len(cells),
        "division_cells_differ_share": differ / len(cells),
        "division_amount_moved_share": moved / total,
        "unmapped_share_as_is": unmapped / total,
    }


def report(runs: list[dict]) -> str:
    def m(key, fmt="{:.3f}", scale=1.0):
        vals = [r[key] * scale for r in runs]
        return (fmt.format(statistics.mean(vals)) + " (" +
                ", ".join(fmt.format(v) for v in vals) + ")")

    lines = [
        "# treeroll benchmark",
        "",
        f"Seeds {[r['seed'] for r in runs]}; each: a 1,500-node cost-centre tree over 1,096 days "
        "(2024-01-01 to 2026-12-31), reorganised on random days and every 1 January. "
        "Values: mean (per seed). Times are medians of 3 runs on one machine.",
        "",
        "| measure | value |",
        "|---|---|",
        f"| hierarchy events | {m('events', '{:.0f}')} |",
        f"| change days | {m('change_days', '{:.0f}')} |",
        f"| facts | {m('facts', '{:,.0f}')} |",
        f"| closure interval rows | {m('closure_rows', '{:,.0f}')} |",
        f"| equivalent daily-snapshot bridge rows | {m('daily_snapshot_rows', '{:,.0f}')} |",
        f"| ancestor chains recomputed: incremental | {m('chains_incremental', '{:,.0f}')} |",
        f"| ancestor chains recomputed: full rebuild per change day | "
        f"{m('chains_full', '{:,.0f}')} |",
        f"| build time incremental (s) | {m('build_incremental_s')} |",
        f"| build time full rebuild (s) | {m('build_full_s')} |",
        f"| as-was monthly rollup, all nodes (s) | {m('rollup_was_month_s')} |",
        f"| as-is monthly rollup, all nodes (s) | {m('rollup_is_month_s')} |",
        "",
        "## Correctness checks (0 = pass)",
        "",
        "| check | per seed |",
        "|---|---|",
    ]
    for k in runs[0]["checks"]:
        lines.append(f"| {k} | {', '.join(str(r['checks'][k]) for r in runs)} |")
    lines += [
        "",
        "## What the common mistakes cost",
        "",
        "| measure | value |",
        "|---|---|",
        f"| naive join (closure on node only, validity ignored): root total / true total | "
        f"{m('naive_root_inflation', '{:.3f}')} |",
        f"| naive join: sum of all node totals / true sum | "
        f"{m('naive_all_nodes_inflation', '{:.3f}')} |",
        f"| naive join: worst single node, naive / true total | "
        f"{m('naive_worst_node_ratio', '{:.1f}x')} |",
        f"| naive join: share of nodes whose all-time total is wrong | "
        f"{m('naive_nodes_wrong_share', '{:.1f}%', 100)} |",
        f"| division-month cells where as-was ≠ as-is (as of 2026-12-31) | "
        f"{m('division_cells_differ_share', '{:.1f}%', 100)} |",
        f"| spend attributed to a different division as-is vs as-was | "
        f"{m('division_amount_moved_share', '{:.1f}%', 100)} |",
        f"| spend on nodes retired by 2026-12-31 (UNMAPPED as-is) | "
        f"{m('unmapped_share_as_is', '{:.2f}%', 100)} |",
        "",
    ]
    return "\n".join(lines)


def benchmark(seeds, out_dir) -> list[dict]:
    runs = [run_seed(s) for s in seeds]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps(runs, indent=2))
    (out / "benchmark.md").write_text(report(runs))
    return runs
