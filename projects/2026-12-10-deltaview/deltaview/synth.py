"""Synthetic retail data and change batches (deterministic for a given seed).

Base tables: customers (dimension) and orders (fact). Change batches mix
new orders, order updates (status / amount / sku / re-assigned customer),
order deletes, customer moves between regions/segments, irrelevant customer
updates (email), new customers and customer deletes - the cases that break
append-only incremental pipelines.
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Any

REGIONS = ["north", "south", "east", "west", "central", "islands"]
REGION_W = [30, 25, 20, 12, 10, 3]
SEGMENTS = ["consumer", "smb", "enterprise"]
STATUSES = ["placed", "shipped", "delivered", "cancelled", "returned"]
STATUS_W = [20, 30, 35, 10, 5]

SPEC: dict[str, Any] = {
    "tables": {
        "customers": {
            "key": ["customer_id"],
            "columns": {
                "customer_id": "INTEGER",
                "region": "TEXT",
                "segment": "TEXT",
                "email": "TEXT",
            },
        },
        "orders": {
            "key": ["order_id"],
            "columns": {
                "order_id": "INTEGER",
                "customer_id": "INTEGER",
                "order_date": "TEXT",
                "status": "TEXT",
                "sku": "TEXT",
                "amount_cents": "INTEGER",
            },
        },
    },
    "views": [
        {
            "name": "revenue_by_region",
            "from": "orders",
            "join": {"table": "customers", "on": {"customer_id": "customer_id"}, "type": "left"},
            "where": [["orders.status", "not_in", ["cancelled"]]],
            "group_by": ["customers.region", "orders.status"],
            "aggregates": {
                "n_orders": ["count", "*"],
                "revenue_cents": ["sum", "orders.amount_cents"],
                "avg_order_cents": ["avg", "orders.amount_cents"],
                "smallest_cents": ["min", "orders.amount_cents"],
                "largest_cents": ["max", "orders.amount_cents"],
                "distinct_skus": ["count_distinct", "orders.sku"],
            },
        },
        {
            "name": "daily_sku",
            "from": "orders",
            "where": [["orders.status", "!=", "cancelled"]],
            "group_by": ["orders.order_date", "orders.sku"],
            "aggregates": {"units": ["count", "*"], "revenue_cents": ["sum", "orders.amount_cents"]},
        },
        {
            "name": "segment_buyers",
            "from": "orders",
            "join": {"table": "customers", "on": {"customer_id": "customer_id"}, "type": "inner"},
            "group_by": ["customers.segment"],
            "aggregates": {
                "buyers": ["count_distinct", "orders.customer_id"],
                "orders": ["count", "*"],
                "revenue_cents": ["sum", "orders.amount_cents"],
                "last_order_date": ["max", "orders.order_date"],
            },
        },
    ],
}


class Generator:
    def __init__(self, n_customers: int, n_orders: int, seed: int = 0, n_skus: int = 400, days: int = 60):
        self.rng = random.Random(seed)
        self.n_skus = n_skus
        self.start = date(2026, 10, 1)
        self.days = days
        self.customers: dict[int, dict] = {}
        self.orders: dict[int, dict] = {}
        self.next_customer = 1
        self.next_order = 1
        for _ in range(n_customers):
            self._new_customer()
        for _ in range(n_orders):
            self._new_order()

    # ----------------------------------------------------------- row makers
    def _sku(self) -> str:
        # Zipf-ish popularity: a few SKUs dominate
        r = self.rng.paretovariate(1.2)
        return f"SKU-{min(int(r), self.n_skus):04d}"

    def _amount(self) -> int | None:
        if self.rng.random() < 0.02:
            return None  # unknown amount (pending price) - exercises NULL handling
        return int(self.rng.lognormvariate(8.3, 0.9))

    def _new_customer(self) -> dict:
        cid = self.next_customer
        self.next_customer += 1
        row = {
            "customer_id": cid,
            "region": self.rng.choices(REGIONS, REGION_W)[0],
            "segment": self.rng.choices(SEGMENTS, [70, 25, 5])[0],
            "email": f"c{cid}@example.test",
        }
        self.customers[cid] = row
        return row

    def _customer_ref(self) -> int:
        # 1% of orders reference a customer we have not seen (late dimension)
        if self.rng.random() < 0.01:
            return self.next_customer + self.rng.randrange(1, 50)
        return self.rng.randrange(1, self.next_customer)

    def _new_order(self) -> dict:
        oid = self.next_order
        self.next_order += 1
        row = {
            "order_id": oid,
            "customer_id": self._customer_ref(),
            "order_date": (self.start + timedelta(days=self.rng.randrange(self.days))).isoformat(),
            "status": self.rng.choices(STATUSES, STATUS_W)[0],
            "sku": self._sku(),
            "amount_cents": self._amount(),
        }
        self.orders[oid] = row
        return row

    # ---------------------------------------------------------------- batch
    def batch(self, n: int, dim_share: float = 0.02) -> list[dict]:
        """`n` changes; about `dim_share` of them touch customers."""
        out: list[dict] = []
        rng = self.rng
        order_ids = list(self.orders)
        for _ in range(n):
            if rng.random() < dim_share and self.customers:
                out.append(self._customer_change())
                continue
            r = rng.random()
            if r < 0.55 or not order_ids:
                out.append({"table": "orders", "op": "upsert", "row": dict(self._new_order())})
                order_ids.append(self.next_order - 1)
            elif r < 0.88:
                oid = rng.choice(order_ids)
                if oid not in self.orders:
                    continue
                row = dict(self.orders[oid])
                kind = rng.random()
                if kind < 0.6:
                    row["status"] = rng.choices(STATUSES, STATUS_W)[0]
                elif kind < 0.8:
                    row["amount_cents"] = self._amount()
                elif kind < 0.9:
                    row["sku"] = self._sku()
                else:
                    row["customer_id"] = self._customer_ref()
                self.orders[oid] = row
                out.append({"table": "orders", "op": "upsert", "row": dict(row)})
            else:
                oid = rng.choice(order_ids)
                self.orders.pop(oid, None)  # deleting a missing key is a legal no-op
                out.append({"table": "orders", "op": "delete", "key": {"order_id": oid}})
        return out

    def _customer_change(self) -> dict:
        rng = self.rng
        r = rng.random()
        if r < 0.25:
            return {"table": "customers", "op": "upsert", "row": dict(self._new_customer())}
        cid = rng.choice(list(self.customers))
        if r < 0.30:
            del self.customers[cid]
            return {"table": "customers", "op": "delete", "key": {"customer_id": cid}}
        row = dict(self.customers[cid])
        if r < 0.70:
            row["region"] = rng.choice(REGIONS)
        elif r < 0.80:
            row["segment"] = rng.choice(SEGMENTS)
        else:
            row["email"] = f"c{cid}.{rng.randrange(10**6)}@example.test"  # irrelevant to all views
        self.customers[cid] = row
        return {"table": "customers", "op": "upsert", "row": dict(row)}
