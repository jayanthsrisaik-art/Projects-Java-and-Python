"""Persist reconciliation results and build the cash waterfall."""
from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter
from pathlib import Path

from .match import Result

RESULT_SCHEMA = """
DROP TABLE IF EXISTS order_links;
DROP TABLE IF EXISTS deposit_links;
DROP TABLE IF EXISTS exceptions;
DROP TABLE IF EXISTS payout_status;
CREATE TABLE order_links (order_id TEXT PRIMARY KEY, txn_id TEXT NOT NULL, method TEXT NOT NULL);
CREATE TABLE deposit_links (payout_id TEXT PRIMARY KEY, line_id TEXT NOT NULL, method TEXT NOT NULL);
CREATE TABLE exceptions (type TEXT, key TEXT, detail TEXT, amount_cents INTEGER,
                         PRIMARY KEY (type, key));
CREATE TABLE payout_status (payout_id TEXT PRIMARY KEY, status TEXT NOT NULL);
"""


def save(conn: sqlite3.Connection, res: Result) -> None:
    with conn:
        conn.executescript(RESULT_SCHEMA)
        conn.executemany("INSERT INTO order_links VALUES (?,?,?)", res.order_links)
        conn.executemany("INSERT INTO deposit_links VALUES (?,?,?)", res.deposit_links)
        conn.executemany("INSERT INTO exceptions VALUES (?,?,?,?)", res.exceptions)
        conn.executemany("INSERT INTO payout_status VALUES (?,?)", sorted(res.payout_status.items()))


def waterfall(conn: sqlite3.Connection) -> dict:
    """Gross sales to cash in bank, with identities that must hold exactly."""
    q = lambda sql: conn.execute(sql).fetchone()[0] or 0  # noqa: E731
    w = {
        "gross_charges": q("SELECT SUM(amount_cents) FROM txns WHERE type='charge'"),
        "refunds": q("SELECT SUM(amount_cents) FROM txns WHERE type='refund'"),
        "disputes": q("SELECT SUM(amount_cents) FROM txns WHERE type='dispute'"),
        "fees": -q("SELECT SUM(fee_cents) FROM txns"),
        "net_activity": q("SELECT SUM(net_cents) FROM txns"),
        "net_in_payouts": q("SELECT SUM(net_cents) FROM txns WHERE payout_id IS NOT NULL"),
        "unpaid_balance": q("SELECT SUM(net_cents) FROM txns WHERE payout_id IS NULL"),
        "payout_adjustments_unexplained": q("""
            SELECT SUM(p.amount_cents - COALESCE(t.net, 0)) FROM payouts p LEFT JOIN
            (SELECT payout_id, SUM(net_cents) net FROM txns GROUP BY payout_id) t
            USING (payout_id)"""),
        "paid_out": q("SELECT SUM(amount_cents) FROM payouts"),
        "deposited_payouts": q("""SELECT SUM(p.amount_cents) FROM payouts p
            JOIN payout_status s USING (payout_id) WHERE s.status='deposited'"""),
        "in_transit": q("""SELECT SUM(p.amount_cents) FROM payouts p
            JOIN payout_status s USING (payout_id) WHERE s.status='in_transit'"""),
        "missing_or_ambiguous": q("""SELECT SUM(p.amount_cents) FROM payouts p
            JOIN payout_status s USING (payout_id) WHERE s.status IN ('missing','ambiguous')"""),
        "bank_credited_for_payouts": q("""SELECT SUM(amount_cents) FROM bank
            WHERE line_id IN (SELECT line_id FROM deposit_links)"""),
    }
    w["deposit_shortfall"] = w["bank_credited_for_payouts"] - w["deposited_payouts"]
    w["checks"] = {
        "activity_components": w["gross_charges"] + w["refunds"] + w["disputes"] + w["fees"]
        == w["net_activity"],
        "activity_split": w["net_in_payouts"] + w["unpaid_balance"] == w["net_activity"],
        "payouts_explained": w["net_in_payouts"] + w["payout_adjustments_unexplained"]
        == w["paid_out"],
        "payout_status_complete": w["deposited_payouts"] + w["in_transit"]
        + w["missing_or_ambiguous"] == w["paid_out"],
    }
    return w


def summary(conn: sqlite3.Connection, res: Result, counts: dict) -> dict:
    methods = Counter(m for _, _, m in res.deposit_links)
    return {
        "loaded": counts,
        "orders_linked": len(res.order_links),
        "order_link_methods": dict(sorted(Counter(m for _, _, m in res.order_links).items())),
        "payouts_by_status": dict(sorted(Counter(res.payout_status.values()).items())),
        "deposit_link_methods": dict(sorted(methods.items())),
        "exceptions_by_type": dict(sorted(Counter(e[0] for e in res.exceptions).items())),
        "waterfall_cents": waterfall(conn),
    }


def write_outputs(out: Path, summ: dict, res: Result) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summ, indent=2) + "\n")
    with (out / "exceptions.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["type", "key", "amount_cents", "detail"])
        for t, k, d, a in res.exceptions:
            w.writerow([t, k, a, d])
    with (out / "deposit_links.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["payout_id", "line_id", "method"])
        w.writerows(sorted(res.deposit_links))
