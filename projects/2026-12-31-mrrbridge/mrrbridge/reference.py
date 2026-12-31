"""Reference engine: the same contract written as plain Python loops.

It shares only the config loaders with the SQL engine. Tests run both on
hand-written scenarios and on random synthetic logs and require identical
output, so a mistake has to be made twice, in two styles, to go unnoticed.
"""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, datetime

from .loaders import Plan, check_rates, month_add, month_range, parse_month, rate
from .model import CATEGORIES, Result

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
_DIGITS = re.compile(r"^\d+$")


def _valid_date(s: str) -> bool:
    if not _DATE.match(s):
        return False
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _valid_ts(s: str) -> bool:
    if not _TS.match(s):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
        return True
    except ValueError:
        return False


def _reason(row: dict[str, str], plans: dict[str, Plan]) -> str | None:
    if not row["event_id"]:
        return "missing_event_id"
    if row["event_type"] not in ("start", "change", "cancel"):
        return "bad_event_type"
    if not _valid_date(row["effective_date"]):
        return "bad_effective_date"
    if not _valid_ts(row["ingested_at"]):
        return "bad_ingested_at"
    if not row["customer_id"] or not row["subscription_id"]:
        return "missing_ids"
    if row["event_type"] != "cancel":
        if row["plan_id"] not in plans:
            return "unknown_plan"
        q = row["quantity"]
        if not _DIGITS.match(q) or len(q) > 7 or not 1 <= int(q) <= 1_000_000:
            return "bad_quantity"
        d = row["discount_pct"]
        if d and (not _DIGITS.match(d) or len(d) > 3 or int(d) > 100):
            return "bad_discount"
    return None


def _mrr_local(row: dict[str, str], plans: dict[str, Plan]) -> tuple[str | None, int]:
    if row["event_type"] == "cancel":
        return None, 0
    p = plans[row["plan_id"]]
    disc = int(row["discount_pct"] or 0)
    num = p.price_cents * int(row["quantity"]) * (100 - disc)
    den = 100 * p.period_months
    return p.currency, (2 * num + den) // (2 * den)  # half-up


def _month_end(month: str) -> str:
    y, m = parse_month(month)
    return f"{month}-{calendar.monthrange(y, m)[1]:02d}"


def run_reference(
    events: list[dict[str, str]],
    plans: dict[str, Plan],
    rates: dict[tuple[str, str], int],
    start: str,
    end: str,
    as_of: str = "9999-12-31T23:59:59",
) -> Result:
    parse_month(start)
    parse_month(end)
    if start > end:
        raise ValueError("start month is after end month")
    res = Result()

    # 1. validate (rows ingested after as_of are invisible, not rejected)
    valid: list[tuple[int, dict[str, str]]] = []
    for rownum, row in enumerate(events, start=2):
        if _TS.match(row["ingested_at"]) and row["ingested_at"] > as_of:
            continue
        why = _reason(row, plans)
        if why:
            res.rejects.append((rownum, row["event_id"], why))
        else:
            valid.append((rownum, row))

    # 2. de-duplicate on event_id: latest ingestion wins, then later file row
    best: dict[str, tuple[int, dict[str, str]]] = {}
    for rownum, row in valid:
        cur = best.get(row["event_id"])
        if cur is None or (row["ingested_at"], rownum) > (cur[1]["ingested_at"], cur[0]):
            best[row["event_id"]] = (rownum, row)
    kept_rows = {rn for rn, _ in best.values()}
    for rownum, row in valid:
        if rownum not in kept_rows:
            res.rejects.append((rownum, row["event_id"], "superseded_duplicate"))

    # 3. a subscription that maps to two customers cannot be attributed
    owners: dict[str, set[str]] = defaultdict(set)
    for _, row in best.values():
        owners[row["subscription_id"]].add(row["customer_id"])
    accepted = []
    for rownum, row in best.values():
        if len(owners[row["subscription_id"]]) > 1:
            res.rejects.append((rownum, row["event_id"], "subscription_customer_conflict"))
        else:
            accepted.append(row)
    res.rejects.sort()
    res.accepted_events = len(accepted)

    # 4. month-end state of each subscription
    first = month_add(start, -1)
    if accepted:
        first = min(first, min(r["effective_date"][:7] for r in accepted))
    months = month_range(first, end)
    by_sub: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in accepted:
        by_sub[row["subscription_id"]].append(row)

    local: dict[tuple[str, str, str], int] = defaultdict(int)  # (month, customer, ccy)
    for sub_rows in by_sub.values():
        order = sorted(
            sub_rows, key=lambda r: (r["effective_date"], r["ingested_at"], r["event_id"])
        )
        for month in months:
            me = _month_end(month)
            state = None
            for r in order:
                if r["effective_date"] <= me:
                    state = r
                else:
                    break
            if state is None:
                continue
            ccy, mrr = _mrr_local(state, plans)
            if mrr > 0:
                local[(month, state["customer_id"], ccy)] += mrr

    active: dict[str, set[str]] = defaultdict(set)  # month -> customers
    for (month, cust, _), v in local.items():
        active[month].add(cust)

    bridge_months = month_range(month_add(start, -1), end)
    used = {c for (m, _, c) in local if m >= bridge_months[0]}
    check_rates(rates, used, bridge_months)

    per_cust: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    for (m, c, ccy), v in local.items():
        per_cust[c].append((m, ccy, v))

    # 5. per-customer movements, then monthly totals
    for month in month_range(start, end):
        prev = month_add(month, -1)
        customers = sorted(active[prev] | active[month])
        totals = {c: 0 for c in CATEGORIES}
        row = {"month": month, "opening": 0, **totals, "fx": 0, "closing": 0,
               "customers_open": len(active[prev]), "customers_close": len(active[month])}
        for cust in customers:
            opening = base = closing = 0
            for m, ccy, v in per_cust[cust]:
                if m == prev:
                    opening += (v * rate(rates, prev, ccy) + 500_000) // 1_000_000
                elif m == month:
                    base += (v * rate(rates, prev, ccy) + 500_000) // 1_000_000
                    closing += (v * rate(rates, month, ccy) + 500_000) // 1_000_000
            was, now = cust in active[prev], cust in active[month]
            if not was and now:
                ever = any(cust in active[m] for m in months if m < month)
                cat = "reactivation" if ever else "new"
            elif was and not now:
                cat = "churn"
            elif base > opening:
                cat = "expansion"
            elif base < opening:
                cat = "contraction"
            else:
                cat = "flat"
            delta, fx = base - opening, closing - base
            res.movements.append((month, cust, cat, opening, delta, fx, closing))
            row["opening"] += opening
            row["fx"] += fx
            row["closing"] += closing
            if cat in totals:
                row[cat] += delta
        res.bridge.append(row)
    return res
