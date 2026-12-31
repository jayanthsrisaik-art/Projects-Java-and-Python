"""Seeded synthetic subscription logs with the mess real billing exports have."""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from .loaders import EVENT_COLUMNS, FX_COLUMNS, PLAN_COLUMNS, month_add, month_range

PLANS = [
    ("starter_m", "month", "29.00", "USD"),
    ("team_m", "month", "99.00", "USD"),
    ("team_y", "year", "990.00", "USD"),
    ("biz_m_eur", "month", "89.00", "EUR"),
    ("biz_y_eur", "year", "899.00", "EUR"),
    ("pro_m_gbp", "month", "49.99", "GBP"),
]
BASE_RATES = {"EUR": 1.08, "GBP": 1.27}


def synth_plans() -> list[dict[str, str]]:
    return [dict(zip(PLAN_COLUMNS, p)) for p in PLANS]


def synth_fx(first: str, last: str, seed: int) -> list[dict[str, str]]:
    rng = random.Random(seed + 1)
    rows = []
    for ccy, base in BASE_RATES.items():
        r = base
        for m in month_range(first, last):
            r *= 1 + rng.uniform(-0.02, 0.02)
            rows.append({"month": m, "currency": ccy, "usd_per_unit": f"{r:.6f}"})
    return rows


def _ts(d: date, rng: random.Random, lag_days: int = 0) -> str:
    t = d + timedelta(days=lag_days)
    return f"{t.isoformat()}T{rng.randrange(24):02d}:{rng.randrange(60):02d}:{rng.randrange(60):02d}"


def synth_events(customers: int, seed: int, first_day=date(2025, 10, 1),
                 last_day=date(2026, 6, 30)) -> list[dict[str, str]]:
    rng = random.Random(seed)
    span = (last_day - first_day).days
    rows: list[dict[str, str]] = []
    n = 0

    def emit(**kw):
        nonlocal n
        n += 1
        row = {c: "" for c in EVENT_COLUMNS}
        row.update(event_id=f"e{seed}-{n:06d}", **kw)
        rows.append(row)
        return row

    for c in range(customers):
        cust = f"c{c:04d}"
        ccy = rng.choice(["USD", "USD", "USD", "EUR", "GBP"])
        choices = [p[0] for p in PLANS if p[3] == ccy]
        for s in range(rng.choice([1, 1, 1, 2])):
            sub = f"{cust}-s{s}"
            d = first_day + timedelta(days=rng.randrange(span))
            plan, qty, disc = rng.choice(choices), rng.randint(1, 20), rng.choice([0, 0, 0, 10, 20])
            emit(customer_id=cust, subscription_id=sub, event_type="start",
                 effective_date=d.isoformat(), plan_id=plan, quantity=str(qty),
                 discount_pct=str(disc), ingested_at=_ts(d, rng, rng.choice([0, 0, 1, 3])))
            active = True
            while True:
                d += timedelta(days=rng.randint(10, 120))
                if d > last_day:
                    break
                roll = rng.random()
                if active and roll < 0.18:
                    emit(customer_id=cust, subscription_id=sub, event_type="cancel",
                         effective_date=d.isoformat(), ingested_at=_ts(d, rng))
                    active = False
                elif not active and roll < 0.35:
                    plan, qty = rng.choice(choices), rng.randint(1, 20)
                    emit(customer_id=cust, subscription_id=sub, event_type="start",
                         effective_date=d.isoformat(), plan_id=plan, quantity=str(qty),
                         discount_pct="", ingested_at=_ts(d, rng))
                    active = True
                elif active:
                    qty = max(1, qty + rng.choice([-3, -1, 1, 2, 5]))
                    if rng.random() < 0.2:
                        plan = rng.choice(choices)
                    if rng.random() < 0.15:
                        disc = rng.choice([0, 10, 25])
                    emit(customer_id=cust, subscription_id=sub, event_type="change",
                         effective_date=d.isoformat(), plan_id=plan, quantity=str(qty),
                         discount_pct=str(disc),
                         # some changes are keyed in weeks late, backdated
                         ingested_at=_ts(d, rng, rng.choice([0, 0, 0, 0, 2, 40])))

    # mess: exact duplicate deliveries, re-sent copies with a later ingestion time
    for row in rng.sample(rows, k=len(rows) // 20):
        rows.append(dict(row))
    for row in rng.sample(rows, k=len(rows) // 40):
        copy = dict(row)
        copy["ingested_at"] = copy["ingested_at"][:11] + "23:59:59"
        rows.append(copy)
    # mess: malformed rows
    bad = [
        {"event_type": "upgrade"},
        {"effective_date": "2026-02-30"},
        {"effective_date": "03/04/2026"},
        {"quantity": "0"},
        {"quantity": "two"},
        {"discount_pct": "150"},
        {"plan_id": "legacy_gold"},
        {"ingested_at": "2026-01-05 10:00"},
        {"customer_id": ""},
    ]
    starts = [r for r in rows if r["event_type"] == "start"]
    for fix in bad:
        for _ in range(2):
            row = dict(rng.choice(starts))
            n += 1
            row["event_id"] = f"e{seed}-bad{n:06d}"
            row.update(fix)
            rows.append(row)
    # mess: one subscription id reused for a different customer
    victim = dict(rng.choice(starts))
    n += 1
    victim.update(event_id=f"e{seed}-x{n}", customer_id="c9999")
    rows.append(victim)
    rng.shuffle(rows)
    return rows


def _write(path: Path, columns, rows) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def write_synthetic(out: Path, customers: int, seed: int) -> int:
    out.mkdir(parents=True, exist_ok=True)
    events = synth_events(customers, seed)
    _write(out / "events.csv", EVENT_COLUMNS, events)
    _write(out / "plans.csv", PLAN_COLUMNS, synth_plans())
    _write(out / "fx.csv", FX_COLUMNS, synth_fx(month_add("2025-10", -1), "2026-06", seed))
    return len(events)
