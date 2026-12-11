"""Constraint-aware gift-exchange draws.

A draw assigns every participant (giver) exactly one recipient. Participants are
indexed 0..n-1. A pair (g, r) is *allowed* when g != r and (g, r) is not
forbidden (same household, an explicit exclusion, ...).

Two draw modes:

* ``any``   - any permutation without fixed points that only uses allowed
              pairs (a perfect matching in the giver -> recipient graph).
* ``cycle`` - the assignment must also form ONE loop (A->B->C->...->A), so
              gifts can be opened in a chain. This is a Hamiltonian cycle.

Sampling is *uniform over all valid draws* whenever the method reported is
``rejection`` or ``exact``. ``approximate`` is only used when the instance is
both large and so constrained that rejection sampling keeps failing; the
method is always returned so callers can surface it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable, Sequence

MODES = ("any", "cycle")

REJECTION_TRIES = 20_000
ANY_EXACT_MAX = 16      # bitmask DP over 2^n receiver subsets
CYCLE_EXACT_MAX = 12    # Held-Karp style DP over 2^n * n^2
CYCLE_SEARCH_BUDGET = 200_000  # DFS nodes for large cycle instances


class Infeasible(Exception):
    """No valid draw exists (or none could be found); ``explanation`` says why."""

    def __init__(self, explanation: dict):
        super().__init__(explanation.get("message", "no valid draw"))
        self.explanation = explanation


@dataclass(frozen=True)
class Problem:
    names: tuple[str, ...]
    forbidden: frozenset[tuple[int, int]]

    @property
    def n(self) -> int:
        return len(self.names)

    def allowed(self, g: int, r: int) -> bool:
        return g != r and (g, r) not in self.forbidden

    def adjacency(self) -> list[list[int]]:
        return [[r for r in range(self.n) if self.allowed(g, r)] for g in range(self.n)]

    def allowed_masks(self) -> list[int]:
        masks = []
        for g in range(self.n):
            m = 0
            for r in range(self.n):
                if self.allowed(g, r):
                    m |= 1 << r
            masks.append(m)
        return masks

    def is_valid(self, assignment: Sequence[int], mode: str = "any") -> bool:
        n = self.n
        if len(assignment) != n or sorted(assignment) != list(range(n)):
            return False
        if not all(self.allowed(g, r) for g, r in enumerate(assignment)):
            return False
        if mode == "cycle":
            return n == 0 or cycle_length(assignment, 0) == n
        return True


def build_problem(
    names: Sequence[str],
    households: Sequence[str | None] | None = None,
    exclusions: Iterable[tuple[str, str]] = (),
) -> Problem:
    """Households forbid giving within the group (both ways); exclusions are one-way
    ``(giver, recipient)`` pairs given by name."""
    index = {name: i for i, name in enumerate(names)}
    if len(index) != len(names):
        raise ValueError("participant names must be unique")
    forbidden: set[tuple[int, int]] = set()
    if households is not None:
        if len(households) != len(names):
            raise ValueError("households must have one entry per participant")
        for i, hi in enumerate(households):
            for j, hj in enumerate(households):
                if i != j and hi and hj and hi.strip().lower() == hj.strip().lower():
                    forbidden.add((i, j))
    for giver, recipient in exclusions:
        if giver not in index or recipient not in index:
            raise ValueError(f"unknown participant in exclusion {giver!r} -> {recipient!r}")
        forbidden.add((index[giver], index[recipient]))
    return Problem(tuple(names), frozenset(forbidden))


def cycle_length(assignment: Sequence[int], start: int) -> int:
    length, cur = 0, start
    while True:
        cur = assignment[cur]
        length += 1
        if cur == start or length > len(assignment):
            return length


# --------------------------------------------------------------------------- #
# Feasibility: bipartite matching + Hall's theorem certificate
# --------------------------------------------------------------------------- #


def max_matching(adj: Sequence[Sequence[int]], n: int, order: Sequence[int] | None = None) -> tuple[list[int], list[int]]:
    """Kuhn's augmenting-path algorithm. Returns (match_of_giver, match_of_receiver)."""
    match_g = [-1] * n
    match_r = [-1] * n

    def augment(g: int, seen: list[bool]) -> bool:
        # iterative DFS with explicit stack to avoid deep recursion
        stack = [(g, iter(adj[g]))]
        path: list[tuple[int, int]] = []
        while stack:
            node, it = stack[-1]
            advanced = False
            for r in it:
                if seen[r]:
                    continue
                seen[r] = True
                if match_r[r] == -1:
                    path.append((node, r))
                    for pg, pr in path:
                        match_g[pg] = pr
                        match_r[pr] = pg
                    return True
                path.append((node, r))
                stack.append((match_r[r], iter(adj[match_r[r]])))
                advanced = True
                break
            if not advanced:
                stack.pop()
                if path:
                    path.pop()
        return False

    for g in order if order is not None else range(n):
        augment(g, [False] * n)
    return match_g, match_r


def hall_violation(problem: Problem) -> tuple[list[int], list[int]] | None:
    """If no perfect matching exists, return (S, N(S)) with |N(S)| < |S|.

    S is grown from an unmatched giver along alternating paths (König); every
    receiver reached is matched (otherwise there would be an augmenting path), so
    |N(S)| = |S| - 1.
    """
    n = problem.n
    adj = problem.adjacency()
    match_g, match_r = max_matching(adj, n)
    unmatched = [g for g in range(n) if match_g[g] == -1]
    if not unmatched:
        return None
    start = unmatched[0]
    givers, receivers = {start}, set()
    queue = [start]
    while queue:
        g = queue.pop()
        for r in adj[g]:
            if r in receivers:
                continue
            receivers.add(r)
            g2 = match_r[r]
            if g2 != -1 and g2 not in givers:
                givers.add(g2)
                queue.append(g2)
    return sorted(givers), sorted(receivers)


def _join(names: list[str]) -> str:
    if not names:
        return "nobody"
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def check(problem: Problem, mode: str = "any") -> dict:
    """Feasibility report. ``count`` is the exact number of valid draws when cheap."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    n = problem.n
    if n < 2:
        return {"feasible": False, "reason": "too_few",
                "message": "A draw needs at least 2 participants.", "givers": [], "receivers": []}
    hv = hall_violation(problem)
    if hv is not None:
        s, ns = hv
        sn = [problem.names[i] for i in s]
        rn = [problem.names[i] for i in ns]
        if len(s) == 1:
            msg = f"{sn[0]} is not allowed to give to anyone."
            if rn:  # cannot happen (|N(S)| = 0) but keep message well-formed
                msg = f"{sn[0]} can only give to {_join(rn)}."
        else:
            msg = (f"{_join(sn)} ({len(s)} people) may only give to {_join(rn)} "
                   f"({len(ns)} {'person' if len(ns) == 1 else 'people'}), so someone is left without a recipient.")
        return {"feasible": False, "reason": "hall", "message": msg, "givers": sn, "receivers": rn}

    if mode == "any":
        count = count_any(problem) if n <= ANY_EXACT_MAX else None
        return {"feasible": True, "reason": None, "message": "OK", "count": count, "givers": [], "receivers": []}

    if n <= CYCLE_EXACT_MAX:
        count = count_cycles(problem)
        if count == 0:
            return {"feasible": False, "reason": "no_cycle", "givers": [], "receivers": [],
                    "message": "Everyone can be given a recipient, but not in a single loop. "
                               "Remove an exclusion or switch to 'any' mode."}
        return {"feasible": True, "reason": None, "message": "OK", "count": count, "givers": [], "receivers": []}
    found = _cycle_search(problem, random.Random(0))
    if found is None:
        return {"feasible": False, "reason": "search_exhausted", "givers": [], "receivers": [],
                "message": "No single loop was found within the search budget. Switch to 'any' mode or relax exclusions."}
    return {"feasible": True, "reason": None, "message": "OK", "count": None, "givers": [], "receivers": []}


# --------------------------------------------------------------------------- #
# Exact counting / uniform sampling
# --------------------------------------------------------------------------- #


def _any_table(problem: Problem) -> list[int]:
    """f[mask] = ways to give givers 0..popcount(mask)-1 the receivers in mask."""
    n = problem.n
    allowed = problem.allowed_masks()
    f = [0] * (1 << n)
    f[0] = 1
    for mask in range(1 << n):
        v = f[mask]
        if not v:
            continue
        k = mask.bit_count()
        if k == n:
            continue
        free = allowed[k] & ~mask
        while free:
            low = free & -free
            f[mask | low] += v
            free ^= low
    return f


def count_any(problem: Problem) -> int:
    if problem.n > ANY_EXACT_MAX:
        raise ValueError("instance too large for exact counting")
    return _any_table(problem)[(1 << problem.n) - 1]


def exact_any(problem: Problem, rng: random.Random) -> list[int]:
    n = problem.n
    f = _any_table(problem)
    full = (1 << n) - 1
    if f[full] == 0:
        raise Infeasible(check(problem, "any"))
    out = [-1] * n
    mask = full
    for g in range(n - 1, -1, -1):
        cands, weights = [], []
        for r in range(n):
            if mask >> r & 1 and problem.allowed(g, r):
                w = f[mask ^ (1 << r)]
                if w:
                    cands.append(r)
                    weights.append(w)
        r = _weighted(rng, cands, weights)
        out[g] = r
        mask ^= 1 << r
    return out


def _cycle_table(problem: Problem) -> list[list[int]]:
    """h[mask][v] = paths that start at 0, visit exactly mask (contains 0 and v), end at v."""
    n = problem.n
    h = [[0] * n for _ in range(1 << n)]
    h[1][0] = 1
    for mask in range(1, 1 << n, 2):  # masks containing vertex 0
        row = h[mask]
        for v in range(n):
            c = row[v]
            if not c:
                continue
            for w in range(1, n):
                if not mask >> w & 1 and problem.allowed(v, w):
                    h[mask | 1 << w][w] += c
    return h


def count_cycles(problem: Problem) -> int:
    n = problem.n
    if n > CYCLE_EXACT_MAX:
        raise ValueError("instance too large for exact counting")
    if n < 2:
        return 0
    h = _cycle_table(problem)
    full = (1 << n) - 1
    return sum(h[full][v] for v in range(1, n) if problem.allowed(v, 0))


def exact_cycle(problem: Problem, rng: random.Random) -> list[int]:
    n = problem.n
    h = _cycle_table(problem)
    full = (1 << n) - 1
    cands = [v for v in range(1, n) if problem.allowed(v, 0) and h[full][v]]
    if not cands:
        raise Infeasible(check(problem, "cycle"))
    out = [-1] * n
    v = _weighted(rng, cands, [h[full][c] for c in cands])
    out[v] = 0
    mask = full
    while v != 0:
        prev_mask = mask ^ (1 << v)
        cands = [u for u in range(n) if prev_mask >> u & 1 and problem.allowed(u, v) and h[prev_mask][u]]
        u = _weighted(rng, cands, [h[prev_mask][c] for c in cands])
        out[u] = v
        mask, v = prev_mask, u
    return out


def _weighted(rng: random.Random, items: list[int], weights: list[int]) -> int:
    total = sum(weights)
    x = rng.randrange(total)  # exact integer arithmetic: no float bias for huge counts
    for item, w in zip(items, weights):
        if x < w:
            return item
        x -= w
    raise AssertionError("unreachable")


# --------------------------------------------------------------------------- #
# Samplers
# --------------------------------------------------------------------------- #


def _reject_any(problem: Problem, rng: random.Random, tries: int) -> list[int] | None:
    n = problem.n
    perm = list(range(n))
    for _ in range(tries):
        rng.shuffle(perm)
        if all(problem.allowed(g, perm[g]) for g in range(n)):
            return list(perm)
    return None


def _reject_cycle(problem: Problem, rng: random.Random, tries: int) -> list[int] | None:
    n = problem.n
    order = list(range(n))
    for _ in range(tries):
        rng.shuffle(order)
        if all(problem.allowed(order[k], order[(k + 1) % n]) for k in range(n)):
            out = [-1] * n
            for k in range(n):
                out[order[k]] = order[(k + 1) % n]
            return out
    return None


def _cycle_search(problem: Problem, rng: random.Random, budget: int = CYCLE_SEARCH_BUDGET) -> list[int] | None:
    """Randomised DFS with a fewest-options-first heuristic (Warnsdorff). Not uniform."""
    n = problem.n
    adj = problem.adjacency()
    for a in adj:
        rng.shuffle(a)
    start = 0
    path = [start]
    on_path = [False] * n
    on_path[start] = True
    nodes = 0
    stack = [iter(sorted(adj[start], key=lambda w: len(adj[w])))]
    while stack:
        nodes += 1
        if nodes > budget:
            return None
        if len(path) == n:
            if problem.allowed(path[-1], start):
                out = [-1] * n
                for k in range(n):
                    out[path[k]] = path[(k + 1) % n]
                return out
            stack.pop()
            on_path[path.pop()] = False
            continue
        nxt = next((w for w in stack[-1] if not on_path[w]), None)
        if nxt is None:
            stack.pop()
            on_path[path.pop()] = False
            continue
        path.append(nxt)
        on_path[nxt] = True
        stack.append(iter(sorted((w for w in adj[nxt] if not on_path[w]), key=lambda w: len(adj[w]))))
    return None


def sample(problem: Problem, mode: str = "any", rng: random.Random | None = None,
           tries: int = REJECTION_TRIES) -> tuple[list[int], str]:
    """Return (assignment, method) where assignment[g] = recipient of g.

    method is ``rejection`` (uniform), ``exact`` (uniform) or ``approximate``.
    Raises Infeasible with an explanation when no draw exists.
    """
    rng = rng or random.Random()
    report = check(problem, mode)
    if not report["feasible"]:
        raise Infeasible(report)
    if mode == "any":
        got = _reject_any(problem, rng, tries)
        if got is not None:
            return got, "rejection"
        if problem.n <= ANY_EXACT_MAX:
            return exact_any(problem, rng), "exact"
        order = list(range(problem.n))
        rng.shuffle(order)
        adj = problem.adjacency()
        for a in adj:
            rng.shuffle(a)
        match_g, _ = max_matching(adj, problem.n, order)
        return match_g, "approximate"
    got = _reject_cycle(problem, rng, tries)
    if got is not None:
        return got, "rejection"
    if problem.n <= CYCLE_EXACT_MAX:
        return exact_cycle(problem, rng), "exact"
    found = _cycle_search(problem, rng)
    if found is None:  # pragma: no cover - check() already searched
        raise Infeasible(report)
    return found, "approximate"


def hat_draw(problem: Problem, rng: random.Random, max_restarts: int = 1000) -> tuple[list[int] | None, int]:
    """Baseline: names in a hat, drawn in order; a dead end restarts the whole draw.

    Returns (assignment or None, attempts used). Each giver draws uniformly from
    the names still in the hat that they are allowed to give to.
    """
    n = problem.n
    for attempt in range(1, max_restarts + 1):
        hat = list(range(n))
        out = [-1] * n
        for g in range(n):
            opts = [r for r in hat if problem.allowed(g, r)]
            if not opts:
                break
            r = rng.choice(opts)
            out[g] = r
            hat.remove(r)
        else:
            return out, attempt
    return None, max_restarts


# --------------------------------------------------------------------------- #
# Changes after the draw: withdrawals and late joiners
# --------------------------------------------------------------------------- #


def repair_withdrawal(problem: Problem, old: Sequence[int], rng: random.Random | None = None,
                      mode: str = "any") -> tuple[list[int], str]:
    """Recompute a draw for ``problem`` (the participants who remain) changing as few
    givers' recipients as possible.

    ``old[g]`` is g's previous recipient as an index into ``problem`` or -1 when the
    previous recipient withdrew. Returns (assignment, method) where method is
    ``min_change`` (provably fewest changes) or ``redraw`` (cycle mode, when
    neither the 1-change splice nor a 3-change segment move keeps one loop).
    """
    rng = rng or random.Random()
    n = problem.n
    if mode == "cycle":
        fixed = _repair_loop(problem, old, rng)
        if fixed is not None:
            return fixed, "min_change"
        assignment, _ = sample(problem, "cycle", rng)
        return assignment, "redraw"

    report = check(problem, "any")
    if not report["feasible"]:
        raise Infeasible(report)
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    big = 10.0 * (n + 1)
    cost = np.full((n, n), big)
    for g in range(n):
        for r in range(n):
            if problem.allowed(g, r):
                cost[g, r] = 0.0 if old[g] == r else 1.0
    # random tie-break among minimum-change repairs; total noise < 1 keeps optimality
    cost += np.array([[rng.random() for _ in range(n)] for _ in range(n)]) / (n + 1) ** 2
    rows, cols = linear_sum_assignment(cost)
    out = [-1] * n
    for g, r in zip(rows, cols):
        out[int(g)] = int(r)
    if not problem.is_valid(out, "any"):  # pragma: no cover - guarded by check()
        raise Infeasible(report)
    return out, "min_change"


def _repair_loop(problem: Problem, old: Sequence[int], rng: random.Random) -> list[int] | None:
    """Close a loop that lost one member with the fewest changed givers.

    Removing x from the loop r -> ... -> g -> (x) leaves a path r ... g in which
    only g lacks a recipient.

    * 1 change: g -> r (splice), if allowed.
    * Otherwise 2 changes never suffice: g must take some y != r, y's old giver a
      must then take r, and that splits the path into two loops. So we look for
      3 changes: cut a segment y1..ym out of the path (a -> y1 ... ym -> b) and
      move it to the end: a -> b, g -> y1, ym -> r. Among all valid segments one
      is chosen uniformly at random.

    Returns None when neither exists (the caller redraws).
    """
    n = problem.n
    broken = [g for g in range(n) if old[g] == -1]
    used = {r for r in old if r != -1}
    missing = [r for r in range(n) if r not in used]
    if len(broken) != 1 or len(missing) != 1:
        return None
    g, r = broken[0], missing[0]
    path = [r]
    while path[-1] != g:
        nxt = old[path[-1]]
        if nxt == -1 or len(path) > n:
            return None
        path.append(nxt)
    if len(path) != n:
        return None
    if problem.allowed(g, r):
        out = list(old)
        out[g] = r
        return out
    k = len(path)
    options = []
    for i in range(1, k - 1):          # y1 = path[i], a = path[i-1]
        if not problem.allowed(g, path[i]):
            continue
        for j in range(i, k - 1):      # ym = path[j], b = path[j+1]
            if problem.allowed(path[j], r) and problem.allowed(path[i - 1], path[j + 1]):
                options.append((i, j))
    if not options:
        return None
    i, j = rng.choice(options)
    out = list(old)
    out[path[i - 1]] = path[j + 1]
    out[g] = path[i]
    out[path[j]] = r
    return out if problem.is_valid(out, "cycle") else None


def insert_late_joiner(problem: Problem, old: Sequence[int], new: int, rng: random.Random | None = None,
                       mode: str = "any") -> tuple[list[int], str]:
    """``problem`` includes the newcomer at index ``new``; ``old`` is the previous draw
    over the other indices (``old[new]`` is ignored). Splices the newcomer into one
    existing pair a->b as a->new->b, changing exactly one existing giver. Falls back
    to a minimum-change repair (any) or a redraw (cycle)."""
    rng = rng or random.Random()
    n = problem.n
    cands = [a for a in range(n) if a != new and problem.allowed(a, new) and problem.allowed(new, old[a])]
    if cands:
        a = rng.choice(cands)
        out = list(old)
        out[new] = old[a]
        out[a] = new
        return out, "splice"
    base = list(old)
    base[new] = -1
    return repair_withdrawal(problem, base, rng, mode)


def changed_givers(before: dict[int, int], after: dict[int, int]) -> list[int]:
    return sorted(g for g in after if g in before and before[g] != after[g])
