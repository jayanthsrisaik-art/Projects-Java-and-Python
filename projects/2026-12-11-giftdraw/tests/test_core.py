import collections
import itertools
import random

import pytest
from scipy.stats import chi2

from giftdraw import core
from giftdraw.core import Problem, build_problem


def random_problem(rng: random.Random, n: int, density: float) -> Problem:
    forbidden = frozenset((g, r) for g in range(n) for r in range(n) if g != r and rng.random() < density)
    return Problem(tuple(f"P{i}" for i in range(n)), forbidden)


def brute(problem: Problem, mode: str) -> list[tuple[int, ...]]:
    return [q for q in itertools.permutations(range(problem.n)) if problem.is_valid(q, mode)]


@pytest.mark.parametrize("mode", core.MODES)
def test_exact_counts_and_feasibility_match_brute_force(mode):
    rng = random.Random(11)
    seen_infeasible = seen_feasible = 0
    for _ in range(250):
        n = rng.randint(2, 7)
        p = random_problem(rng, n, rng.choice([0.1, 0.3, 0.5, 0.7]))
        valid = brute(p, mode)
        report = core.check(p, mode)
        assert report["feasible"] == bool(valid)
        if valid:
            seen_feasible += 1
            assert report["count"] == len(valid)
        else:
            seen_infeasible += 1
            assert report["reason"] in {"hall", "no_cycle"}
        counter = core.count_any if mode == "any" else core.count_cycles
        assert counter(p) == len(valid)
    assert seen_feasible > 30 and seen_infeasible > 30


def test_hall_certificate_is_a_real_violation():
    rng = random.Random(5)
    checked = 0
    for _ in range(400):
        p = random_problem(rng, rng.randint(2, 9), 0.6)
        hv = core.hall_violation(p)
        if hv is None:
            continue
        s, ns = hv
        neighbours = {r for g in s for r in range(p.n) if p.allowed(g, r)}
        assert set(ns) == neighbours
        assert len(ns) < len(s)
        checked += 1
    assert checked > 50


def test_household_only_instances_follow_the_half_rule():
    # with only household constraints, a draw (and a single loop) exists iff no
    # household holds more than half of the people
    rng = random.Random(3)
    for _ in range(150):
        n = rng.randint(2, 10)
        households = [rng.choice("abc") if rng.random() < 0.8 else None for _ in range(n)]
        p = build_problem([f"P{i}" for i in range(n)], households)
        sizes = collections.Counter(h for h in households if h)
        expected = max(sizes.values(), default=1) <= n / 2
        assert core.check(p, "any")["feasible"] == expected
        assert core.check(p, "cycle")["feasible"] == expected


def test_messages_name_the_people_involved():
    p = build_problem(["Ana", "Ben", "Cai", "Dev", "Eli"], ["f", "f", "f", None, None])
    report = core.check(p)
    assert not report["feasible"] and report["reason"] == "hall"
    assert report["givers"] == ["Ana", "Ben", "Cai"]
    assert report["receivers"] == ["Dev", "Eli"]
    lonely = build_problem(["A", "B", "C"], exclusions=[("A", "B"), ("A", "C")])
    assert core.check(lonely)["message"] == "A is not allowed to give to anyone."
    assert core.check(build_problem(["Solo"]))["reason"] == "too_few"


def test_cycle_mode_can_be_impossible_when_any_mode_is_not():
    # A and B may only give to each other: fine for 'any', impossible as one loop
    p = build_problem(list("ABCD"), exclusions=[("A", "C"), ("A", "D"), ("B", "C"), ("B", "D")])
    assert core.check(p, "any")["feasible"]
    report = core.check(p, "cycle")
    assert not report["feasible"] and report["reason"] == "no_cycle"
    with pytest.raises(core.Infeasible):
        core.sample(p, "cycle", random.Random(0))


@pytest.mark.parametrize("mode,tries,method", [
    ("any", core.REJECTION_TRIES, "rejection"), ("any", 0, "exact"),
    ("cycle", core.REJECTION_TRIES, "rejection"), ("cycle", 0, "exact"),
])
def test_uniform_samplers_pass_chi_square(mode, tries, method):
    p = build_problem(list("ABCDEF"), ["x", "x", "y", "y", None, None], [("E", "F")])
    valid = brute(p, mode)
    rng = random.Random(2024)
    n_samples = 30 * len(valid)
    counts = collections.Counter()
    for _ in range(n_samples):
        a, got = core.sample(p, mode, rng, tries=tries)
        assert got == method
        counts[tuple(a)] += 1
    assert set(counts) <= set(valid)
    expected = n_samples / len(valid)
    stat = sum((counts[v] - expected) ** 2 / expected for v in valid)
    assert stat < chi2.ppf(0.999, len(valid) - 1)


def test_hat_draw_baseline_is_measurably_biased():
    p = build_problem(list("ABCD"))
    valid = brute(p, "any")
    rng = random.Random(1)
    counts = collections.Counter(tuple(core.hat_draw(p, rng)[0]) for _ in range(18_000))
    expected = 18_000 / len(valid)
    stat = sum((counts[v] - expected) ** 2 / expected for v in valid)
    assert stat > chi2.ppf(0.999999, len(valid) - 1)


def test_large_and_tight_instances_fall_back_and_stay_valid():
    rng = random.Random(9)
    names = [f"P{i}" for i in range(150)]
    households = [f"h{i // 4}" for i in range(150)]
    p = build_problem(names, households)
    for mode in core.MODES:
        a, method = core.sample(p, mode, rng)
        assert p.is_valid(a, mode) and method == "rejection"
    # no rejection budget: n > exact limits -> approximate fallback, still valid
    p20 = build_problem(names[:20], households[:20])
    for mode in core.MODES:
        a, method = core.sample(p20, mode, rng, tries=0)
        assert p20.is_valid(a, mode) and method == "approximate"


def min_changes_brute(p: Problem, old: list[int], mode: str) -> int:
    return min(sum(1 for g in range(p.n) if q[g] != old[g]) for q in brute(p, mode))


def test_withdrawal_repair_changes_the_fewest_givers():
    rng = random.Random(77)
    trials = 0
    while trials < 120:
        n = rng.randint(4, 8)
        full = random_problem(rng, n, rng.choice([0.1, 0.3, 0.5]))
        if not core.check(full)["feasible"]:
            continue
        before, _ = core.sample(full, "any", rng)
        x = rng.randrange(n)
        keep = [i for i in range(n) if i != x]
        sub = Problem(tuple(full.names[i] for i in keep),
                      frozenset((keep.index(g), keep.index(r)) for g, r in full.forbidden if g != x and r != x))
        if not core.check(sub)["feasible"]:
            with pytest.raises(core.Infeasible):
                core.repair_withdrawal(sub, [-1] * sub.n, rng)
            continue
        old = [keep.index(before[g]) if before[g] != x else -1 for g in keep]
        after, method = core.repair_withdrawal(sub, old, rng)
        assert method == "min_change" and sub.is_valid(after)
        changed = sum(1 for g in range(sub.n) if after[g] != old[g])
        assert changed == min_changes_brute(sub, old, "any")
        assert changed >= 1  # the giver who had x must change
        trials += 1


def test_cycle_withdrawal_splices_the_loop_when_allowed():
    p = build_problem(list("ABCDE"))
    old = [1, 2, 3, 4, 0]  # A->B->C->D->E->A
    # C withdraws: B had C, so B -> D closes the loop with one change
    sub = build_problem(list("ABDE"))
    after, method = core.repair_withdrawal(sub, [1, -1, 3, 0], random.Random(0), "cycle")
    assert method == "min_change" and after == [1, 2, 3, 0] and sub.is_valid(after, "cycle")
    assert p.is_valid(old, "cycle")
    # if B may not give to D, a segment of the loop is moved instead: 3 changes, still one loop
    sub2 = build_problem(list("ABDE"), exclusions=[("B", "D")])
    after2, method2 = core.repair_withdrawal(sub2, [1, -1, 3, 0], random.Random(0), "cycle")
    assert method2 == "min_change" and sub2.is_valid(after2, "cycle")
    assert sum(1 for g, r in enumerate(after2) if r != [1, -1, 3, 0][g]) == 3
    # when no splice or segment move exists the loop is redrawn
    sub3 = build_problem(list("ABDE"), exclusions=[("B", "D"), ("B", "E"), ("B", "A")])
    with pytest.raises(core.Infeasible):
        core.repair_withdrawal(sub3, [1, -1, 3, 0], random.Random(0), "cycle")


def test_cycle_withdrawal_is_minimal_whenever_it_claims_to_be():
    rng = random.Random(8)
    claimed = redrawn = 0
    while claimed + redrawn < 150:
        n = rng.randint(4, 8)
        full = random_problem(rng, n, rng.choice([0.2, 0.4, 0.5]))
        if not core.check(full, "cycle")["feasible"]:
            continue
        before, _ = core.sample(full, "cycle", rng)
        x = rng.randrange(n)
        keep = [i for i in range(n) if i != x]
        sub = Problem(tuple(full.names[i] for i in keep),
                      frozenset((keep.index(g), keep.index(r)) for g, r in full.forbidden if g != x and r != x))
        if not core.check(sub, "cycle")["feasible"]:
            continue
        old = [keep.index(before[g]) if before[g] != x else -1 for g in keep]
        after, method = core.repair_withdrawal(sub, old, rng, "cycle")
        assert sub.is_valid(after, "cycle")
        best = min_changes_brute(sub, old, "cycle")
        changed = sum(1 for g in range(sub.n) if after[g] != old[g])
        if method == "min_change":
            claimed += 1
            assert changed == best and changed in (1, 3)
        else:
            redrawn += 1
            assert best > 3  # a redraw only happens when no 1- or 3-change repair exists
    assert claimed > 100


@pytest.mark.parametrize("mode", core.MODES)
def test_late_joiner_is_spliced_in_with_one_change(mode):
    rng = random.Random(4)
    for _ in range(50):
        names = [f"P{i}" for i in range(8)]
        households = [rng.choice("ab") for _ in range(7)] + [None]
        p = build_problem(names, households)
        sub = build_problem(names[:7], households[:7])
        if not core.check(sub, mode)["feasible"]:
            continue
        before, _ = core.sample(sub, mode, rng)
        old = before + [-1]
        after, method = core.insert_late_joiner(p, old, 7, rng, mode)
        assert method == "splice" and p.is_valid(after, mode)
        assert sum(1 for g in range(7) if after[g] != old[g]) == 1


def test_late_joiner_falls_back_when_no_splice_exists():
    # Z may only give to A and only receive from A: splicing Z into a pair is impossible
    names = list("ABCZ")
    ex = [("Z", "B"), ("Z", "C"), ("B", "Z"), ("C", "Z")]
    p = build_problem(names, exclusions=ex)
    old = [1, 2, 0, -1]  # A->B->C->A
    after, method = core.insert_late_joiner(p, old, 3, random.Random(0), "any")
    assert method == "min_change" and p.is_valid(after)
    assert after[0] == 3 and after[3] == 0


def test_build_problem_validates_input():
    with pytest.raises(ValueError):
        build_problem(["A", "A"])
    with pytest.raises(ValueError):
        build_problem(["A", "B"], exclusions=[("A", "Q")])
    with pytest.raises(ValueError):
        build_problem(["A", "B"], ["x"])
    # households compare case- and space-insensitively
    p = build_problem(["A", "B", "C"], [" Rao", "rao ", None])
    assert not p.allowed(0, 1) and not p.allowed(1, 0) and p.allowed(0, 2)
