"""Score the matcher and the baseline against generator ground truth."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import defaultdict
from pathlib import Path

from .baseline import reconcile_baseline
from .generate import generate, write_dataset
from .load import load
from .match import Result, reconcile


def _prf(pred: set, true: set) -> dict:
    tp = len(pred & true)
    return {"tp": tp, "fp": len(pred - true), "fn": len(true - pred),
            "precision": round(tp / len(pred), 4) if pred else 1.0,
            "recall": round(tp / len(true), 4) if true else 1.0}


def score(res: Result, truth: dict) -> dict:
    exc_pred = {(t, k) for t, k, _, _ in res.exceptions}
    exc_true = {tuple(e) for e in truth["exceptions"]}
    by_type = {}
    for typ in sorted({t for t, _ in exc_pred | exc_true}):
        by_type[typ] = _prf({e for e in exc_pred if e[0] == typ}, {e for e in exc_true if e[0] == typ})
    return {
        "order_links": _prf({(o, t) for o, t, _ in res.order_links}, set(truth["order_charge"].items())),
        "deposit_links": _prf({(p, l) for p, l, _ in res.deposit_links}, set(truth["payout_deposit"].items())),
        "exceptions": _prf(exc_pred, exc_true),
        "exceptions_by_type": by_type,
    }


def run_seed(seed: int, workdir: Path, **gen_kw) -> dict:
    data = generate(seed=seed, **gen_kw)
    d = workdir / f"seed{seed}"
    write_dataset(data, d)
    conn = sqlite3.connect(":memory:")
    load(d, conn)
    return {"payoutrec": score(reconcile(conn, data["config"]), data["truth"]),
            "baseline": score(reconcile_baseline(conn, data["config"]), data["truth"]),
            "n_orders": len(data["orders"]), "n_payouts": len(data["payouts"]),
            "n_true_exceptions": len(data["truth"]["exceptions"])}


def evaluate(seeds: list[int], **gen_kw) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        per_seed = {s: run_seed(s, Path(tmp), **gen_kw) for s in seeds}
    agg: dict = {}
    for method in ("payoutrec", "baseline"):
        tot = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
        for r in per_seed.values():
            m = r[method]
            for key in ("order_links", "deposit_links", "exceptions"):
                for c in ("tp", "fp", "fn"):
                    tot[key][c] += m[key][c]
            for typ, v in m["exceptions_by_type"].items():
                for c in ("tp", "fp", "fn"):
                    tot["exc:" + typ][c] += v[c]
        out = {}
        for key, c in sorted(tot.items()):
            p = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else 1.0
            rcl = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else 1.0
            out[key] = {**c, "precision": round(p, 4), "recall": round(rcl, 4)}
        agg[method] = out
    return {"profile": gen_kw.get("profile", "standard"), "seeds": seeds,
            "per_seed": per_seed, "aggregate": agg}


def markdown(ev: dict) -> str:
    a = ev["aggregate"]
    keys = ["order_links", "deposit_links", "exceptions"] + sorted(
        k for k in set(a["payoutrec"]) | set(a["baseline"]) if k.startswith("exc:"))
    lines = [f"Profile: {ev['profile']}, seeds: {ev['seeds']}", "",
             "| metric | payoutrec P | payoutrec R | baseline P | baseline R | payoutrec tp/fp/fn | baseline tp/fp/fn |",
             "|---|---|---|---|---|---|---|"]
    empty = {"precision": 1.0, "recall": 1.0, "tp": 0, "fp": 0, "fn": 0}
    for k in keys:
        m, b = a["payoutrec"].get(k, empty), a["baseline"].get(k, empty)
        lines.append(f"| {k} | {m['precision']:.3f} | {m['recall']:.3f} | {b['precision']:.3f} | "
                     f"{b['recall']:.3f} | {m['tp']}/{m['fp']}/{m['fn']} | {b['tp']}/{b['fp']}/{b['fn']} |")
    return "\n".join(lines) + "\n"


def write(ev: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "eval.json").write_text(json.dumps(ev, indent=2, default=str) + "\n")
    (out / "eval.md").write_text(markdown(ev))
