"""Measured benchmark: bytes read, row groups scanned and wall time per query and layout.

Every colzone result is checked against SQLite on the same rows before it is reported.
Usage: python bench.py [--rows 200000] [--seed 7] [--out reports/bench.md]
"""

from __future__ import annotations

import argparse
import csv
import gzip
import os
import random
import statistics
import sys
import tempfile
import time

from colzone.datagen import SCHEMA, START, generate, write_csv
from colzone.fileformat import ColzoneFile, WriteOptions, read_csv, write_table
from colzone.oracle import SqliteOracle
from colzone.predicate import parse_where
from colzone.schema import days_to_date


def _key(r):
    return tuple((v is None, "" if v is None else str(v + 0.0 if isinstance(v, float) else v)) for v in r)


def csv_scan(path, conds, columns):
    """Baseline: parse the whole CSV and filter in Python. Reads every byte."""
    from colzone.predicate import row_test

    idx = {c: i for i, c in enumerate(SCHEMA.names)}
    tests = [(idx[c.column], row_test(c)) for c in conds]
    proj = [idx[c] for c in columns]
    out = []
    for r in read_csv(path, SCHEMA):
        if all(t(r[i]) for i, t in tests):
            out.append(tuple(r[i] for i in proj))
    return out


def timed(fn, reps):
    ts = []
    res = None
    for _ in range(reps):
        t = time.perf_counter()
        res = fn()
        ts.append(time.perf_counter() - t)
    return res, statistics.median(ts)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=200_000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--row-group-size", type=int, default=10_000)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--fuzz", type=int, default=300)
    ap.add_argument("--out", default="reports/bench.md")
    a = ap.parse_args(argv)

    rows = generate(a.rows, a.seed)
    oracle = SqliteOracle(SCHEMA, rows)
    tmp = tempfile.mkdtemp(prefix="colzone-bench-")
    csv_path = os.path.join(tmp, "events.csv")
    write_csv(csv_path, rows)
    with open(csv_path, "rb") as fh, gzip.open(os.path.join(tmp, "e.csv.gz"), "wb", 6) as gz:
        gz.write(fh.read())
    rg = a.row_group_size
    layouts = {
        "plain (no encodings/zlib, no stats)": WriteOptions(rg, encodings=("PLAIN",), compress=False, stats=False),
        "encoded, no stats": WriteOptions(rg, stats=False),
        "encoded + zone maps": WriteOptions(rg),
        "encoded + zone maps + bloom": WriteOptions(rg, bloom_columns=("user_id", "sku")),
        "sorted by country,ts + zone maps + bloom": WriteOptions(rg, sort_by=("country", "ts"), bloom_columns=("user_id", "sku")),
    }
    paths = {}
    write_s = {}
    for name, opts in layouts.items():
        p = os.path.join(tmp, f"{len(paths)}.czn")
        t = time.perf_counter()
        write_table(p, SCHEMA, rows, opts)
        write_s[name] = time.perf_counter() - t
        paths[name] = p

    rng = random.Random(a.seed + 1)
    day = START // 86_400 + 17
    present_users = sorted({r[3] for r in rows if r[3] > 500})
    user = rng.choice(present_users)
    sku = "SKU-01234"
    queries = [
        ("one day, 3 cols", f"ts BETWEEN {day * 86400} AND {day * 86400 + 86399}", "event_id,user_id,amount"),
        ("rare country", "country = 'IS'", None),
        ("point lookup user", f"user_id = {user}", None),
        ("sku purchases", f"sku = '{sku}' AND event_type = 'purchase'", "ts,user_id,amount"),
        ("large amounts", "amount > 1000", "event_id,amount"),
        ("revenue column only", "event_type = 'purchase'", "amount"),
    ]

    lines = []
    w = lines.append
    w(f"# colzone benchmark\n")
    w(f"Synthetic clickstream: {a.rows:,} rows, seed {a.seed}, row group size {rg:,}, "
      f"{a.rows // rg} row groups, median of {a.reps} runs. Python {sys.version.split()[0]}.\n")
    w("## File size\n")
    w("| layout | bytes | vs CSV | write s |")
    w("|---|---:|---:|---:|")
    csv_size = os.path.getsize(csv_path)
    w(f"| CSV | {csv_size:,} | 1.000 | – |")
    gz_size = os.path.getsize(os.path.join(tmp, "e.csv.gz"))
    w(f"| CSV + gzip -6 | {gz_size:,} | {gz_size / csv_size:.3f} | – |")
    for name, p in paths.items():
        s = os.path.getsize(p)
        w(f"| {name} | {s:,} | {s / csv_size:.3f} | {write_s[name]:.2f} |")
    w("")
    with ColzoneFile(paths["encoded + zone maps + bloom"]) as f:
        info = f.inspect()
    w("Encodings chosen per column (encoded + zone maps + bloom):\n")
    w("| column | encodings (row groups) | data bytes | bloom bytes |")
    w("|---|---|---:|---:|")
    for c, ci in info["columns"].items():
        enc = ", ".join(f"{k}×{v}" for k, v in ci["encodings"].items())
        w(f"| {c} | {enc} | {ci['bytes']:,} | {ci['bloom_bytes']:,} |")
    w("")

    w("## Queries\n")
    w("Bytes read include the footer. `groups` = row groups whose column chunks were read. "
      "Every result was compared with SQLite (`ok`).\n")
    all_ok = True
    for label, where, sel in queries:
        conds = parse_where(where, SCHEMA)
        cols = sel.split(",") if sel else SCHEMA.names
        want = sorted(oracle.query(conds, cols), key=_key)
        w(f"### {label}: `{where}`" + (f" → `{sel}`" if sel else " → all columns"))
        w(f"\n{len(want):,} matching rows.\n")
        w("| layout | bytes read | % of file | % of CSV | groups | ms | ok |")
        w("|---|---:|---:|---:|---:|---:|:-:|")
        got, secs = timed(lambda: csv_scan(csv_path, conds, cols), 1)
        ok = sorted([tuple(days_to_date(v) if SCHEMA.column(c).type == "date" and v is not None else v
                           for c, v in zip(cols, r)) for r in got], key=_key) == want
        all_ok &= ok
        w(f"| CSV full parse (1 run) | {csv_size:,} | 100.0 | 100.0 | – | {secs * 1000:.0f} | {'✓' if ok else '✗'} |")
        for name, p in paths.items():
            def run():
                with ColzoneFile(p) as f:
                    r = f.scan(conds, cols)
                    return r, f.bytes_read
            (res, nbytes), secs = timed(run, a.reps)
            ok = sorted(res.rows, key=_key) == want
            all_ok &= ok
            size = os.path.getsize(p)
            w(f"| {name} | {nbytes:,} | {100 * nbytes / size:.1f} | {100 * nbytes / csv_size:.2f} | "
              f"{res.stats.scanned}/{res.stats.row_groups} | {secs * 1000:.0f} | {'✓' if ok else '✗'} |")
        w("")

    # Randomised differential check across all layouts.
    frng = random.Random(a.seed + 2)
    mismatches = 0
    checks = 0
    files = {n: ColzoneFile(p) for n, p in paths.items()}
    for _ in range(a.fuzz):
        where = random_where(frng, rows)
        conds = parse_where(where, SCHEMA)
        want = sorted(oracle.query(conds), key=_key)
        for f in files.values():
            checks += 1
            if sorted(f.scan(conds).rows, key=_key) != want:
                mismatches += 1
                print("MISMATCH", where, file=sys.stderr)
    for f in files.values():
        f.close()
    all_ok &= mismatches == 0
    w("## Differential check\n")
    w(f"{a.fuzz} random conjunctive WHERE clauses × {len(files)} layouts = {checks} scans compared with SQLite: "
      f"{mismatches} mismatches.\n")
    text = "\n".join(lines)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print(text)
    return 0 if all_ok else 1


def random_where(rng, rows):
    sample = rng.choice(rows)
    parts = []
    for _ in range(rng.randint(1, 3)):
        ci = rng.randrange(len(SCHEMA.columns))
        col = SCHEMA.columns[ci]
        v = rng.choice(rows)[ci] if rng.random() < 0.7 else sample[ci]
        if v is None or rng.random() < 0.1:
            parts.append(f"{col.name} IS {'NOT ' if rng.random() < 0.5 else ''}NULL")
            continue
        lit = (f"'{days_to_date(v)}'" if col.type == "date" else f"'{v}'" if col.type == "string" else repr(v))
        op = rng.choice(["=", "!=", "<", "<=", ">", ">=", "between", "in", "not in"])
        if op == "between":
            v2 = rng.choice(rows)[ci]
            if v2 is None:
                v2 = v
            lo, hi = sorted([v, v2])
            f = (lambda x: f"'{days_to_date(x)}'" if col.type == "date" else f"'{x}'" if col.type == "string" else repr(x))
            parts.append(f"{col.name} BETWEEN {f(lo)} AND {f(hi)}")
        elif op in ("in", "not in"):
            vals = {v} | {rng.choice(rows)[ci] for _ in range(rng.randint(0, 3))}
            vals.discard(None)
            f = (lambda x: f"'{days_to_date(x)}'" if col.type == "date" else f"'{x}'" if col.type == "string" else repr(x))
            parts.append(f"{col.name} {op.upper()} ({', '.join(f(x) for x in sorted(vals))})")
        else:
            parts.append(f"{col.name} {op} {lit}")
    return " AND ".join(parts)


if __name__ == "__main__":
    sys.exit(main())
