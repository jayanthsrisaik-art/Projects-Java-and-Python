import random

import pytest

from retrystorm import Backoff


def test_exponential_growth_and_cap():
    b = Backoff(base=0.1, cap=1.0, multiplier=2.0, jitter="none")
    assert [round(b.delay(n), 6) for n in range(1, 7)] == [0.1, 0.2, 0.4, 0.8, 1.0, 1.0]


def test_huge_retry_number_does_not_overflow():
    b = Backoff(base=0.1, cap=3.0, jitter="none")
    assert b.delay(10_000) == 3.0


@pytest.mark.parametrize("mode", ["full", "equal"])
def test_jitter_stays_within_bounds(mode):
    b = Backoff(base=0.1, cap=2.0, jitter=mode, rng=random.Random(7))
    for n in range(1, 8):
        exp = b.exponential(n)
        lo = 0.0 if mode == "full" else exp / 2
        for _ in range(200):
            d = b.delay(n)
            assert lo <= d <= exp


def test_full_jitter_actually_spreads_values():
    b = Backoff(base=1.0, cap=1.0, jitter="full", rng=random.Random(1))
    vals = [b.delay(1) for _ in range(2000)]
    # uniform(0,1): mean ~0.5, both halves well populated
    assert 0.45 < sum(vals) / len(vals) < 0.55
    assert sum(v < 0.5 for v in vals) > 800


def test_decorrelated_uses_previous_delay_and_cap():
    b = Backoff(base=0.1, cap=1.0, jitter="decorrelated", rng=random.Random(3))
    prev = None
    for n in range(1, 50):
        d = b.delay(n, prev)
        upper = 0.3 if prev is None else max(0.1, prev * 3)
        assert 0.1 <= d <= min(1.0, upper) + 1e-12
        prev = d


def test_same_seed_same_sequence():
    a = Backoff(jitter="full", rng=random.Random(42))
    b = Backoff(jitter="full", rng=random.Random(42))
    assert [a.delay(n) for n in range(1, 10)] == [b.delay(n) for n in range(1, 10)]


@pytest.mark.parametrize("kwargs", [dict(base=0), dict(cap=0.01, base=0.1), dict(multiplier=0.5), dict(jitter="wild")])
def test_rejects_bad_config(kwargs):
    with pytest.raises(ValueError):
        Backoff(**kwargs)


def test_retry_number_starts_at_one():
    with pytest.raises(ValueError):
        Backoff().delay(0)
