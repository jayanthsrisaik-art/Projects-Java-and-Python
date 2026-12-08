import pytest

from retrystorm import CircuitBreaker
from retrystorm.breaker import CLOSED, HALF_OPEN, OPEN


def _fail(br, n, now=0.0):
    for _ in range(n):
        br.record(br.allow(now), False, now)


def make(**kw):
    d = dict(failure_threshold=0.5, window=10, min_calls=4, open_seconds=5.0, half_open_probes=2)
    d.update(kw)
    return CircuitBreaker(**d)


def test_needs_min_calls_before_opening():
    br = make()
    _fail(br, 3)
    assert br.state == CLOSED
    _fail(br, 1)
    assert br.state == OPEN


def test_failure_rate_below_threshold_stays_closed():
    br = make(window=10, min_calls=10)
    for i in range(100):
        br.record(br.allow(0), i % 3 != 0, 0)  # 1/3 failures < 0.5
    assert br.state == CLOSED


def test_open_rejects_until_timeout_then_half_open_limits_probes():
    br = make()
    _fail(br, 4, now=1.0)
    assert br.allow(3.0) is None and br.rejected == 1
    p1 = br.allow(6.0)
    assert br.state == HALF_OPEN and p1.probe
    p2 = br.allow(6.0)
    assert p2 is not None
    assert br.allow(6.0) is None  # only 2 probes in flight
    br.record(p1, True, 6.1)
    assert br.state == HALF_OPEN
    assert br.allow(6.1) is None  # 1 success + 1 in flight = probe quota used
    br.record(p2, True, 6.2)
    assert br.state == CLOSED


def test_probe_failure_reopens_and_restarts_timer():
    br = make()
    _fail(br, 4, now=0.0)
    p = br.allow(5.0)
    br.record(p, False, 5.5)
    assert br.state == OPEN
    assert br.allow(10.0) is None  # opened again at 5.5
    assert br.allow(10.5) is not None


def test_stale_results_are_ignored():
    br = make()
    slow = br.allow(0.0)  # admitted while closed
    _fail(br, 4, now=0.0)
    assert br.state == OPEN
    probe = br.allow(5.0)
    # the slow call from the old generation succeeds: must not count as a probe
    br.record(slow, True, 5.1)
    assert br.state == HALF_OPEN
    br.record(probe, False, 5.2)
    assert br.state == OPEN


def test_closing_clears_history():
    br = make()
    _fail(br, 4)
    a, b = br.allow(5), br.allow(5)
    br.record(a, True, 5)
    br.record(b, True, 5)
    assert br.state == CLOSED
    _fail(br, 3, now=6)
    assert br.state == CLOSED  # old failures were forgotten
    assert [s for _, s in br.transitions] == [OPEN, HALF_OPEN, CLOSED]


@pytest.mark.parametrize("kw", [dict(failure_threshold=0), dict(window=5, min_calls=6), dict(half_open_probes=0), dict(open_seconds=0)])
def test_rejects_bad_config(kw):
    with pytest.raises(ValueError):
        make(**kw)
