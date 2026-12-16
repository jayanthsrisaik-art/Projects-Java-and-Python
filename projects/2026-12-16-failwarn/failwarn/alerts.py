"""Alert policy and event-level evaluation.

Policy: on each machine, raise an alert on day d when score >= threshold, unless an alert was
already raised within the previous ``cooldown`` days of the same repair segment (one crew visit
per warning, not one per day). After a repair the cooldown resets.

Evaluation is per failure event, because that is what the maintenance team cares about:

* event recall: share of failures with at least one alert in [f - H, f - 1];
* lead time: days between the first such alert and the failure;
* alert precision: share of alerts followed by a failure within H days (alerts whose window
  runs past the end of the data are not counted either way);
* alert rate: alerts per 1,000 machine-days, the workload the crew has to absorb.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def raise_alerts(
    frame: pd.DataFrame, scores: np.ndarray, threshold: float, cooldown: int
) -> pd.DataFrame:
    """frame: machine_id, date, segment (any order). Returns alerts (machine_id, date, score)."""
    df = frame[["machine_id", "date", "segment"]].assign(score=scores)
    cand = df[df["score"] >= threshold].sort_values(["machine_id", "date"])
    rows = []
    for (_m, _seg), g in cand.groupby(["machine_id", "segment"], sort=False):
        last = None
        dates = g["date"].to_numpy()
        for i, d in enumerate(dates):
            if last is None or (d - last) > np.timedelta64(cooldown, "D"):
                rows.append(g.index[i])
                last = d
    return df.loc[rows, ["machine_id", "date", "score"]].sort_values(["machine_id", "date"])


def alert_rate(alerts: pd.DataFrame, n_machine_days: int) -> float:
    return 1000.0 * len(alerts) / max(1, n_machine_days)


def choose_threshold(
    frame: pd.DataFrame, scores: np.ndarray, budget: float, cooldown: int
) -> float:
    """Lowest threshold whose alert rate is <= budget (alerts per 1,000 machine-days).

    The number of alerts under the greedy cooldown policy is monotone non-increasing in the
    threshold (the greedy pass picks a maximum set of candidates spaced > cooldown apart, and
    raising the threshold only shrinks the candidate set), so a binary search is exact.
    """
    finite = np.unique(scores[np.isfinite(scores)])
    if finite.size == 0:
        return np.inf
    n = len(frame)
    lo, hi = 0, finite.size - 1  # search over candidate thresholds
    if alert_rate(raise_alerts(frame, scores, finite[hi], cooldown), n) > budget:
        return float(np.nextafter(finite[hi], np.inf))
    while lo < hi:
        mid = (lo + hi) // 2
        if alert_rate(raise_alerts(frame, scores, finite[mid], cooldown), n) <= budget:
            hi = mid
        else:
            lo = mid + 1
    return float(finite[lo])


def evaluate_alerts(
    alerts: pd.DataFrame,
    failures: pd.DataFrame,
    region: pd.DataFrame,
    horizon: int,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> dict:
    """Score alerts raised over ``region`` (rows with date in (start, end]).

    Failures count as events when their whole warning window [f-H, f-1] lies inside the region.
    """
    h = pd.Timedelta(days=horizon)
    machines = set(region["machine_id"])
    ev = failures[
        failures["machine_id"].isin(machines)
        & (failures["date"] - h > start)
        & (failures["date"] <= end)
    ].copy()
    by_machine = {m: np.sort(g["date"].to_numpy()) for m, g in alerts.groupby("machine_id")}
    leads = []
    detected = []
    for m, f in zip(ev["machine_id"], ev["date"].to_numpy()):
        a = by_machine.get(m, np.array([], dtype="datetime64[ns]"))
        inside = a[(a >= f - h.to_timedelta64()) & (a < f)]
        detected.append(inside.size > 0)
        if inside.size:
            leads.append(int((f - inside.min()) / np.timedelta64(1, "D")))
    ev["detected"] = detected

    fail_by_machine = {m: np.sort(g["date"].to_numpy()) for m, g in failures.groupby("machine_id")}
    hits, known = 0, 0
    for m, d in zip(alerts["machine_id"], alerts["date"].to_numpy()):
        f = fail_by_machine.get(m, np.array([], dtype="datetime64[ns]"))
        hit = bool(((f > d) & (f <= d + h.to_timedelta64())).any())
        if hit:
            hits += 1
            known += 1
        elif d + h.to_timedelta64() <= end.to_datetime64():
            known += 1
    out = {
        "events": int(len(ev)),
        "detected": int(ev["detected"].sum()),
        "event_recall": float(ev["detected"].mean()) if len(ev) else float("nan"),
        "median_lead_days": float(np.median(leads)) if leads else float("nan"),
        "alerts": int(len(alerts)),
        "alert_precision": hits / known if known else float("nan"),
        "alerts_per_1000_machine_days": alert_rate(alerts, len(region)),
    }
    if "cause" in failures.columns and len(ev):
        for cause, g in ev.groupby("cause"):
            out[f"recall_{cause}"] = float(g["detected"].mean())
            out[f"events_{cause}"] = int(len(g))
    return out
