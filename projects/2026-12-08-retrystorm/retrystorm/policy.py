"""Retry policy = attempts cap + backoff + budget + breaker + overall deadline.

``CallState`` is the clock-agnostic core: it never sleeps, it only answers
"may I send?" and "should I retry, and after how long?". The discrete-event
simulator drives it with simulated time; ``retry_call`` drives it with a real
clock and ``time.sleep``.

Order of checks for a retry (cheapest-to-undo first, budget last so that a
retry we were going to abandon anyway never spends a token):

1. outcome is SUCCESS / FATAL                      -> stop
2. attempts used == max_attempts                   -> stop ("max_attempts")
3. delay = max(backoff, Retry-After)               (Retry-After only if honoured)
4. now + delay would pass the overall deadline     -> stop ("deadline")
5. retry budget has no token                       -> stop ("budget")
"""

from __future__ import annotations

import enum
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .backoff import Backoff
from .breaker import CircuitBreaker, Permit
from .budget import RetryBudget


class Outcome(enum.Enum):
    SUCCESS = "success"
    RETRYABLE = "retryable"  # 429/503, connection reset, ...
    TIMEOUT = "timeout"      # we stopped waiting; the server may still be working
    FATAL = "fatal"          # 4xx validation errors etc.: retrying cannot help


@dataclass
class RetryPolicy:
    max_attempts: int = 3
    backoff: Backoff | None = None  # None = retry immediately
    budget: RetryBudget | None = None
    breaker: CircuitBreaker | None = None
    deadline: float | None = None  # seconds for the whole logical call
    honour_retry_after: bool = True
    max_retry_after: float = 30.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.deadline is not None and self.deadline <= 0:
            raise ValueError("deadline must be positive")


@dataclass
class Decision:
    retry: bool
    delay: float = 0.0
    reason: str = ""


@dataclass
class CallState:
    policy: RetryPolicy
    started: float
    attempts: int = 0
    last_delay: float | None = None
    finished: str | None = None
    _permit: Permit | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.policy.budget is not None:
            self.policy.budget.deposit(self.started)

    @property
    def deadline_at(self) -> float | None:
        d = self.policy.deadline
        return None if d is None else self.started + d

    def remaining(self, now: float) -> float | None:
        at = self.deadline_at
        return None if at is None else max(0.0, at - now)

    def begin_attempt(self, now: float) -> bool:
        """Ask the breaker for permission. False = fail fast, do not send."""
        if self.finished:
            raise RuntimeError("call already finished: " + self.finished)
        breaker = self.policy.breaker
        if breaker is not None:
            permit = breaker.allow(now)
            if permit is None:
                self.finished = "breaker_open"
                return False
            self._permit = permit
        self.attempts += 1
        return True

    def finish_attempt(self, outcome: Outcome, now: float, retry_after: float | None = None) -> Decision:
        p = self.policy
        if p.breaker is not None and self._permit is not None:
            # FATAL means the server answered correctly; it is not a health signal.
            p.breaker.record(self._permit, outcome in (Outcome.SUCCESS, Outcome.FATAL), now)
            self._permit = None
        if outcome is Outcome.SUCCESS:
            return self._stop("success")
        if outcome is Outcome.FATAL:
            return self._stop("fatal")
        if self.attempts >= p.max_attempts:
            return self._stop("max_attempts")
        delay = 0.0
        if p.backoff is not None:
            delay = p.backoff.delay(self.attempts, self.last_delay)
        if retry_after is not None and p.honour_retry_after:
            delay = max(delay, min(retry_after, p.max_retry_after))
        at = self.deadline_at
        if at is not None and now + delay >= at:
            return self._stop("deadline")
        if p.budget is not None and not p.budget.try_withdraw(now):
            return self._stop("budget")
        self.last_delay = delay
        return Decision(True, delay, "retry")

    def _stop(self, reason: str) -> Decision:
        self.finished = reason
        return Decision(False, 0.0, reason)


# ---------------------------------------------------------------- sync API


class Retryable(Exception):
    """Raise from your callable to signal a retryable failure.

    ``retry_after`` (seconds) is honoured when the policy allows it, e.g.
    parsed from an HTTP ``Retry-After`` header.
    """

    def __init__(self, message: str = "", retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RetryError(Exception):
    def __init__(self, reason: str, attempts: int, last: BaseException | None) -> None:
        super().__init__(f"gave up after {attempts} attempt(s): {reason}")
        self.reason = reason
        self.attempts = attempts
        self.last = last


@dataclass
class AttemptContext:
    number: int
    deadline_at: float | None
    clock: Callable[[], float]

    def remaining(self) -> float | None:
        """Time left for the whole call - forward it to the server (deadline propagation)."""
        if self.deadline_at is None:
            return None
        return max(0.0, self.deadline_at - self.clock())


def default_classify(exc: BaseException) -> Outcome:
    if isinstance(exc, Retryable):
        return Outcome.RETRYABLE
    if isinstance(exc, TimeoutError):
        return Outcome.TIMEOUT
    if isinstance(exc, (ConnectionError,)):
        return Outcome.RETRYABLE
    return Outcome.FATAL


def retry_call(
    fn: Callable[[AttemptContext], Any],
    policy: RetryPolicy,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    classify: Callable[[BaseException], Outcome] = default_classify,
) -> Any:
    """Call ``fn`` under ``policy``. Returns its value or raises.

    FATAL errors are re-raised unchanged; every other way of giving up raises
    ``RetryError`` carrying the reason and the last exception.
    """
    state = CallState(policy, clock())
    last: BaseException | None = None
    while True:
        now = clock()
        if not state.begin_attempt(now):
            raise RetryError("breaker_open", state.attempts, last)
        try:
            value = fn(AttemptContext(state.attempts, state.deadline_at, clock))
        except Exception as exc:  # noqa: BLE001 - classified below
            last = exc
            outcome = classify(exc)
            decision = state.finish_attempt(outcome, clock(), getattr(exc, "retry_after", None))
            if outcome is Outcome.FATAL:
                raise
            if not decision.retry:
                raise RetryError(decision.reason, state.attempts, last) from exc
            if decision.delay > 0:
                sleep(decision.delay)
            continue
        state.finish_attempt(Outcome.SUCCESS, clock())
        return value
