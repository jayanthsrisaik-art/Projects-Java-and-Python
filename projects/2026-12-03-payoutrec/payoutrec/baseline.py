"""Spreadsheet-style baseline: exact-key lookups and same-day exact-amount matching.

This is what a VLOOKUP reconciliation does: order id looked up verbatim in the
charge reference, first hit wins; each payout takes the first bank credit with
the same amount posted on the expected arrival date, whatever its description.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date

from .bizdays import Calendar
from .match import Result, check_payout_totals


def reconcile_baseline(conn: sqlite3.Connection, cfg: dict, cal: Calendar | None = None) -> Result:
    cal = cal or Calendar()
    res = Result()
    proc = re.compile(cfg.get("processor_pattern", r"\bSTRIPE\b"), re.IGNORECASE)
    first_charge = {}
    for txn_id, ref, amount in conn.execute(
            "SELECT txn_id, reference, amount_cents FROM txns WHERE type='charge' "
            "ORDER BY created_at, txn_id"):
        first_charge.setdefault(ref, (txn_id, amount))
    order_ids = set()
    for oid, oamt in conn.execute("SELECT order_id, amount_cents FROM orders ORDER BY order_id"):
        order_ids.add(oid)
        hit = first_charge.get(oid)
        if hit is None:
            res.exc("order_without_charge", oid, "lookup failed", oamt)
            continue
        res.order_links.append((oid, hit[0], "exact_lookup"))
        if hit[1] != oamt:
            res.exc("amount_mismatch", oid, "amount differs", hit[1] - oamt)
    for txn_id, ref, amount in conn.execute(
            "SELECT txn_id, reference, amount_cents FROM txns WHERE type='charge'"):
        if ref not in order_ids:
            res.exc("charge_without_order", txn_id, "lookup failed", amount)

    check_payout_totals(conn, res)

    as_of = date.fromisoformat(cfg["as_of"])
    lag = cfg.get("max_posting_lag_bdays", 3)
    credits = conn.execute("SELECT line_id, posted_on, amount_cents, description FROM bank "
                           "WHERE amount_cents > 0 ORDER BY posted_on, line_id").fetchall()
    used = set()
    for pid, amt, arr in conn.execute(
            "SELECT payout_id, amount_cents, arrival_date FROM payouts ORDER BY arrival_date"):
        hit = next((lid for lid, posted, a, _ in credits
                    if lid not in used and a == amt and posted == arr), None)
        if hit:
            used.add(hit)
            res.deposit_links.append((pid, hit, "same_day_amount"))
            res.payout_status[pid] = "deposited"
        elif cal.add(date.fromisoformat(arr), lag) <= as_of:
            res.payout_status[pid] = "missing"
            res.exc("payout_not_deposited", pid, "no same-day credit", amt)
        else:
            res.payout_status[pid] = "in_transit"
    for lid, _, a, desc in credits:
        if lid not in used and proc.search(desc):
            res.exc("unexplained_deposit", lid, "no payout matched", a)
    res.exceptions.sort(key=lambda e: (e[0], e[1]))
    return res
