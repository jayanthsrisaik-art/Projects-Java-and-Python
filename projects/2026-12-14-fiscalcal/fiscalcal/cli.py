"""Command-line interface: python -m fiscalcal <command> ..."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from . import experiment, synth, warehouse
from .calendar import CalendarError, fiscal_day, load_config
from .dimension import build_rows, check_published, validate_rows, write_csv, year_table


def _date(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an ISO date: {s!r}") from exc


def _print_table(rows: list[dict], out=None) -> None:
    out = out or sys.stdout
    if not rows:
        print("(no rows)", file=out)
        return
    cols = list(rows[0])
    w = csv.DictWriter(out, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)


def cmd_years(a) -> int:
    _print_table(year_table(load_config(a.config), a.first, a.last))
    return 0


def cmd_lookup(a) -> int:
    cfg = load_config(a.config)
    out = []
    for d in a.dates:
        f = asdict(fiscal_day(cfg, d))
        out.append({k: (v.isoformat() if isinstance(v, date) else v) for k, v in f.items()})
    print(json.dumps(out, indent=2))
    return 0


def cmd_build_dim(a) -> int:
    cfg = load_config(a.config)
    rows = build_rows(cfg, a.start, a.end)
    problems = validate_rows(cfg, rows)
    if problems:
        print("dimension failed validation:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    write_csv(rows, a.out)
    print(f"wrote {len(rows)} rows ({a.start}..{a.end}) to {a.out}")
    return 0


def cmd_check(a) -> int:
    cfg = load_config(a.config)
    mismatches = check_published(cfg, a.published)
    if mismatches:
        print("MISMATCH", *mismatches, sep="\n  ")
        return 1
    with open(a.published, newline="", encoding="utf-8") as fh:
        n = sum(1 for _ in csv.DictReader(fh))
    print(f"OK: {n} fiscal years match {a.published}")
    return 0


def cmd_synth(a) -> int:
    data = synth.generate(a.start, a.end, n_stores=a.stores, seed=a.seed, noise=a.noise)
    synth.write(data, a.out_dir)
    print(f"wrote {len(data.stores)} stores and {len(data.sales)} sales rows to {a.out_dir}")
    return 0


def cmd_load(a) -> int:
    cfg = load_config(a.config)
    con = warehouse.connect(a.db)
    try:
        s = warehouse.load(con, cfg, a.stores, a.sales)
    except warehouse.LoadError as exc:
        print(f"load rejected, warehouse unchanged: {exc}", file=sys.stderr)
        return 1
    finally:
        con.close()
    print(f"loaded {s.stores} stores, {s.sales_rows} sales rows; dim_date {s.dim_start}..{s.dim_end}; "
          f"{s.windows} comparison windows")
    return 0


def cmd_comps(a) -> int:
    con = warehouse.connect(a.db)
    try:
        rows = warehouse.comps(con, a.method, all_stores=a.all_stores, year=a.year)
    finally:
        con.close()
    for r in rows:
        r["growth"] = None if r["growth"] is None else round(r["growth"], 6)
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8") as fh:
            _print_table(rows, fh)
        print(f"wrote {len(rows)} rows to {a.out}")
    else:
        _print_table(rows)
    return 0


def cmd_bench(a) -> int:
    cfg = load_config(a.config)
    seeds = list(range(a.seeds))
    rows, summary = experiment.run(cfg, seeds, n_stores=a.stores, start=a.start, end=a.end)
    meta = {"calendar": cfg.name, "seeds": seeds, "stores": a.stores,
            "start": a.start.isoformat(), "end": a.end.isoformat()}
    experiment.write_report(rows, summary, a.out_dir, meta)
    print((Path(a.out_dir) / "benchmark.md").read_text())
    return 0


def build_parser() -> argparse.ArgumentParser:
    default_cfg = str(Path(__file__).resolve().parent.parent / "configs" / "nrf_454.toml")
    p = argparse.ArgumentParser(prog="fiscalcal", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--config", default=default_cfg, help="calendar TOML (default: NRF 4-5-4)")
        sp.set_defaults(fn=fn)
        return sp

    sp = add("years", cmd_years, "list fiscal year boundaries and period lengths")
    sp.add_argument("first", type=int)
    sp.add_argument("last", type=int)

    sp = add("lookup", cmd_lookup, "fiscal attributes of one or more dates")
    sp.add_argument("dates", type=_date, nargs="+")

    sp = add("build-dim", cmd_build_dim, "write a validated date dimension CSV")
    sp.add_argument("--start", type=_date, required=True)
    sp.add_argument("--end", type=_date, required=True)
    sp.add_argument("--out", required=True)

    sp = add("check", cmd_check, "compare year boundaries with a published calendar CSV")
    sp.add_argument("published")

    sp = add("synth", cmd_synth, "generate synthetic chain sales")
    sp.add_argument("--out-dir", required=True)
    sp.add_argument("--start", type=_date, default=date(2021, 1, 31))
    sp.add_argument("--end", type=_date, default=date(2026, 1, 31))
    sp.add_argument("--stores", type=int, default=12)
    sp.add_argument("--seed", type=int, default=0)
    sp.add_argument("--noise", type=float, default=0.05)

    sp = add("load", cmd_load, "validate and load stores/sales into a SQLite warehouse")
    sp.add_argument("--db", required=True)
    sp.add_argument("--stores", required=True)
    sp.add_argument("--sales", required=True)

    sp = add("comps", cmd_comps, "comparable-sales growth per window")
    sp.add_argument("--db", required=True)
    sp.add_argument("--method", choices=warehouse.METHODS, default="fiscal_restated")
    sp.add_argument("--all-stores", action="store_true", help="ignore the comp-store rule")
    sp.add_argument("--year", type=int)
    sp.add_argument("--out")

    sp = add("bench", cmd_bench, "measure comp error of each convention on synthetic data")
    sp.add_argument("--seeds", type=int, default=5)
    sp.add_argument("--stores", type=int, default=20)
    sp.add_argument("--start", type=_date, default=date(2015, 2, 1))
    sp.add_argument("--end", type=_date, default=date(2026, 1, 31))
    sp.add_argument("--out-dir", default="reports")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (CalendarError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
