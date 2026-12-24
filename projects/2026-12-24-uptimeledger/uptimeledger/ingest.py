"""Load probe and maintenance CSVs into SQLite, quarantining bad rows.

Every accepted probe row lands in ``raw_probes``. ``probes`` is the
deduplicated view the interval engine reads: one row per
(service, region, ts). When duplicates disagree the failure wins
(pessimistic: a probe agent that saw an error at that instant is believed).
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from .config import Config
from .timeparse import TimestampError, parse_ts

OK_VALUES = {"1": 1, "true": 1, "up": 1, "ok": 1, "0": 0, "false": 0, "down": 0, "fail": 0}
PROBE_COLUMNS = ("ts", "service", "region", "ok")

SCHEMA = """
CREATE TABLE raw_probes (
    src_line INTEGER NOT NULL,
    service TEXT NOT NULL,
    region TEXT NOT NULL,
    ts INTEGER NOT NULL,
    ok INTEGER NOT NULL CHECK (ok IN (0, 1)),
    latency_ms REAL
);
CREATE TABLE quarantine (
    source TEXT NOT NULL,
    src_line INTEGER NOT NULL,
    reason TEXT NOT NULL,
    raw TEXT NOT NULL
);
CREATE TABLE maintenance (
    service TEXT NOT NULL,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER NOT NULL,
    CHECK (end_ts > start_ts)
);
CREATE TABLE probes (
    service TEXT NOT NULL,
    region TEXT NOT NULL,
    ts INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    copies INTEGER NOT NULL,
    conflicting INTEGER NOT NULL,
    PRIMARY KEY (service, region, ts)
) WITHOUT ROWID;
"""


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _quarantine(conn, source, line, reason, row) -> None:
    raw = ",".join("" if v is None else str(v) for v in row.values()) if isinstance(row, dict) else str(row)
    conn.execute("INSERT INTO quarantine VALUES (?,?,?,?)", (source, line, reason, raw))


def load_probes(conn: sqlite3.Connection, path: str | Path, cfg: Config) -> dict:
    accepted = rejected = 0
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in PROBE_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"probe file is missing columns: {missing}")
        batch = []
        for i, row in enumerate(reader, start=2):  # header is line 1
            reason = None
            service = (row.get("service") or "").strip()
            region = (row.get("region") or "").strip()
            ok = OK_VALUES.get((row.get("ok") or "").strip().lower())
            try:
                ts = parse_ts(row.get("ts") or "")
            except TimestampError as exc:
                reason = str(exc)
                ts = None
            if reason is None and service not in cfg.services:
                reason = f"unknown service {service!r}"
            elif reason is None and region not in cfg.services[service].regions:
                reason = f"unknown region {region!r} for service {service!r}"
            elif reason is None and ok is None:
                reason = f"invalid ok value {row.get('ok')!r}"
            latency = None
            if reason is None and (row.get("latency_ms") or "").strip():
                try:
                    latency = float(row["latency_ms"])
                except ValueError:
                    reason = f"invalid latency_ms {row['latency_ms']!r}"
            if reason:
                _quarantine(conn, "probes", i, reason, row)
                rejected += 1
                continue
            batch.append((i, service, region, ts, ok, latency))
            accepted += 1
        conn.executemany("INSERT INTO raw_probes VALUES (?,?,?,?,?,?)", batch)
    conn.execute(
        """
        INSERT INTO probes
        SELECT service, region, ts, MIN(ok), COUNT(*), MIN(ok) <> MAX(ok)
        FROM raw_probes GROUP BY service, region, ts
        """
    )
    dup_rows, conflicts = conn.execute(
        "SELECT COALESCE(SUM(copies - 1), 0), COALESCE(SUM(conflicting), 0) FROM probes"
    ).fetchone()
    return {
        "probe_rows_accepted": accepted,
        "probe_rows_quarantined": rejected,
        "duplicate_rows_collapsed": dup_rows,
        "conflicting_duplicate_instants": conflicts,
    }


def load_maintenance(conn: sqlite3.Connection, path: str | Path | None, cfg: Config) -> dict:
    accepted = rejected = 0
    if path is None:
        return {"maintenance_windows": 0, "maintenance_rows_quarantined": 0}
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for i, row in enumerate(csv.DictReader(fh), start=2):
            service = (row.get("service") or "").strip()
            try:
                s, e = parse_ts(row.get("start") or ""), parse_ts(row.get("end") or "")
            except TimestampError as exc:
                _quarantine(conn, "maintenance", i, str(exc), row)
                rejected += 1
                continue
            if service not in cfg.services:
                _quarantine(conn, "maintenance", i, f"unknown service {service!r}", row)
                rejected += 1
            elif e <= s:
                _quarantine(conn, "maintenance", i, "end is not after start", row)
                rejected += 1
            else:
                conn.execute("INSERT INTO maintenance VALUES (?,?,?)", (service, s, e))
                accepted += 1
    return {"maintenance_windows": accepted, "maintenance_rows_quarantined": rejected}
