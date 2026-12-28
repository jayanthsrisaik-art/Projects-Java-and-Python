"""End-to-end run: CSV -> SQLite (punches, shifts, exceptions, timesheets) -> CSV reports."""
from __future__ import annotations

import csv
import sqlite3
from dataclasses import asdict
from pathlib import Path

from . import ingest
from .core import CoreResult, process
from .model import Policy
from .timesheet import compute_pay, day_seconds, weekly
from .tz import to_local

OUTPUT_SCHEMA = """
DROP TABLE IF EXISTS shifts;
DROP TABLE IF EXISTS exceptions;
DROP TABLE IF EXISTS timesheet_daily;
DROP TABLE IF EXISTS timesheet_weekly;
CREATE TABLE shifts (shift_id TEXT PRIMARY KEY, employee_id TEXT, work_date TEXT, start_utc TEXT, end_utc TEXT,
    start_local TEXT, end_local TEXT, worked_seconds INTEGER, break_seconds INTEGER, segments INTEGER,
    warnings TEXT);
CREATE TABLE exceptions (employee_id TEXT, kind TEXT, local_time TEXT, utc TEXT, source TEXT, line INTEGER,
    detail TEXT);
CREATE TABLE timesheet_daily (employee_id TEXT, work_date TEXT, week_start TEXT, worked INTEGER,
    regular INTEGER, overtime INTEGER, doubletime INTEGER, PRIMARY KEY (employee_id, work_date));
CREATE TABLE timesheet_weekly (employee_id TEXT, week_start TEXT, days INTEGER, worked INTEGER, regular INTEGER,
    overtime INTEGER, doubletime INTEGER, exceptions INTEGER, blocking_warnings INTEGER,
    compliance_warnings INTEGER, needs_review INTEGER, PRIMARY KEY (employee_id, week_start));
"""


def _local(utc, tz_name) -> str:
    return to_local(utc, tz_name).strftime("%Y-%m-%d %H:%M:%S%z")


def hours(seconds: int) -> str:
    return f"{seconds / 3600:.2f}"


def build_reports(core: CoreResult, policy: Policy) -> dict[str, list[dict]]:
    day_pay = compute_pay(day_seconds(core.shifts, policy), policy)
    week_rows = weekly(day_pay, core, policy)
    shifts = [{
        "employee_id": s.employee_id, "shift_id": s.shift_id, "work_date": s.work_date.isoformat(),
        "start_utc": s.start.isoformat(), "end_utc": s.end.isoformat(),
        "start_local": _local(s.start, s.site_tz), "end_local": _local(s.end, s.site_tz),
        "worked_seconds": s.worked_seconds, "break_seconds": s.break_seconds, "segments": len(s.segments),
        "warnings": ";".join(s.warnings),
    } for s in sorted(core.shifts, key=lambda s: (s.employee_id, s.start))]
    exceptions = [{
        "employee_id": e.employee_id, "kind": e.kind,
        "local_time": _local(e.punch.utc, e.punch.punch.site_tz), "utc": e.punch.utc.isoformat(),
        "source": e.punch.punch.source, "line": e.punch.punch.line, "detail": e.detail,
    } for e in sorted(core.exceptions, key=lambda e: (e.employee_id, e.punch.utc, e.kind))]
    daily = [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in asdict(d).items()} for d in day_pay]
    week = [{**r, "week_start": r["week_start"].isoformat(), "needs_review": int(r["needs_review"])}
            for r in week_rows]
    return {"shifts": shifts, "exceptions": exceptions, "timesheet_daily": daily, "timesheet_weekly": week}


def write_db(conn: sqlite3.Connection, reports: dict[str, list[dict]]) -> None:
    """Replace all derived tables in one transaction, so a rerun never leaves a mix."""
    cols = {
        "shifts": ["shift_id", "employee_id", "work_date", "start_utc", "end_utc", "start_local", "end_local",
                   "worked_seconds", "break_seconds", "segments", "warnings"],
        "exceptions": ["employee_id", "kind", "local_time", "utc", "source", "line", "detail"],
        "timesheet_daily": ["employee_id", "work_date", "week_start", "worked", "regular", "overtime",
                            "doubletime"],
        "timesheet_weekly": ["employee_id", "week_start", "days", "worked", "regular", "overtime", "doubletime",
                             "exceptions", "blocking_warnings", "compliance_warnings", "needs_review"],
    }
    conn.execute("BEGIN")
    try:
        for stmt in OUTPUT_SCHEMA.strip().split(";"):
            if stmt.strip():
                conn.execute(stmt)
        for table, names in cols.items():
            conn.executemany(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                             [[r[n] for n in names] for r in reports[table]])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def write_csvs(out_dir: Path, reports: dict[str, list[dict]]) -> None:
    """Human-facing CSVs (durations in hours, 2 decimals)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    secs_cols = {"worked_seconds", "break_seconds", "worked", "regular", "overtime", "doubletime"}
    for name, rows in reports.items():
        path = out_dir / f"{name}.csv"
        if not rows:
            path.write_text("")
            continue
        header = [(c.replace("_seconds", "") + "_hours") if c in secs_cols else c for c in rows[0]]
        with path.open("w", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(header)
            for r in rows:
                w.writerow([hours(v) if k in secs_cols else v for k, v in r.items()])


def run(punch_csv: str | Path, db_path: str | Path, out_dir: str | Path | None, policy: Policy) -> dict:
    punches, rejects = ingest.parse_file(punch_csv)
    conn = ingest.connect(db_path)
    load_stats = ingest.load(conn, punches, rejects, batch=Path(punch_csv).name)
    core = process(ingest.read_punches(conn), policy)
    reports = build_reports(core, policy)
    write_db(conn, reports)
    conn.close()
    if out_dir is not None:
        write_csvs(Path(out_dir), reports)
        if rejects:
            with (Path(out_dir) / "rejects.csv").open("w", newline="") as fh:
                w = csv.writer(fh, lineterminator="\n")
                w.writerow(["line", "reason"])
                for r in rejects:
                    w.writerow([r.line, r.reason])
    weeks = reports["timesheet_weekly"]
    return {
        "load": load_stats,
        "core": core.stats,
        "weeks": len(weeks),
        "weeks_needing_review": sum(r["needs_review"] for r in weeks),
        "rejects": [{"line": r.line, "reason": r.reason} for r in rejects],
    }
