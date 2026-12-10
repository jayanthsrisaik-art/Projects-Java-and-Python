"""Command line interface: init / apply / show / verify / history / bench."""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any

from .changes import ChangeError, read_changes
from .engine import STRATEGIES, Engine, EngineError
from .spec import Spec, SpecError, load_spec


def _convert(spec: Spec, table: str, col: str, raw: str, where: str) -> Any:
    if raw == "":
        return None
    typ = spec.tables[table].columns[col]
    try:
        if typ == "INTEGER":
            return int(raw)
        if typ == "REAL":
            return float(raw)
    except ValueError:
        raise SpecError(f"{where}: {table}.{col} expects {typ}, got {raw!r}") from None
    return raw


def read_csv(spec: Spec, table: str, path: str) -> list[dict[str, Any]]:
    t = spec.tables[table]
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames or []
        if sorted(header) != sorted(t.columns):
            raise SpecError(f"{path}: header {header} does not match {table} columns {list(t.columns)}")
        rows = []
        for i, rec in enumerate(reader, start=2):
            row = {c: _convert(spec, table, c, rec[c], f"{path}:{i}") for c in t.columns}
            for k in t.key:
                if row[k] is None:
                    raise SpecError(f"{path}:{i}: key column {k} is empty")
            rows.append(row)
        return rows


def _fmt(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def render_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "(no rows)"
    cols = list(rows[0])
    cells = [[_fmt(r[c]) for c in cols] for r in rows]
    width = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    line = lambda vals: "  ".join(v.rjust(w) if v.replace(".", "").replace("-", "").isdigit() else v.ljust(w) for v, w in zip(vals, width))  # noqa: E731
    return "\n".join([line(cols), line(["-" * w for w in width])] + [line(r) for r in cells])


def render_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if v is None else (f"{v:.6f}" if isinstance(v, float) else v)) for k, v in r.items()})
    return buf.getvalue()


def cmd_init(a: argparse.Namespace) -> int:
    spec = load_spec(a.spec)
    loads = []
    for item in a.load or []:
        if "=" not in item:
            raise SpecError(f"--load expects table=path.csv, got {item!r}")
        table, path = item.split("=", 1)
        if table not in spec.tables:
            raise SpecError(f"--load: unknown table {table!r}")
        loads.append((table, read_csv(spec, table, path)))
    eng = Engine.create(a.db, spec, a.strategy)
    try:
        for table, rows in loads:
            eng.load_rows(table, rows)
            print(f"loaded {len(rows)} rows into {table}")
        eng.rebuild()
        for v in spec.views:
            n = eng.conn.execute(f'SELECT COUNT(*) FROM "{v.name}"').fetchone()[0]
            print(f"built view {v.name}: {n} groups ({a.strategy})")
    finally:
        eng.close()
    return 0


def cmd_apply(a: argparse.Namespace) -> int:
    eng = Engine.open(a.db)
    try:
        for path in a.changes:
            changes = read_changes(path, eng.spec)
            res = eng.apply_batch(changes, a.batch_id or None)
            res["file"] = path
            print(json.dumps(res, sort_keys=True))
    finally:
        eng.close()
    return 0


def cmd_show(a: argparse.Namespace) -> int:
    eng = Engine.open(a.db)
    try:
        rows = eng.rows(a.view)
    finally:
        eng.close()
    if a.format == "csv":
        sys.stdout.write(render_csv(rows))
    elif a.format == "json":
        print(json.dumps(rows, indent=2))
    else:
        print(render_table(rows))
    return 0


def cmd_verify(a: argparse.Namespace) -> int:
    eng = Engine.open(a.db)
    try:
        rep = eng.verify()
    finally:
        eng.close()
    print(json.dumps(rep, indent=2, default=str))
    return 0 if rep["ok"] else 1


def cmd_history(a: argparse.Namespace) -> int:
    eng = Engine.open(a.db)
    try:
        for b in eng.batches():
            s = b["stats"]
            print(f"{b['applied_at']}  {b['batch_id']}  changes={s['changes']}  net={s['net']}  {s['ms']} ms")
    finally:
        eng.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="deltaview", description="Incrementally maintained aggregate views over SQLite")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create a database from a spec, optionally loading CSVs")
    s.add_argument("db")
    s.add_argument("--spec", required=True)
    s.add_argument("--load", action="append", metavar="TABLE=CSV")
    s.add_argument("--strategy", choices=STRATEGIES, default="ivm")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("apply", help="apply JSONL change batches (one transaction each)")
    s.add_argument("db")
    s.add_argument("changes", nargs="+")
    s.add_argument("--batch-id", help="idempotency key (default: content digest)")
    s.set_defaults(fn=cmd_apply)

    s = sub.add_parser("show", help="print a view")
    s.add_argument("db")
    s.add_argument("view")
    s.add_argument("--format", choices=("table", "csv", "json"), default="table")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("verify", help="compare views with a full recompute; exit 1 on mismatch")
    s.add_argument("db")
    s.set_defaults(fn=cmd_verify)

    s = sub.add_parser("history", help="list applied batches")
    s.add_argument("db")
    s.set_defaults(fn=cmd_history)

    sub.add_parser("bench", help="run the benchmark (deltaview bench --help for its options)")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["bench"]:  # pass every remaining flag straight through to the benchmark
        from .bench import main as bench_main

        return bench_main(argv[1:])
    a = build_parser().parse_args(argv)
    if a.cmd == "apply" and a.batch_id and len(a.changes) > 1:
        print("error: --batch-id needs exactly one changes file", file=sys.stderr)
        return 2
    try:
        return a.fn(a)
    except (SpecError, ChangeError, EngineError, KeyError, FileNotFoundError) as e:
        msg = e.args[0] if isinstance(e, KeyError) and e.args else e
        print(f"error: {msg}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
