import datetime as dt

import numpy as np

from pvwatch import detect


def days(n, start="2025-06-01"):
    s = dt.date.fromisoformat(start)
    return [(s + dt.timedelta(days=i)).isoformat() for i in range(n)]


P = detect.Params(thr=0.9, k=2, margin=0.03, close_days=2, outage_thr=0.2)


def run(scores, valid=None, params=P):
    d = days(len(scores))
    return detect.detect("S", d, scores, valid or [True] * len(scores), params, d[0]), d


def test_needs_k_consecutive_low_days():
    eps, _ = run([1.0, 0.85, 1.0, 0.85, 1.0])
    assert eps == []
    eps, d = run([1.0, 0.85, 0.86, 1.0, 1.0, 1.0])
    assert len(eps) == 1
    ep = eps[0]
    assert ep.start == d[1] and ep.opened_on == d[2] and ep.end == d[2] and ep.days == [d[2]]


def test_outage_opens_immediately():
    eps, d = run([1.0, 0.0, 1.0, 1.0])
    assert eps[0].start == d[1] and eps[0].opened_on == d[1] and eps[0].min_score == 0.0


def test_invalid_days_neither_count_nor_reset():
    # low, (gap), low -> opens; a gap inside an open episode keeps it open
    eps, d = run([0.85, None, 0.85, None, 0.5, 1.0, 1.0], [True, False, True, False, True, True, True])
    assert len(eps) == 1
    assert eps[0].start == d[0] and eps[0].opened_on == d[2] and eps[0].end == d[4]
    assert eps[0].days == d[2:5]


def test_close_requires_recovery_above_threshold_plus_margin():
    eps, _ = run([0.8, 0.8, 0.91, 0.92, 0.91, 0.8])  # 0.91 < 0.93: still open
    assert len(eps) == 1 and eps[0].end is None


def test_two_separate_episodes():
    eps, _ = run([0.8, 0.8, 1.0, 1.0, 1.0, 0.1, 1.0, 1.0])
    assert len(eps) == 2 and eps[1].min_score == 0.1


def test_start_date_is_respected():
    d = days(4)
    eps = detect.detect("S", d, [0.0, 0.0, 1.0, 1.0], [True] * 4, P, d[2])
    assert eps == []


def test_step_vs_ramp_separates_soiling_from_lost_string():
    rng = np.random.default_rng(1)
    x = np.arange(-40, 7)
    step = np.where(x >= 0, 0.83, 1.0) + rng.normal(0, 0.02, len(x))
    ramp = 1.0 - np.clip((x + 25) * 0.005, 0, None) + rng.normal(0, 0.02, len(x))
    s, r = detect.step_vs_ramp(x, step), detect.step_vs_ramp(x, ramp)
    assert s["step_sse"] < s["ramp_sse"] or s["ramp_slope"] > -0.002
    assert r["ramp_sse"] < r["step_sse"] and r["ramp_slope"] <= -0.002
