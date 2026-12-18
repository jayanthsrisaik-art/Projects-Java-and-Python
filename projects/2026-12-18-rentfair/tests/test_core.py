import random
from fractions import Fraction

import pytest

from rentfair import core
from helpers import brute_maximin, random_bids


def test_hungarian_matches_brute_force():
    rng = random.Random(11)
    for _ in range(400):
        n = rng.randint(2, 7)
        V = random_bids(rng, n, rng.randint(n, 10_000), palette=range(0, 50))
        a = core.max_welfare_assignment(V)
        assert sorted(a) == list(range(n))
        assert core.welfare(V, a) == core.welfare(V, core.brute_force_assignment(V))


def test_two_people_closed_form():
    # A bids x for room 0, B bids y < x: A gets room 0 at (x + y) / 2, equal surplus.
    R = 100_000
    for x, y in [(70_000, 40_000), (60_001, 60_000), (100_000, 0)]:
        sol = core.solve([[x, R - x], [y, R - y]], R)
        assert sol.room_of == [0, 1]
        assert sol.prices_exact[0] == Fraction(x + y, 2)
        assert sol.utilities_exact[0] == sol.utilities_exact[1]


@pytest.mark.parametrize("nonneg", [False, True])
def test_maximin_equals_brute_force_on_scaled_instances(nonneg):
    # Scaling bids and rent by n makes the maximin utilities integral, so the
    # exhaustive integer search must find exactly the same optimum.
    rng = random.Random(5 if nonneg else 6)
    checked = 0
    for _ in range(120):
        n = 3
        R0 = rng.randint(3, 12)
        V = [[v * n for v in row] for row in random_bids(rng, n, R0)]
        R = R0 * n
        room_of = core.max_welfare_assignment(V)
        u = core.ef_utilities(V, room_of, R, nonnegative=nonneg)
        best = brute_maximin(V, R, nonneg)
        if u is None:
            assert best is None
            continue
        assert best == min(u)
        checked += 1
    assert checked > 100


def test_exact_solution_is_envy_free_and_rounded_within_a_cent():
    rng = random.Random(7)
    for _ in range(1500):
        n = rng.randint(2, 8)
        R = rng.randint(n, 900_000)
        V = random_bids(rng, n, R, palette=range(0, 30))
        sol = core.solve(V, R)
        assert sum(sol.prices_exact) == R
        assert core.max_envy(V, sol.room_of, sol.prices_exact) == 0
        assert sum(sol.prices_cents) == R
        assert sol.max_envy_cents <= 1
        assert all(abs(sol.prices_cents[j] - sol.prices_exact[j]) < 1 for j in range(n))
        if not sol.warnings or "negative prices allowed" not in sol.warnings[0]:
            assert min(sol.prices_cents) >= 0


def test_nonnegative_costs_little_and_only_binds_when_needed():
    rng = random.Random(8)
    for _ in range(800):
        n = rng.randint(2, 6)
        R = rng.randint(n, 50_000)
        V = random_bids(rng, n, R, palette=range(0, 40))
        free = core.solve(V, R, allow_negative=True)
        nn = core.solve(V, R)
        assert nn.min_utility_exact <= free.min_utility_exact
        if min(free.prices_exact) >= 0:
            assert nn.utilities_exact == free.utilities_exact


def test_maximin_beats_any_favoured_vertex():
    rng = random.Random(9)
    for _ in range(300):
        n = rng.randint(2, 6)
        R = rng.randint(n, 10_000)
        V = random_bids(rng, n, R)
        sol = core.solve(V, R, allow_negative=True)
        for f in range(n):
            fav = core.ef_utilities(V, sol.room_of, R, favour=f)
            assert min(fav) <= sol.min_utility_exact
            assert core.max_envy(V, sol.room_of, core.prices_from_utilities(V, sol.room_of, fav)) == 0


def test_utilities_do_not_depend_on_which_optimal_assignment_is_used():
    # With ties in welfare, every optimal assignment gives each person the same
    # maximin utility (EF prices make everyone indifferent among optimal rooms).
    from itertools import permutations
    rng = random.Random(12)
    found = 0
    for _ in range(3000):
        n = rng.randint(2, 4)
        R = n * 6
        V = random_bids(rng, n, R, palette=(0, 1, 2))
        best = max(core.welfare(V, list(p)) for p in permutations(range(n)))
        optimal = [list(p) for p in permutations(range(n)) if core.welfare(V, list(p)) == best]
        if len(optimal) < 2:
            continue
        found += 1
        ref = core.ef_utilities(V, optimal[0], R)
        for perm in optimal[1:]:
            assert core.ef_utilities(V, perm, R) == ref
            assert core.ef_utilities(V, perm, R, nonnegative=True) == core.ef_utilities(V, optimal[0], R, nonnegative=True)
    assert found > 100


def test_identical_flat_bids_give_equal_split():
    R = 100_001
    n = 3
    row = core.equal_split_prices(n, R)
    sol = core.solve([row[:] for _ in range(n)], R)
    assert sorted(sol.prices_cents) == sorted(row)
    assert sol.max_envy_cents <= 1


def test_known_infeasible_nonnegative_instance_falls_back_with_warning():
    V = [[14037, 27979, 25563, 46338, 411583], [12155, 62520, 42062, 51357, 357406],
         [23034, 81642, 48736, 191406, 180682], [36146, 59309, 116872, 73516, 239657],
         [15243, 90502, 28862, 191015, 199878]]
    room_of = core.max_welfare_assignment(V)
    assert core.ef_utilities(V, room_of, 525500, nonnegative=True) is None
    sol = core.solve(V, 525500)
    assert any("non-negative" in w for w in sol.warnings)
    assert min(sol.prices_cents) < 0 and sol.max_envy_cents == 0


@pytest.mark.parametrize("bids,rent,msg", [
    ([[1, 1]], 2, "at least 2"),
    ([[1, 1], [2]], 2, "one per room"),
    ([[1, 1], [3, -1]], 2, "negative"),
    ([[1, 1], [1, 2]], 2, "sums to 3"),
    ([[1.5, 0.5], [1, 1]], 2, "non-integer"),
    ([[1, 1], [1, 1]], 0, "positive"),
])
def test_validation(bids, rent, msg):
    with pytest.raises(core.BidError, match=msg):
        core.solve(bids, rent)


def test_explain_rows_show_no_better_room():
    V = [[150000, 90000, 60000], [120000, 110000, 70000], [100000, 100000, 100000]]
    sol = core.solve(V, 300000)
    for i in range(3):
        rows = core.explain(V, sol, i)
        mine = next(r for r in rows if r["yours"])
        assert all(r["your_surplus_cents"] <= mine["your_surplus_cents"] for r in rows)
        assert mine["your_surplus_cents"] == sol.utilities_cents[i]


def test_baselines_sum_to_rent():
    V = [[150000, 90000, 60000], [120000, 110000, 70000], [100000, 100000, 100000]]
    assert core.equal_split_prices(3, 100) == [34, 33, 33]
    assert sum(core.mean_bid_prices(V, 300000)) == 300000
