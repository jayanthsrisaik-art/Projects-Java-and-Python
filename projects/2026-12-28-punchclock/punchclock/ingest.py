"""CSV parsing, validation with line-numbered rejects, and idempotent SQLite loading."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .model import Punch
from .tz import is_valid_zone

REQUIRED = ("employee_id", "site_tz", "local_time")
OPTIONAL = ("utc_offset", "kind", "source")
KINDS = {"IN": "IN", "I": "IN", "OUT": "OUT", "O": "OUT", "": None, "?": None}
TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M")
OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


@dataclass
class Reject:
    line: int
    reason: str
    raw: dict


def parse_offset(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    if text.upper() in ("Z", "UTC"):
        return 0
    m = OFFSET_RE.match(text)
    if not m:
        raise ValueError(f"bad utc_offset {text!r}")
    sign = -1 if m.group(1) == "-" else 1
    hours, minutes = int(m.group(2)), int(m.group(3))
    if hours > 14 or minutes >= 60:
        raise ValueError(f"utc_offset out of range {text!r}")
    return sign * (hours * 3600 + minutes * 60)


def parse_time(text: str) -> datetime:
    text = text.strip()
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"bad local_time {text!r}")


def punch_key(employee_id: str, site_tz: str, local_time: datetime, offset: int | None, kind: str | None,
              source: str) -> str:
    raw = "|".join([employee_id, site_tz, local_time.isoformat(), str(offset), str(kind), source])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def parse_rows(text: str) -> tuple[list[Punch], list[Reject]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise ValueError(f"missing required columns: {', '.join(missing)}")
    punches: list[Punch] = []
    rejects: list[Reject] = []
    for i, row in enumerate(reader, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None}
        try:
            emp = row["employee_id"]
            if not emp:
                raise ValueError("empty employee_id")
            tz_name = row["site_tz"]
            if not is_valid_zone(tz_name):
                raise ValueError(f"unknown site_tz {tz_name!r}")
            local = parse_time(row["local_time"])
            offset = parse_offset(row.get("utc_offset", ""))
            kind_text = row.get("kind", "").upper()
            if kind_text not in KINDS:
                raise ValueError(f"bad kind {row.get('kind')!r}")
            kind = KINDS[kind_text]
            source = row.get("source", "") or "unknown"
        except ValueError as exc:
            rejects.append(Reject(i, str(exc), row))
            continue
        punches.append(Punch(punch_key(emp, tz_name, local, offset, kind, source), emp, tz_name, local, offset,
                             kind, source, i))
    return punches, rejects


def parse_file(path: str | Path) -> tuple[list[Punch], list[Reject]]:
    return parse_rows(Path(path).read_text(encoding="utf-8"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS punches (
    punch_key TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    site_tz TEXT NOT NULL,
    local_time TEXT NOT NULL,
    utc_offset_seconds INTEGER,
    kind TEXT CHECK (kind IN ('IN', 'OUT') OR kind IS NULL),
    source TEXT NOT NULL,
    line INTEGER NOT NULL,
    batch TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rejects (
    batch TEXT NOT NULL,
    line INTEGER NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (batch, line)
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), isolation_level=None)  # explicit BEGIN/COMMIT below
    conn.executescript(SCHEMA)
    return conn


def load(conn: sqlite3.Connection, punches: list[Punch], rejects: list[Reject], batch: str) -> dict:
    """Insert punches; rows already loaded (same key) are skipped, so reloading a file is a no-op."""
    conn.execute("BEGIN")
    try:
        before = conn.execute("SELECT COUNT(*) FROM punches").fetchone()[0]
        conn.executemany(
            "INSERT OR IGNORE INTO punches VALUES (?,?,?,?,?,?,?,?,?)",
            [(p.punch_key, p.employee_id, p.site_tz, p.local_time.isoformat(sep=" "), p.utc_offset_seconds,
              p.kind, p.source, p.line, batch) for p in punches],
        )
        conn.executemany("INSERT OR REPLACE INTO rejects VALUES (?,?,?)", [(batch, r.line, r.reason) for r in rejects])
        after = conn.execute("SELECT COUNT(*) FROM punches").fetchone()[0]
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"rows": len(punches) + len(rejects), "inserted": after - before,
            "already_loaded_or_exact_duplicate": len(punches) - (after - before), "rejected": len(rejects)}


def read_punches(conn: sqlite3.Connection) -> list[Punch]:
    rows = conn.execute(
        "SELECT punch_key, employee_id, site_tz, local_time, utc_offset_seconds, kind, source, line FROM punches"
    ).fetchall()
    return [Punch(k, e, tz, datetime.fromisoformat(t), off, kind, src, line)
            for k, e, tz, t, off, kind, src, line in rows]
