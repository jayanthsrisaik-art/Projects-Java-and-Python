"""Machine x time split with a purge gap.

* test machines are never seen in training (new units joining the fleet);
* test rows are strictly after the cutoff (the model is used going forward);
* training and validation rows are purged so their label windows (d, d+H] end before the next
  region starts: a training row on cutoff - 3 days would otherwise be labelled with a failure
  that happens inside the test period.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Split:
    fit: np.ndarray  # boolean masks aligned with the frame
    val: np.ndarray
    test: np.ndarray
    cutoff: pd.Timestamp
    val_start: pd.Timestamp
    test_machines: list[str]


def machine_time_split(
    frame: pd.DataFrame,
    cutoff: pd.Timestamp,
    horizon: int,
    val_days: int = 120,
    test_frac: float = 0.3,
    seed: int = 0,
) -> Split:
    machines = np.array(sorted(frame["machine_id"].unique()))
    rng = np.random.default_rng(seed)
    n_test = max(1, int(round(test_frac * len(machines))))
    test_machines = sorted(rng.choice(machines, size=n_test, replace=False).tolist())
    is_test_machine = frame["machine_id"].isin(test_machines).to_numpy()
    date = frame["date"]
    h = pd.Timedelta(days=horizon)
    val_start = cutoff - pd.Timedelta(days=val_days)
    fit = (~is_test_machine) & (date + h <= val_start).to_numpy()
    val = (~is_test_machine) & (date > val_start).to_numpy() & (date + h <= cutoff).to_numpy()
    test = is_test_machine & (date > cutoff).to_numpy()
    return Split(fit, val, test, cutoff, val_start, test_machines)
