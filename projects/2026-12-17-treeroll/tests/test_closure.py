import pytest

from helpers import ev
from treeroll.closure import (
    ClosureRow,
    build_closure,
    pairs_from_parents,
    pairs_valid_on,
    parents_as_of,
)
from treeroll.events import OPEN_END
from treeroll.simulate import simulate

BASE = [
    ev("r", None, "2024-01-01"),
    ev("a", "r", "2024-01-01"),
    ev("b", "a", "2024-01-01"),
    ev("c", "r", "2024-01-01"),
]


def rows_for(res, desc):
    return [r for r in res.rows if r.descendant == desc]


def test_moving_a_subtree_closes_and_opens_rows_for_every_descendant():
    res = build_closure(BASE + [ev("a", "c", "2024-02-01")])
    assert not res.issues
    assert sorted(rows_for(res, "b")) == sorted([
        ClosureRow("b", "b", 0, "2024-01-01", OPEN_END),
        ClosureRow("a", "b", 1, "2024-01-01", OPEN_END),  # a stays b's parent: one row
        ClosureRow("r", "b", 2, "2024-01-01", "2024-02-01"),
        ClosureRow("c", "b", 2, "2024-02-01", OPEN_END),
        ClosureRow("r", "b", 3, "2024-02-01", OPEN_END),  # same ancestor, new depth
    ])
    assert pairs_valid_on(res.rows, "2024-01-31") == pairs_from_parents(
        {"r": None, "a": "r", "b": "a", "c": "r"})


def test_retire_and_reactivate():
    res = build_closure(BASE + [ev("b", None, "2024-03-01", "retire"),
                                ev("b", "c", "2024-05-01")])
    assert not res.issues
    b = sorted(rows_for(res, "b"), key=lambda r: (r.valid_from, r.depth))
    assert ("b", "b", 0, "2024-01-01", "2024-03-01") in [tuple(vars(r).values()) for r in b]
    assert not any(r.valid_from <= "2024-04-01" < r.valid_to for r in b)
    assert ClosureRow("c", "b", 1, "2024-05-01", OPEN_END) in b


def test_noop_is_a_warning_and_changes_nothing():
    res = build_closure(BASE + [ev("b", "a", "2024-02-01")])
    assert [i.kind for i in res.issues] == ["noop"]
    assert not res.rejected_days
    assert sorted(res.rows) == sorted(build_closure(BASE).rows)


@pytest.mark.parametrize("bad, kind", [
    ([ev("a", "b", "2024-02-01")], "cycle"),
    ([ev("c", "zzz", "2024-02-01")], "orphan"),
    ([ev("a", None, "2024-02-01", "retire")], "retired-with-children"),
    ([ev("q", None, "2024-02-01", "retire")], "unknown-node"),
    ([ev("c", "a", "2024-02-01"), ev("c", "b", "2024-02-01")], "duplicate"),
])
def test_bad_day_is_rejected_atomically(bad, kind):
    good_same_day = ev("d", "r", "2024-02-01")  # valid, but shares the bad day
    later = ev("e", "c", "2024-03-01")
    res = build_closure(BASE + bad + [good_same_day, later])
    assert kind in {i.kind for i in res.issues if i.is_error}
    assert res.rejected_days == ["2024-02-01"]
    # whole batch rolled back: identical to never having received that day
    assert sorted(res.rows) == sorted(build_closure(BASE + [later]).rows)


def test_rejected_day_can_cascade_into_later_days():
    res = build_closure(BASE + [ev("d", "zzz", "2024-02-01"), ev("x", "r", "2024-02-01"),
                                ev("y", "x", "2024-03-01")])
    assert res.rejected_days == ["2024-02-01", "2024-03-01"]  # y's parent x never arrived
    assert [i.kind for i in res.issues if i.date == "2024-03-01"] == ["orphan"]


def test_cycle_names_only_the_nodes_that_closed_it():
    res = build_closure(BASE + [ev("a", "b", "2024-02-01")])
    assert [(i.node, i.kind) for i in res.issues] == [("a", "cycle")]


def test_parent_and_child_moving_on_the_same_day():
    res = build_closure(BASE + [ev("a", "c", "2024-02-01"), ev("b", "r", "2024-02-01"),
                                ev("c", "b", "2024-02-01")])
    # a->c, c->b, b->r : chain r <- b <- c <- a, valid
    assert not res.rejected_days
    assert pairs_valid_on(res.rows, "2024-02-01") == pairs_from_parents(
        {"r": None, "b": "r", "c": "b", "a": "c"})


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
def test_incremental_equals_full_rebuild_and_independent_replay(seed):
    events, _ = simulate(n_nodes=150, days=500, seed=seed, fact_rate=0.0)
    inc, full = build_closure(events), build_closure(events, full=True)
    assert not inc.issues
    assert sorted(inc.rows) == sorted(full.rows)
    assert inc.recomputed_chains < full.recomputed_chains / 5
    for day in sorted({e.valid_from for e in events})[::5]:
        assert pairs_valid_on(inc.rows, day) == pairs_from_parents(parents_as_of(events, day))
    assert all(r.valid_from < r.valid_to for r in inc.rows)
    # at most one row per (ancestor, descendant) on any day
    day = "2024-09-15"
    valid = [(r.ancestor, r.descendant) for r in inc.rows if r.valid_from <= day < r.valid_to]
    assert len(valid) == len(set(valid))
