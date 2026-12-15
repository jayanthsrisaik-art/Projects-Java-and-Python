"""Deterministic discrete-event simulation of workers sharing a counter under a lock.

Each worker repeatedly does a read-modify-write increment of one key in a
:class:`FencedStore`, guarded by a lease from a :class:`LockService`. Both
services run the real code on in-memory SQLite, driven by the simulated clock.

Faults injected:

* process pauses (GC, VM steal, swapping) at a random point in the critical
  section, including *after* the client's own lease check;
* network delay with occasional spikes on every message;
* client clock drift (each client's local clock runs at ``1 + drift``).

The correctness measure is **lost updates**: increments a worker saw
acknowledged by the store minus the final counter value.
"""

from __future__ import annotations

import heapq
import math
import random
from dataclasses import asdict, dataclass, field, replace
from typing import Generator, Iterator

from .locks import Lease, LockService
from .store import FencedStore, StaleTokenError

LOCK = "counter-lock"
KEY = "counter"


@dataclass(frozen=True)
class Strategy:
    name: str
    use_lock: bool
    client_check: bool  # check local lease deadline before read and before write
    fence_reads: bool
    fence_writes: bool


STRATEGIES: dict[str, Strategy] = {
    s.name: s
    for s in [
        Strategy("no-lock", False, False, False, False),
        Strategy("lease", True, False, False, False),
        Strategy("lease+check", True, True, False, False),
        Strategy("fence-writes", True, False, False, True),
        Strategy("fence-rw", True, False, True, True),
        Strategy("check+fence-rw", True, True, True, True),
    ]
}


@dataclass(frozen=True)
class SimConfig:
    workers: int = 5
    duration: float = 30.0         # seconds of simulated time in which workers start new increments
    ttl: float = 0.5               # lease TTL
    net_delay: tuple = (0.001, 0.005)
    net_spike_p: float = 0.01      # probability a single message is delayed by a spike
    net_spike: tuple = (0.05, 0.6)
    pause_p: float = 0.05          # probability a critical section contains one process pause
    pause: tuple = (0.1, 2.0)      # log-uniform pause length
    compute: float = 0.002         # time to compute the new value
    think: tuple = (0.0, 0.02)     # idle time between increments
    clock_drift: float = 0.0       # each client's clock rate error drawn from [-d, +d]
    assumed_drift: float = 0.01    # drift bound the client check assumes
    check_margin: float = 0.05     # safety margin the client check subtracts


SCENARIOS: dict[str, SimConfig] = {
    "calm": SimConfig(pause_p=0.0, net_spike_p=0.0),
    "gc-pauses": SimConfig(),
    "slow-network": SimConfig(pause_p=0.0, net_spike_p=0.05),
    "drifting-clocks": SimConfig(clock_drift=0.5),
}


@dataclass
class Metrics:
    strategy: str
    scenario: str
    seed: int
    acked: int = 0              # increments acknowledged to workers
    final_value: int = 0
    lost_updates: int = 0
    rejected_reads: int = 0     # fenced reads refused by the store
    rejected_writes: int = 0    # fenced writes refused by the store
    client_aborts: int = 0      # critical sections abandoned by the client's own check
    acquisitions: int = 0
    expired_writes: int = 0     # accepted writes sent by a holder whose lease had expired (service clock)
    pauses: int = 0
    sim_seconds: float = 0.0

    @property
    def throughput(self) -> float:
        return self.acked / self.sim_seconds if self.sim_seconds else 0.0

    def as_dict(self) -> dict:
        d = asdict(self)
        d["throughput"] = round(self.throughput, 3)
        d["sim_seconds"] = round(self.sim_seconds, 6)
        return d


class _Scheduler:
    def __init__(self) -> None:
        self.now = 0.0
        self._q: list = []
        self._seq = 0

    def spawn(self, gen: Iterator[float], at: float = 0.0) -> None:
        heapq.heappush(self._q, (at, self._seq, gen))
        self._seq += 1

    def run(self) -> None:
        while self._q:
            t, _, gen = heapq.heappop(self._q)
            self.now = t
            try:
                dt = next(gen)
            except StopIteration:
                continue
            if dt < 0 or math.isnan(dt):
                raise ValueError("negative delay")
            heapq.heappush(self._q, (t + dt, self._seq, gen))
            self._seq += 1


def _log_uniform(rng: random.Random, lo: float, hi: float) -> float:
    return math.exp(rng.uniform(math.log(lo), math.log(hi)))


def simulate(strategy: str | Strategy, cfg: SimConfig, seed: int, scenario: str = "custom") -> Metrics:
    strat = STRATEGIES[strategy] if isinstance(strategy, str) else strategy
    sched = _Scheduler()
    clock = lambda: sched.now  # noqa: E731
    locks = LockService(clock=clock, assume_clock_reset=False)
    store = FencedStore(clock=clock, audit=False)
    m = Metrics(strat.name, scenario, seed)
    master = random.Random(seed)

    def worker(wid: int, rng: random.Random, drift: float) -> Generator[float, None, None]:
        owner = f"w{wid}"

        def local() -> float:
            return sched.now * (1.0 + drift)

        def net() -> float:
            d = rng.uniform(*cfg.net_delay)
            if cfg.net_spike_p and rng.random() < cfg.net_spike_p:
                d += rng.uniform(*cfg.net_spike)
            return d

        while sched.now < cfg.duration:
            lease: Lease | None = None
            deadline = math.inf
            if strat.use_lock:
                sent_local = local()  # measure from send time, not receive time
                yield net()
                res = locks.acquire(LOCK, owner, cfg.ttl)
                yield net()
                if not isinstance(res, Lease):
                    # back off until the service says the lease ends, plus jitter
                    yield min(res.retry_after, cfg.ttl) + rng.uniform(0.0, 0.01)
                    continue
                lease = res
                m.acquisitions += 1
                deadline = sent_local + cfg.ttl * (1.0 - cfg.assumed_drift) - cfg.check_margin

            # one process pause per critical section with probability pause_p,
            # at a uniformly chosen point: 0 = before read, 1 = after read, 2 = after the write check
            pause_at = rng.randrange(3) if (cfg.pause_p and rng.random() < cfg.pause_p) else -1

            def maybe_pause(point: int):
                if point == pause_at:
                    m.pauses += 1
                    return _log_uniform(rng, *cfg.pause)
                return 0.0

            token = lease.token if lease else None
            ok = True
            yield maybe_pause(0)
            if strat.client_check and local() >= deadline:
                m.client_aborts += 1
                ok = False
            if ok:
                yield net()
                try:
                    r = store.read(KEY, token=token if strat.fence_reads else None, reader=owner)
                    value = r.value or 0
                except StaleTokenError:
                    m.rejected_reads += 1
                    ok = False
                yield net()
            if ok:
                yield maybe_pause(1)
                yield cfg.compute
                if strat.client_check and local() >= deadline:
                    m.client_aborts += 1
                    ok = False
            if ok:
                yield maybe_pause(2)
                yield net()
                expired = lease is not None and (
                    locks.status(LOCK).token != lease.token or sched.now >= lease.expires_at
                )
                try:
                    store.write(KEY, value + 1, token=token if strat.fence_writes else None, writer=owner)
                    accepted = True
                    if expired:
                        m.expired_writes += 1
                except StaleTokenError:
                    m.rejected_writes += 1
                    accepted = False
                yield net()
                if accepted:
                    m.acked += 1
            if lease is not None:
                yield net()
                locks.release(LOCK, owner, lease.token)
                yield net()
            yield rng.uniform(*cfg.think)

    for wid in range(cfg.workers):
        wrng = random.Random(master.getrandbits(64))
        drift = wrng.uniform(-cfg.clock_drift, cfg.clock_drift) if cfg.clock_drift else 0.0
        sched.spawn(worker(wid, wrng, drift), at=wrng.uniform(0.0, 0.01))
    sched.run()

    m.sim_seconds = sched.now
    m.final_value = store.read(KEY).value or 0
    m.lost_updates = m.acked - m.final_value
    locks.close()
    store.close()
    return m


def config_from_dict(d: dict) -> SimConfig:
    base = SCENARIOS.get(d.get("scenario", ""), SimConfig())
    overrides = {k: (tuple(v) if isinstance(v, list) else v) for k, v in d.get("overrides", {}).items()}
    return replace(base, **overrides)
