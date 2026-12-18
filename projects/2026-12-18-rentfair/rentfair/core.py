"""Envy-free rent division with the maximin rule, in exact arithmetic.

Model (quasi-linear): every housemate i states a value ``V[i][j]`` in cents for
every room j, and each row sums to the total rent R. If i gets room j at
price p_j, i's utility is ``V[i][j] - p_j``. An allocation is *envy-free* when
nobody would rather have someone else's room at that room's price.

Algorithm
---------
1. Assign rooms to maximise total stated value (Hungarian algorithm). Every
   envy-free allocation uses a welfare-maximising assignment, and any such
   assignment supports exactly the same set of envy-free prices.
2. Write the envy-free conditions as difference constraints on utilities:
   i does not envy k  <=>  u_i >= u_k + a(k->i),  a(k->i) = V[i][room_k] - V[k][room_k].
   Welfare maximality means the graph with these weights has no positive cycle.
3. Let L_i be the longest path to i from a virtual source (weight 0 edges).
   The componentwise-smallest feasible utility vector with min(u) >= t is
   ``t + L``; its sum must equal total welfare minus rent, which gives
   ``t* = (S - sum L) / n``. The maximin utility vector ``t* + L`` is unique.
4. Prices follow as ``p = V[i][room_i] - u_i`` (Fractions, so exact), then are
   rounded to cents. Floor/ceil roundings that keep the total are searched to
   minimise envy; integer-cent envy after rounding is provably <= 1 cent and is
   0 whenever any floor/ceil rounding is envy-free.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations, permutations
from math import floor

MAX_ROOMS = 10


class BidError(ValueError):
    """Raised when the bids cannot be used (shape, sign or sum)."""


def validate_bids(bids: list[list[int]], rent_cents: int) -> None:
    if not isinstance(rent_cents, int) or rent_cents <= 0:
        raise BidError("rent must be a positive whole number of cents")
    n = len(bids)
    if n < 2:
        raise BidError("need at least 2 housemates")
    if n > MAX_ROOMS:
        raise BidError(f"at most {MAX_ROOMS} rooms are supported")
    for i, row in enumerate(bids):
        if len(row) != n:
            raise BidError(f"bid row {i} has {len(row)} values; expected one per room ({n})")
        for v in row:
            if not isinstance(v, int) or isinstance(v, bool):
                raise BidError(f"bid row {i} contains a non-integer value")
            if v < 0:
                raise BidError(f"bid row {i} contains a negative value")
        s = sum(row)
        if s != rent_cents:
            raise BidError(f"bid row {i} sums to {s} cents; it must equal the rent ({rent_cents})")


def max_welfare_assignment(V: list[list[int]]) -> list[int]:
    """Hungarian algorithm (O(n^3)). Returns room index for each agent.

    Ties are broken deterministically by the algorithm's scan order.
    """
    n = len(V)
    big = max(max(r) for r in V)
    # Minimise cost = big - value. 1-indexed potentials (classic e-maxx form).
    cost = [[big - V[i][j] for j in range(n)] for i in range(n)]
    INF = float("inf")
    u = [0] * (n + 1)
    v = [0] * (n + 1)
    p = [0] * (n + 1)  # p[j] = agent (1-indexed) matched to room j
    way = [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [INF] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = INF
            j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    room_of = [0] * n
    for j in range(1, n + 1):
        room_of[p[j] - 1] = j - 1
    return room_of


def welfare(V: list[list[int]], room_of: list[int]) -> int:
    return sum(V[i][room_of[i]] for i in range(len(V)))


def _edge(V, room_of, k, i) -> int:
    """a(k->i): lower bound on u_i - u_k for i not to envy k."""
    return V[i][room_of[k]] - V[k][room_of[k]]


def _longest_paths(V, room_of, sources: list[int] | None) -> list[int]:
    """Longest path lengths in the envy-constraint graph (Bellman-Ford).

    ``sources=None`` means a virtual source with 0-weight edges to all agents.
    """
    n = len(V)
    NEG = None
    dist: list[int | None] = [0] * n if sources is None else [NEG] * n
    if sources is not None:
        for s in sources:
            dist[s] = 0
    for _ in range(n + 1):
        changed = False
        for k in range(n):
            if dist[k] is None:
                continue
            for i in range(n):
                if i == k:
                    continue
                cand = dist[k] + _edge(V, room_of, k, i)
                if dist[i] is None or cand > dist[i]:
                    dist[i] = cand
                    changed = True
        if not changed:
            return [d if d is not None else 0 for d in dist]
    raise RuntimeError("positive cycle: assignment is not welfare-maximising")


def _all_pairs_longest(V, room_of) -> list[list[int]]:
    """P[i][k] = longest path i -> k (P[i][i] = 0); Floyd-Warshall."""
    n = len(V)
    P = [[0 if i == k else _edge(V, room_of, i, k) for k in range(n)] for i in range(n)]
    for m in range(n):
        for i in range(n):
            for k in range(n):
                if P[i][m] + P[m][k] > P[i][k]:
                    P[i][k] = P[i][m] + P[m][k]
    if any(P[i][i] > 0 for i in range(n)):
        raise RuntimeError("positive cycle: assignment is not welfare-maximising")
    return P


def ef_utilities(V, room_of, rent_cents: int, favour: int | None = None,
                 nonnegative: bool = False) -> list[Fraction] | None:
    """Exact envy-free utilities.

    ``favour=None`` -> maximin (the EF utility vector maximising the minimum
    utility). ``favour=j`` -> the EF vertex maximising agent j's utility, used
    as a baseline for "some envy-free solution".

    ``nonnegative=True`` adds price >= 0 for every room, i.e. u_i <= c_i with
    c_i = V[i][room_i]. The EF set is a lattice (closed under componentwise
    min/max), so with U = the largest EF vector below c, every feasible u lies
    in [t + L, U]. The best t is min((S - sum L)/n, min_i(U_i - L_i)); the
    returned vector is min(U, lam + L) with lam chosen so the sum is exact.
    Returns None if no envy-free split with non-negative prices exists.
    """
    n = len(V)
    S = welfare(V, room_of) - rent_cents
    L = _longest_paths(V, room_of, None if favour is None else [favour])
    t0 = Fraction(S - sum(L), n)
    if not nonnegative:
        return [t0 + L[i] for i in range(n)]
    if favour is not None:
        raise ValueError("favour and nonnegative cannot be combined")
    P = _all_pairs_longest(V, room_of)
    c = [V[i][room_of[i]] for i in range(n)]
    U = [min(c[k] - P[i][k] for k in range(n)) for i in range(n)]
    if sum(U) < S:
        return None
    t_cap = min(U[i] - L[i] for i in range(n))
    if t0 <= t_cap:
        return [t0 + L[i] for i in range(n)]
    t = Fraction(t_cap)
    # f(lam) = sum_i min(U_i, lam + L_i) is piecewise linear and increasing;
    # f(t) <= S <= f(inf) = sum U. Walk the breakpoints U_i - L_i.
    lam = t
    for bp in sorted(set(Fraction(U[i] - L[i]) for i in range(n) if U[i] - L[i] > t)) + [None]:
        free = [i for i in range(n) if U[i] - L[i] > lam]  # still rising with lam
        fixed_sum = sum(U[i] for i in range(n) if i not in free)
        # sum over free of (x + L_i) + fixed_sum = S
        x = Fraction(S - fixed_sum - sum(L[i] for i in free), len(free)) if free else lam
        if bp is None or x <= bp:
            lam = x
            break
        lam = bp
    return [min(Fraction(U[i]), lam + L[i]) for i in range(n)]


def prices_from_utilities(V, room_of, utils: list[Fraction]) -> list[Fraction]:
    n = len(V)
    prices = [Fraction(0)] * n
    for i in range(n):
        prices[room_of[i]] = V[i][room_of[i]] - utils[i]
    return prices


def envy_matrix(V, room_of, prices) -> list[list]:
    """envy[i][k] = how much more i would get from k's room at its price (>=0)."""
    n = len(V)
    out = []
    for i in range(n):
        own = V[i][room_of[i]] - prices[room_of[i]]
        out.append([max(0, (V[i][room_of[k]] - prices[room_of[k]]) - own) if k != i else 0 for k in range(n)])
    return out


def max_envy(V, room_of, prices):
    return max(max(row) for row in envy_matrix(V, room_of, prices))


def round_prices(V, room_of, exact: list[Fraction], rent_cents: int) -> list[int]:
    """Round exact prices to whole cents keeping the total equal to the rent.

    Each price goes to its floor or ceiling. Among roundings with the right
    total, pick the one with (lowest max envy, fewest envious pairs, highest
    minimum utility, earliest room order). Integer prices pass through.
    """
    n = len(exact)
    floors = [floor(p) for p in exact]
    frac_rooms = [j for j in range(n) if exact[j] != floors[j]]
    deficit = rent_cents - sum(floors)
    assert 0 <= deficit <= len(frac_rooms), "exact prices must sum to the rent"
    best_key = None
    best = floors
    for up in combinations(frac_rooms, deficit):
        cand = floors[:]
        for j in up:
            cand[j] += 1
        env = envy_matrix(V, room_of, cand)
        worst = max(max(r) for r in env)
        pairs = sum(1 for r in env for e in r if e > 0)
        min_u = min(V[i][room_of[i]] - cand[room_of[i]] for i in range(n))
        key = (worst, pairs, -min_u)
        if best_key is None or key < best_key:
            best_key, best = key, cand
    return best


@dataclass
class Solution:
    room_of: list[int]  # agent -> room
    prices_exact: list[Fraction]  # by room
    utilities_exact: list[Fraction]  # by agent
    prices_cents: list[int]  # by room, sums to rent
    utilities_cents: list[int]  # by agent, after rounding
    max_envy_cents: int
    warnings: list[str] = field(default_factory=list)

    @property
    def min_utility_exact(self) -> Fraction:
        return min(self.utilities_exact)


def solve(bids: list[list[int]], rent_cents: int, allow_negative: bool = False) -> Solution:
    """Maximin envy-free split. By default no room gets a negative price."""
    validate_bids(bids, rent_cents)
    room_of = max_welfare_assignment(bids)
    warnings = []
    utils = None
    if not allow_negative:
        utils = ef_utilities(bids, room_of, rent_cents, nonnegative=True)
        if utils is None:
            warnings.append("no envy-free split with non-negative prices exists; negative prices allowed")
    if utils is None:
        utils = ef_utilities(bids, room_of, rent_cents)
    exact = prices_from_utilities(bids, room_of, utils)
    assert sum(exact) == rent_cents
    assert max_envy(bids, room_of, exact) == 0
    cents = round_prices(bids, room_of, exact, rent_cents)
    n = len(bids)
    ucents = [bids[i][room_of[i]] - cents[room_of[i]] for i in range(n)]
    if any(p < 0 for p in cents):
        warnings.append("some room has a negative price (the occupant is paid); bids are very lopsided")
    me = max_envy(bids, room_of, cents)
    if me:
        warnings.append(f"whole-cent rounding leaves {me} cent of envy; exact prices are envy-free")
    return Solution(room_of, exact, utils, cents, ucents, me, warnings)


def explain(bids, sol: Solution, agent: int) -> list[dict]:
    """Per-room view for one housemate: their value, the price, their surplus."""
    n = len(bids)
    occupant = {sol.room_of[i]: i for i in range(n)}
    rows = []
    for j in range(n):
        rows.append({
            "room": j,
            "occupant": occupant[j],
            "your_value_cents": bids[agent][j],
            "price_cents": sol.prices_cents[j],
            "your_surplus_cents": bids[agent][j] - sol.prices_cents[j],
            "yours": occupant[j] == agent,
        })
    return rows


# ---------------------------------------------------------------- baselines

def largest_remainder(weights: list[Fraction], total: int) -> list[int]:
    """Integers proportional to ``weights`` summing to ``total`` (ties by index)."""
    s = sum(weights)
    raw = [Fraction(w) * total / s for w in weights] if s else [Fraction(total, len(weights))] * len(weights)
    base = [floor(x) for x in raw]
    left = total - sum(base)
    order = sorted(range(len(raw)), key=lambda j: (-(raw[j] - base[j]), j))
    for j in order[:left]:
        base[j] += 1
    return base


def equal_split_prices(n: int, rent_cents: int) -> list[int]:
    return largest_remainder([Fraction(1)] * n, rent_cents)


def mean_bid_prices(bids: list[list[int]], rent_cents: int) -> list[int]:
    """Price each room at the housemates' average bid (a common spreadsheet rule)."""
    n = len(bids)
    col = [Fraction(sum(bids[i][j] for i in range(n)), n) for j in range(n)]
    return largest_remainder(col, rent_cents)


def brute_force_assignment(V) -> list[int]:
    """Reference: best permutation by exhaustive search (small n only)."""
    n = len(V)
    best = max(permutations(range(n)), key=lambda perm: sum(V[i][perm[i]] for i in range(n)))
    return list(best)
