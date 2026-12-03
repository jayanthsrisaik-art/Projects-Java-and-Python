"""Validated CSV -> SQLite staging. Bad rows go to ``rejects`` with a line number."""
from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE orders (
  order_id TEXT PRIMARY KEY, customer_email TEXT NOT NULL,
  amount_cents INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE txns (
  txn_id TEXT PRIMARY KEY, type TEXT NOT NULL, reference TEXT, customer_email TEXT,
  amount_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL, net_cents INTEGER NOT NULL,
  created_at TEXT NOT NULL, available_on TEXT NOT NULL, payout_id TEXT);
CREATE TABLE payouts (
  payout_id TEXT PRIMARY KEY, amount_cents INTEGER NOT NULL,
  created_on TEXT NOT NULL, arrival_date TEXT NOT NULL);
CREATE TABLE bank (
  line_id TEXT PRIMARY KEY, posted_on TEXT NOT NULL,
  amount_cents INTEGER NOT NULL, description TEXT NOT NULL);
CREATE TABLE rejects (file TEXT, line INTEGER, reason TEXT, raw TEXT);
"""

TXN_TYPES = {"charge", "refund", "dispute", "adjustment"}


def _int(v: str) -> int:
    if not re.fullmatch(r"-?\d+", v.strip()):
        raise ValueError(f"not an integer amount in cents: {v!r}")
    return int(v)


def _date(v: str) -> str:
    return date.fromisoformat(v.strip()).isoformat()


def _dt(v: str) -> str:
    return datetime.fromisoformat(v.strip()).isoformat(timespec="seconds")


def _orders(r):
    if not r["order_id"].strip():
        raise ValueError("empty order_id")
    return (r["order_id"].strip(), r["customer_email"].strip().lower(),
            _int(r["amount_cents"]), _dt(r["created_at"]))


def _txns(r):
    t = r["type"].strip()
    if t not in TXN_TYPES:
        raise ValueError(f"unknown txn type {t!r}")
    amount, fee, net = _int(r["amount_cents"]), _int(r["fee_cents"]), _int(r["net_cents"])
    if amount - fee != net:
        raise ValueError(f"net {net} != amount {amount} - fee {fee}")
    return (r["txn_id"].strip(), t, r["reference"].strip(), r["customer_email"].strip().lower(),
            amount, fee, net, _dt(r["created_at"]), _date(r["available_on"]),
            r["payout_id"].strip() or None)


def _payouts(r):
    return (r["payout_id"].strip(), _int(r["amount_cents"]), _date(r["created_on"]),
            _date(r["arrival_date"]))


def _bank(r):
    return (r["line_id"].strip(), _date(r["posted_on"]), _int(r["amount_cents"]),
            " ".join(r["description"].split()))


FILES = [
    ("orders.csv", "orders", _orders, 4),
    ("processor_txns.csv", "txns", _txns, 10),
    ("payouts.csv", "payouts", _payouts, 4),
    ("bank_statement.csv", "bank", _bank, 4),
]


def load(data_dir: Path, conn: sqlite3.Connection) -> dict:
    """Rebuild staging tables from the CSVs in one transaction. Returns row counts."""
    counts = {}
    with conn:
        for table in ("orders", "txns", "payouts", "bank", "rejects"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.executescript(SCHEMA)
        for fname, table, parse, ncols in FILES:
            ok = 0
            with (data_dir / fname).open(newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                seen = set()
                for row in reader:
                    line = reader.line_num
                    try:
                        if None in row or any(v is None for v in row.values()):
                            raise ValueError("wrong number of columns")
                        vals = parse(row)
                        if vals[0] in seen:
                            raise ValueError(f"duplicate key {vals[0]}")
                        seen.add(vals[0])
                    except (ValueError, KeyError) as e:
                        conn.execute("INSERT INTO rejects VALUES (?,?,?,?)",
                                     (fname, line, str(e), repr(row)))
                        continue
                    conn.execute(f"INSERT INTO {table} VALUES ({','.join('?' * ncols)})", vals)
                    ok += 1
            counts[table] = ok
        counts["rejects"] = conn.execute("SELECT COUNT(*) FROM rejects").fetchone()[0]
    return counts
