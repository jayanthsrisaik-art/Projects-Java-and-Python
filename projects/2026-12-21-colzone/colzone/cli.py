"""Command line: write / scan / count / inspect / verify / gen."""

from __future__ import annotations

import argparse
import json
import sys

from .datagen import SCHEMA, generate, write_csv
from .encodings import ENCODINGS
from .fileformat import ColzoneFile, CorruptFile, InputError, WriteOptions, read_csv, write_csv_rows, write_table
from .oracle import SqliteOracle
from .predicate import PredicateError, parse_where
from .schema import Schema, SchemaError


def _csv_list(s: str | None) -> tuple[str, ...]:
    return tuple(x.strip() for x in s.split(",") if x.strip()) if s else ()


def cmd_write(a) -> int:
    schema = Schema.load(a.schema)
    encs = _csv_list(a.encodings) or None
    if encs:
        bad = [e for e in encs if e not in ENCODINGS]
        if bad:
            raise SchemaError(f"unknown encodings {bad}; choose from {ENCODINGS}")
    opts = WriteOptions(
        row_group_size=a.row_group_size,
        sort_by=_csv_list(a.sort_by),
        bloom_columns=_csv_list(a.bloom),
        bloom_fpp=a.bloom_fpp,
        encodings=encs,
        compress=not a.no_compress,
        stats=not a.no_stats,
    )
    footer = write_table(a.output, schema, read_csv(a.input, schema), opts)
    print(f"wrote {a.output}: {footer['rows']} rows in {len(footer['row_groups'])} row groups", file=sys.stderr)
    return 0


def cmd_scan(a) -> int:
    with ColzoneFile(a.file) as f:
        cols = list(_csv_list(a.select)) or None
        res = f.scan(a.where, cols, limit=a.limit, use_stats=not a.no_stats, use_bloom=not a.no_bloom)
        write_csv_rows(sys.stdout, f.schema, res.columns, res.rows)
        if a.stats:
            print(json.dumps(res.stats.as_dict()), file=sys.stderr)
    return 0


def cmd_count(a) -> int:
    with ColzoneFile(a.file) as f:
        n, st = f.count(a.where)
        print(n)
        if a.stats:
            print(json.dumps(st.as_dict()), file=sys.stderr)
    return 0


def cmd_inspect(a) -> int:
    with ColzoneFile(a.file) as f:
        print(json.dumps(f.inspect(), indent=2))
    return 0


def cmd_verify(a) -> int:
    """Run a WHERE through colzone and SQLite on the source CSV and compare row multisets."""
    with ColzoneFile(a.file) as f:
        rows = list(read_csv(a.csv, f.schema))
        conds = parse_where(a.where, f.schema)
        got = f.scan(conds, raw=False).rows
        want = SqliteOracle(f.schema, rows).query(conds)
        key = lambda r: tuple((v is None, "" if v is None else str(v)) for v in r)
        ok = sorted(got, key=key) == sorted(want, key=key)
        print(json.dumps({"match": ok, "colzone_rows": len(got), "sqlite_rows": len(want)}))
        return 0 if ok else 1


def cmd_gen(a) -> int:
    write_csv(a.output, generate(a.rows, a.seed))
    if a.schema_out:
        with open(a.schema_out, "w", encoding="utf-8") as fh:
            json.dump(SCHEMA.to_json(), fh, indent=2)
            fh.write("\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="colzone", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("write", help="CSV -> .czn")
    w.add_argument("input")
    w.add_argument("output")
    w.add_argument("--schema", required=True)
    w.add_argument("--row-group-size", type=int, default=10_000)
    w.add_argument("--sort-by", help="comma-separated columns to cluster by")
    w.add_argument("--bloom", help="comma-separated columns to build Bloom filters for")
    w.add_argument("--bloom-fpp", type=float, default=0.01)
    w.add_argument("--encodings", help=f"restrict encodings (subset of {','.join(ENCODINGS)})")
    w.add_argument("--no-compress", action="store_true")
    w.add_argument("--no-stats", action="store_true", help="omit zone maps (baseline)")
    w.set_defaults(fn=cmd_write)

    s = sub.add_parser("scan", help="filter + project to CSV on stdout")
    s.add_argument("file")
    s.add_argument("--where")
    s.add_argument("--select")
    s.add_argument("--limit", type=int)
    s.add_argument("--no-stats", action="store_true")
    s.add_argument("--no-bloom", action="store_true")
    s.add_argument("--stats", action="store_true", help="print scan statistics to stderr")
    s.set_defaults(fn=cmd_scan)

    c = sub.add_parser("count")
    c.add_argument("file")
    c.add_argument("--where")
    c.add_argument("--stats", action="store_true")
    c.set_defaults(fn=cmd_count)

    i = sub.add_parser("inspect")
    i.add_argument("file")
    i.set_defaults(fn=cmd_inspect)

    v = sub.add_parser("verify", help="compare a scan with SQLite over the source CSV")
    v.add_argument("file")
    v.add_argument("csv")
    v.add_argument("--where")
    v.set_defaults(fn=cmd_verify)

    g = sub.add_parser("gen", help="generate the synthetic clickstream CSV")
    g.add_argument("output")
    g.add_argument("--rows", type=int, default=2000)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--schema-out")
    g.set_defaults(fn=cmd_gen)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except (InputError, SchemaError, PredicateError, CorruptFile, FileNotFoundError) as exc:
        print(f"colzone: error: {exc}", file=sys.stderr)
        return 2
