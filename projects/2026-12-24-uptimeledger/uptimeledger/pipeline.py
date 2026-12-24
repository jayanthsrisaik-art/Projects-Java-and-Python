"""End-to-end build: CSV inputs -> SQLite ledger -> CSV/JSON exports.

The build is a pure function of (inputs, config): it writes a fresh database
to ``<db>.tmp`` and atomically renames it over ``<db>``, so re-running is
idempotent and a crash never leaves a half-built ledger behind.
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from collections import defaultdict
from pathlib import Path

from . import intervals as iv
from .config import Config
from .ingest import create_schema, load_maintenance, load_probes
from .timeparse import day_of, fmt_ts, month_of

DERIVED_SCHEMA = """
CREATE TABLE region_intervals (service TEXT, region TEXT, start_ts INTEGER, end_ts INTEGER, state TEXT);
CREATE TABLE service_intervals (service TEXT, start_ts INTEGER, end_ts INTEGER, state TEXT);
CREATE TABLE daily_availability (
    service TEXT, day TEXT, up_s INTEGER, down_s INTEGER, unknown_s INTEGER,
    maintenance_s INTEGER, availability REAL, PRIMARY KEY (service, day));
CREATE TABLE incidents (
    service TEXT, incident_id TEXT, start_ts INTEGER, end_ts INTEGER, downtime_s INTEGER,
    span_s INTEGER, down_runs INTEGER, regions_affected TEXT);
CREATE TABLE monthly_sla (
    service TEXT, month TEXT, window_s INTEGER, eligible_s INTEGER, downtime_s INTEGER,
    availability REAL, target REAL, allowed_downtime_s REAL, budget_remaining_s REAL,
    breached INTEGER, PRIMARY KEY (service, month));
CREATE TABLE quality (key TEXT PRIMARY KEY, value TEXT);
"""


def availability(up: int, down: int, unknown: int, policy: str) -> float | None:
    bad = down + (unknown if policy == "down" else 0)
    denom = up + bad
    return None if denom == 0 else up / denom


def compute(conn: sqlite3.Connection, cfg: Config) -> dict:
    """Derive every output table from loaded probes/maintenance."""
    regions = iv.region_intervals(conn, cfg)
    maint_rows = conn.execute("SELECT service, start_ts, end_ts FROM maintenance").fetchall()
    maint: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for service, s, e in maint_rows:
        maint[service].append((s, e))

    timelines, all_incidents, daily = {}, [], {}
    for name, svc in sorted(cfg.services.items()):
        rivs = {r: regions.get((name, r), []) for r in svc.regions}
        tl = iv.service_timeline(rivs, svc, maint[name], cfg.start, cfg.end, cfg.min_down_s)
        timelines[name] = tl
        for n, inc in enumerate(iv.incidents(tl, cfg.incident_merge_s, rivs), start=1):
            inc = {"service": name, "incident_id": f"{name}-{n:03d}", **inc}
            all_incidents.append(inc)
        for day_start, s, e, st in iv.split_days(tl):
            key = (name, day_of(day_start))
            row = daily.setdefault(key, {iv.UP: 0, iv.DOWN: 0, iv.UNKNOWN: 0, iv.MAINT: 0})
            row[st] += e - s

    monthly: dict[tuple[str, str], dict] = {}
    for (name, day), c in sorted(daily.items()):
        m = monthly.setdefault((name, day[:7]), {iv.UP: 0, iv.DOWN: 0, iv.UNKNOWN: 0, iv.MAINT: 0})
        for k in m:
            m[k] += c[k]
    sla = []
    for (name, month), c in sorted(monthly.items()):
        target = cfg.services[name].target
        bad = c[iv.DOWN] + (c[iv.UNKNOWN] if cfg.unknown_policy == "down" else 0)
        eligible = c[iv.UP] + bad
        allowed = (1 - target) * eligible
        avail = availability(c[iv.UP], c[iv.DOWN], c[iv.UNKNOWN], cfg.unknown_policy)
        sla.append({
            "service": name, "month": month, "window_s": sum(c.values()), "eligible_s": eligible,
            "downtime_s": bad, "availability": avail, "target": target,
            "allowed_downtime_s": round(allowed, 3), "budget_remaining_s": round(allowed - bad, 3),
            "breached": int(avail is not None and avail < target),
        })
    return {"regions": regions, "timelines": timelines, "incidents": all_incidents,
            "daily": daily, "sla": sla}


def build(probes: str | Path, maintenance: str | Path | None, cfg: Config, db_path: str | Path) -> dict:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_name(db_path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        create_schema(conn)
        conn.executescript(DERIVED_SCHEMA)
        quality = load_probes(conn, probes, cfg)
        quality.update(load_maintenance(conn, maintenance, cfg))
        res = compute(conn, cfg)
        conn.executemany(
            "INSERT INTO region_intervals VALUES (?,?,?,?,?)",
            [(s, r, a, b, st) for (s, r), ivs in sorted(res["regions"].items()) for a, b, st in ivs],
        )
        conn.executemany(
            "INSERT INTO service_intervals VALUES (?,?,?,?)",
            [(n, a, b, st) for n, tl in res["timelines"].items() for a, b, st in tl],
        )
        conn.executemany(
            "INSERT INTO daily_availability VALUES (?,?,?,?,?,?,?)",
            [(n, d, c[iv.UP], c[iv.DOWN], c[iv.UNKNOWN], c[iv.MAINT],
              availability(c[iv.UP], c[iv.DOWN], c[iv.UNKNOWN], cfg.unknown_policy))
             for (n, d), c in sorted(res["daily"].items())],
        )
        conn.executemany(
            "INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?)",
            [(i["service"], i["incident_id"], i["start_ts"], i["end_ts"], i["downtime_s"],
              i["span_s"], i["down_runs"], ";".join(i["regions_affected"])) for i in res["incidents"]],
        )
        conn.executemany(
            "INSERT INTO monthly_sla VALUES (?,?,?,?,?,?,?,?,?,?)",
            [tuple(r.values()) for r in res["sla"]],
        )
        quality["incidents"] = len(res["incidents"])
        conn.executemany("INSERT INTO quality VALUES (?,?)", [(k, json.dumps(v)) for k, v in quality.items()])
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, db_path)
    return {"quality": quality, **res}


def _fmt_avail(a):
    return "" if a is None else f"{a:.6f}"


def export(db_path: str | Path, out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    written = []
    try:
        def write(name, header, rows):
            p = out / name
            with open(p, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, lineterminator="\n")
                w.writerow(header)
                w.writerows(rows)
            written.append(p)

        write("daily_availability.csv",
              ["service", "day", "up_s", "down_s", "unknown_s", "maintenance_s", "availability"],
              [(*r[:6], _fmt_avail(r[6])) for r in conn.execute(
                  "SELECT * FROM daily_availability ORDER BY service, day")])
        write("incidents.csv",
              ["incident_id", "service", "start", "end", "downtime_s", "span_s", "down_runs", "regions_affected"],
              [(r[1], r[0], fmt_ts(r[2]), fmt_ts(r[3]), *r[4:]) for r in conn.execute(
                  "SELECT * FROM incidents ORDER BY service, start_ts")])
        write("monthly_sla.csv",
              ["service", "month", "window_s", "eligible_s", "downtime_s", "availability", "target",
               "allowed_downtime_s", "budget_remaining_s", "breached"],
              [(*r[:5], _fmt_avail(r[5]), r[6], f"{r[7]:.3f}", f"{r[8]:.3f}", r[9]) for r in conn.execute(
                  "SELECT * FROM monthly_sla ORDER BY service, month")])
        write("service_intervals.csv", ["service", "start", "end", "duration_s", "state"],
              [(r[0], fmt_ts(r[1]), fmt_ts(r[2]), r[2] - r[1], r[3]) for r in conn.execute(
                  "SELECT * FROM service_intervals ORDER BY service, start_ts")])
        q = {k: json.loads(v) for k, v in conn.execute("SELECT key, value FROM quality ORDER BY key")}
        reasons = conn.execute(
            "SELECT source, reason, COUNT(*) FROM quarantine GROUP BY source, reason ORDER BY source, reason"
        ).fetchall()
        q["quarantine_reasons"] = [{"source": s, "reason": r, "rows": n} for s, r, n in reasons]
        p = out / "quality.json"
        p.write_text(json.dumps(q, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(p)
    finally:
        conn.close()
    return written


__all__ = ["build", "export", "compute", "availability", "month_of"]
