"""Benchmark hierbridge against ground truth and common shortcuts.

For every posting the generator's own day-by-day parent map gives the true
ancestor chain (as-was) and, following true merge chains, the chain on the
report date (as-is). Each method's chain is compared with the truth; a
posting whose chain differs (or that the method cannot place) counts as
misrouted, weighted by amount.

Methods (as-was):
  hierbridge          bridge table joined on posting date (SQL)
  current_only        today's hierarchy applied to all history
  month_end_snapshot  hierarchy as of each month end, joined on posting month
  processing_time     changes applied on the day they were recorded (naive SCD2 load)
  no_validation       effective-date replay without state checks, last-recorded row wins
Methods (as-is):
  hierbridge          restated onto the report-date hierarchy via merge chains
  as_is_no_merges     same, but postings on closed nodes are dropped as unmapped

Usage: python -m hierbridge.bench [--seeds 0 1 2] [--out reports]
"""
from __future__ import annotations

import argparse
import bisect
import calendar
import csv
import datetime as dt
import hashlib
import json
import random
import sqlite3
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from . import synth
from . import warehouse as wh
from .inputs import load_changes
from .timeline import build_timeline


def chain_in(parents: dict, node: str, limit: int = 50):
    if node not in parents:
        return None
    out = [node]
    while parents.get(out[-1]) is not None:
        nxt = parents[out[-1]]
        if nxt not in parents or nxt in out or len(out) > limit:
            return None  # dangling parent or cycle
        out.append(nxt)
    return tuple(out)


class Snapshots:
    def __init__(self, pairs):  # [(day, {node: parent})]
        self.days = [d for d, _ in pairs]
        self.maps = [m for _, m in pairs]

    def at(self, day):
        i = bisect.bisect_right(self.days, day) - 1
        return self.maps[i] if i >= 0 else {}


def from_timeline(tl):
    return Snapshots([(v.valid_from, {n: p for n, (p, _) in v.nodes.items()}) for v in tl.versions])


def true_successor(truth, node, report_date, live):
    seen = set()
    while node not in live:
        if node in seen:
            return None
        seen.add(node)
        closes = [c for c in truth["closed"].get(node, []) if c[0] <= report_date]
        if not closes or closes[-1][1] is None:
            return None
        node = closes[-1][1]
    return node


def unvalidated_snapshots(changes):
    """Apply every syntactically valid row in effective-date order, no checks."""
    state, pairs = {}, []
    by_day = {}
    for c in sorted(changes, key=lambda c: (c.effective_date, c.recorded_date, c.line_no)):
        by_day.setdefault(c.effective_date, []).append(c)
    for day in sorted(by_day):
        for c in by_day[day]:
            if c.status == "active":
                state[c.node_id] = c.parent_id
            else:
                state.pop(c.node_id, None)
        pairs.append((day, dict(state)))
    return Snapshots(pairs)


def month_end(day: str) -> str:
    y, m = int(day[:4]), int(day[5:7])
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def run_seed(seed: int, work: Path, n_postings: int) -> dict:
    d = work / f"seed{seed}"
    truth = synth.generate(d, seed=seed, n_postings=n_postings)
    db = d / "wh.db"
    t0 = time.perf_counter()
    summary = wh.build(d / "changes.csv", d / "postings.csv", db)
    build_s = time.perf_counter() - t0
    report_date = truth["end"]
    true_snaps = Snapshots([(day, m) for day, m in truth["snapshots"]])

    con = sqlite3.connect(db)
    postings = con.execute("SELECT posting_id, node_id, posting_date, amount_cents FROM postings").fetchall()
    hb_chain = {}
    for pid, chain in con.execute("""
        SELECT posting_id, group_concat(ancestor_id, '>') FROM (
          SELECT p.posting_id, b.ancestor_id FROM postings p JOIN bridge b
            ON b.descendant_id=p.node_id AND b.valid_from<=p.posting_date AND p.posting_date<b.valid_to
          ORDER BY p.posting_id, b.depth) GROUP BY posting_id"""):
        hb_chain[pid] = tuple(chain.split(">"))
    # As-is through the SQL rollup machinery: mapped node per posting node.
    nodes = sorted({p[1] for p in postings})
    hb_map = {n: wh.resolve_successor(con, n, report_date)[0] for n in nodes}
    report_parents = {r[0]: r[1] for r in con.execute(
        "SELECT node_id, parent_id FROM dim_node WHERE valid_from<=? AND ?<valid_to", (report_date, report_date))}
    con.close()

    changes, _ = load_changes(d / "changes.csv")
    tl = build_timeline(changes)
    final = tl.versions[-1]
    current_parents = {n: p for n, (p, _) in final.nodes.items()}
    hb_snaps = from_timeline(tl)
    proc_changes = [replace(c, effective_date=c.recorded_date) for c in changes]
    proc_snaps = from_timeline(build_timeline(proc_changes))
    raw_snaps = unvalidated_snapshots(changes)

    methods = {
        "hierbridge": lambda p: hb_chain.get(p[0]),
        "current_only": lambda p: chain_in(current_parents, p[1]),
        "month_end_snapshot": lambda p: chain_in(hb_snaps.at(month_end(p[2])), p[1]),
        "processing_time": lambda p: chain_in(proc_snaps.at(p[2]), p[1]),
        "no_validation": lambda p: chain_in(raw_snaps.at(p[2]), p[1]),
    }
    total = sum(p[3] for p in postings)
    res = {"seed": seed, "postings": len(postings), "build_seconds": round(build_s, 3),
           "versions": summary["versions"], "bridge_rows": summary["bridge_rows"],
           "changes_applied": summary["changes_applied"], "as_was": {}, "as_is": {}}
    truth_chain = {p[0]: chain_in(true_snaps.at(p[2]), p[1]) for p in postings}
    assert all(truth_chain.values()), "generator produced a posting on an inactive node"
    for name, fn in methods.items():
        bad_amt = bad_n = unplaced = 0
        for p in postings:
            got = fn(p)
            if got != truth_chain[p[0]]:
                bad_amt += p[3]
                bad_n += 1
                unplaced += got is None
        res["as_was"][name] = {"misrouted_amount_pct": round(100 * bad_amt / total, 3),
                               "misrouted_postings": bad_n, "unplaced_postings": unplaced}
    # Division-by-month totals: share of cells off by more than 1%.
    def div_month(chain_fn):
        cells = {}
        for p in postings:
            ch = chain_fn(p)
            key = (ch[-2] if ch and len(ch) >= 2 else "?", p[2][:7])
            cells[key] = cells.get(key, 0) + p[3]
        return cells
    truth_cells = div_month(lambda p: truth_chain[p[0]])
    for name, fn in methods.items():
        cells = div_month(fn)
        keys = set(cells) | set(truth_cells)
        off = sum(1 for k in keys if abs(cells.get(k, 0) - truth_cells.get(k, 0)) > 0.01 * max(truth_cells.get(k, 0), 1))
        res["as_was"][name]["division_month_cells_off_gt1pct"] = f"{off}/{len(keys)}"

    # As-is.
    live_true = true_snaps.at(report_date)
    truth_asis = {}
    for p in postings:
        m = true_successor(truth, p[1], report_date, live_true)
        truth_asis[p[0]] = chain_in(live_true, m) if m else None
    asis_methods = {
        "hierbridge": lambda p: chain_in(report_parents, hb_map[p[1]]) if hb_map[p[1]] else None,
        "as_is_no_merges": lambda p: chain_in(report_parents, p[1]),
    }
    for name, fn in asis_methods.items():
        bad_amt = bad_n = unmapped = 0
        for p in postings:
            got = fn(p)
            unmapped += got is None
            if got != truth_asis[p[0]]:
                bad_amt += p[3]
                bad_n += 1
        res["as_is"][name] = {"misrouted_amount_pct": round(100 * bad_amt / total, 3),
                              "misrouted_postings": bad_n, "unmapped_postings": unmapped}

    # Rejects vs injected faults.
    got = {k.split(":", 1)[1]: v for k, v in summary["rejects"].items()}
    res["rejects_expected"] = truth["expected_rejects"]
    res["rejects_got"] = got
    res["rejects_match"] = got == truth["expected_rejects"]

    # Order independence: shuffled change file must give an identical warehouse.
    rows = list(csv.DictReader(open(d / "changes.csv")))
    random.Random(seed + 99).shuffle(rows)
    with open(d / "changes_shuffled.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    wh.build(d / "changes_shuffled.csv", d / "postings.csv", d / "wh2.db")
    # line numbers differ after shuffling, so compare without the rejects table line_no
    res["shuffle_identical"] = _no_lines(db) == _no_lines(d / "wh2.db")
    return res


def _no_lines(path):
    con = sqlite3.connect(path)
    h = hashlib.sha256()
    for table, cols in (("dim_node", "*"), ("bridge", "*"), ("node_close", "*"), ("postings", "*"),
                        ("rejects", "source, row_ref, reason, detail")):
        for row in sorted(con.execute(f"SELECT {cols} FROM {table}"), key=repr):
            h.update(repr(row).encode())
    con.close()
    return h.hexdigest()


def render(results) -> str:
    lines = ["# hierbridge benchmark", "",
             f"Generated by `python -m hierbridge.bench` on {dt.date.today().isoformat()}. "
             "Synthetic 2-year org history per seed (initial 127 nodes: 1 group, 6 divisions, 24 departments, "
             "96 teams; ~146 reorg events incl. moves, merges, new teams, renames, same-day department merges, "
             "late-recorded and corrected rows; 26 injected invalid rows; 40,000 valid postings + 20 on closed nodes).",
             "", "## As-was (each posting under the hierarchy valid on its posting date)", "",
             "| seed | method | misrouted amount % | misrouted postings | unplaced | division×month cells off >1% |",
             "|---|---|---:|---:|---:|---:|"]
    for r in results:
        for m, v in r["as_was"].items():
            lines.append(f"| {r['seed']} | {m} | {v['misrouted_amount_pct']:.3f} | {v['misrouted_postings']} | "
                         f"{v['unplaced_postings']} | {v['division_month_cells_off_gt1pct']} |")
    lines += ["", "## As-is (restated onto the report-date hierarchy)", "",
              "| seed | method | misrouted amount % | misrouted postings | unmapped |", "|---|---|---:|---:|---:|"]
    for r in results:
        for m, v in r["as_is"].items():
            lines.append(f"| {r['seed']} | {m} | {v['misrouted_amount_pct']:.3f} | {v['misrouted_postings']} | "
                         f"{v['unmapped_postings']} |")
    lines += ["", "## Build, validation, determinism", "",
              "| seed | versions | bridge rows | changes applied | build s | rejects match injected | shuffled input identical |",
              "|---|---:|---:|---:|---:|---|---|"]
    for r in results:
        lines.append(f"| {r['seed']} | {r['versions']} | {r['bridge_rows']} | {r['changes_applied']} | "
                     f"{r['build_seconds']} | {r['rejects_match']} | {r['shuffle_identical']} |")
    lines += ["", "Expected vs actual rejects per seed:", ""]
    for r in results:
        lines.append(f"- seed {r['seed']}: expected `{json.dumps(r['rejects_expected'], sort_keys=True)}`, "
                     f"got `{json.dumps(r['rejects_got'], sort_keys=True)}`")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--postings", type=int, default=40_000)
    ap.add_argument("--out", default="reports")
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        results = [run_seed(s, Path(tmp), args.postings) for s in args.seeds]
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    (out / "benchmark.md").write_text(render(results))
    print(render(results))


if __name__ == "__main__":
    main()
