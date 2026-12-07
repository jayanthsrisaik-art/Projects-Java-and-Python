"""Synthetic skewed join inputs (no external data needed).

* ``factdim``  – orders LEFT JOIN customers: Zipf customer ids on orders, a share
  of guest orders with NULL customer_id, unique keys on the dimension.
* ``factfact`` – clicks INNER JOIN impressions on campaign_id, both Zipf, so a
  hot key also multiplies output rows.
* ``uniform``  – factfact without skew, to check the planner leaves it alone.
"""
from __future__ import annotations

import itertools
import random

from .table import Table


def _zipf_sampler(rng: random.Random, n_keys: int, s: float, prefix: str):
    ids = [f"{prefix}{i:06d}" for i in range(n_keys)]
    rng.shuffle(ids)  # hot keys are not simply the smallest ids
    cum = list(itertools.accumulate(1.0 / (r ** s) for r in range(1, n_keys + 1)))
    return lambda k: rng.choices(ids, cum_weights=cum, k=k)


def factdim(seed: int = 0, n_orders: int = 200_000, n_customers: int = 40_000,
            zipf: float = 1.1, null_share: float = 0.15):
    rng = random.Random(seed)
    draw = _zipf_sampler(rng, n_customers, zipf, "C")
    keys = draw(n_orders)
    orders = []
    for i, k in enumerate(keys):
        cust = None if rng.random() < null_share else k
        orders.append((f"O{i:07d}", cust, f"{rng.randint(100, 99_999) / 100:.2f}"))
    customers = [(f"C{i:06d}", rng.choice(("NA", "EU", "APAC", "LATAM")),
                  rng.choice(("free", "pro", "enterprise"))) for i in range(n_customers)]
    rng.shuffle(customers)
    return (Table("orders", ["order_id", "customer_id", "amount"], orders), "customer_id",
            Table("customers", ["customer_id", "region", "tier"], customers), "customer_id", "left")


def factfact(seed: int = 0, n_clicks: int = 40_000, n_impressions: int = 4_000,
             n_campaigns: int = 3_000, zipf: float = 1.0):
    rng = random.Random(seed)
    draw = _zipf_sampler(rng, n_campaigns, zipf, "K")
    clicks = [(f"c{i:07d}", k, rng.choice(("web", "ios", "android")))
              for i, k in enumerate(draw(n_clicks))]
    imps = [(f"i{i:07d}", k, f"{rng.randint(1, 500) / 100:.2f}")
            for i, k in enumerate(draw(n_impressions))]
    return (Table("clicks", ["click_id", "campaign_id", "device"], clicks), "campaign_id",
            Table("impressions", ["impression_id", "campaign_id", "cpm"], imps), "campaign_id",
            "inner")


def uniform(seed: int = 0, **kw):
    return factfact(seed, zipf=0.0, **kw)


SCENARIOS = {"factdim": factdim, "factfact": factfact, "uniform": uniform}
