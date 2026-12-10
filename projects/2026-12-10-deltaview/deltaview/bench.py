"""Benchmark: ivm vs full refresh vs naive append-only incremental.

Every strategy gets the same base tables and the same change batches, each in
its own on-disk SQLite database. Timings cover apply_batch only (staging, base
upserts, view maintenance, commit); verification runs outside the timer.

    python -m deltaview.bench --out reports/
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from .changes import changes_from_dicts
from .engine import Engine
from .spec import parse_spec
from .synth import SPEC, Generator

SPEC_OBJ = parse_spec(SPEC)


def _fresh(tmp: Path, name: str, strategy: str, customers: list, orders: list) -> Engine:
    eng = Engine.create(tmp / f"{name}.db", SPEC_OBJ, strategy)
    eng.load_rows("customers", customers)
    eng.load_rows("orders", orders)
    eng.rebuild()
    return eng


def _drift(eng: Engine) -> dict[str, Any]:
    rep = eng.verify()
    out = {}
    for name, v in rep["views"].items():
        bad = v["n_missing"] + v["n_extra"] + v["n_wrong"]
        out[name] = {"groups": v["groups_expected"], "bad_groups": bad}
    truth = eng.conn.execute(
        "SELECT SUM(amount_cents) FROM orders WHERE status != 'cancelled'"
    ).fetchone()[0] or 0
    shown = eng.conn.execute("SELECT SUM(revenue_cents) FROM daily_sku").fetchone()[0] or 0
    out["revenue_error_pct"] = round(100.0 * (shown - truth) / truth, 3) if truth else 0.0
    out["ok"] = rep["ok"]
    return out


def steady_state(tmp: Path, n_orders: int, seed: int, batches: int, batch_size: int) -> dict[str, Any]:
    gen = Generator(max(n_orders // 20, 50), n_orders, seed=seed)
    customers = [dict(r) for r in gen.customers.values()]
    orders = [dict(r) for r in gen.orders.values()]
    plan = [changes_from_dicts(gen.batch(batch_size), SPEC_OBJ) for _ in range(batches)]
    res: dict[str, Any] = {"n_orders": n_orders, "seed": seed, "batches": batches, "batch_size": batch_size}
    for strategy in ("ivm", "full", "naive"):
        eng = _fresh(tmp, f"ss_{strategy}_{n_orders}_{seed}", strategy, customers, orders)
        ms, verified, first_bad = [], 0, None
        for i, ch in enumerate(plan):
            t0 = time.perf_counter()
            eng.apply_batch(ch, batch_id=f"b{i}")
            ms.append((time.perf_counter() - t0) * 1000)
            ok = eng.verify()["ok"]
            verified += ok
            if not ok and first_bad is None:
                first_bad = i
        res[strategy] = {
            "median_ms": round(statistics.median(ms), 2),
            "max_ms": round(max(ms), 2),
            "batches_matching_recompute": verified,
            "first_wrong_batch": first_bad,
            "final": _drift(eng),
        }
        eng.close()
    return res


def batch_sweep(tmp: Path, n_orders: int, sizes: list[int], seed: int) -> list[dict[str, Any]]:
    """For each batch size, a fresh pair of databases gets one batch of that size."""
    out = []
    for size in sizes:
        gen = Generator(n_orders // 20, n_orders, seed=seed)
        customers = [dict(r) for r in gen.customers.values()]
        orders = [dict(r) for r in gen.orders.values()]
        ch = changes_from_dicts(gen.batch(size), SPEC_OBJ)
        row: dict[str, Any] = {"batch_size": size}
        for strategy in ("ivm", "full"):
            eng = _fresh(tmp, f"sw_{strategy}_{size}", strategy, customers, orders)
            t0 = time.perf_counter()
            stats = eng.apply_batch(ch, batch_id="sweep")
            row[f"{strategy}_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            assert eng.verify()["ok"], f"{strategy} wrong at batch size {size}"
            if strategy == "ivm":
                row["affected_rows"] = stats["views"]["revenue_by_region"]["affected_fact_rows"]
            eng.close()
            (tmp / f"sw_{strategy}_{size}.db").unlink()
        row["speedup"] = round(row["full_ms"] / row["ivm_ms"], 2)
        out.append(row)
    return out


def dimension_fanout(tmp: Path, n_orders: int, seed: int) -> list[dict[str, Any]]:
    """Customer-only batches: region moves fan out to the customers' orders;
    email-only updates must not touch any view."""
    gen = Generator(n_orders // 20, n_orders, seed=seed)
    customers = [dict(r) for r in gen.customers.values()]
    orders = [dict(r) for r in gen.orders.values()]
    rng = gen.rng
    k = min(100, len(gen.customers) // 2)
    cids = rng.sample(list(gen.customers), 2 * k)
    moves, emails = [], []
    for cid in cids[:k]:
        row = dict(gen.customers[cid])
        row["region"] = "islands" if row["region"] != "islands" else "north"
        moves.append({"table": "customers", "op": "upsert", "row": row})
    for cid in cids[k:]:
        row = dict(gen.customers[cid])
        row["email"] = f"new{cid}@example.test"
        emails.append({"table": "customers", "op": "upsert", "row": row})
    out = []
    for label, items in ((f"{k} region moves", moves), (f"{k} email-only updates", emails)):
        ch = changes_from_dicts(items, SPEC_OBJ)
        row: dict[str, Any] = {"batch": label}
        for strategy in ("ivm", "full", "naive"):
            eng = _fresh(tmp, f"dim_{strategy}_{len(out)}", strategy, customers, orders)
            t0 = time.perf_counter()
            stats = eng.apply_batch(ch, batch_id="dim")
            row[f"{strategy}_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            row[f"{strategy}_ok"] = eng.verify()["ok"]
            if strategy == "ivm":
                row["affected_rows"] = stats["views"].get("revenue_by_region", {}).get("affected_fact_rows", 0)
            eng.close()
        out.append(row)
    return out


def to_markdown(r: dict[str, Any]) -> str:
    L = ["# deltaview benchmark", "", f"Generated by `python -m deltaview.bench` ({r['config']}).", ""]
    L += ["## Steady state: batches of %d changes (~2%% customer changes)" % r["config"]["batch_size"], ""]
    L += ["| orders | seed | strategy | median ms/batch | max ms | batches matching recompute | groups wrong at end | revenue error |",
          "|---:|---:|---|---:|---:|---:|---:|---:|"]
    for s in r["steady_state"]:
        for strat in ("ivm", "full", "naive"):
            x = s[strat]
            bad = sum(v["bad_groups"] for k, v in x["final"].items() if isinstance(v, dict))
            tot = sum(v["groups"] for k, v in x["final"].items() if isinstance(v, dict))
            L.append(f"| {s['n_orders']:,} | {s['seed']} | {strat} | {x['median_ms']} | {x['max_ms']} | "
                     f"{x['batches_matching_recompute']}/{s['batches']} | {bad}/{tot} | {x['final']['revenue_error_pct']}% |")
    L += ["", "## One batch of growing size (%s orders)" % f"{r['config']['sweep_orders']:,}", "",
          "| changes in batch | fact rows affected | ivm ms | full refresh ms | full / ivm |", "|---:|---:|---:|---:|---:|"]
    for s in r["batch_sweep"]:
        L.append(f"| {s['batch_size']:,} | {s['affected_rows']:,} | {s['ivm_ms']} | {s['full_ms']} | {s['speedup']} |")
    L += ["", "## Dimension-only batches (%s orders)" % f"{r['config']['sweep_orders']:,}", "",
          "| batch | fact rows affected (ivm) | ivm ms | full ms | naive ms | ivm correct | full correct | naive correct |",
          "|---|---:|---:|---:|---:|---|---|---|"]
    for s in r["dimension_fanout"]:
        L.append(f"| {s['batch']} | {s['affected_rows']:,} | {s['ivm_ms']} | {s['full_ms']} | {s['naive_ms']} | "
                 f"{s['ivm_ok']} | {s['full_ok']} | {s['naive_ok']} |")
    L += ["", f"Machine: {r['machine']}. Timings are wall-clock on one run; treat ratios, not absolute numbers, as the result.", ""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="deltaview bench")
    p.add_argument("--out", default="reports")
    p.add_argument("--sizes", default="20000,100000,400000", help="order counts for the steady-state runs")
    p.add_argument("--seeds", default="0,1,2")
    p.add_argument("--batches", type=int, default=8)
    p.add_argument("--batch-size", type=int, default=1000)
    p.add_argument("--sweep-orders", type=int, default=200000)
    p.add_argument("--sweep-sizes", default="100,1000,10000,50000,200000")
    p.add_argument("--quick", action="store_true", help="tiny configuration for smoke tests")
    a = p.parse_args(argv)
    if a.quick:
        a.sizes, a.seeds, a.batches, a.batch_size = "3000", "0", 3, 200
        a.sweep_orders, a.sweep_sizes = 3000, "50,3000"
    import platform
    import sqlite3

    res: dict[str, Any] = {
        "config": {
            "sizes": a.sizes, "seeds": a.seeds, "batches": a.batches, "batch_size": a.batch_size,
            "sweep_orders": a.sweep_orders, "sweep_sizes": a.sweep_sizes,
        },
        "machine": f"Python {platform.python_version()}, SQLite {sqlite3.sqlite_version}, {platform.machine()}",
    }
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        res["steady_state"] = []
        for n in map(int, a.sizes.split(",")):
            for seed in map(int, a.seeds.split(",")):
                r = steady_state(tmp, n, seed, a.batches, a.batch_size)
                res["steady_state"].append(r)
                print(f"steady n={n} seed={seed}: ivm {r['ivm']['median_ms']} ms, full {r['full']['median_ms']} ms, "
                      f"naive ok batches {r['naive']['batches_matching_recompute']}/{a.batches}", flush=True)
        res["batch_sweep"] = batch_sweep(tmp, a.sweep_orders, list(map(int, a.sweep_sizes.split(","))), seed=7)
        print("sweep:", res["batch_sweep"], flush=True)
        res["dimension_fanout"] = dimension_fanout(tmp, a.sweep_orders, seed=11)
        print("dimension:", res["dimension_fanout"], flush=True)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "bench.json").write_text(json.dumps(res, indent=2) + "\n")
    (out / "bench.md").write_text(to_markdown(res))
    print(f"wrote {out / 'bench.json'} and {out / 'bench.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
