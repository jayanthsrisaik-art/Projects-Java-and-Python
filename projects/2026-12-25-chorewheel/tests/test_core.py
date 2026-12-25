import random
from datetime import date, timedelta

import pytest

from chorewheel.core import (
    DONE, SKIPPED, Away, Chore, House, Member, Record, apply_done, eligible, empty_ledger,
    ledger, plan_balanced, plan_round_robin, plan_wheel, project, split_obligation,
)

D0 = date(2026, 3, 2)


def house(**kw):
    members = kw.get("members") or [Member(1, "A"), Member(2, "B"), Member(3, "C")]
    chores = kw.get("chores") or [Chore(1, "dishes", 20, 1, D0), Chore(2, "vacuum", 30, 7, D0)]
    return House(members, chores, kw.get("aways", []))


def test_occurs_on_respects_start_and_period():
    c = Chore(1, "x", 10, 3, D0)
    assert [c.occurs_on(D0 + timedelta(days=k)) for k in range(-1, 7)] == [
        False, True, False, False, True, False, False, True]


def test_obligation_split_by_share():
    h = house(members=[Member(1, "A", 1.0), Member(2, "B", 0.5)])
    assert split_obligation(h, 30, [1, 2]) == {1: 20.0, 2: 10.0}


def test_balances_sum_to_zero_and_credit_the_doer():
    h = house()
    recs = [Record(1, D0, DONE, 1, 1), Record(1, D0 + timedelta(1), DONE, 1, 2), Record(2, D0, DONE, 3, 3)]
    led = ledger(h, recs)
    assert sum(led.balance.values()) == pytest.approx(0)
    assert led.credit == {1: 20, 2: 20, 3: 30}
    assert led.obligation[1] == pytest.approx(70 / 3)


def test_away_and_excluded_members_owe_nothing():
    h = house(chores=[Chore(1, "cook", 30, 1, D0, frozenset({3}))], aways=[Away(2, D0, D0)])
    assert eligible(h, h.chore(1), D0) == [1]
    led = ledger(h, [Record(1, D0, DONE, 1, 1)])
    assert led.balance == {1: 0, 2: 0, 3: 0}


def test_left_member_is_not_eligible_from_leave_day():
    h = house(members=[Member(1, "A"), Member(2, "B", left=D0)])
    assert eligible(h, h.chore(1), D0) == [1]
    assert eligible(h, h.chore(1), D0 - timedelta(1)) == [1, 2]


def test_new_member_owes_nothing_for_history_before_joining():
    h = house(members=[Member(1, "A"), Member(2, "B"), Member(3, "C", joined=D0 + timedelta(2))])
    recs = [Record(1, D0, DONE, 1, 1), Record(1, D0 + timedelta(1), DONE, 2, 2)]
    led = ledger(h, recs)
    assert led.balance == {1: 0, 2: 0, 3: 0}
    assert eligible(h, h.chore(1), D0 + timedelta(1)) == [1, 2]
    assert eligible(h, h.chore(1), D0 + timedelta(2)) == [1, 2, 3]


def test_skipped_occurrence_has_no_ledger_effect_and_is_not_replanned():
    h = house()
    recs = [Record(1, D0, SKIPPED, 1, None)]
    assert ledger(h, recs).max_abs() == 0
    plan = plan_balanced(h, recs, D0, 1)
    assert [(a.chore_id, a.day) for a in plan] == [(2, D0)]


def test_balanced_plan_pays_back_debt_first():
    h = house(chores=[Chore(1, "dishes", 20, 1, D0)])
    # A did dishes three days running: B and C should get the next ones
    recs = [Record(1, D0 + timedelta(k), DONE, 1, 1) for k in range(3)]
    plan = plan_balanced(h, recs, D0 + timedelta(3), 3)
    assert [a.assignee for a in plan][:2] == [2, 3]  # tie between B and C broken by id
    assert 1 not in [a.assignee for a in plan]


def test_pin_is_respected_and_rest_of_plan_compensates():
    h = house(chores=[Chore(1, "dishes", 20, 1, D0)])
    free = plan_balanced(h, [], D0, 6)
    pinned = plan_balanced(h, [], D0, 6, pins={(1, D0): 2, (1, D0 + timedelta(1)): 2})
    assert pinned[0].assignee == 2 and pinned[0].pinned and pinned[1].assignee == 2
    # over the six days everyone still does two
    for plan in (free, pinned):
        assert sorted(a.assignee for a in plan) == [1, 1, 2, 2, 3, 3]


def test_pin_for_unavailable_member_is_dropped_with_a_note():
    h = house(aways=[Away(2, D0, D0)])
    plan = plan_balanced(h, [], D0, 1, pins={(1, D0): 2})
    a = next(a for a in plan if a.chore_id == 1)
    assert a.assignee != 2 and not a.pinned and "pin dropped" in a.note


def test_nobody_available_is_reported():
    h = house(members=[Member(1, "A")], aways=[Away(1, D0, D0 + timedelta(1))])
    plan = plan_balanced(h, [], D0, 1)
    assert all(a.assignee is None and a.note == "nobody available" for a in plan)


def test_stickiness_keeps_previous_assignee_within_tolerance():
    h = house(chores=[Chore(1, "dishes", 20, 1, D0)])
    # B and C did one each, so A is the fair pick today: projected A 0, C +20
    recs = [Record(1, D0 - timedelta(2), DONE, 2, 2), Record(1, D0 - timedelta(1), DONE, 3, 3)]
    prev = {(1, D0): 3}  # yesterday's plan had C
    assert plan_balanced(h, recs, D0, 1, previous=prev)[0].assignee == 1
    assert plan_balanced(h, recs, D0, 1, previous=prev, stickiness=10)[0].assignee == 1
    assert plan_balanced(h, recs, D0, 1, previous=prev, stickiness=25)[0].assignee == 3


def test_exact_tie_keeps_previous_assignee():
    h = house(chores=[Chore(1, "dishes", 20, 1, D0)])
    assert plan_balanced(h, [], D0, 1)[0].assignee == 1
    assert plan_balanced(h, [], D0, 1, previous={(1, D0): 3})[0].assignee == 3


def test_projection_equals_ledger_after_doing_the_plan():
    h = house()
    plan = plan_balanced(h, [], D0, 10)
    recs = [Record(a.chore_id, a.day, DONE, a.assignee, a.assignee) for a in plan]
    assert project(h, [], plan).balance == pytest.approx(ledger(h, recs).balance)


def _random_house(seed, exclusions):
    r = random.Random(seed)
    n = r.randint(2, 6)
    members = [Member(i + 1, f"m{i}", r.choice([1, 1, 0.5, 0.75])) for i in range(n)]
    chores = [Chore(j + 1, f"c{j}", r.randint(5, 60), r.choice([1, 2, 3, 7]), D0,
                    frozenset(x for x in range(1, n + 1) if exclusions and r.random() < 0.3))
              for j in range(r.randint(1, 8))]
    aways = []
    for _ in range(r.randint(0, 4)):
        s = r.randrange(60)
        aways.append(Away(r.randint(1, n), D0 + timedelta(s), D0 + timedelta(s + r.randrange(10))))
    return House(members, chores, aways)


@pytest.mark.parametrize("exclusions", [False, True])
def test_balance_stays_within_one_largest_chore_on_random_houses(exclusions):
    # Empirical property (not a proof): checked on 150 fixed random houses over 90 days.
    for seed in range(150):
        h = _random_house(seed, exclusions)
        biggest = max(c.minutes for c in h.chores)
        led = empty_ledger(h)
        for a in plan_balanced(h, [], D0, 90):
            if a.assignee is not None:
                apply_done(h, led, h.chore(a.chore_id), a.day, a.assignee)
                assert led.max_abs() <= biggest + 1e-9, seed


def test_round_robin_rotates_and_skips_away_members():
    h = house(chores=[Chore(1, "dishes", 20, 1, D0)], aways=[Away(2, D0 + timedelta(1), D0 + timedelta(1))])
    assert [a.assignee for a in plan_round_robin(h, [], D0, 4)] == [1, 3, 1, 2]


def test_round_robin_continues_from_history():
    h = house(chores=[Chore(1, "dishes", 20, 1, D0)])
    recs = [Record(1, D0, DONE, 2, 2)]
    assert [a.assignee for a in plan_round_robin(h, recs, D0 + timedelta(1), 2)] == [3, 1]


def test_wheel_rotates_weekly():
    h = house(chores=[Chore(1, "a", 10, 7, D0), Chore(2, "b", 10, 7, D0)])
    plan = plan_wheel(h, [], D0, 14, epoch=D0)
    assert [(a.chore_id, a.assignee) for a in plan] == [(1, 1), (2, 2), (1, 2), (2, 3)]
