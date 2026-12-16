"""Point-in-time features: every value at (machine, day d) uses only records dated <= d.

Rolling windows never cross a repair: they are computed within a "segment" (the stretch of
history since the machine's last failure), because a repaired machine starts from low wear and
mixing pre-failure readings into its windows would make it look degraded. Each segment also
gets a reference level (mean of its first 30 days, available after 7 readings), so vibration
can be expressed relative to the machine's own healthy baseline rather than an absolute
fleet-wide threshold.

``center=True`` exists only for the leakage demonstration: it centres the rolling windows,
so each feature sees a few days of the future. Never use it for a real model.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from failwarn.simulate import MODELS

FEATURES = [
    "days_since_repair",
    "days_since_service",
    "failures_365d",
    "temp_mean_7d",
    "temp_mean_30d",
    "temp_slope_14d",
    "temp_vs_ref",
    "vib_mean_7d",
    "vib_mean_30d",
    "vib_max_3d",
    "vib_slope_14d",
    "vib_ratio_ref",
    "vib_ratio_ref_30d",
    "pressure_mean_7d",
    "load_mean_30d",
    *[f"model_{m}" for m in MODELS],
]

REF_DAYS = 30
REF_MIN_OBS = 7


def _last_event_before(
    telemetry: pd.DataFrame, events: pd.DataFrame, inclusive: bool
) -> pd.Series:
    """Date of the most recent event at or before (inclusive) / before each row."""
    left = telemetry[["machine_id", "date"]].reset_index().sort_values("date")
    right = events[["machine_id", "date"]].rename(columns={"date": "event_date"})
    right = right.sort_values("event_date")
    merged = pd.merge_asof(
        left,
        right,
        left_on="date",
        right_on="event_date",
        by="machine_id",
        direction="backward",
        allow_exact_matches=inclusive,
    )
    return merged.set_index("index")["event_date"].reindex(telemetry.index)


def _count_in_window(telemetry: pd.DataFrame, events: pd.DataFrame, days: int) -> np.ndarray:
    """Number of events in (d - days, d] for each row."""
    out = np.zeros(len(telemetry), dtype=float)
    ev = {m: np.sort(g["date"].to_numpy()) for m, g in events.groupby("machine_id")}
    for m, idx in telemetry.groupby("machine_id").indices.items():
        if m not in ev:
            continue
        dates = telemetry["date"].to_numpy()[idx]
        hi = np.searchsorted(ev[m], dates, side="right")
        lo = np.searchsorted(ev[m], dates - np.timedelta64(days, "D"), side="right")
        out[idx] = hi - lo
    return out


def build_features(
    telemetry: pd.DataFrame,
    failures: pd.DataFrame,
    maintenance: pd.DataFrame,
    machines: pd.DataFrame,
    center: bool = False,
) -> pd.DataFrame:
    """Return a frame aligned with ``telemetry`` (same index) holding FEATURES + keys."""
    tel = telemetry.sort_values(["machine_id", "date"])
    order = tel.index
    tel = tel.reset_index(drop=True)
    out = pd.DataFrame({"machine_id": tel["machine_id"], "date": tel["date"]})

    info = machines.set_index("machine_id")
    install = tel["machine_id"].map(info["install_date"])
    last_fail = _last_event_before(tel, failures, inclusive=False)
    last_pm = _last_event_before(tel, maintenance, inclusive=True)
    repair_ref = last_fail.fillna(install)
    service_ref = pd.concat([repair_ref, last_pm], axis=1).max(axis=1)
    out["days_since_repair"] = (tel["date"] - repair_ref).dt.days.astype(float)
    out["days_since_service"] = (tel["date"] - service_ref).dt.days.astype(float)
    out["failures_365d"] = _count_in_window(tel, failures, 365)
    # segment = number of failures before this day -> windows never cross a repair
    out["segment"] = _count_in_window(tel, failures, 100_000).astype(int)

    work = tel.assign(segment=out["segment"])
    groups = work.groupby(["machine_id", "segment"], sort=False)

    def roll(col: str, window: str, how: str, min_periods: int) -> np.ndarray:
        r = groups.rolling(window, on="date", center=center, min_periods=min_periods)[col]
        res = getattr(r, how)()
        assert len(res) == len(work)
        return res.to_numpy()

    t_days = (work["date"] - pd.Timestamp("2000-01-01")).dt.days.astype(float)

    def slope(col: str, window: str) -> np.ndarray:
        x = work[col]
        t = t_days.where(x.notna())
        tmp = work[["machine_id", "segment", "date"]].assign(
            t=t, x=x, tx=t * x, tt=t * t
        )
        g = tmp.groupby(["machine_id", "segment"], sort=False)
        means = {
            c: g.rolling(window, on="date", center=center, min_periods=5)[c].mean().to_numpy()
            for c in ("t", "x", "tx", "tt")
        }
        var = means["tt"] - means["t"] ** 2
        with np.errstate(invalid="ignore", divide="ignore"):
            s = (means["tx"] - means["t"] * means["x"]) / var
        s[~np.isfinite(s) | (var < 1e-9)] = np.nan
        return s

    def reference(col: str) -> np.ndarray:
        seg_start = groups["date"].transform("min")
        early = work[col].where((work["date"] - seg_start).dt.days < REF_DAYS)
        ref = (
            early.groupby([work["machine_id"], work["segment"]], sort=False)
            .expanding(min_periods=REF_MIN_OBS)
            .mean()
        )
        return ref.to_numpy()

    out["temp_mean_7d"] = roll("temperature", "7D", "mean", 3)
    out["temp_mean_30d"] = roll("temperature", "30D", "mean", 10)
    out["temp_slope_14d"] = slope("temperature", "14D")
    out["temp_vs_ref"] = out["temp_mean_7d"] - reference("temperature")
    out["vib_mean_7d"] = roll("vibration", "7D", "mean", 3)
    out["vib_mean_30d"] = roll("vibration", "30D", "mean", 10)
    out["vib_max_3d"] = roll("vibration", "3D", "max", 1)
    out["vib_slope_14d"] = slope("vibration", "14D")
    vib_ref = reference("vibration")
    out["vib_ratio_ref"] = out["vib_mean_7d"] / vib_ref
    out["vib_ratio_ref_30d"] = out["vib_mean_30d"] / vib_ref
    out["pressure_mean_7d"] = roll("pressure", "7D", "mean", 3)
    out["load_mean_30d"] = roll("load", "30D", "mean", 10)
    model = tel["machine_id"].map(info["model"])
    for m in MODELS:
        out[f"model_{m}"] = (model == m).astype(float)

    out.index = order
    return out.reindex(telemetry.index)
