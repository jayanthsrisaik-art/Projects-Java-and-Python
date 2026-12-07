"""Sample-based key profiling and the skew-aware join planner.

Cost model (per partition, in "work units"): every input row that lands on the
partition costs 1 and every output row it produces costs ``output_weight``.
A key with ``l`` left rows and ``r`` right rows therefore costs
``l + r + output_weight * l * r`` wherever it is joined.

A key is *hot* when that cost is more than ``fragment_target`` of a fair share
(total / partitions).  A hot key is cut into ``s`` fragments: one side's rows
are split round-robin across ``s`` partitions and the other side's rows are
replicated to all of them, so every pair still meets exactly once.  Which side
may be split depends on join semantics:

* INNER: either side; we split the side that makes replication cheapest.
* LEFT:  only the left (preserved) side.  Splitting the right side would make a
  left row look unmatched in partitions that received none of its matches and
  emit spurious NULL-extended rows.

Fragments are then packed onto partitions largest-first (LPT) on top of the
estimated cold-key load, never placing two fragments of one key together.
"""
from __future__ import annotations

import json
import math
import random
from collections import Counter
from dataclasses import asdict, dataclass, field

from .table import Table, key_hash

JOIN_TYPES = ("inner", "left")


@dataclass
class SideProfile:
    rows: int
    null_rows: int
    sample_rate: float
    sample_counts: Counter
    exact: dict = field(default_factory=dict)  # exact counts for candidate keys

    def est(self, key: str) -> float:
        if key in self.exact:
            return float(self.exact[key])
        return self.sample_counts.get(key, 0) / self.sample_rate

    def sampled(self, key: str) -> int:
        return self.sample_counts.get(key, 0)


def profile(table: Table, key_col: str, sample_rate: float = 0.1, seed: int = 0) -> SideProfile:
    """One pass: exact row/NULL counts (cheap, usually known from metadata) plus a
    Bernoulli sample of non-NULL keys.  ``sample_rate=1.0`` gives exact counts."""
    if not 0 < sample_rate <= 1:
        raise ValueError("sample_rate must be in (0, 1]")
    idx = table.col(key_col)
    rng = random.Random(seed)
    counts: Counter = Counter()
    nulls = 0
    for row in table.rows:
        k = row[idx]
        if k is None:
            nulls += 1
            continue
        if sample_rate >= 1 or rng.random() < sample_rate:
            counts[k] += 1
    return SideProfile(len(table.rows), nulls, sample_rate, counts)


def count_exact(table: Table, key_col: str, keys) -> dict:
    """Second pass: exact row counts for a small set of candidate keys."""
    idx = table.col(key_col)
    out = dict.fromkeys(keys, 0)
    for row in table.rows:
        k = row[idx]
        if k in out:
            out[k] += 1
    return out


def profile_pair(left: Table, left_key: str, right: Table, right_key: str,
                 sample_rate: float = 0.1, seed: int = 0, min_sample: int = 3,
                 exact_pass: bool = True):
    """Sample both sides, then count candidate keys exactly on *both* sides.

    Candidates are keys sampled at least ``min_sample`` times on either side.
    The exact pass matters because a key that is hot on one side can be rare on
    the other (a dimension has one row per key): a 10% sample misses that row
    90% of the time, and the product estimate of its output collapses to 0."""
    lp = profile(left, left_key, sample_rate, seed)
    rp = profile(right, right_key, sample_rate, seed + 1)
    if not exact_pass:
        return lp, rp
    cand = {k for k, c in lp.sample_counts.items() if c >= min_sample}
    cand |= {k for k, c in rp.sample_counts.items() if c >= min_sample}
    lp.exact = count_exact(left, left_key, cand)
    rp.exact = count_exact(right, right_key, cand)
    return lp, rp


def key_work(l: float, r: float, output_weight: float) -> float:
    return l + r + output_weight * l * r


@dataclass
class HotKey:
    key: str
    est_left: float
    est_right: float
    split_side: str          # "left" or "right"
    partitions: list[int]    # one per fragment, all distinct
    est_work: float          # whole-key cost before splitting
    est_fragment_work: float
    extra_rows: float        # replicated rows added by splitting

    @property
    def fragments(self) -> int:
        return len(self.partitions)


@dataclass
class Plan:
    partitions: int
    join_type: str
    output_weight: float
    target: float                      # fair share = estimated total / partitions
    fragment_target: float = 0.5
    hot: dict[str, HotKey] = field(default_factory=dict)
    est_partition_work: list[float] = field(default_factory=list)
    est_null_left: int = 0
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        d = asdict(self)
        d["hot"] = [asdict(h) for h in self.hot.values()]
        return json.dumps(d, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "Plan":
        d = json.loads(text)
        hot = {h["key"]: HotKey(**h) for h in d.pop("hot")}
        plan = cls(**d, hot=hot)
        plan.validate()
        return plan

    def validate(self) -> None:
        if self.join_type not in JOIN_TYPES:
            raise ValueError(f"unsupported join type {self.join_type!r}")
        for h in self.hot.values():
            if h.split_side not in ("left", "right"):
                raise ValueError(f"{h.key}: bad split_side {h.split_side!r}")
            if self.join_type == "left" and h.split_side == "right":
                raise ValueError(
                    f"{h.key}: a LEFT join cannot split the right side "
                    "(would emit spurious unmatched rows)")
            if len(set(h.partitions)) != len(h.partitions) or not h.partitions:
                raise ValueError(f"{h.key}: fragment partitions must be non-empty and distinct")
            if any(not 0 <= p < self.partitions for p in h.partitions):
                raise ValueError(f"{h.key}: partition out of range")

    @property
    def est_max_work(self) -> float:
        return max(self.est_partition_work) if self.est_partition_work else 0.0


def _choose_split(el: float, er: float, sides: tuple[str, ...], partitions: int,
                  goal_frac: float, target: float, ow: float):
    """Return (side, s, fragment_work, extra_rows); s == 1 means 'do not split'."""
    best = None
    for side in sides:
        big, small = (el, er) if side == "left" else (er, el)
        smax = max(1, min(partitions, math.floor(big)))

        def frag(s: int) -> float:
            return big / s + small + ow * big * small / s

        # If the replicated side alone dominates, splitting stops paying off:
        # accept anything within 10% of the best achievable fragment.
        goal = max(goal_frac * target, frag(smax) * 1.1)
        s = next(s for s in range(1, smax + 1) if frag(s) <= goal or s == smax)
        fw, extra = frag(s), (s - 1) * small
        # Prefer options that get the fragment under target; among those the one
        # replicating fewest rows; otherwise the smallest fragment.  (Ranking on
        # replication alone would pick "split the 1-row side", i.e. no split.)
        rank = (0, extra, fw) if fw <= goal_frac * target else (1, fw, extra)
        if best is None or rank < best[0]:
            best = (rank, (side, s, fw, extra))
    return best[1]


FRAGMENT_LADDER = (0.5, 0.25, 0.125)


def build_plan(left: SideProfile, right: SideProfile, partitions: int, join_type: str = "inner",
               output_weight: float = 1.0, fragment_target: float | None = None,
               min_sample: int = 3) -> Plan:
    """Plan a join.  With ``fragment_target=None`` try each rung of
    ``FRAGMENT_LADDER`` and keep the finer one only if it cuts the estimated
    slowest partition by at least 5% (finer splits replicate more rows)."""
    if fragment_target is not None:
        return _build_plan(left, right, partitions, join_type, output_weight,
                           fragment_target, min_sample)
    best = None
    for ft in FRAGMENT_LADDER:
        cand = _build_plan(left, right, partitions, join_type, output_weight, ft, min_sample)
        if best is None or cand.est_max_work < 0.95 * best.est_max_work:
            best = cand
    best.notes.append(f"fragment_target={best.fragment_target} chosen from {list(FRAGMENT_LADDER)}")
    return best


def _build_plan(left: SideProfile, right: SideProfile, partitions: int, join_type: str,
                output_weight: float, fragment_target: float, min_sample: int) -> Plan:
    if join_type not in JOIN_TYPES:
        raise ValueError(f"join_type must be one of {JOIN_TYPES}")
    if partitions < 1:
        raise ValueError("partitions must be >= 1")
    ow = output_weight
    keys = set(left.sample_counts) | set(right.sample_counts)
    work = {k: key_work(left.est(k), right.est(k), ow) for k in keys}
    # NULL keys never match.  INNER drops them before the shuffle; LEFT keeps the
    # left ones (each emits one NULL-extended row) and sprays them round-robin.
    null_work = left.null_rows * (1 + ow) if join_type == "left" else 0.0
    total = sum(work.values()) + null_work
    target = total / partitions if total else 0.0
    plan = Plan(partitions, join_type, ow, target, fragment_target,
                est_null_left=left.null_rows if join_type == "left" else 0)

    def evidence(k: str) -> int:
        if k in left.exact or k in right.exact:
            return max(min_sample, left.sampled(k), right.sampled(k))
        return max(left.sampled(k), right.sampled(k))

    # Keys seen fewer than ``min_sample`` times have very noisy estimates (one
    # sampled row at rate 1% "is" 100 rows); treat them as the smooth background
    # that hashing spreads evenly instead of pinning noise to a partition.
    background = sum(w for k, w in work.items() if evidence(k) < min_sample)
    loads = [(null_work + background) / partitions] * partitions
    sides = ("left", "right") if join_type == "inner" else ("left",)
    hot_choices = []
    for k in sorted(keys, key=lambda k: (-work[k], k)):
        if evidence(k) < min_sample:
            continue
        w = work[k]
        if w <= fragment_target * target:
            loads[key_hash(k) % partitions] += w
            continue
        side, s, fw, extra = _choose_split(left.est(k), right.est(k), sides, partitions,
                                           fragment_target, target, ow)
        if s == 1:
            loads[key_hash(k) % partitions] += w
            if join_type == "left" and right.est(k) > left.est(k):
                plan.notes.append(f"key {k!r} is hot on the right side but a LEFT join "
                                  "cannot split it; left unsplit")
            continue
        hot_choices.append((k, side, s, fw, extra, w))

    # LPT packing, biggest fragments first, distinct partitions per key.
    for k, side, s, fw, extra, w in sorted(hot_choices, key=lambda c: (-c[3], c[0])):
        used: list[int] = []
        for _ in range(s):
            p = min((p for p in range(partitions) if p not in used), key=lambda p: (loads[p], p))
            used.append(p)
            loads[p] += fw
        plan.hot[k] = HotKey(k, left.est(k), right.est(k), side, used, w, fw, extra)
    plan.est_partition_work = loads
    plan.validate()
    return plan
