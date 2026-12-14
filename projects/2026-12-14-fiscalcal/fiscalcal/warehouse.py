"""SQLite warehouse: validated loads of sales/stores, dim_date, and comp queries."""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .calendar import CalendarConfig, fiscal_year_of
from .dimension import COLUMNS, build_rows, validate_rows

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
METHODS = ("calendar_month", "fiscal_unrestated", "fiscal_restated",
           "fiscal_year_unrestated", "fiscal_year_restated")


class LoadError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        shown = "\n  ".join(problems[:20])
        more = f"\n  ... and {len(problems) - 20} more" if len(problems) > 20 else ""
        super().__init__(f"{len(problems)} problem(s):\n  {shown}{more}")


@dataclass
class LoadSummary:
    stores: int
    sales_rows: int
    dim_start: str
    dim_end: str
    windows: int


def _parse_date(value: str, where: str, problems: list[str]) -> date | None:
    try:
        return date.fromisoformat(value.strip())
    except (ValueError, AttributeError):
        problems.append(f"{where}: bad date {value!r}")
        return None


def read_stores(path: str | Path) -> list[tuple[str, str, str | None]]:
    problems, out, seen = [], [], set()
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = {"store_id", "open_date", "close_date"} - set(reader.fieldnames or [])
        if missing:
            raise LoadError([f"{path}: missing columns {sorted(missing)}"])
        for n, r in enumerate(reader, start=2):
            where = f"{Path(path).name}:{n}"
            sid = (r["store_id"] or "").strip()
            if not sid:
                problems.append(f"{where}: empty store_id")
                continue
            if sid in seen:
                problems.append(f"{where}: duplicate store_id {sid}")
                continue
            seen.add(sid)
            o = _parse_date(r["open_date"], where, problems)
            c = None
            if (r["close_date"] or "").strip():
                c = _parse_date(r["close_date"], where, problems)
                if o and c and c <= o:
                    problems.append(f"{where}: close_date {c} is not after open_date {o}")
            if o:
                out.append((sid, o.isoformat(), c.isoformat() if c else None))
    if problems:
        raise LoadError(problems)
    return out


def read_sales(path: str | Path, stores: dict[str, tuple[str, str | None]]) -> list[tuple[str, str, float]]:
    problems, out, seen = [], [], set()
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = {"store_id", "date", "sales"} - set(reader.fieldnames or [])
        if missing:
            raise LoadError([f"{path}: missing columns {sorted(missing)}"])
        for n, r in enumerate(reader, start=2):
            where = f"{Path(path).name}:{n}"
            sid = (r["store_id"] or "").strip()
            d = _parse_date(r["date"], where, problems)
            try:
                v = float(r["sales"])
                if not v >= 0:  # also rejects NaN
                    raise ValueError
            except (TypeError, ValueError):
                problems.append(f"{where}: sales must be a non-negative number, got {r['sales']!r}")
                continue
            if d is None:
                continue
            if sid not in stores:
                problems.append(f"{where}: unknown store_id {sid!r}")
                continue
            open_d, close_d = stores[sid]
            iso = d.isoformat()
            if iso < open_d or (close_d and iso >= close_d):
                problems.append(f"{where}: {sid} has sales on {iso} outside its open dates")
                continue
            if (sid, iso) in seen:
                problems.append(f"{where}: duplicate row for {sid} on {iso}")
                continue
            seen.add((sid, iso))
            out.append((sid, iso, v))
    if problems:
        raise LoadError(problems)
    if not out:
        raise LoadError([f"{path}: no sales rows"])
    return out


def connect(db_path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def load(con: sqlite3.Connection, cfg: CalendarConfig, stores_csv: str | Path,
         sales_csv: str | Path) -> LoadSummary:
    """Validate inputs, then replace the warehouse contents in one transaction.

    The date dimension covers whole fiscal years around the sales, plus one
    prior year, so every comp window can be resolved. Re-running with the same
    inputs produces the same database (idempotent full refresh).
    """
    stores = read_stores(stores_csv)
    sales = read_sales(sales_csv, {s[0]: (s[1], s[2]) for s in stores})
    first = min(r[1] for r in sales)
    last = max(r[1] for r in sales)
    dim_start = fiscal_year_of(cfg, date.fromisoformat(first) - timedelta(days=371)).start
    dim_end = fiscal_year_of(cfg, date.fromisoformat(last)).end
    rows = build_rows(cfg, dim_start, dim_end)
    problems = validate_rows(cfg, rows)
    if problems:
        raise LoadError(["dim_date failed validation: " + p for p in problems])

    schema = (SQL_DIR / "schema.sql").read_text()
    windows = (SQL_DIR / "windows.sql").read_text()
    con.executescript(schema)  # idempotent DDL
    with con:  # one transaction for the data: all or nothing
        con.execute("DELETE FROM fact_sales")
        con.execute("DELETE FROM dim_store")
        con.execute("DELETE FROM dim_date")
        con.execute("DELETE FROM load_meta")
        con.executemany(
            f"INSERT INTO dim_date ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
            ([r[c] for c in COLUMNS] for r in rows))
        con.executemany("INSERT INTO dim_store VALUES (?, ?, ?)", stores)
        con.executemany("INSERT INTO fact_sales VALUES (?, ?, ?)", sales)
        for k, v in {"calendar": cfg.name, "pattern": "-".join(map(str, cfg.pattern)),
                     "sales_first": first, "sales_last": last}.items():
            con.execute("INSERT INTO load_meta VALUES (?, ?)", (k, v))
        for stmt in _split_sql(windows):
            con.execute(stmt)
    n_windows = con.execute("SELECT COUNT(*) FROM comp_window").fetchone()[0]
    return LoadSummary(len(stores), len(sales), dim_start.isoformat(), dim_end.isoformat(), n_windows)


def _split_sql(script: str) -> list[str]:
    lines = [ln for ln in script.splitlines() if not ln.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def comps(con: sqlite3.Connection, method: str, all_stores: bool = False,
          year: int | None = None) -> list[dict]:
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    sql = (SQL_DIR / "comps.sql").read_text()
    rows = [dict(r) for r in con.execute(sql, {"method": method, "all_stores": int(all_stores)})]
    if year is not None:
        rows = [r for r in rows if r["year"] == year]
    return rows
