"""Horizon labels with honest handling of the end of the observation window.

Row (machine m, day d) is positive when m fails on some day in (d, d + H]. A row with no
failure in that window is negative only if the whole window has been observed; otherwise its
label is unknown (NaN) and it is excluded from training and evaluation. Treating those rows as
negatives would teach the model that the last H days of every history are safe.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def next_failure(telemetry: pd.DataFrame, failures: pd.DataFrame) -> pd.Series:
    """Date of the first failure strictly after each telemetry row (NaT if none)."""
    left = telemetry[["machine_id", "date"]].reset_index().sort_values("date")
    right = failures[["machine_id", "date"]].rename(columns={"date": "next_failure"})
    right = right.sort_values("next_failure")
    merged = pd.merge_asof(
        left,
        right,
        left_on="date",
        right_on="next_failure",
        by="machine_id",
        direction="forward",
        allow_exact_matches=False,
    )
    return merged.set_index("index")["next_failure"].reindex(telemetry.index)


def make_labels(
    telemetry: pd.DataFrame,
    failures: pd.DataFrame,
    horizon: int = 7,
    observed_until: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Return machine_id, date, days_to_failure, y (1.0 / 0.0 / NaN)."""
    if observed_until is None:
        observed_until = max(
            telemetry["date"].max(),
            failures["date"].max() if len(failures) else telemetry["date"].max(),
        )
    nf = next_failure(telemetry, failures)
    dtf = (nf - telemetry["date"]).dt.days
    y = pd.Series(np.nan, index=telemetry.index)
    positive = dtf.le(horizon)
    window_seen = telemetry["date"] + pd.Timedelta(days=horizon) <= observed_until
    y[positive] = 1.0
    y[~positive & window_seen] = 0.0
    return pd.DataFrame(
        {
            "machine_id": telemetry["machine_id"],
            "date": telemetry["date"],
            "days_to_failure": dtf,
            "y": y,
        }
    )
