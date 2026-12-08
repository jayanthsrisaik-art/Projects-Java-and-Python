"""Deterministic discrete-event simulation of clients retrying against an overloaded service.

Model
-----
* Open-loop Poisson arrivals of *logical calls* at ``arrival_rate`` per second
  (users keep arriving whether or not the service is healthy).
* One service: ``workers`` parallel workers, exponential service times with
  mean ``service_mean`` (capacity = workers / service_mean requests/s), a FIFO
  queue of at most ``queue_limit`` attempts. A full queue rejects immediately
  (cheap 503, optionally with Retry-After).
* Incidents multiply service time (``slowdown``) and/or add a per-attempt
  error probability (``error_rate``) during [start, end).
* The client gives each attempt ``attempt_timeout`` seconds (capped by the
  call's remaining deadline). On timeout it abandons the attempt - but the
  server does *not* know: the queued attempt is still served later, which is
  wasted work. That is the mechanism behind metastable retry storms.
* ``propagate_deadline`` models the server receiving the attempt deadline
  (e.g. ``grpc-timeout``) and dropping already-expired attempts at dequeue
  time instead of serving them.

Every client decision goes through ``retrystorm.policy.CallState`` - the same
code ``retry_call`` uses - so the simulator measures the library, not a copy.

Randomness is split into independent seeded streams (arrivals, service, errors,
jitter) so that, for a seed, every policy sees the same arrival sequence.
"""

from __future__ import annotations

import heapq
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .backoff import Backoff
from .breaker import CircuitBreaker
from .budget import RetryBudget
from .policy import CallState, Outcome, RetryPolicy


@dataclass
class Incident:
    start: float
    end: float
    slowdown: float = 1.0
    error_rate: float = 0.0


@dataclass
class Scenario:
    name: str
    duration: float = 120.0
    arrival_rate: float = 150.0
    workers: int = 10
    service_mean: float = 0.05
    queue_limit: int = 2000
    attempt_timeout: float = 1.0
    call_deadline: float = 4.0
    base_error_rate: float = 0.0
    reject_retry_after: float | None = None
    network_delay: float = 0.002
    recovery_threshold: float = 0.9
    incidents: list[Incident] = field(default_factory=list)
    description: str = ""

    @property
    def capacity(self) -> float:
        return self.workers / self.service_mean

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Scenario":
        d = dict(d)
        d["incidents"] = [Incident(**i) for i in d.get("incidents", [])]
        s = cls(**d)
        s.validate()
        return s

    def validate(self) -> None:
        if self.duration <= 0 or self.arrival_rate <= 0:
            raise ValueError("duration and arrival_rate must be positive")
        if self.workers < 1 or self.service_mean <= 0 or self.queue_limit < 0:
            raise ValueError("workers >= 1, service_mean > 0, queue_limit >= 0 required")
        if self.attempt_timeout <= 0 or self.call_deadline <= 0:
            raise ValueError("timeouts must be positive")
        for i in self.incidents:
            if not (0 <= i.start < i.end) or i.slowdown <= 0 or not 0 <= i.error_rate <= 1:
                raise ValueError(f"bad incident {i}")


@dataclass
class PolicySpec:
    """JSON-friendly description of a client policy; builds fresh state per run."""

    name: str
    max_attempts: int = 1
    backoff: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    breaker: dict[str, Any] | None = None
    propagate_deadline: bool = False
    honour_retry_after: bool = True
    description: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PolicySpec":
        return cls(**d)

    def build(self, scenario: Scenario, rng: random.Random) -> RetryPolicy:
        return RetryPolicy(
            max_attempts=self.max_attempts,
            backoff=Backoff(rng=rng, **self.backoff) if self.backoff else None,
            budget=RetryBudget(**self.budget) if self.budget else None,
            breaker=CircuitBreaker(**self.breaker) if self.breaker else None,
            deadline=scenario.call_deadline,
            honour_retry_after=self.honour_retry_after,
        )


def load_scenario(path: str | Path) -> Scenario:
    return Scenario.from_dict(json.loads(Path(path).read_text()))


def load_policies(path: str | Path) -> list[PolicySpec]:
    data = json.loads(Path(path).read_text())
    specs = [PolicySpec.from_dict(p) for p in data["policies"]]
    names = [s.name for s in specs]
    if len(set(names)) != len(names):
        raise ValueError("duplicate policy names")
    return specs


# event kinds (ints keep heap tuples cheap and totally ordered)
ARRIVAL, SEND, DONE, TIMEOUT, RESPONSE = range(5)


@dataclass
class _Attempt:
    call: "_Call"
    sent: float
    expires: float
    pending: bool = True  # client still waiting for it


@dataclass
class _Call:
    cid: int
    arrived: float
    state: CallState
    outcome: str | None = None
    finished: float | None = None


class Simulation:
    def __init__(self, scenario: Scenario, spec: PolicySpec, seed: int) -> None:
        self.sc = scenario
        self.spec = spec
        base = random.Random(seed)
        self.rng_arrival = random.Random(base.getrandbits(64))
        self.rng_service = random.Random(base.getrandbits(64))
        self.rng_error = random.Random(base.getrandbits(64))
        self.rng_jitter = random.Random(base.getrandbits(64))
        self.policy = spec.build(scenario, self.rng_jitter)
        self.heap: list[tuple[float, int, int, Any]] = []
        self._seq = 0
        self.queue: list[_Attempt] = []  # FIFO via head index
        self._qhead = 0
        self.idle = scenario.workers
        self.calls: list[_Call] = []
        # counters
        self.attempts_sent = 0
        self.rejected_full = 0
        self.dropped_expired = 0
        self.busy_useful = 0.0
        self.busy_wasted = 0.0

    # ---------------------------------------------------------------- helpers
    def _push(self, t: float, kind: int, payload: Any) -> None:
        self._seq += 1
        heapq.heappush(self.heap, (t, self._seq, kind, payload))

    def _incident(self, t: float) -> tuple[float, float]:
        slow, err = 1.0, self.sc.base_error_rate
        for i in self.sc.incidents:
            if i.start <= t < i.end:
                slow *= i.slowdown
                err = 1 - (1 - err) * (1 - i.error_rate)
        return slow, err

    def _qlen(self) -> int:
        return len(self.queue) - self._qhead

    def _dequeue(self) -> _Attempt | None:
        if self._qhead >= len(self.queue):
            return None
        a = self.queue[self._qhead]
        self._qhead += 1
        if self._qhead > 4096 and self._qhead * 2 > len(self.queue):
            del self.queue[: self._qhead]
            self._qhead = 0
        return a

    # ---------------------------------------------------------------- client
    def _send(self, call: _Call, now: float) -> None:
        if not call.state.begin_attempt(now):
            self._finish(call, now, "breaker_open")
            return
        timeout = self.sc.attempt_timeout
        rem = call.state.remaining(now)
        if rem is not None:
            timeout = min(timeout, rem)
        att = _Attempt(call, now, now + timeout)
        self.attempts_sent += 1
        self._push(now + timeout, TIMEOUT, att)
        self._server_receive(att, now + self.sc.network_delay)

    def _client_result(self, att: _Attempt, outcome: Outcome, now: float, retry_after: float | None = None) -> None:
        if not att.pending:
            return
        att.pending = False
        call = att.call
        d = call.state.finish_attempt(outcome, now, retry_after)
        if outcome is Outcome.SUCCESS:
            self._finish(call, now, "success")
        elif d.retry:
            self._push(now + d.delay, SEND, call)
        else:
            self._finish(call, now, d.reason)

    def _finish(self, call: _Call, now: float, outcome: str) -> None:
        call.outcome = outcome
        call.finished = now

    # ---------------------------------------------------------------- server
    def _server_receive(self, att: _Attempt, now: float) -> None:
        if self.idle > 0:
            self._start_service(att, now)
        elif self._qlen() >= self.sc.queue_limit:
            self.rejected_full += 1
            self._push(now + self.sc.network_delay, RESPONSE, (att, Outcome.RETRYABLE, self.sc.reject_retry_after))
        else:
            self.queue.append(att)

    def _start_service(self, att: _Attempt, now: float) -> None:
        slow, err = self._incident(now)
        st = self.rng_service.expovariate(1.0 / (self.sc.service_mean * slow))
        failed = self.rng_error.random() < err
        self.idle -= 1
        self._push(now + st, DONE, (att, st, failed))

    def _next_from_queue(self, now: float) -> None:
        while self.idle > 0:
            att = self._dequeue()
            if att is None:
                return
            if self.spec.propagate_deadline and now >= att.expires:
                self.dropped_expired += 1
                continue
            self._start_service(att, now)

    # ---------------------------------------------------------------- loop
    def run(self, max_events: int = 50_000_000) -> dict[str, Any]:
        self._push(self.rng_arrival.expovariate(self.sc.arrival_rate), ARRIVAL, None)
        events = 0
        while self.heap:
            events += 1
            if events > max_events:
                raise RuntimeError("event limit exceeded")
            now, _, kind, payload = heapq.heappop(self.heap)
            if kind == ARRIVAL:
                call = _Call(len(self.calls), now, CallState(self.policy, now))
                self.calls.append(call)
                self._send(call, now)
                nxt = now + self.rng_arrival.expovariate(self.sc.arrival_rate)
                if nxt < self.sc.duration:
                    self._push(nxt, ARRIVAL, None)
            elif kind == SEND:
                self._send(payload, now)
            elif kind == TIMEOUT:
                self._client_result(payload, Outcome.TIMEOUT, now)
            elif kind == DONE:
                att, st, failed = payload
                self.idle += 1
                if att.pending:
                    self.busy_useful += st
                    out = Outcome.RETRYABLE if failed else Outcome.SUCCESS
                    self._push(now + self.sc.network_delay, RESPONSE, (att, out, None))
                else:
                    self.busy_wasted += st
                self._next_from_queue(now)
            elif kind == RESPONSE:
                att, out, ra = payload
                self._client_result(att, out, now, ra)
        return summarize(self)


def _percentile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def success_series(calls: list[_Call], duration: float, bucket: float = 1.0) -> list[float | None]:
    """Success share of calls by *arrival* bucket (None for an empty bucket)."""
    n = int(math.ceil(duration / bucket))
    tot = [0] * n
    ok = [0] * n
    for c in calls:
        if c.arrived >= duration:
            continue
        b = min(n - 1, int(c.arrived // bucket))
        tot[b] += 1
        ok[b] += c.outcome == "success"
    return [None if t == 0 else o / t for o, t in zip(ok, tot)]


def recovery_time(series: list[float | None], incident_end: float, threshold: float, bucket: float = 1.0) -> float | None:
    """Seconds after ``incident_end`` until every later bucket stays >= threshold.

    Returns None when the service never re-stabilises within the run.
    """
    start = int(math.ceil(incident_end / bucket))
    last_bad = None
    for i in range(start, len(series)):
        v = series[i]
        if v is not None and v < threshold:
            last_bad = i
    if last_bad is None:
        return 0.0
    if last_bad == len(series) - 1:
        return None
    return round((last_bad + 1) * bucket - incident_end, 6)


def summarize(sim: Simulation) -> dict[str, Any]:
    sc = sim.sc
    calls = sim.calls
    unresolved = sum(c.outcome is None for c in calls)
    if unresolved:
        raise AssertionError(f"{unresolved} calls never resolved")
    # Arrivals stop at ``duration``; calls arriving in the last ``call_deadline``
    # seconds see a system that is already draining, which would fake a
    # recovery. Time-sliced metrics therefore stop at duration - call_deadline.
    measured_until = max(0.0, sc.duration - sc.call_deadline)
    total = len(calls)
    succ = [c for c in calls if c.outcome == "success"]
    reasons: dict[str, int] = {}
    for c in calls:
        reasons[c.outcome] = reasons.get(c.outcome, 0) + 1
    lat = sorted(c.finished - c.arrived for c in succ)
    series = success_series(calls, measured_until)
    out: dict[str, Any] = {
        "scenario": sc.name,
        "measured_until_s": measured_until,
        "policy": sim.spec.name,
        "calls": total,
        "success_rate": round(len(succ) / total, 4) if total else None,
        "goodput_rps": round(len(succ) / sc.duration, 2),
        "attempts_sent": sim.attempts_sent,
        "amplification": round(sim.attempts_sent / total, 3) if total else None,
        "rejected_queue_full": sim.rejected_full,
        "dropped_expired": sim.dropped_expired,
        "wasted_work_share": round(sim.busy_wasted / (sim.busy_wasted + sim.busy_useful), 4)
        if (sim.busy_wasted + sim.busy_useful) > 0
        else 0.0,
        "latency_p50_ms": None if not lat else round(_percentile(lat, 0.5) * 1000, 1),
        "latency_p99_ms": None if not lat else round(_percentile(lat, 0.99) * 1000, 1),
        "outcomes": dict(sorted(reasons.items())),
    }
    if sc.incidents:
        inc = sc.incidents[0]
        def share(lo: float, hi: float) -> float | None:
            sel = [c for c in calls if lo <= c.arrived < hi]
            return None if not sel else round(sum(c.outcome == "success" for c in sel) / len(sel), 4)
        out["success_before"] = share(0, inc.start)
        out["success_during"] = share(inc.start, inc.end)
        out["success_after"] = share(inc.end, measured_until)
        out["recovery_s"] = recovery_time(series, inc.end, sc.recovery_threshold)
    if sim.policy.breaker is not None:
        out["breaker_transitions"] = len(sim.policy.breaker.transitions)
    if sim.policy.budget is not None:
        out["budget_denied"] = sim.policy.budget.denied
    out["series"] = [None if v is None else round(v, 3) for v in series]
    return out


def simulate(scenario: Scenario, spec: PolicySpec, seed: int) -> dict[str, Any]:
    return Simulation(scenario, spec, seed).run()
