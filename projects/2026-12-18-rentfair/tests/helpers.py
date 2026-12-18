import itertools
import random
from fractions import Fraction

from rentfair import core


def random_bids(rng: random.Random, n: int, rent: int, palette=(0, 0, 1, 2, 3, 5, 9)) -> list[list[int]]:
    return [core.largest_remainder([Fraction(rng.choice(palette)) for _ in range(n)], rent) for _ in range(n)]


def brute_maximin(V, R, nonneg: bool):
    """Best min-utility over all integer EF price vectors (small instances)."""
    n = len(V)
    room_of = core.max_welfare_assignment(V)
    lo = 0 if nonneg else -2 * R
    best = None
    for head in itertools.product(range(lo, 2 * R + 1), repeat=n - 1):
        p = list(head) + [R - sum(head)]
        if nonneg and p[-1] < 0:
            continue
        if core.max_envy(V, room_of, p) > 0:
            continue
        m = min(V[i][room_of[i]] - p[room_of[i]] for i in range(n))
        best = m if best is None else max(best, m)
    return best
