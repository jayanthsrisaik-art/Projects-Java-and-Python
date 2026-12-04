"""Independent reference count used only by tests and the benchmark.

It is written differently from :mod:`runoff.tabulate` on purpose: each ballot
is first reduced to the list of candidates the count could ever reach plus a
terminal reason, and every round is recounted from scratch from those lists
(no incremental transfers). Tie-breaking re-implements the published rule
from its description, not from the production code.
"""

from __future__ import annotations

import hashlib


def _reduce(ballot, max_skips):
    seen: list[str] = []
    blanks = 0
    marks = [tuple(m) for m in ballot]
    for idx in range(len(marks)):
        m = marks[idx]
        if len(m) == 0:
            blanks += 1
            if max_skips is not None and blanks == max_skips + 1:
                rest_marked = [x for x in marks[idx + 1:] if len(x) > 0]
                return seen, ("skipped" if rest_marked else "no_more_rankings")
        elif len(set(m)) > 1:
            return seen, "overvote"
        else:
            blanks = 0
            if m[0] not in seen:
                seen.append(m[0])
    return seen, "no_more_rankings"


def oracle_count(ballots, candidates, max_skips=1, seed="runoff"):
    """Return (winner, [(tallies, exhausted, eliminated), ...])."""
    reduced = [_reduce(b, max_skips) for b in ballots if any(len(m) for m in b)]
    alive = list(candidates)
    rounds = []
    past: list[dict] = []
    while True:
        tallies = dict.fromkeys(alive, 0)
        exhausted = {"overvote": 0, "skipped": 0, "no_more_rankings": 0}
        for prefs, why in reduced:
            hit = [c for c in prefs if c in tallies]
            if hit:
                tallies[hit[0]] += 1
            else:
                exhausted[why] += 1
        total = sum(tallies.values())
        if len(alive) == 1:
            rounds.append((tallies, exhausted, None))
            return alive[0], rounds
        best = sorted(tallies.items(), key=lambda kv: -kv[1])
        if total > 0 and 2 * best[0][1] > total and (len(best) == 1 or best[1][1] < best[0][1]):
            rounds.append((tallies, exhausted, None))
            return best[0][0], rounds
        fewest = min(tallies.values())
        group = {c for c in alive if tallies[c] == fewest}
        for prev in reversed(past):
            if len(group) == 1:
                break
            m = min(prev[c] for c in group)
            group = {c for c in group if prev[c] == m}
        if len(group) > 1:
            rn = len(past) + 1
            group = {min(group, key=lambda c: hashlib.sha256(
                (seed + "|" + str(rn) + "|" + c).encode()).hexdigest())}
        out = group.pop()
        rounds.append((tallies, exhausted, out))
        past.append(tallies)
        alive.remove(out)
