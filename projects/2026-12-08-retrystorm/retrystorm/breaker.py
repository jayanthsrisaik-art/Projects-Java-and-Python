"""Count-based circuit breaker with generation-stamped permits.

CLOSED     every call is admitted; the last ``window`` results are kept and the
           breaker opens once at least ``min_calls`` are recorded and the
           failure share reaches ``failure_threshold``.
OPEN       calls are rejected without being sent, for ``open_seconds``.
HALF_OPEN  at most ``half_open_probes`` calls are in flight as probes. When
           that many probes have succeeded the breaker closes; any probe
           failure reopens it.

Results of calls admitted under an earlier state are matched against the
permit's generation and ignored when stale, so a slow call admitted while
CLOSED cannot close (or reopen) a breaker that has since moved on.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


@dataclass(frozen=True)
class Permit:
    generation: int
    probe: bool


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: float = 0.5,
        window: int = 20,
        min_calls: int = 10,
        open_seconds: float = 5.0,
        half_open_probes: int = 3,
    ) -> None:
        if not 0 < failure_threshold <= 1:
            raise ValueError("failure_threshold must be in (0, 1]")
        if window < 1 or not 1 <= min_calls <= window:
            raise ValueError("need window >= 1 and 1 <= min_calls <= window")
        if half_open_probes < 1 or open_seconds <= 0:
            raise ValueError("half_open_probes >= 1 and open_seconds > 0 required")
        self.failure_threshold = failure_threshold
        self.window = window
        self.min_calls = min_calls
        self.open_seconds = open_seconds
        self.half_open_probes = half_open_probes
        self.state = CLOSED
        self.generation = 0
        self._results: deque[bool] = deque(maxlen=window)
        self._opened_at = 0.0
        self._probes_in_flight = 0
        self._probe_successes = 0
        self.transitions: list[tuple[float, str]] = []
        self.rejected = 0

    def _move(self, state: str, now: float) -> None:
        self.state = state
        self.generation += 1
        self._results.clear()
        self._probes_in_flight = 0
        self._probe_successes = 0
        if state == OPEN:
            self._opened_at = now
        self.transitions.append((now, state))

    def current_state(self, now: float) -> str:
        if self.state == OPEN and now >= self._opened_at + self.open_seconds:
            self._move(HALF_OPEN, now)
        return self.state

    def allow(self, now: float) -> Permit | None:
        state = self.current_state(now)
        if state == CLOSED:
            return Permit(self.generation, probe=False)
        if state == HALF_OPEN and self._probes_in_flight + self._probe_successes < self.half_open_probes:
            self._probes_in_flight += 1
            return Permit(self.generation, probe=True)
        self.rejected += 1
        return None

    def record(self, permit: Permit, ok: bool, now: float) -> None:
        if permit.generation != self.generation:
            return  # stale result from an earlier state
        if self.state == CLOSED:
            self._results.append(ok)
            n = len(self._results)
            if n >= self.min_calls:
                failures = n - sum(self._results)
                if failures / n >= self.failure_threshold:
                    self._move(OPEN, now)
        elif self.state == HALF_OPEN and permit.probe:
            self._probes_in_flight -= 1
            if not ok:
                self._move(OPEN, now)
            else:
                self._probe_successes += 1
                if self._probe_successes >= self.half_open_probes:
                    self._move(CLOSED, now)
