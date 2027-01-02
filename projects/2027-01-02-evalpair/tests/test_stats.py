import itertools
import math
import random

import pytest

from evalpair import stats


def brute_signflip(a, b):
    diffs = [cb[0] / cb[1] - ca[0] / ca[1] for ca, cb in zip(a, b)]
    nz = [d for d in diffs if d != 0]
    obs = abs(sum(diffs))
    hits = sum(abs(sum(s * x for s, x in zip(signs, nz))) >= obs - 1e-12
               for signs in itertools.product((1, -1), repeat=len(nz)))
    return hits / 2 ** len(nz)


@pytest.mark.parametrize("seed", range(6))
def test_exact_signflip_matches_brute_force(seed):
    rng = random.Random(seed)
    k = rng.choice([1, 3, 5])
    n = rng.randint(4, 12)
    a = [(rng.randint(0, k), k) for _ in range(n)]
    b = [(rng.randint(0, k), k) for _ in range(n)]
    p, method = stats.signflip_test(a, b)
    assert method == "exact"
    assert p == pytest.approx(brute_signflip(a, b), abs=1e-12)


def test_signflip_k1_is_exact_mcnemar():
    # 9 discordant pairs, all in B's favour: two-sided exact binomial p = 2 * 0.5**9
    a = [(0, 1)] * 9 + [(1, 1)] * 20
    b = [(1, 1)] * 9 + [(1, 1)] * 20
    p, _ = stats.signflip_test(a, b)
    assert p == pytest.approx(2 * 0.5 ** 9)


def test_signflip_handles_unequal_sample_counts_and_no_difference():
    a = [(1, 2), (2, 3), (0, 1)]
    assert stats.signflip_test(a, a) == (1.0, "exact")
    b = [(2, 2), (3, 3), (1, 1)]
    p, method = stats.signflip_test(a, b)
    assert method == "exact" and p == pytest.approx(0.25)


def test_signflip_monte_carlo_fallback_agrees_with_exact():
    rng = random.Random(3)
    a = [(rng.randint(0, 5), 5) for _ in range(40)]
    b = [(min(5, x + rng.choice([0, 0, 1])), 5) for x, _ in a]
    exact, m1 = stats.signflip_test(a, b)
    mc, m2 = stats.signflip_test(a, b, n_perm=20000, max_grid=0)
    assert (m1, m2) == ("exact", "monte_carlo")
    assert abs(exact - mc) < 0.01


def test_bootstrap_ci_reproducible_and_contains_mean():
    diffs = [0.2, -0.4, 0.0, 0.6, 0.2, 0.0, -0.2, 0.4, 0.8, 0.0]
    ci1 = stats.bootstrap_ci(diffs, seed=7)
    assert ci1 == stats.bootstrap_ci(diffs, seed=7)
    assert ci1[0] < stats.mean(diffs) < ci1[1]
    assert stats.bootstrap_ci([0.5, 0.5]) == (0.5, 0.5)


def test_naive_pooled_z_matches_hand_computation():
    a = [(3, 5), (2, 5)]  # 5/10
    b = [(4, 5), (4, 5)]  # 8/10
    diff, p, (lo, hi) = stats.naive_pooled_z(a, b)
    pooled = 13 / 20
    z = 0.3 / math.sqrt(pooled * (1 - pooled) * (2 / 10))
    assert diff == pytest.approx(0.3)
    assert p == pytest.approx(2 * (1 - stats.NormalDist().cdf(z)))
    assert lo < 0.3 < hi


def test_cases_needed_and_holm():
    assert stats.cases_needed(0.3, 0.05) == math.ceil(((1.959964 + 0.841621) * 0.3 / 0.05) ** 2)
    assert stats.cases_needed(0.0, 0.05) is None
    adj = stats.holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adj == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})
