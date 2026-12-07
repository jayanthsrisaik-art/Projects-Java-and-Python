"""Shuffle + per-partition hash join, simulating a distributed join on one machine.

A *router* decides which partition(s) each row is sent to.  Every router here
keeps the invariant that each (left row, matching right row) pair meets in
exactly one partition, and — for LEFT joins — that each left row lands in
exactly one partition holding *all* of its key's right rows.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .plan import JOIN_TYPES, Plan
from .table import Table, key_hash

MASK = (1 << 64) - 1


class Router:
    name = "router"

    def __init__(self, partitions: int, join_type: str):
        if join_type not in JOIN_TYPES:
            raise ValueError(f"join_type must be one of {JOIN_TYPES}")
        if not isinstance(partitions, int) or partitions < 1:
            raise ValueError("partitions must be an integer >= 1")
        self.partitions = partitions
        self.join_type = join_type
        self._rr: dict = {}

    def _next(self, slot, n: int) -> int:
        i = self._rr.get(slot, 0)
        self._rr[slot] = i + 1
        return i % n

    def route_null(self, side: str) -> list[int]:
        """NULL keys never match: drop them unless they are preserved (left side of LEFT)."""
        if side == "right" or self.join_type == "inner":
            return []
        return [self._null_partition()]

    def _null_partition(self) -> int:
        return self._next("null", self.partitions)

    def route(self, side: str, key: str) -> list[int]:  # pragma: no cover - interface
        raise NotImplementedError


class HashRouter(Router):
    """Plain hash shuffle, as an engine does with no skew handling.  NULL keys of a
    LEFT join all hash to one partition (the classic 'null skew')."""
    name = "hash"

    def _null_partition(self) -> int:
        return key_hash("") % self.partitions

    def route(self, side, key):
        return [key_hash(key) % self.partitions]


class PlanRouter(Router):
    """skewjoin: hash for cold keys, plan-driven split/replicate for hot keys,
    NULLs sprayed round-robin."""
    name = "skewjoin"

    def __init__(self, plan: Plan):
        plan.validate()
        super().__init__(plan.partitions, plan.join_type)
        self.plan = plan

    def route(self, side, key):
        h = self.plan.hot.get(key)
        if h is None:
            return [key_hash(key) % self.partitions]
        if side == h.split_side:
            return [h.partitions[self._next(key, len(h.partitions))]]
        return list(h.partitions)


class BlanketSaltRouter(Router):
    """Salt *every* key into ``salts`` buckets: split left, replicate right."""
    name = "blanket-salt"

    def __init__(self, partitions, join_type, salts: int = 8):
        super().__init__(partitions, join_type)
        if salts < 1:
            raise ValueError("salts must be >= 1")
        self.salts = min(salts, partitions)

    def _parts(self, key):
        base = key_hash(key) % self.partitions
        return [(base + i) % self.partitions for i in range(self.salts)]

    def route(self, side, key):
        parts = self._parts(key)
        if side == "left":
            return [parts[self._next(key, self.salts)]]
        return parts


class BroadcastRouter(Router):
    """Broadcast join: whole right side to every partition, left round-robin."""
    name = "broadcast"

    def route(self, side, key):
        if side == "left":
            return [self._next("left", self.partitions)]
        return list(range(self.partitions))


@dataclass
class PartitionStats:
    left_rows: int = 0
    right_rows: int = 0
    output_rows: int = 0
    seconds: float = 0.0

    def work(self, output_weight: float = 1.0) -> float:
        return self.left_rows + self.right_rows + output_weight * self.output_rows


@dataclass
class JoinResult:
    strategy: str
    stats: list[PartitionStats]
    output_rows: int
    digest: int
    rows: list[tuple] | None = None
    header: list[str] = field(default_factory=list)

    @property
    def shuffled_rows(self) -> int:
        return sum(s.left_rows + s.right_rows for s in self.stats)

    def max_work(self, ow: float = 1.0) -> float:
        return max(s.work(ow) for s in self.stats)

    def imbalance(self, ow: float = 1.0) -> float:
        works = [s.work(ow) for s in self.stats]
        mean = sum(works) / len(works)
        return max(works) / mean if mean else 1.0

    @property
    def max_seconds(self) -> float:
        return max(s.seconds for s in self.stats)

    @property
    def total_seconds(self) -> float:
        return sum(s.seconds for s in self.stats)


def output_header(left: Table, right: Table) -> list[str]:
    lh = [f"l.{c}" for c in left.header]
    rh = [f"r.{c}" for c in right.header]
    return lh + rh


def _shuffle(left: Table, li: int, right: Table, ri: int, router: Router):
    """Send every row to the partition(s) its router picks."""
    parts_l: list[list[tuple]] = [[] for _ in range(router.partitions)]
    parts_r: list[list[tuple]] = [[] for _ in range(router.partitions)]
    for side, table, idx, parts in (("right", right, ri, parts_r), ("left", left, li, parts_l)):
        for row in table.rows:
            k = row[idx]
            for p in router.route_null(side) if k is None else router.route(side, k):
                parts[p].append(row)
    return parts_l, parts_r


def _join_partition(lrows, rrows, li: int, ri: int, pad: tuple, preserve_left: bool, out):
    """Hash join one partition: build on the right, probe with the left.
    Returns (output_rows, digest); appends rows to ``out`` when it is a list."""
    build: dict[str, list[tuple]] = {}
    for r in rrows:
        build.setdefault(r[ri], []).append(r)
    cnt, dig = 0, 0
    for lrow in lrows:
        k = lrow[li]
        matches = build.get(k) if k is not None else None
        if matches:
            produced = [lrow + r for r in matches]
        elif preserve_left:
            produced = [lrow + pad]
        else:
            continue
        for o in produced:
            dig += hash(o)
        cnt += len(produced)
        if out is not None:
            out.extend(produced)
    return cnt, dig


def run_join(left: Table, left_key: str, right: Table, right_key: str, router: Router,
             materialize: bool = False) -> JoinResult:
    """Shuffle with ``router`` and join every partition.

    The digest is an order-independent sum of Python ``hash`` values of the
    output tuples: comparable within one process (the SQLite oracle uses the
    same scheme), not across processes, because str hashing is salted."""
    li, ri = left.col(left_key), right.col(right_key)
    parts_l, parts_r = _shuffle(left, li, right, ri, router)
    pad = (None,) * len(right.header)
    preserve_left = router.join_type == "left"
    stats, digest, total, out = [], 0, 0, [] if materialize else None
    for lrows, rrows in zip(parts_l, parts_r):
        t0 = time.perf_counter()
        cnt, dig = _join_partition(lrows, rrows, li, ri, pad, preserve_left, out)
        stats.append(PartitionStats(len(lrows), len(rrows), cnt, time.perf_counter() - t0))
        digest = (digest + dig) & MASK
        total += cnt
    return JoinResult(router.name, stats, total, digest, out, output_header(left, right))
