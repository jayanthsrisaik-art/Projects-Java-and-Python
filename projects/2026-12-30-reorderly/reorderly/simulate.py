"""Synthetic grocery order histories with known, item-specific repurchase cycles.

Each user has a handful of *staples*. A staple has a personal repurchase cycle
(milk every ~6 days, detergent every ~35 days) and a regularity: the chance of
buying it rises as the time since the last purchase approaches the cycle.
Staples can be adopted part-way through a history and can be dropped for good.
On top of that, every order picks up a few *impulse* items that are rarely
bought again. Users order at their own cadence with jitter.

The generator writes three tables:

* ``items``        item_id, name, category, base_cycle_days
* ``orders``       order_id, user_id, order_number (1-based), day (days since
                   the user's first order)
* ``order_items``  order_id, item_id

Ground-truth cycles are written to ``items`` only for inspection; nothing in
the feature pipeline reads ``base_cycle_days``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

CATEGORIES = [
    ("dairy", 7.0),
    ("produce", 5.0),
    ("bakery", 4.0),
    ("meat", 9.0),
    ("pantry", 21.0),
    ("snacks", 12.0),
    ("drinks", 10.0),
    ("household", 35.0),
    ("personal", 40.0),
    ("frozen", 14.0),
]


@dataclass(frozen=True)
class SimConfig:
    n_users: int = 2000
    n_items: int = 200
    min_orders: int = 8
    max_orders: int = 40
    seed: int = 0


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + np.exp(-x))


def simulate(cfg: SimConfig) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(cfg.seed)

    # ---- catalogue -------------------------------------------------------
    cat_idx = rng.integers(0, len(CATEGORIES), size=cfg.n_items)
    base_cycle = np.array(
        [CATEGORIES[c][1] * rng.lognormal(0.0, 0.3) for c in cat_idx]
    )
    popularity = rng.pareto(1.2, size=cfg.n_items) + 0.05
    popularity /= popularity.sum()
    items = pd.DataFrame(
        {
            "item_id": np.arange(cfg.n_items),
            "name": [f"{CATEGORIES[c][0]}-{i}" for i, c in enumerate(cat_idx)],
            "category": [CATEGORIES[c][0] for c in cat_idx],
            "base_cycle_days": np.round(base_cycle, 2),
        }
    )

    order_rows: list[tuple[int, int, int, int]] = []
    item_rows: list[tuple[int, int]] = []
    order_id = 0

    for user in range(cfg.n_users):
        cadence = rng.uniform(3.5, 14.0)
        n_orders = int(rng.integers(cfg.min_orders, cfg.max_orders + 1))
        impulse_rate = rng.uniform(0.3, 2.5)

        # staples: item, personal cycle, regularity (sigmoid slope), max prob,
        # first order index where adopted, order index where dropped
        n_staples = int(rng.integers(3, 15))
        staple_items = rng.choice(cfg.n_items, size=n_staples, replace=False, p=popularity)
        staples = []
        for it in staple_items:
            cycle = max(1.5, base_cycle[it] * rng.lognormal(0.0, 0.25))
            slope = rng.uniform(2.0, 8.0)
            pmax = rng.uniform(0.6, 0.97)
            start = 0 if rng.random() < 0.75 else int(rng.integers(1, max(2, n_orders - 2)))
            stop = n_orders + 1
            if rng.random() < 0.25:
                stop = int(rng.integers(start + 1, n_orders + 1))
            staples.append([int(it), cycle, slope, pmax, start, stop, None])

        day = 0
        for k in range(n_orders):
            if k > 0:
                day += max(1, int(round(cadence * rng.lognormal(0.0, 0.35))))
            basket: set[int] = set()
            for st in staples:
                it, cycle, slope, pmax, start, stop, last = st
                if k < start or k >= stop:
                    continue
                if last is None:
                    p = 0.7
                else:
                    ratio = (day - last) / cycle
                    p = pmax * _sigmoid(slope * (ratio - 1.0))
                if rng.random() < p:
                    basket.add(it)
                    st[6] = day
            n_imp = int(rng.poisson(impulse_rate))
            if n_imp or not basket:
                n_imp = max(n_imp, 1 if not basket else 0)
                for it in rng.choice(cfg.n_items, size=n_imp, replace=False, p=popularity):
                    basket.add(int(it))
            for st in staples:  # an impulse pick of a staple still restarts its cycle
                if st[0] in basket and st[4] <= k < st[5]:
                    st[6] = day
            order_rows.append((order_id, user, k + 1, day))
            for it in sorted(basket):
                item_rows.append((order_id, it))
            order_id += 1

    orders = pd.DataFrame(order_rows, columns=["order_id", "user_id", "order_number", "day"])
    order_items = pd.DataFrame(item_rows, columns=["order_id", "item_id"])
    return {"items": items, "orders": orders, "order_items": order_items}


def write_tables(tables: dict[str, pd.DataFrame], out_dir) -> None:
    from pathlib import Path

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(out / f"{name}.csv", index=False)
