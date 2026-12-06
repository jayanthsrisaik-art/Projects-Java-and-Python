"""SQLite pipeline: idempotent ingest -> salary parsing -> repost clustering -> one row per job.

`ingest` is safe to re-run on the same file (no duplicates; changed postings are updated).
`build` recomputes the derived tables from `postings` inside one transaction, so readers
never see half a build.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path

from .dedupe import cluster_postings, norm_company, norm_title, strip_boilerplate
from .salary_parse import parse_salary

SCHEMA = """
CREATE TABLE IF NOT EXISTS postings (
    posting_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    posted_date TEXT NOT NULL,
    company TEXT NOT NULL,
    company_size TEXT,
    title TEXT NOT NULL,
    location TEXT NOT NULL,
    country TEXT NOT NULL,
    description TEXT NOT NULL,
    salary_text TEXT,
    content_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS salary_parsed (
    posting_id TEXT PRIMARY KEY REFERENCES postings(posting_id),
    status TEXT NOT NULL, kind TEXT, min REAL, max REAL, currency TEXT, period TEXT,
    annual_usd_min REAL, annual_usd_max REAL, annual_usd_mid REAL,
    confidence REAL NOT NULL, notes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_postings (
    posting_id TEXT PRIMARY KEY REFERENCES postings(posting_id),
    job_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    rep_posting_id TEXT NOT NULL,
    company TEXT NOT NULL,
    company_norm TEXT NOT NULL,
    company_size TEXT,
    title TEXT NOT NULL,
    title_norm TEXT NOT NULL,
    location TEXT NOT NULL,
    country TEXT NOT NULL,
    description TEXT NOT NULL,
    n_postings INTEGER NOT NULL,
    salary_kind TEXT,
    annual_usd_min REAL, annual_usd_max REAL, annual_usd_mid REAL,
    salary_posting_id TEXT,
    salary_conflict INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_job_postings_job ON job_postings(job_id);
"""

FIELDS = ["posting_id", "source", "posted_date", "company", "company_size", "title", "location",
          "country", "description", "salary_text"]
MIN_CONFIDENCE = 0.6
CONFLICT_TOLERANCE = 0.10


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _hash(rec: dict) -> str:
    payload = json.dumps([rec.get(f) for f in FIELDS], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate(rec: dict) -> list[str]:
    errs = [f"missing {f}" for f in FIELDS if f not in ("salary_text", "company_size") and not rec.get(f)]
    if rec.get("country") and len(rec["country"]) != 2:
        errs.append("country must be ISO-2")
    return errs


def ingest_records(conn: sqlite3.Connection, records) -> dict:
    stats = Counter()
    with conn:
        for rec in records:
            errs = validate(rec)
            if errs:
                stats["rejected"] += 1
                continue
            h = _hash(rec)
            row = conn.execute("SELECT content_hash FROM postings WHERE posting_id=?", (rec["posting_id"],)).fetchone()
            if row is None:
                stats["inserted"] += 1
            elif row["content_hash"] == h:
                stats["unchanged"] += 1
                continue
            else:
                stats["updated"] += 1
            conn.execute(
                f"INSERT OR REPLACE INTO postings ({','.join(FIELDS)}, content_hash) VALUES ({','.join('?' * (len(FIELDS) + 1))})",
                [rec.get(f) for f in FIELDS] + [h],
            )
    return dict(stats)


def ingest_jsonl(conn: sqlite3.Connection, path: str | Path) -> dict:
    def gen():
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)

    return ingest_records(conn, gen())


def _resolve_salary(parsed: list[dict]) -> dict:
    """Pick one salary for a job from its postings' parsed salaries."""
    usable = [p for p in parsed if p["status"] == "parsed" and p["confidence"] >= MIN_CONFIDENCE]
    if not usable:
        return {"salary_kind": None}
    point = [p for p in usable if p["kind"] in ("range", "single")]
    pool = point or usable
    pool.sort(key=lambda p: (p["source"] != "careers", -p["confidence"], p["posting_id"]))
    best = pool[0]
    conflict = 0
    if point:
        mids = [p["annual_usd_mid"] for p in point]
        if max(abs(m / best["annual_usd_mid"] - 1) for m in mids) > CONFLICT_TOLERANCE:
            conflict = 1
    return {
        "salary_kind": best["kind"],
        "annual_usd_min": best["annual_usd_min"],
        "annual_usd_max": best["annual_usd_max"],
        "annual_usd_mid": best["annual_usd_mid"],
        "salary_posting_id": best["posting_id"],
        "salary_conflict": conflict,
    }


def build(conn: sqlite3.Connection, threshold: float = 0.8) -> dict:
    postings = [dict(r) for r in conn.execute("SELECT * FROM postings ORDER BY posting_id")]
    parsed = {}
    for p in postings:
        r = parse_salary(p["salary_text"], p["country"]).to_dict()
        r["notes"] = json.dumps(r["notes"])
        r["posting_id"], r["source"] = p["posting_id"], p["source"]
        parsed[p["posting_id"]] = r
    clusters = cluster_postings(postings, threshold=threshold)
    members: dict[str, list[dict]] = {}
    for p in postings:
        members.setdefault(clusters[p["posting_id"]], []).append(p)

    with conn:
        conn.execute("DELETE FROM salary_parsed")
        conn.execute("DELETE FROM job_postings")
        conn.execute("DELETE FROM jobs")
        conn.executemany(
            "INSERT INTO salary_parsed VALUES (:posting_id,:status,:kind,:min,:max,:currency,:period,"
            ":annual_usd_min,:annual_usd_max,:annual_usd_mid,:confidence,:notes)",
            list(parsed.values()),
        )
        for rep_id, ps in members.items():
            job_id = "job-" + rep_id
            conn.executemany("INSERT INTO job_postings VALUES (?,?)", [(p["posting_id"], job_id) for p in ps])
            rep = sorted(ps, key=lambda p: (p["source"] != "careers", -len(p["description"]), p["posting_id"]))[0]
            sal = _resolve_salary([parsed[p["posting_id"]] for p in ps])
            conn.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, rep["posting_id"], rep["company"], norm_company(rep["company"]), rep["company_size"],
                 rep["title"], norm_title(rep["title"]), rep["location"], rep["country"],
                 strip_boilerplate(rep["description"]), len(ps), sal["salary_kind"],
                 sal.get("annual_usd_min"), sal.get("annual_usd_max"), sal.get("annual_usd_mid"),
                 sal.get("salary_posting_id"), sal.get("salary_conflict", 0)),
            )
    stats = Counter(p["status"] for p in parsed.values())
    return {"postings": len(postings), "jobs": len(members), **{f"salary_{k}": v for k, v in stats.items()},
            "jobs_with_salary": conn.execute("SELECT COUNT(*) FROM jobs WHERE salary_kind IS NOT NULL").fetchone()[0],
            "salary_conflicts": conn.execute("SELECT COUNT(*) FROM jobs WHERE salary_conflict=1").fetchone()[0]}


def job_detail(conn: sqlite3.Connection, job_id: str) -> dict | None:
    job = conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    if job is None:
        return None
    rows = conn.execute(
        "SELECT p.posting_id, p.source, p.posted_date, p.title, p.salary_text, s.status, s.kind, s.currency,"
        " s.period, s.annual_usd_mid, s.confidence FROM job_postings jp JOIN postings p USING(posting_id)"
        " JOIN salary_parsed s USING(posting_id) WHERE jp.job_id=? ORDER BY p.posted_date, p.posting_id",
        (job_id,),
    ).fetchall()
    out = dict(job)
    out["postings"] = [dict(r) for r in rows]
    return out
