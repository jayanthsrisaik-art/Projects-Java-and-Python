import pytest

from conftest import FakeClock
from retrystorm import (
    Backoff,
    CallState,
    CircuitBreaker,
    Outcome,
    RetryBudget,
    RetryError,
    RetryPolicy,
    Retryable,
    retry_call,
)


def test_success_first_try_no_sleep():
    clk = FakeClock()
    assert retry_call(lambda ctx: ctx.number, RetryPolicy(max_attempts=3), clock=clk, sleep=clk.sleep) == 1
    assert clk.sleeps == []


def test_retries_with_backoff_then_succeeds():
    clk = FakeClock()
    calls = []

    def fn(ctx):
        calls.append(ctx.number)
        if ctx.number < 3:
            raise Retryable("503")
        return "ok"

    pol = RetryPolicy(max_attempts=5, backoff=Backoff(base=0.1, cap=10, jitter="none"))
    assert retry_call(fn, pol, clock=clk, sleep=clk.sleep) == "ok"
    assert calls == [1, 2, 3]
    assert clk.sleeps == pytest.approx([0.1, 0.2])


def test_gives_up_after_max_attempts_with_reason():
    clk = FakeClock()
    def fn(ctx):
        raise ConnectionError("reset")
    with pytest.raises(RetryError) as ei:
        retry_call(fn, RetryPolicy(max_attempts=3), clock=clk, sleep=clk.sleep)
    assert ei.value.reason == "max_attempts" and ei.value.attempts == 3
    assert isinstance(ei.value.last, ConnectionError)


def test_fatal_errors_are_not_retried_and_reraised():
    clk = FakeClock()
    n = []
    def fn(ctx):
        n.append(1)
        raise KeyError("bad request")
    with pytest.raises(KeyError):
        retry_call(fn, RetryPolicy(max_attempts=5), clock=clk, sleep=clk.sleep)
    assert len(n) == 1


def test_retry_after_overrides_shorter_backoff_and_is_clamped():
    clk = FakeClock()
    def fn(ctx):
        if ctx.number == 1:
            raise Retryable("429", retry_after=2.5)
        if ctx.number == 2:
            raise Retryable("429", retry_after=999)
        return "ok"
    pol = RetryPolicy(max_attempts=3, backoff=Backoff(base=0.1, jitter="none"), max_retry_after=5.0)
    retry_call(fn, pol, clock=clk, sleep=clk.sleep)
    assert clk.sleeps == [2.5, 5.0]


def test_retry_after_ignored_when_not_honoured():
    clk = FakeClock()
    def fn(ctx):
        if ctx.number == 1:
            raise Retryable("429", retry_after=9)
        return "ok"
    retry_call(fn, RetryPolicy(max_attempts=2, honour_retry_after=False), clock=clk, sleep=clk.sleep)
    assert clk.sleeps == []


def test_deadline_stops_retry_that_would_land_too_late_and_is_propagated():
    clk = FakeClock(100.0)
    seen = []
    def fn(ctx):
        seen.append(ctx.remaining())
        clk.t += 1.5  # each attempt takes 1.5 s
        raise TimeoutError()
    pol = RetryPolicy(max_attempts=10, backoff=Backoff(base=1.0, cap=1.0, jitter="none"), deadline=5.0)
    with pytest.raises(RetryError) as ei:
        retry_call(fn, pol, clock=clk, sleep=clk.sleep)
    assert ei.value.reason == "deadline"
    # attempt 1 at t=100 (5.0 left), attempt 2 at 102.5 (2.5 left); after it t=104 and 104+1 >= 105
    assert seen == [5.0, 2.5]


def test_budget_denial_and_token_not_spent_when_giving_up_anyway():
    budget = RetryBudget(ratio=0.0, min_per_sec=0.0, cap=1.0, initial=1.0)
    pol = RetryPolicy(max_attempts=2, budget=budget)
    s = CallState(pol, 0.0)
    assert s.begin_attempt(0.0)
    assert s.finish_attempt(Outcome.TIMEOUT, 0.0).retry
    assert s.begin_attempt(0.0)
    # max_attempts reached: decided before the budget, so nothing is withdrawn
    assert s.finish_attempt(Outcome.TIMEOUT, 0.0).reason == "max_attempts"
    assert budget.withdrawn == 1 and budget.denied == 0
    s2 = CallState(pol, 0.0)
    s2.begin_attempt(0.0)
    assert s2.finish_attempt(Outcome.RETRYABLE, 0.0).reason == "budget"


def test_breaker_open_fails_fast_without_calling():
    clk = FakeClock()
    br = CircuitBreaker(failure_threshold=0.5, window=4, min_calls=2, open_seconds=10)
    pol = RetryPolicy(max_attempts=1, breaker=br)
    called = []
    def bad(ctx):
        called.append(1)
        raise Retryable()
    for _ in range(2):
        with pytest.raises(RetryError):
            retry_call(bad, pol, clock=clk, sleep=clk.sleep)
    with pytest.raises(RetryError) as ei:
        retry_call(bad, pol, clock=clk, sleep=clk.sleep)
    assert ei.value.reason == "breaker_open" and ei.value.attempts == 0
    assert len(called) == 2


def test_fatal_counts_as_healthy_for_breaker():
    br = CircuitBreaker(failure_threshold=0.5, window=4, min_calls=2, open_seconds=10)
    pol = RetryPolicy(max_attempts=1, breaker=br)
    for _ in range(5):
        s = CallState(pol, 0.0)
        s.begin_attempt(0.0)
        s.finish_attempt(Outcome.FATAL, 0.0)
    assert br.state == "closed"


def test_finished_call_cannot_send_again():
    s = CallState(RetryPolicy(max_attempts=1), 0.0)
    s.begin_attempt(0.0)
    s.finish_attempt(Outcome.SUCCESS, 0.0)
    with pytest.raises(RuntimeError):
        s.begin_attempt(0.0)


def test_policy_validation():
    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError):
        RetryPolicy(deadline=0)
