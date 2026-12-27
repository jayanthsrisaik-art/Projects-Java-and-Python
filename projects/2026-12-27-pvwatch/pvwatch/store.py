"""SQLite storage and idempotent, validating CSV ingestion."""
from __future__ import annotations

import csv
import datetime as dt
import io
import sqlite3
from collections import Counter, defaultdict

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
  site_id TEXT PRIMARY KEY, region TEXT NOT NULL, lat REAL NOT NULL,
  dc_kw REAL NOT NULL CHECK (dc_kw > 0), ac_kw REAL NOT NULL CHECK (ac_kw > 0),
  tilt_deg REAL NOT NULL, azimuth_deg REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS weather (
  region TEXT NOT NULL, ts TEXT NOT NULL, ghi_wm2 REAL NOT NULL, t_air_c REAL NOT NULL,
  PRIMARY KEY (region, ts)
);
CREATE TABLE IF NOT EXISTS telemetry (
  site_id TEXT NOT NULL REFERENCES sites(site_id), ts TEXT NOT NULL, ac_kwh REAL NOT NULL,
  PRIMARY KEY (site_id, ts)
);
CREATE TABLE IF NOT EXISTS quarantine (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, raw TEXT NOT NULL,
  reason TEXT NOT NULL, UNIQUE (source, raw, reason)
);
CREATE TABLE IF NOT EXISTS expected (
  site_id TEXT NOT NULL, ts TEXT NOT NULL, prior_kwh REAL NOT NULL, ml_kwh REAL NOT NULL,
  peer_kwh REAL, PRIMARY KEY (site_id, ts)
);
CREATE TABLE IF NOT EXISTS daily (
  site_id TEXT NOT NULL, date TEXT NOT NULL, method TEXT NOT NULL,
  actual_kwh REAL, expected_kwh REAL, coverage REAL, score REAL, valid INTEGER NOT NULL,
  PRIMARY KEY (site_id, date, method)
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, site_id TEXT NOT NULL, method TEXT NOT NULL,
  start_date TEXT NOT NULL, end_date TEXT, status TEXT NOT NULL, cause TEXT,
  min_score REAL, lost_kwh REAL, evidence TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

TS_FORMAT = "%Y-%m-%dT%H:%M"
NIGHT_TARE_KWH = 0.05  # small negative readings up to this are clamped to 0
VALUE_TOLERANCE = 0.0005


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def _parse_ts(text: str) -> str | None:
    try:
        t = dt.datetime.strptime(text.strip(), TS_FORMAT)
    except ValueError:
        return None
    if t.minute != 0:
        return None
    return t.strftime(TS_FORMAT)


def _read(src) -> list[list[str]]:
    if isinstance(src, str) and "\n" not in src:
        with open(src, newline="") as f:
            return list(csv.reader(f))
    return list(csv.reader(io.StringIO(src)))


def ingest_sites(conn: sqlite3.Connection, src) -> int:
    rows = _read(src)
    header = rows[0]
    n = 0
    with conn:
        for r in rows[1:]:
            rec = dict(zip(header, r))
            conn.execute(
                "INSERT INTO sites VALUES (?,?,?,?,?,?,?) ON CONFLICT(site_id) DO UPDATE SET "
                "region=excluded.region, lat=excluded.lat, dc_kw=excluded.dc_kw, ac_kw=excluded.ac_kw, "
                "tilt_deg=excluded.tilt_deg, azimuth_deg=excluded.azimuth_deg",
                (rec["site_id"], rec["region"], float(rec["lat"]), float(rec["dc_kw"]), float(rec["ac_kw"]),
                 float(rec["tilt_deg"]), float(rec["azimuth_deg"])),
            )
            n += 1
    return n


def ingest_weather(conn: sqlite3.Connection, src) -> dict:
    rows = _read(src)
    report = Counter()
    good = []
    for r in rows[1:]:
        raw = ",".join(r)
        ts = _parse_ts(r[1]) if len(r) == 4 else None
        try:
            ghi, ta = float(r[2]), float(r[3])
            ok = ts is not None and -50 <= ghi <= 1500 and -60 <= ta <= 70
        except (ValueError, IndexError):
            ok = False
        if not ok:
            conn.execute("INSERT OR IGNORE INTO quarantine(source, raw, reason) VALUES ('weather', ?, 'invalid')", (raw,))
            report["quarantined"] += 1
            continue
        good.append((r[0], ts, max(ghi, 0.0), ta))
    with conn:
        before = conn.total_changes
        conn.executemany("INSERT OR IGNORE INTO weather VALUES (?,?,?,?)", good)
        report["inserted"] = conn.total_changes - before
    report["rows"] = len(rows) - 1
    return dict(report)


def ingest_telemetry(conn: sqlite3.Connection, src, source: str = "telemetry") -> dict:
    """Validate and load hourly AC energy. Order-independent and idempotent:

    * identical duplicates collapse to one row;
    * conflicting values for the same (site, hour) in one batch are all
      quarantined (the hour becomes missing, which the detector treats as
      unknown rather than as zero production);
    * a value that disagrees with one already stored is quarantined
      (first committed batch wins).
    """
    rows = _read(src)
    sites = {r["site_id"]: r["ac_kw"] for r in conn.execute("SELECT site_id, ac_kw FROM sites")}
    report = Counter()
    bad: list[tuple[str, str]] = []
    by_key: dict[tuple[str, str], list[tuple[float, str]]] = defaultdict(list)
    for r in rows[1:]:
        raw = ",".join(r)
        report["rows"] += 1
        if len(r) != 3:
            bad.append((raw, "wrong_field_count"))
            continue
        sid, ts_text, val_text = r
        ts = _parse_ts(ts_text)
        if ts is None:
            bad.append((raw, "bad_timestamp"))
            continue
        if sid not in sites:
            bad.append((raw, "unknown_site"))
            continue
        try:
            val = float(val_text)
        except ValueError:
            bad.append((raw, "bad_value"))
            continue
        if val != val or val < -NIGHT_TARE_KWH:
            bad.append((raw, "bad_value"))
            continue
        if val > sites[sid] * 1.05:
            bad.append((raw, "exceeds_ac_rating"))
            continue
        if val < 0:
            report["night_tare_clamped"] += 1
            val = 0.0
        by_key[(sid, ts)].append((val, raw))

    good = []
    for key, vals in by_key.items():
        lo = min(v for v, _ in vals)
        hi = max(v for v, _ in vals)
        if hi - lo > VALUE_TOLERANCE:
            bad.extend((raw, "conflicting_duplicate") for _, raw in vals)
            continue
        report["duplicates_collapsed"] += len(vals) - 1
        good.append((key[0], key[1], vals[0][0]))

    with conn:
        existing = {}
        if good:
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS _in (site_id TEXT, ts TEXT, ac_kwh REAL)")
            conn.execute("DELETE FROM _in")
            conn.executemany("INSERT INTO _in VALUES (?,?,?)", good)
            for r in conn.execute(
                "SELECT i.site_id, i.ts, t.ac_kwh FROM _in i JOIN telemetry t USING (site_id, ts)"
            ):
                existing[(r[0], r[1])] = r[2]
        fresh = []
        for sid, ts, val in good:
            if (sid, ts) in existing:
                if abs(existing[(sid, ts)] - val) > VALUE_TOLERANCE:
                    bad.append((f"{sid},{ts},{val}", "conflicts_with_stored"))
                else:
                    report["already_loaded"] += 1
                continue
            fresh.append((sid, ts, val))
        conn.executemany("INSERT INTO telemetry VALUES (?,?,?)", fresh)
        report["inserted"] = len(fresh)
        for raw, reason in bad:
            conn.execute("INSERT OR IGNORE INTO quarantine(source, raw, reason) VALUES (?,?,?)", (source, raw, reason))
    reasons = Counter(reason for _, reason in bad)
    report["quarantined"] = sum(reasons.values())
    out = dict(report)
    out["quarantine_reasons"] = dict(sorted(reasons.items()))
    return out


def set_meta(conn, key: str, value: str) -> None:
    with conn:
        conn.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def get_meta(conn, key: str, default: str | None = None) -> str | None:
    r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default
