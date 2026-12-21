"""Deterministic synthetic clickstream: arrives roughly in time order, like a real event log."""

from __future__ import annotations

import csv
import datetime as dt
import random

from .schema import Column, Schema

SCHEMA = Schema(
    (
        Column("event_id", "int"),
        Column("ts", "int"),
        Column("event_date", "date"),
        Column("user_id", "int"),
        Column("country", "string"),
        Column("event_type", "string"),
        Column("sku", "string"),
        Column("amount", "float"),
    )
)

COUNTRIES = [
    ("US", 30), ("IN", 18), ("DE", 9), ("GB", 8), ("BR", 7), ("FR", 6), ("JP", 5), ("CA", 4),
    ("MX", 3), ("ES", 3), ("IT", 2), ("NL", 2), ("SE", 1), ("PL", 1), ("AU", 1), ("IS", 0.05),
]
EVENTS = [("view", 70), ("cart", 20), ("purchase", 8), ("refund", 2)]
START = int(dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc).timestamp())


def generate(n: int, seed: int = 7, days: int = 30, users: int = 50_000, skus: int = 5_000) -> list[list]:
    rng = random.Random(seed)
    cnames, cweights = zip(*COUNTRIES)
    enames, eweights = zip(*EVENTS)
    span = days * 86_400
    rows = []
    for i in range(n):
        # base time increases with i; up to 15 minutes of arrival jitter -> out-of-order events
        ts = START + int(i * span / n) + rng.randint(-900, 900)
        ts = max(START, min(START + span - 1, ts))
        etype = rng.choices(enames, eweights)[0]
        amount = None
        if etype in ("purchase", "refund"):
            amount = round(rng.lognormvariate(3.3, 0.9), 2)
            if etype == "refund":
                amount = -amount
        # 30% of traffic from a small set of heavy users, the rest spread over the user base
        user = int(rng.paretovariate(1.2)) % 500 + 1 if rng.random() < 0.3 else rng.randint(1, users)
        sku = f"SKU-{rng.randint(1, skus):05d}" if etype != "view" or rng.random() < 0.9 else None
        rows.append(
            [
                i + 1,
                ts,
                (ts - START) // 86_400 + (START // 86_400),
                user,
                rng.choices(cnames, cweights)[0],
                etype,
                sku,
                amount,
            ]
        )
    return rows


def write_csv(path: str, rows: list[list], schema: Schema = SCHEMA) -> None:
    from .schema import format_value

    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(schema.names)
        for r in rows:
            w.writerow([format_value(c.type, v) for c, v in zip(schema.columns, r)])
