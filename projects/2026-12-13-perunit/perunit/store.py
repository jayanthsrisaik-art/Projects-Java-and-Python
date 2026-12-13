"""SQLite pipeline: validated, idempotent ingest of listing CSVs, parse results, comparisons.

Tables
  listings  one row per (store, sku, observed_at); re-ingesting the same file is a no-op
  rejects   rows that failed validation, with file, line and reason
  parsed    the model's reading of each listing, stamped with the model fingerprint
"""
from __future__ import annotations

import csv
import io
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .model import RoleModel

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    store TEXT NOT NULL,
    sku TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    title TEXT NOT NULL,
    price REAL NOT NULL CHECK (price > 0),
    grp TEXT NOT NULL,
    PRIMARY KEY (store, sku, observed_at)
);
CREATE TABLE IF NOT EXISTS rejects (
    source TEXT NOT NULL,
    line INTEGER NOT NULL,
    reason TEXT NOT NULL,
    raw TEXT NOT NULL,
    PRIMARY KEY (source, line)
);
CREATE TABLE IF NOT EXISTS parsed (
    store TEXT NOT NULL,
    sku TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    model TEXT NOT NULL,
    dim TEXT,
    total REAL,
    unit_price REAL,
    basis TEXT,
    confidence REAL NOT NULL,
    needs_review INTEGER NOT NULL,
    PRIMARY KEY (store, sku, observed_at),
    FOREIGN KEY (store, sku, observed_at) REFERENCES listings(store, sku, observed_at)
);
"""

REQUIRED = ("store", "sku", "observed_at", "title", "price", "group")


@dataclass
class IngestReport:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    parsed: int = 0

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def connect(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


def validate(row: dict) -> tuple[dict | None, str | None]:
    missing = [k for k in REQUIRED if not (row.get(k) or "").strip()]
    if missing:
        return None, f"missing {', '.join(missing)}"
    try:
        price = float(row["price"])
    except ValueError:
        return None, f"price is not a number: {row['price']!r}"
    if not math.isfinite(price) or price <= 0:
        return None, f"price must be positive: {row['price']!r}"
    title = " ".join(row["title"].split())
    if len(title) > 300:
        return None, "title longer than 300 characters"
    return {"store": row["store"].strip(), "sku": row["sku"].strip(), "observed_at": row["observed_at"].strip(),
            "title": title, "price": round(price, 2), "grp": row["group"].strip()}, None


def ingest_rows(con: sqlite3.Connection, rows: list[dict], source: str, model: RoleModel) -> IngestReport:
    """Upsert rows and (re)parse every listing whose parse is missing, stale or out of date."""
    rep = IngestReport()
    with con:  # one transaction: a crash leaves the database as it was
        for line, raw in enumerate(rows, start=2):  # line 1 is the CSV header
            row, err = validate(raw)
            if err:
                con.execute("INSERT OR REPLACE INTO rejects VALUES (?, ?, ?, ?)",
                            (source, line, err, repr({k: raw.get(k) for k in REQUIRED})))
                rep.rejected += 1
                continue
            key = (row["store"], row["sku"], row["observed_at"])
            old = con.execute("SELECT title, price, grp FROM listings WHERE store=? AND sku=? AND observed_at=?", key).fetchone()
            if old is None:
                con.execute("INSERT INTO listings VALUES (:store, :sku, :observed_at, :title, :price, :grp)", row)
                rep.inserted += 1
            elif (old["title"], old["price"], old["grp"]) != (row["title"], row["price"], row["grp"]):
                con.execute("UPDATE listings SET title=:title, price=:price, grp=:grp "
                            "WHERE store=:store AND sku=:sku AND observed_at=:observed_at", row)
                con.execute("DELETE FROM parsed WHERE store=? AND sku=? AND observed_at=?", key)
                rep.updated += 1
            else:
                rep.unchanged += 1
        rep.parsed = reparse(con, model)
    return rep


def ingest_csv(con: sqlite3.Connection, path: Path, model: RoleModel) -> IngestReport:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return ingest_csv_text(con, f.read(), path.name, model)


def ingest_csv_text(con: sqlite3.Connection, text: str, source: str, model: RoleModel) -> IngestReport:
    reader = csv.DictReader(io.StringIO(text))
    missing = [k for k in REQUIRED if k not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"{source}: missing columns {missing}")
    return ingest_rows(con, list(reader), source, model)


def reparse(con: sqlite3.Connection, model: RoleModel) -> int:
    """Parse listings with no parse or a parse from a different model version."""
    fp = model.fingerprint()
    todo = con.execute(
        "SELECT l.store, l.sku, l.observed_at, l.title, l.price FROM listings l "
        "LEFT JOIN parsed p USING (store, sku, observed_at) WHERE p.model IS NULL OR p.model <> ?", (fp,)
    ).fetchall()
    for r in todo:
        p = model.parse(r["title"])
        up, basis = p.quantity.unit_price(r["price"]) if p.quantity else (None, None)
        review = p.quantity is None or p.confidence < model.threshold
        con.execute(
            "INSERT OR REPLACE INTO parsed VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (r["store"], r["sku"], r["observed_at"], fp, p.quantity.dim if p.quantity else None,
             p.quantity.total if p.quantity else None, up, basis, p.confidence, int(review)),
        )
    return len(todo)


COMPARE_SQL = """
WITH latest AS (          -- most recent observation per store/sku
    SELECT l.*, ROW_NUMBER() OVER (PARTITION BY store, sku ORDER BY observed_at DESC) AS rn
    FROM listings l WHERE grp = :grp
),
cur AS (
    SELECT l.store, l.sku, l.observed_at, l.title, l.price, p.dim, p.total, p.unit_price, p.basis,
           p.confidence, p.needs_review
    FROM latest l JOIN parsed p USING (store, sku, observed_at) WHERE l.rn = 1
),
main_dim AS (             -- the dimension most trusted listings in the group are sold by
    SELECT dim FROM cur WHERE needs_review = 0 AND dim IS NOT NULL
    GROUP BY dim ORDER BY COUNT(*) DESC, dim LIMIT 1
),
flagged AS (
    SELECT cur.*,
           CASE WHEN cur.needs_review = 1 THEN 'needs review'
                WHEN cur.dim IS NOT (SELECT dim FROM main_dim)
                    THEN 'sold by ' || COALESCE(cur.dim, 'unknown') || ', not comparable'
           END AS excluded_reason
    FROM cur
)
SELECT flagged.*,
       CASE WHEN excluded_reason IS NULL
            THEN RANK() OVER (PARTITION BY excluded_reason IS NULL ORDER BY unit_price) END AS rank
FROM flagged
ORDER BY rank IS NULL, rank, store, sku
"""


def compare(con: sqlite3.Connection, group: str) -> dict:
    rows = [dict(r) for r in con.execute(COMPARE_SQL, {"grp": group}).fetchall()]
    for r in rows:
        for k, nd in (("unit_price", 4), ("total", 2), ("confidence", 4)):
            if r[k] is not None:
                r[k] = round(r[k], nd)
    ranked = [r for r in rows if r["rank"] is not None]
    return {
        "group": group,
        "dimension": ranked[0]["dim"] if ranked else None,
        "basis": ranked[0]["basis"] if ranked else None,
        "ranked": [{k: r[k] for k in ("rank", "store", "sku", "title", "price", "unit_price", "total", "confidence")} for r in ranked],
        "excluded": [{k: r[k] for k in ("store", "sku", "title", "price", "dim", "confidence", "excluded_reason")}
                     for r in rows if r["rank"] is None],
    }


def review_queue(con: sqlite3.Connection, limit: int = 100) -> list[dict]:
    q = ("SELECT l.store, l.sku, l.observed_at, l.title, l.price, p.dim, p.total, p.confidence "
         "FROM parsed p JOIN listings l USING (store, sku, observed_at) WHERE p.needs_review = 1 "
         "ORDER BY p.confidence LIMIT ?")
    out = [dict(r) for r in con.execute(q, (limit,)).fetchall()]
    for r in out:
        r["total"] = round(r["total"], 2) if r["total"] is not None else None
        r["confidence"] = round(r["confidence"], 4)
    return out
