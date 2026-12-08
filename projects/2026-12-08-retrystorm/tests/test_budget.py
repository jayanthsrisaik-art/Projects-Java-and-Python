import pytest

from retrystorm import RetryBudget


def test_retries_bounded_by_ratio_of_requests():
    b = RetryBudget(ratio=0.1, min_per_sec=0.0, cap=5.0, initial=0.0)
    granted = 0
    for i in range(1000):
        b.deposit(0.0)
        if b.try_withdraw(0.0):  # every request fails and wants a retry
            granted += 1
    assert granted == 100  # exactly 10% of 1000 originals (0.1 * 10 = 1 token)
    assert b.denied == 900


def test_balance_is_capped():
    b = RetryBudget(ratio=1.0, min_per_sec=0.0, cap=3.0, initial=0.0)
    for _ in range(100):
        b.deposit(0.0)
    assert b.tokens == 3.0
    assert [b.try_withdraw(0.0) for _ in range(4)] == [True, True, True, False]


def test_time_floor_accrues_and_caps():
    b = RetryBudget(ratio=0.0, min_per_sec=2.0, cap=4.0, initial=0.0)
    assert not b.try_withdraw(0.0)
    assert b.try_withdraw(0.5)  # 1 token after 0.5 s at 2/s
    assert not b.try_withdraw(0.5)
    assert b.try_withdraw(100.0)  # capped at 4, not 200
    assert b.tokens == pytest.approx(3.0)


def test_time_going_backwards_is_ignored():
    b = RetryBudget(ratio=0.0, min_per_sec=1.0, cap=10.0, initial=0.0)
    b.try_withdraw(10.0)
    b.try_withdraw(5.0)  # must not subtract or add
    assert b.tokens == 0.0


def test_starts_full_by_default():
    b = RetryBudget(ratio=0.1, cap=10.0)
    assert b.tokens == 10.0


@pytest.mark.parametrize("kwargs", [dict(ratio=-1), dict(min_per_sec=-1), dict(cap=0.5)])
def test_rejects_bad_config(kwargs):
    with pytest.raises(ValueError):
        RetryBudget(**kwargs)
