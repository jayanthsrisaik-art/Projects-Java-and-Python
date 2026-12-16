"""Synthetic fleet simulator with a hidden wear process.

Each machine carries a latent wear level ``w`` that grows with daily load. The daily failure
hazard rises steeply once wear passes 0.75, plus a small wear-independent "sudden" hazard that
no model can anticipate. Sensors respond to wear with noise, per-machine offsets, seasonal
effects, transient spikes and dropouts. A failure takes the machine offline for a few days, then
a repair resets wear. Preventive maintenance halves wear but does not reset it.

Only the observable tables are returned; ``w`` never leaves this module except through the
optional ``truth`` frame, which the benchmark uses for sanity checks only.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

START = pd.Timestamp("2025-01-01")
MODELS = ("A", "B", "C")
MODEL_WEAR_MULT = {"A": 0.8, "B": 1.0, "C": 1.3}
MODEL_TEMP_OFFSET = {"A": 0.0, "B": 4.0, "C": -3.0}
DOWNTIME_DAYS = 3
SUDDEN_HAZARD = 0.0004


@dataclass
class Fleet:
    machines: pd.DataFrame  # machine_id, model, install_date
    telemetry: pd.DataFrame  # machine_id, date, temperature, vibration, pressure, load
    failures: pd.DataFrame  # machine_id, date, cause(hidden: 'wear'|'sudden' only in truth)
    maintenance: pd.DataFrame  # machine_id, date, kind
    truth: pd.DataFrame  # machine_id, date, wear  (never used by models)


def simulate(n_machines: int = 400, n_days: int = 730, seed: int = 0) -> Fleet:
    rng = np.random.default_rng(seed)
    ids = [f"M{i:04d}" for i in range(n_machines)]
    models = rng.choice(MODELS, size=n_machines, p=[0.4, 0.35, 0.25])
    wear_mult = np.array([MODEL_WEAR_MULT[m] for m in models])
    temp_off = np.array([MODEL_TEMP_OFFSET[m] for m in models])
    rate = np.exp(rng.normal(np.log(1 / 320), 0.35, n_machines)) * wear_mult
    mean_load = rng.uniform(0.8, 1.2, n_machines)
    vib_base = np.exp(rng.normal(np.log(2.0), 0.35, n_machines))
    install_age = rng.integers(30, 900, n_machines)
    wear = rng.uniform(0.0, 0.55, n_machines)
    next_pm = rng.integers(20, 200, n_machines)
    down_until = np.full(n_machines, -1)

    tel_rows: list[np.ndarray] = []
    truth_rows: list[np.ndarray] = []
    failures: list[tuple[int, int, str]] = []
    maint: list[tuple[int, int]] = []

    for day in range(n_days):
        up = day > down_until
        # repairs complete on the first day back up
        returning = up & (down_until == day - 1)
        wear[returning] = rng.uniform(0.0, 0.05, returning.sum())

        pm = up & (day >= next_pm)
        if pm.any():
            wear[pm] *= 0.5
            for i in np.flatnonzero(pm):
                maint.append((i, day))
            next_pm[pm] = day + rng.integers(150, 211, pm.sum())

        load = np.clip(rng.normal(mean_load, 0.18), 0.2, 1.8)
        wear[up] += rate[up] * load[up]

        excess = np.clip((wear - 0.75) / 0.25, 0.0, None)
        hazard = np.minimum(0.3, 0.2 * excess**3)
        wear_fail = up & ((rng.random(n_machines) < hazard) | (wear > 1.25))
        sudden = up & ~wear_fail & (rng.random(n_machines) < SUDDEN_HAZARD)
        failed = wear_fail | sudden
        for i in np.flatnonzero(failed):
            failures.append((i, day, "wear" if wear_fail[i] else "sudden"))
        down_until[failed] = day + DOWNTIME_DAYS - 1

        report = up & ~failed  # no telemetry on the failure day or during downtime
        idx = np.flatnonzero(report)
        if idx.size == 0:
            continue
        w = wear[idx]
        season = np.sin(2 * np.pi * day / 365.25)
        temperature = (
            60 + temp_off[idx] + 9 * w**2 + 3 * season + 2.5 * (load[idx] - 1)
            + rng.normal(0, 1.5, idx.size)
        )
        vib_wear = 1 + 3.0 * np.clip(w - 0.5, 0, None) ** 2
        vibration = vib_base[idx] * vib_wear * (1 + rng.normal(0, 0.07, idx.size))
        spikes = rng.random(idx.size) < 0.01
        vibration[spikes] += vib_base[idx][spikes] * rng.uniform(0.5, 1.5, spikes.sum())
        pressure = 5 + 0.5 * load[idx] + rng.normal(0, 0.3, idx.size)
        block = np.column_stack(
            [idx, np.full(idx.size, day), temperature, vibration, pressure, load[idx]]
        )
        tel_rows.append(block)
        truth_rows.append(np.column_stack([idx, np.full(idx.size, day), w]))

    tel = pd.DataFrame(
        np.vstack(tel_rows),
        columns=["m", "day", "temperature", "vibration", "pressure", "load"],
    )
    for col in ("temperature", "vibration", "pressure", "load"):
        drop = rng.random(len(tel)) < 0.02
        tel.loc[drop, col] = np.nan
    tel["machine_id"] = [ids[int(i)] for i in tel["m"]]
    tel["date"] = START + pd.to_timedelta(tel["day"].astype(int), unit="D")
    tel = tel[["machine_id", "date", "temperature", "vibration", "pressure", "load"]]
    tel[["temperature", "vibration", "pressure", "load"]] = tel[
        ["temperature", "vibration", "pressure", "load"]
    ].round(3)

    machines = pd.DataFrame(
        {
            "machine_id": ids,
            "model": models,
            "install_date": [START - pd.Timedelta(days=int(a)) for a in install_age],
        }
    )
    fail_df = pd.DataFrame(failures, columns=["m", "day", "cause"])
    fail_df["machine_id"] = [ids[i] for i in fail_df["m"]]
    fail_df["date"] = START + pd.to_timedelta(fail_df["day"], unit="D")
    maint_df = pd.DataFrame(maint, columns=["m", "day"])
    maint_df["machine_id"] = [ids[i] for i in maint_df["m"]]
    maint_df["date"] = START + pd.to_timedelta(maint_df["day"], unit="D")
    maint_df["kind"] = "preventive"
    truth = pd.DataFrame(np.vstack(truth_rows), columns=["m", "day", "wear"])
    truth["machine_id"] = [ids[int(i)] for i in truth["m"]]
    truth["date"] = START + pd.to_timedelta(truth["day"].astype(int), unit="D")

    return Fleet(
        machines=machines,
        telemetry=tel.sort_values(["machine_id", "date"]).reset_index(drop=True),
        failures=fail_df[["machine_id", "date", "cause"]]
        .sort_values(["machine_id", "date"])
        .reset_index(drop=True),
        maintenance=maint_df[["machine_id", "date", "kind"]]
        .sort_values(["machine_id", "date"])
        .reset_index(drop=True),
        truth=truth[["machine_id", "date", "wear"]],
    )
