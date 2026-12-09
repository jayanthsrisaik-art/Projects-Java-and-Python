"""Synthetic daily store sales with the structure that makes reconciliation matter.

* stores of very different size (log-normal levels),
* weekly profiles shared within a region plus store-specific perturbation,
* annual seasonality with a region-specific phase,
* per-store trends, including one fast-growing and one declining store,
* one store that opens part-way through the history (zeros before),
* AR(1) shocks on the log scale shared by a region (correlated errors) and by everyone,
* over-dispersed count noise (Poisson-gamma).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

REGION_NAMES = ("east", "north", "south", "west")


def generate(
    seed: int = 0,
    n_days: int = 1096,
    stores_per_region: tuple[int, ...] = (6, 5, 5, 4),
    start: str = "2023-01-01",
    open_day: int | None = 700,
) -> pd.DataFrame:
    """Return a long frame with columns date, region, store, sales (integers)."""
    rng = np.random.default_rng(seed)
    if len(stores_per_region) > len(REGION_NAMES):
        raise ValueError("at most 4 regions")
    dates = pd.date_range(start, periods=n_days, freq="D")
    t = np.arange(n_days)
    dow = dates.dayofweek.to_numpy()
    doy = dates.dayofyear.to_numpy()

    def ar1(sd: float, phi: float = 0.8) -> np.ndarray:
        x = np.zeros(n_days)
        eps = rng.normal(0.0, sd, n_days)
        x[0] = eps[0] / np.sqrt(1 - phi**2)
        for i in range(1, n_days):
            x[i] = phi * x[i - 1] + eps[i]
        return x

    global_shock = ar1(0.03)
    rows = []
    store_no = 0
    n_stores = sum(stores_per_region)
    grower = int(rng.integers(n_stores))
    decliner = (grower + 1 + int(rng.integers(n_stores - 1))) % n_stores
    opener = None
    if open_day is not None:
        candidates = [i for i in range(n_stores) if i not in (grower, decliner)]
        opener = int(rng.choice(candidates))

    for r, n_in_region in enumerate(stores_per_region):
        region = REGION_NAMES[r]
        weekly = 1.0 + rng.normal(0.0, 0.18, 7)
        weekly[5:] += rng.uniform(0.1, 0.5)  # weekends busier, by a region-specific amount
        phase = rng.uniform(0, 365.25)
        amp = rng.uniform(0.08, 0.25)
        annual = amp * np.cos(2 * np.pi * (doy - phase) / 365.25)
        region_shock = ar1(0.07)
        for _ in range(n_in_region):
            store_no += 1
            idx = store_no - 1
            level = np.exp(rng.normal(4.3, 0.7))
            growth = rng.normal(0.0, 0.08)
            if idx == grower:
                growth = 0.45
            elif idx == decliner:
                growth = -0.30
            store_weekly = weekly * (1.0 + rng.normal(0.0, 0.06, 7))
            log_mu = (
                np.log(level)
                + np.log(np.clip(store_weekly[dow], 0.2, None))
                + annual
                + growth * t / 365.25
                + region_shock
                + global_shock
                + ar1(0.03)  # idiosyncratic store-level drift
            )
            mu = np.exp(log_mu)
            lam = mu * rng.gamma(20.0, 1.0 / 20.0, n_days)
            sales = rng.poisson(lam).astype(float)
            if opener is not None and idx == opener:
                ramp = np.clip((t - open_day) / 60.0, 0.0, 1.0)
                sales = np.where(t < open_day, 0.0, rng.poisson(lam * (0.4 + 0.6 * ramp)))
            store = f"{region[0].upper()}{store_no:02d}"
            rows.append(
                pd.DataFrame(
                    {
                        "date": dates.strftime("%Y-%m-%d"),
                        "region": region,
                        "store": store,
                        "sales": sales.astype(int),
                    }
                )
            )
    return pd.concat(rows, ignore_index=True)
