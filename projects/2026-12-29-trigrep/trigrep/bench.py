"""Benchmark: planner vs longest-literal baseline vs full scan.

For every seed a synthetic corpus is generated, indexed and queried.  For each
query we record the candidate fraction, the wall time of each method (median of
``repeats`` runs) and check that every method returns exactly the files a full
``re`` scan returns.  Nothing here is estimated: all numbers are measured.
"""

from __future__ import annotations

import csv
import statistics
import tempfile
import time
from pathlib import Path

from . import corpus, index
from .baseline import literal_query
from .search import full_scan, search

QUERIES = [
    r"deadline exceeded",
    r"def \w+_refund\(",
    r"TODO|FIXME",
    r"(?i)todo\(sam\)",
    r"retry_count=[3-5]\)",
    r"raise ValueError\(\"(not found|permission denied)\"\)",
    r"/api/v2/(order|invoice)s/",
    r"func (Sync|Reconcile)\w*\(",
    r"timeout_ms=(250|3000)\b",
    r"errors\.New\(\"rate limited\"\)",
    r"UPDATE (ledger|audit) SET",
    r"\bWEBHOOK_TIMEOUT_MS=\d+",
    r"interval '\d+ days'",
    r"(?i)deprecated: use v2",
    r"import_job_id",
    r"ca(che|rt)_id",
    r"apply_(coupon|discount)\(",
    r"Ελληνικά",
    r"(?i)straße",
    r"fooBarNotThere",
    r"[0-9a-f]{8}-[0-9a-f]{4}-",
    r"x?y*",
    r"(?x) deadline \s exceeded",
]


def _timed(fn, repeats: int):
    times, out = [], None
    for _ in range(repeats):
        t = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t)
    return out, statistics.median(times) * 1000


def run(seeds=(1, 2, 3), n_files: int = 3000, repeats: int = 3, out_dir: str | Path = "reports") -> list[dict]:
    rows: list[dict] = []
    builds: list[dict] = []
    for seed in seeds:
        with tempfile.TemporaryDirectory() as tmp:
            root = corpus.generate(Path(tmp) / "repo", n_files, seed)
            ix, build_ms = _timed(lambda: index.build(root), 1)
            idx_path = Path(tmp) / "repo.tgi"
            size = index.save(ix, idx_path)
            corpus_bytes = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
            builds.append({"seed": seed, "docs": len(ix.docs), "corpus_bytes": corpus_bytes,
                           "index_bytes": size, "build_ms": round(build_ms, 1),
                           "trigrams": len(ix.postings)})
            for pattern in QUERIES:
                truth, scan_ms = _timed(lambda: full_scan(root, pattern), repeats)
                res, trusted_ms = _timed(lambda: search(ix, pattern, trust_index=True, files_only=True), repeats)
                res_walk, walk_ms = _timed(lambda: search(ix, pattern, files_only=True), repeats)
                lq = literal_query(pattern)
                base, base_ms = _timed(lambda: search(ix, pattern, trust_index=True, query=lq, files_only=True), repeats)
                rows.append({
                    "seed": seed,
                    "pattern": pattern,
                    "plan": res.plan.reason,
                    "docs": len(ix.docs),
                    "matched": len(truth),
                    "cand_planner": res.stats["candidates"],
                    "cand_literal": base.stats["candidates"],
                    "ms_full_scan": round(scan_ms, 2),
                    "ms_planner": round(trusted_ms, 2),
                    "ms_planner_statwalk": round(walk_ms, 2),
                    "ms_literal": round(base_ms, 2),
                    "correct": res.matched_files == truth and res_walk.matched_files == truth
                    and base.matched_files == truth,
                })
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "bench_runs.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out_dir / "bench_summary.md").write_text(_summary(rows, builds, n_files, repeats), encoding="utf-8")
    return rows


def _summary(rows: list[dict], builds: list[dict], n_files: int, repeats: int) -> str:
    seeds = sorted({r["seed"] for r in rows})
    lines = [f"# trigrep benchmark ({len(seeds)} seeds x {n_files} synthetic files, median of {repeats} runs)", ""]
    lines.append("| seed | docs | corpus KiB | index KiB | trigrams | build ms |")
    lines.append("|---|---|---|---|---|---|")
    for b in builds:
        lines.append(f"| {b['seed']} | {b['docs']} | {b['corpus_bytes'] / 1024:.0f} | {b['index_bytes'] / 1024:.0f} "
                     f"| {b['trigrams']} | {b['build_ms']:.0f} |")
    lines += ["", "Per query, averaged over seeds. All methods answer \"which files match?\" (`re.search` per verified file); "
              "candidates are % of indexed files; times in ms:", ""]
    lines.append("| pattern | plan | matched files | planner cand % | literal cand % | full scan ms | planner ms | planner+stat walk ms | literal ms | correct |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for pattern in QUERIES:
        rs = [r for r in rows if r["pattern"] == pattern]
        m = lambda k: statistics.mean(r[k] for r in rs)  # noqa: E731
        pct = lambda k: 100 * statistics.mean(r[k] / r["docs"] for r in rs)  # noqa: E731
        pat = pattern.replace("|", "\\|")
        lines.append(f"| `{pat}` | {rs[0]['plan']} | {m('matched'):.1f} | {pct('cand_planner'):.2f} | "
                     f"{pct('cand_literal'):.2f} | {m('ms_full_scan'):.1f} | {m('ms_planner'):.2f} | "
                     f"{m('ms_planner_statwalk'):.1f} | {m('ms_literal'):.2f} | {all(r['correct'] for r in rs)} |")
    tot = lambda k: sum(r[k] for r in rows)  # noqa: E731
    lines += ["", f"Totals over all {len(rows)} (seed, query) runs: full scan {tot('ms_full_scan'):.0f} ms, "
              f"planner {tot('ms_planner'):.0f} ms, planner with stat walk {tot('ms_planner_statwalk'):.0f} ms, "
              f"literal baseline {tot('ms_literal'):.0f} ms; "
              f"candidates verified: planner {tot('cand_planner')}, literal {tot('cand_literal')}, "
              f"full scan {tot('docs')}; result mismatches vs full scan: {sum(not r['correct'] for r in rows)}.", ""]
    return "\n".join(lines)
