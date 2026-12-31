"""The production engine: the whole pipeline as set-based SQL in SQLite.

Stages (each a table, so a run can be inspected with the sqlite3 shell):

1. ``raw_events``   - the CSV as text, plus file row number
2. ``ev_checked``   - first failing validation rule per row (or NULL)
3. ``ev_accepted``  - valid, de-duplicated, conflict-free events with MRR in local cents
4. ``sub_month``    - each subscription's state at every month end (latest event wins)
5. ``cust_ccy``     - customer x currency x month-end local MRR
6. ``movements``    - per customer and bridge month: opening, delta, fx, closing, category
7. ``bridge``       - monthly totals
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .loaders import EVENT_COLUMNS, Plan, check_rates, month_add, month_range, parse_month
from .model import CATEGORIES, Result

DATE_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
TS_GLOB = DATE_GLOB + "T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]"

STAGE_SQL = f"""
CREATE TABLE ev_checked AS
SELECT r.*,
  CASE
    WHEN event_id = '' THEN 'missing_event_id'
    WHEN event_type NOT IN ('start', 'change', 'cancel') THEN 'bad_event_type'
    WHEN effective_date NOT GLOB '{DATE_GLOB}'
      OR date(effective_date) IS NOT effective_date THEN 'bad_effective_date'
    WHEN ingested_at NOT GLOB '{TS_GLOB}'
      OR strftime('%Y-%m-%dT%H:%M:%S', ingested_at) IS NOT ingested_at THEN 'bad_ingested_at'
    WHEN customer_id = '' OR subscription_id = '' THEN 'missing_ids'
    WHEN event_type <> 'cancel'
      AND NOT EXISTS (SELECT 1 FROM plans p WHERE p.plan_id = r.plan_id) THEN 'unknown_plan'
    WHEN event_type <> 'cancel'
      AND (quantity = '' OR quantity GLOB '*[^0-9]*' OR length(quantity) > 7
           OR CAST(quantity AS INTEGER) NOT BETWEEN 1 AND 1000000) THEN 'bad_quantity'
    WHEN event_type <> 'cancel' AND discount_pct <> ''
      AND (discount_pct GLOB '*[^0-9]*' OR length(discount_pct) > 3
           OR CAST(discount_pct AS INTEGER) > 100) THEN 'bad_discount'
  END AS reject_reason
FROM raw_events r
WHERE NOT (r.ingested_at GLOB '{TS_GLOB}' AND r.ingested_at > :as_of);

CREATE TABLE ev_dedup AS
SELECT *, ROW_NUMBER() OVER (
         PARTITION BY event_id ORDER BY ingested_at DESC, rownum DESC) AS copy_rank
FROM ev_checked WHERE reject_reason IS NULL;

CREATE TABLE conflicted AS
SELECT subscription_id FROM ev_dedup WHERE copy_rank = 1
GROUP BY subscription_id HAVING COUNT(DISTINCT customer_id) > 1;

CREATE TABLE rejects AS
SELECT rownum, event_id, reject_reason AS reason FROM ev_checked WHERE reject_reason IS NOT NULL
UNION ALL
SELECT rownum, event_id, 'superseded_duplicate' FROM ev_dedup WHERE copy_rank > 1
UNION ALL
SELECT d.rownum, d.event_id, 'subscription_customer_conflict'
FROM ev_dedup d JOIN conflicted c USING (subscription_id) WHERE d.copy_rank = 1;

-- Each accepted event carries the subscription's full state from its effective date.
-- MRR in local cents, rounded half-up once per subscription state:
--   price_cents * qty * (100 - discount) / (100 * period_months)
CREATE TABLE ev_accepted AS
SELECT d.event_id, d.customer_id, d.subscription_id, d.event_type, d.effective_date,
       d.ingested_at,
       CASE WHEN d.event_type = 'cancel' THEN NULL ELSE p.currency END AS currency,
       CASE WHEN d.event_type = 'cancel' THEN 0 ELSE
         (p.price_cents * CAST(d.quantity AS INTEGER)
            * (100 - CAST(COALESCE(NULLIF(d.discount_pct, ''), '0') AS INTEGER)) * 2
          + 100 * p.period_months) / (200 * p.period_months)
       END AS mrr_local
FROM ev_dedup d
LEFT JOIN plans p ON p.plan_id = d.plan_id
WHERE d.copy_rank = 1
  AND d.subscription_id NOT IN (SELECT subscription_id FROM conflicted);

CREATE TABLE month_ends AS
WITH RECURSIVE m(month) AS (
  SELECT MIN(:first_month, COALESCE((SELECT MIN(substr(effective_date, 1, 7)) FROM ev_accepted),
                                    :first_month))
  UNION ALL
  SELECT strftime('%Y-%m', month || '-01', '+1 month') FROM m WHERE month < :end_month
)
SELECT month, date(month || '-01', '+1 month', '-1 day') AS month_end FROM m;

CREATE TABLE sub_month AS
SELECT month, customer_id, subscription_id, currency, mrr_local FROM (
  SELECT me.month, e.*, ROW_NUMBER() OVER (
           PARTITION BY e.subscription_id, me.month
           ORDER BY e.effective_date DESC, e.ingested_at DESC, e.event_id DESC) AS rn
  FROM month_ends me JOIN ev_accepted e ON e.effective_date <= me.month_end
) WHERE rn = 1;

CREATE TABLE cust_ccy AS
SELECT month, customer_id, currency, SUM(mrr_local) AS mrr_local
FROM sub_month WHERE mrr_local > 0
GROUP BY month, customer_id, currency;

CREATE INDEX cust_ccy_month ON cust_ccy (month, customer_id);

CREATE TABLE cust_active AS
SELECT DISTINCT month, customer_id FROM cust_ccy;

CREATE UNIQUE INDEX cust_active_key ON cust_active (customer_id, month);
"""

MOVEMENT_SQL = """
CREATE TABLE bridge_months AS
SELECT month, strftime('%Y-%m', month || '-01', '-1 month') AS prev
FROM month_ends WHERE month BETWEEN :start_month AND :end_month;

-- Opening is valued at last month's rate, closing at this month's rate.
-- base = closing local MRR valued at last month's rate; base - opening is the
-- business movement, closing - base is the FX effect. Integer half-up rounding
-- per (customer, currency) keeps opening + delta + fx = closing exact.
CREATE TABLE cust_usd AS
SELECT bm.month, x.customer_id,
       SUM(CASE WHEN x.month = bm.prev THEN (x.mrr_local * rp.rate + 500000) / 1000000 ELSE 0 END)
         AS opening,
       SUM(CASE WHEN x.month = bm.month THEN (x.mrr_local * rp.rate + 500000) / 1000000 ELSE 0 END)
         AS base,
       SUM(CASE WHEN x.month = bm.month THEN (x.mrr_local * rc.rate + 500000) / 1000000 ELSE 0 END)
         AS closing
FROM bridge_months bm
JOIN cust_ccy x ON x.month IN (bm.prev, bm.month)
JOIN fx rp ON rp.month = bm.prev AND rp.currency = x.currency
JOIN fx rc ON rc.month = bm.month AND rc.currency = x.currency
GROUP BY bm.month, x.customer_id;

CREATE TABLE movements AS
SELECT u.month, u.customer_id,
  CASE
    WHEN po.customer_id IS NULL AND cl.customer_id IS NOT NULL THEN
      CASE WHEN EXISTS (SELECT 1 FROM cust_active h
                        WHERE h.customer_id = u.customer_id AND h.month < u.month)
           THEN 'reactivation' ELSE 'new' END
    WHEN po.customer_id IS NOT NULL AND cl.customer_id IS NULL THEN 'churn'
    WHEN u.base > u.opening THEN 'expansion'
    WHEN u.base < u.opening THEN 'contraction'
    ELSE 'flat'
  END AS category,
  u.opening, u.base - u.opening AS delta, u.closing - u.base AS fx, u.closing
FROM cust_usd u
JOIN bridge_months bm ON bm.month = u.month
LEFT JOIN cust_active po ON po.month = bm.prev AND po.customer_id = u.customer_id
LEFT JOIN cust_active cl ON cl.month = bm.month AND cl.customer_id = u.customer_id;

CREATE TABLE bridge AS
SELECT bm.month,
  COALESCE(SUM(m.opening), 0) AS opening,
  {category_sums},
  COALESCE(SUM(m.fx), 0) AS fx,
  COALESCE(SUM(m.closing), 0) AS closing,
  COUNT(CASE WHEN m.category NOT IN ('new', 'reactivation') THEN 1 END) AS customers_open,
  COUNT(CASE WHEN m.category <> 'churn' THEN 1 END) AS customers_close
FROM bridge_months bm LEFT JOIN movements m ON m.month = bm.month
GROUP BY bm.month;
""".format(
    category_sums=",\n  ".join(
        f"COALESCE(SUM(CASE WHEN m.category = '{c}' THEN m.delta END), 0) AS {c}"
        for c in CATEGORIES
    )
)


def run_sql(
    events: list[dict[str, str]],
    plans: dict[str, Plan],
    rates: dict[tuple[str, str], int],
    start: str,
    end: str,
    as_of: str = "9999-12-31T23:59:59",
    db_path: str | Path = ":memory:",
) -> Result:
    parse_month(start)
    parse_month(end)
    if start > end:
        raise ValueError("start month is after end month")
    con = sqlite3.connect(str(db_path))
    try:
        cols = ", ".join(EVENT_COLUMNS)
        con.executescript(
            f"""
            DROP TABLE IF EXISTS raw_events;
            CREATE TABLE raw_events (rownum INTEGER PRIMARY KEY, {', '.join(c + ' TEXT' for c in EVENT_COLUMNS)});
            CREATE TABLE plans (plan_id TEXT PRIMARY KEY, period_months INTEGER,
                                price_cents INTEGER, currency TEXT);
            CREATE TABLE fx (month TEXT, currency TEXT, rate INTEGER,
                             PRIMARY KEY (month, currency));
            """
        )
        con.executemany(
            f"INSERT INTO raw_events (rownum, {cols}) VALUES (?, {', '.join('?' * len(EVENT_COLUMNS))})",
            [(i, *(row[c] for c in EVENT_COLUMNS)) for i, row in enumerate(events, start=2)],
        )
        con.executemany(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            [(p.plan_id, p.period_months, p.price_cents, p.currency) for p in plans.values()],
        )
        params = {"as_of": as_of, "first_month": month_add(start, -1), "end_month": end}
        for stmt in _split(STAGE_SQL):
            con.execute(stmt, {k: v for k, v in params.items() if ":" + k in stmt})

        bridge_months = month_range(month_add(start, -1), end)
        used = {
            r[0]
            for r in con.execute(
                "SELECT DISTINCT currency FROM cust_ccy WHERE month >= ?", (bridge_months[0],)
            )
        }
        check_rates(rates, used, bridge_months)
        fx_rows = [(m, c, r) for (m, c), r in rates.items()]
        fx_rows += [(m, "USD", 1_000_000) for m in bridge_months if (m, "USD") not in rates]
        con.executemany("INSERT INTO fx VALUES (?, ?, ?)", fx_rows)
        params = {"start_month": start, "end_month": end}
        for stmt in _split(MOVEMENT_SQL):
            con.execute(stmt, {k: v for k, v in params.items() if ":" + k in stmt})
        con.commit()

        res = Result()
        res.rejects = [tuple(r) for r in con.execute("SELECT * FROM rejects ORDER BY rownum")]
        res.accepted_events = con.execute("SELECT COUNT(*) FROM ev_accepted").fetchone()[0]
        res.movements = [
            tuple(r)
            for r in con.execute(
                "SELECT month, customer_id, category, opening, delta, fx, closing "
                "FROM movements ORDER BY month, customer_id"
            )
        ]
        cur = con.execute("SELECT * FROM bridge ORDER BY month")
        names = [d[0] for d in cur.description]
        res.bridge = [dict(zip(names, r)) for r in cur]
        return res
    finally:
        con.close()


def _split(script: str) -> list[str]:
    """Split on statement-ending semicolons (none of our SQL has ';' inside strings)."""
    out = []
    for chunk in script.split(";\n"):
        lines = [ln for ln in chunk.splitlines() if not ln.strip().startswith("--")]
        stmt = "\n".join(lines).strip().rstrip(";")
        if stmt:
            out.append(stmt)
    return out
