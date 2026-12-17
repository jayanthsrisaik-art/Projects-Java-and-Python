import dataclasses

import pytest

from treeroll import store, verify
from treeroll.closure import build_closure
from treeroll.simulate import simulate


@pytest.fixture(scope="module")
def world():
    events, facts = simulate(n_nodes=120, days=400, seed=4)
    res = build_closure(events)
    return events, facts, res.rows


def _db(rows, events, facts):
    conn = store.connect()
    store.load(conn, rows, facts, events)
    return conn


def test_clean_build_passes_every_check(world):
    events, facts, rows = world
    checks = verify.run_all(_db(rows, events, facts), rows, events, facts)
    assert checks.pop("dates_checked") > 50
    assert checks == {k: 0 for k in checks}


def test_checks_catch_a_missing_row(world):
    events, facts, rows = world
    victim = next(r for r in rows if r.depth == 1 and r.valid_to != "9999-12-31")
    broken = [r for r in rows if r != victim]
    conn = _db(broken, events, facts)
    days = verify.check_dates(events)
    assert verify.closure_vs_replay(broken, events, days) > 0
    assert verify.rollup_vs_brute(conn, events, facts) > 0


def test_checks_catch_an_overlapping_interval(world):
    events, facts, rows = world
    closed = next(r for r in rows if r.depth > 0 and r.valid_to != "9999-12-31")
    stretched = [dataclasses.replace(r, valid_to="9999-12-31") if r == closed else r
                 for r in rows]
    conn = _db(stretched, events, facts)
    assert verify.rollup_vs_brute(conn, events, facts) > 0
    assert verify.closure_vs_replay(stretched, events, verify.check_dates(events)) > 0
