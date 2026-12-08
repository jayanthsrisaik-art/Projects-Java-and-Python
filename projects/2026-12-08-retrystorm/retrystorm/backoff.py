"""Exponential backoff with the common jitter strategies.

Delays follow ``min(cap, base * multiplier ** (n - 1))`` for retry ``n``
(1 = first retry). Jitter spreads retries that would otherwise land in
synchronised waves:

* ``none``          the exponential value itself
* ``full``          uniform(0, exp)
* ``equal``         exp/2 + uniform(0, exp/2)
* ``decorrelated``  min(cap, uniform(base, 3 * previous_delay))
"""

from __future__ import annotations

import random

JITTER_MODES = ("none", "full", "equal", "decorrelated")


class Backoff:
    def __init__(
        self,
        base: float = 0.1,
        cap: float = 5.0,
        multiplier: float = 2.0,
        jitter: str = "full",
        rng: random.Random | None = None,
    ) -> None:
        if base <= 0 or cap <= 0:
            raise ValueError("base and cap must be positive")
        if cap < base:
            raise ValueError("cap must be >= base")
        if multiplier < 1:
            raise ValueError("multiplier must be >= 1")
        if jitter not in JITTER_MODES:
            raise ValueError(f"jitter must be one of {JITTER_MODES}, got {jitter!r}")
        self.base = base
        self.cap = cap
        self.multiplier = multiplier
        self.jitter = jitter
        self.rng = rng or random.Random()

    def exponential(self, retry_number: int) -> float:
        if retry_number < 1:
            raise ValueError("retry_number starts at 1")
        # Guard the power so huge retry numbers do not overflow.
        exp = self.base
        for _ in range(retry_number - 1):
            exp *= self.multiplier
            if exp >= self.cap:
                return self.cap
        return min(self.cap, exp)

    def delay(self, retry_number: int, previous: float | None = None) -> float:
        exp = self.exponential(retry_number)
        if self.jitter == "none":
            return exp
        if self.jitter == "full":
            return self.rng.uniform(0.0, exp)
        if self.jitter == "equal":
            return exp / 2 + self.rng.uniform(0.0, exp / 2)
        prev = previous if previous is not None else self.base
        return min(self.cap, self.rng.uniform(self.base, max(self.base, prev * 3)))
