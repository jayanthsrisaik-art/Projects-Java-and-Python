import numpy as np
import pandas as pd

from failwarn.alerts import alert_rate, choose_threshold, evaluate_alerts, raise_alerts

D0 = pd.Timestamp("2025-01-01")


def day(n):
    return D0 + pd.Timedelta(days=n)


def frame(days, segment=None, machine="m"):
    return pd.DataFrame(
        {
            "machine_id": machine,
            "date": [day(d) for d in days],
            "segment": segment if segment is not None else [0] * len(days),
        }
    )


def test_cooldown_suppresses_repeats_and_resets_after_repair():
    f = frame(range(20), segment=[0] * 12 + [1] * 8)
    scores = np.ones(20)
    a = raise_alerts(f, scores, threshold=0.5, cooldown=5)
    # segment 0: days 0, 6 (gap > 5), then 12 starts a new segment
    assert [d.day - 1 for d in a["date"]] == [0, 6, 12, 18]


def test_threshold_respects_budget_and_is_lowest():
    rng = np.random.default_rng(0)
    f = pd.concat([frame(range(200), machine=f"m{i}") for i in range(10)], ignore_index=True)
    s = rng.random(len(f))
    budget = 10.0
    thr = choose_threshold(f, s, budget, cooldown=7)
    assert alert_rate(raise_alerts(f, s, thr, 7), len(f)) <= budget
    lower = s[s < thr].max()
    assert alert_rate(raise_alerts(f, s, lower, 7), len(f)) > budget


def test_alert_count_is_monotone_in_threshold():
    rng = np.random.default_rng(1)
    f = pd.concat([frame(range(100), machine=f"m{i}") for i in range(5)], ignore_index=True)
    s = rng.random(len(f))
    counts = [len(raise_alerts(f, s, t, 4)) for t in np.linspace(0, 1, 41)]
    assert all(a >= b for a, b in zip(counts, counts[1:]))


def test_event_metrics_by_hand():
    region = frame(range(1, 61))
    failures = pd.DataFrame(
        {"machine_id": ["m", "m", "m"], "date": [day(20), day(40), day(3)], "cause": "wear"}
    )
    alerts = pd.DataFrame(
        {"machine_id": "m", "date": [day(15), day(17), day(30), day(58)], "score": 1.0}
    )
    r = evaluate_alerts(alerts, failures, region, horizon=7, start=day(0), end=day(60))
    # failure on day 3 has an incomplete warning window -> not an event
    assert r["events"] == 2 and r["detected"] == 1
    assert r["event_recall"] == 0.5
    assert r["median_lead_days"] == 5  # first alert in [13, 19] is day 15
    # day 15 and 17 hit (failure within 7 days), day 30 misses, day 58 is unresolved
    assert r["alert_precision"] == 2 / 3
    assert r["alerts_per_1000_machine_days"] == 1000 * 4 / 60
    assert r["recall_wear"] == 0.5
