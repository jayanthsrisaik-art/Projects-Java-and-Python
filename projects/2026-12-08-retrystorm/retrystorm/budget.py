"""Retry budget: retries may only be a bounded fraction of original requests.

Every original request deposits ``ratio`` tokens; every retry withdraws one.
A small time-based allowance (``min_per_sec``) lets a low-traffic client
still retry occasionally. The balance is capped at ``cap`` so a long quiet
period cannot bank an unbounded retry burst. With ``ratio=0.1`` the retry
traffic a client can add is at most ~10% of its own traffic (plus the floor),
whatever the failure rate - which is what stops retry amplification.
"""

from __future__ import annotations

# Ten deposits of 0.1 sum to 0.9999999999999999; without slack a 10% budget
# would pay for 99 retries per 1000 requests instead of 100.
_EPS = 1e-9


class RetryBudget:
    def __init__(
        self,
        ratio: float = 0.1,
        min_per_sec: float = 1.0,
        cap: float = 10.0,
        initial: float | None = None,
    ) -> None:
        if ratio < 0 or min_per_sec < 0:
            raise ValueError("ratio and min_per_sec must be >= 0")
        if cap < 1:
            raise ValueError("cap must be >= 1 or no retry could ever be paid for")
        self.ratio = ratio
        self.min_per_sec = min_per_sec
        self.cap = cap
        self.tokens = cap if initial is None else min(cap, max(0.0, initial))
        self._last: float | None = None
        self.deposits = 0
        self.withdrawn = 0
        self.denied = 0

    def _accrue(self, now: float) -> None:
        if self._last is not None and now > self._last:
            self.tokens = min(self.cap, self.tokens + (now - self._last) * self.min_per_sec)
        if self._last is None or now > self._last:
            self._last = now

    def deposit(self, now: float) -> None:
        """Record an original (non-retry) request."""
        self._accrue(now)
        self.tokens = min(self.cap, self.tokens + self.ratio)
        self.deposits += 1

    def try_withdraw(self, now: float) -> bool:
        """Pay for one retry; False means the budget is exhausted."""
        self._accrue(now)
        if self.tokens >= 1.0 - _EPS:
            self.tokens = max(0.0, self.tokens - 1.0)
            self.withdrawn += 1
            return True
        self.denied += 1
        return False
