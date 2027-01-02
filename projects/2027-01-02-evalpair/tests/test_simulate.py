import random

import pytest

from evalpair import simulate as sim


def test_mixed_null_population_effect_is_zero_and_gain_is_eight():
    rng = random.Random(0)
    for sc, want in (("mixed_null", 0.0), ("gain8", 0.08)):
        draws = [sim.draw_case(sc, rng) for _ in range(40000)]
        assert all(0 <= p <= 1 for d in draws for p in d)
        assert sum(b - a for a, b in draws) / len(draws) == pytest.approx(want, abs=0.004)


def test_naive_test_overrejects_under_mixed_null_while_paired_tests_hold_level():
    """The headline claim, on a small seeded run (deterministic)."""
    r = sim.run("mixed_null", n_cases=60, k=5, trials=400, seed=1)
    assert r.rate(r.reject_naive) > 0.10
    assert r.rate(r.reject_signflip) < 0.09
    assert r.rate(r.reject_boot) < 0.09
    assert r.reject_verdict <= min(r.reject_boot, r.reject_signflip)
    assert r.rate(r.cover_boot) > r.rate(r.cover_naive)


def test_run_is_reproducible():
    a = sim.run("identical", 20, 3, 30, seed=4)
    b = sim.run("identical", 20, 3, 30, seed=4)
    assert (a.reject_naive, a.reject_boot, a.reject_signflip) == (b.reject_naive, b.reject_boot, b.reject_signflip)
