"""Paired, case-clustered statistics for A/B eval comparisons.

The unit of replication is the *case*, not the sample. With k samples per case, the k outcomes
of one case share that case's difficulty and the variant's case-specific behaviour, so they are
not k independent observations. Everything here therefore works on per-case pass rates:

* ``bootstrap_ci``: percentile CI for the mean per-case difference, resampling whole cases.
* ``signflip_test``: paired randomisation test. Under H0 "A and B are exchangeable on each case"
  the sign of each per-case difference is a fair coin. Exact (dynamic programming over integer
  sums) when the differences live on a small grid, Monte Carlo otherwise. With k = 1 this is the
  exact McNemar test.
* ``naive_pooled_z``: the common shortcut (two-proportion z-test over all samples as if they
  were independent). Kept as a baseline to show what goes wrong.
"""

from __future__ import annotations

import math
import random
from fractions import Fraction
from functools import reduce
from statistics import NormalDist
from typing import Sequence

Counts = tuple[int, int]  # (passes, samples) for one case under one variant

_Z = NormalDist()


def rate(c: Counts) -> float:
    return c[0] / c[1]


def case_diffs(a: Sequence[Counts], b: Sequence[Counts]) -> list[float]:
    if len(a) != len(b):
        raise ValueError("a and b must cover the same cases")
    return [rate(cb) - rate(ca) for ca, cb in zip(a, b)]


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _quantile(sorted_xs: Sequence[float], q: float) -> float:
    """Linear-interpolated quantile (type 7) of already-sorted data."""
    if not sorted_xs:
        return float("nan")
    pos = (len(sorted_xs) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_xs) - 1)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


def bootstrap_ci(diffs: Sequence[float], alpha: float = 0.05, n_boot: int = 5000, seed: int = 0) -> tuple[float, float]:
    """Percentile CI for mean(diffs), resampling cases with replacement."""
    n = len(diffs)
    if n == 0:
        return (float("nan"), float("nan"))
    if all(d == diffs[0] for d in diffs):
        return (diffs[0], diffs[0])
    rng = random.Random(seed)
    choices = rng.choices
    boots = sorted(sum(choices(diffs, k=n)) / n for _ in range(n_boot))
    return (_quantile(boots, alpha / 2), _quantile(boots, 1 - alpha / 2))


def _lcm(a: int, b: int) -> int:
    return a * b // math.gcd(a, b)


def signflip_test(
    a: Sequence[Counts], b: Sequence[Counts], n_perm: int = 20000, seed: int = 0, max_grid: int = 200_000
) -> tuple[float, str]:
    """Two-sided paired sign-flip p-value for mean(b - a). Returns (p, method)."""
    diffs = [Fraction(cb[0], cb[1]) - Fraction(ca[0], ca[1]) for ca, cb in zip(a, b)]
    nz = [abs(d) for d in diffs if d != 0]
    if not nz:
        return 1.0, "exact"
    observed = abs(sum(diffs))
    scale = reduce(_lcm, (d.denominator for d in nz), 1)
    ints = [int(d * scale) for d in nz]
    if sum(ints) <= max_grid:
        # distribution of sum(s_i * x_i), s_i = +-1, via counts over integer sums
        dist = {0: 1}
        for x in ints:
            nxt: dict[int, int] = {}
            for s, c in dist.items():
                nxt[s + x] = nxt.get(s + x, 0) + c
                nxt[s - x] = nxt.get(s - x, 0) + c
            dist = nxt
        thresh = int(observed * scale)
        extreme = sum(c for s, c in dist.items() if abs(s) >= thresh)
        return extreme / 2 ** len(ints), "exact"
    rng = random.Random(seed)
    xs = [float(d) for d in nz]
    obs = float(observed) - 1e-12
    hits = 0
    for _ in range(n_perm):
        s = 0.0
        for x in xs:
            s += x if rng.random() < 0.5 else -x
        if abs(s) >= obs:
            hits += 1
    return (hits + 1) / (n_perm + 1), "monte_carlo"


def naive_pooled_z(a: Sequence[Counts], b: Sequence[Counts]) -> tuple[float, float, tuple[float, float]]:
    """Two-proportion z-test pooling every sample as independent. Returns (diff, p, 95% Wald CI).

    This is the baseline people reach for. It ignores that samples of one case are correlated
    and that both variants ran on the same cases.
    """
    pa, na = sum(c[0] for c in a), sum(c[1] for c in a)
    pb, nb = sum(c[0] for c in b), sum(c[1] for c in b)
    ra, rb = pa / na, pb / nb
    pooled = (pa + pb) / (na + nb)
    se0 = math.sqrt(pooled * (1 - pooled) * (1 / na + 1 / nb))
    diff = rb - ra
    p = 1.0 if se0 == 0 else 2 * (1 - _Z.cdf(abs(diff) / se0))
    se = math.sqrt(ra * (1 - ra) / na + rb * (1 - rb) / nb)
    z = _Z.inv_cdf(0.975)
    return diff, p, (diff - z * se, diff + z * se)


def cases_needed(diff_sd: float, effect: float, alpha: float = 0.05, power: float = 0.8) -> int | None:
    """Normal-approximation number of cases to detect a mean per-case difference of ``effect``."""
    if effect <= 0 or diff_sd <= 0:
        return None
    z = _Z.inv_cdf(1 - alpha / 2) + _Z.inv_cdf(power)
    return math.ceil((z * diff_sd / effect) ** 2)


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p-values (controls family-wise error across tags)."""
    order = sorted(pvalues, key=pvalues.get)
    m = len(order)
    adj, running = {}, 0.0
    for i, key in enumerate(order):
        running = max(running, min(1.0, (m - i) * pvalues[key]))
        adj[key] = running
    return adj
