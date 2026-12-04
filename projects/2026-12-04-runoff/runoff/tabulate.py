"""Instant-runoff (single-winner ranked-choice) tabulation.

A ballot is a sequence of *marks*. Each mark is a tuple of candidate names:

* ``()``          -- a skipped ranking (nothing marked at this rank)
* ``("A",)``      -- one candidate marked at this rank
* ``("A", "B")``  -- an overvote (two or more candidates at the same rank)

Ballots cast through the web API only ever contain single-candidate marks.
Paper cast-vote records (see :mod:`runoff.cvr`) can contain all three.

Ballot rules (all configurable through :class:`Rules`):

* A repeated candidate is ignored at its later ranks.
* An overvote exhausts the ballot when the count reaches it.
* ``max_skips`` consecutive skipped rankings are tolerated; one more exhausts
  the ballot if a later rank is marked (``None`` = unlimited skips).

Count rules:

* Each round a ballot counts for its highest-ranked continuing candidate.
* A candidate wins with strictly more than half of the ballots that are still
  continuing in that round (exhausted ballots leave the denominator).
* Otherwise the candidate with the fewest votes is eliminated. Ties for last
  are broken by the most recent previous round in which the tied candidates
  had different totals, then by a published, seeded lot.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Iterable, Sequence

Mark = tuple[str, ...]
Ballot = Sequence[Mark]

# Exhaustion reasons
OVERVOTE = "overvote"
SKIPPED = "skipped"
EXHAUSTED = "no_more_rankings"
REASONS = (OVERVOTE, SKIPPED, EXHAUSTED)


@dataclass(frozen=True)
class Rules:
    max_skips: int | None = 1
    tiebreak_seed: str = "runoff"

    def __post_init__(self) -> None:
        if self.max_skips is not None and self.max_skips < 0:
            raise ValueError("max_skips must be >= 0 or None")


@dataclass
class Round:
    number: int
    tallies: dict[str, int]
    continuing_ballots: int
    threshold: int  # votes needed to win this round (> half)
    exhausted: dict[str, int]  # cumulative, by reason
    eliminated: str | None = None
    tiebreak: dict | None = None
    transfers: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "round": self.number,
            "tallies": self.tallies,
            "continuing_ballots": self.continuing_ballots,
            "threshold": self.threshold,
            "exhausted": self.exhausted,
            "eliminated": self.eliminated,
            "tiebreak": self.tiebreak,
            "transfers": self.transfers,
        }


@dataclass
class Result:
    candidates: list[str]
    winner: str | None
    rounds: list[Round]
    ballots_total: int
    undervotes: int
    plurality_winner: str | None
    condorcet_winner: str | None
    pairwise: dict[str, dict[str, int]]
    rules: Rules

    def to_dict(self) -> dict:
        return {
            "candidates": self.candidates,
            "winner": self.winner,
            "ballots_total": self.ballots_total,
            "undervotes": self.undervotes,
            "rules": {"max_skips": self.rules.max_skips,
                      "tiebreak_seed": self.rules.tiebreak_seed},
            "rounds": [r.to_dict() for r in self.rounds],
            "plurality_winner": self.plurality_winner,
            "condorcet_winner": self.condorcet_winner,
            "pairwise": self.pairwise,
        }


def validate(ballots: Iterable[Ballot], candidates: Sequence[str]) -> list[list[Mark]]:
    """Return ballots as lists of tuples; raise ValueError on unknown names."""
    if len(candidates) == 0:
        raise ValueError("at least one candidate is required")
    if len(set(candidates)) != len(candidates):
        raise ValueError("candidate names must be unique")
    known = set(candidates)
    out: list[list[Mark]] = []
    for i, ballot in enumerate(ballots):
        marks: list[Mark] = []
        for mark in ballot:
            mark = tuple(mark)
            for name in mark:
                if name not in known:
                    raise ValueError(f"ballot {i}: unknown candidate {name!r}")
            if len(set(mark)) != len(mark):
                mark = tuple(dict.fromkeys(mark))
            marks.append(mark)
        out.append(marks)
    return out


def current_choice(ballot: Ballot, continuing: set[str], rules: Rules) -> str:
    """Scan a ballot and return its continuing candidate or an exhaustion reason.

    Returned value is a candidate name or one of REASONS (reasons are not valid
    candidate names; see :func:`tabulate`).
    """
    blank_run = 0
    for i, mark in enumerate(ballot):
        if len(mark) == 0:
            blank_run += 1
            if rules.max_skips is not None and blank_run > rules.max_skips:
                if any(len(m) > 0 for m in ballot[i + 1:]):
                    return SKIPPED
                return EXHAUSTED
            continue
        if len(mark) > 1:
            return OVERVOTE
        blank_run = 0
        if mark[0] in continuing:
            return mark[0]
    return EXHAUSTED


def _lot_key(seed: str, round_no: int, name: str) -> str:
    return hashlib.sha256(f"{seed}|{round_no}|{name}".encode()).hexdigest()


def break_tie(tied: Sequence[str], history: Sequence[dict[str, int]],
              round_no: int, seed: str) -> tuple[str, dict]:
    """Pick which of ``tied`` (all with the lowest total) to eliminate."""
    remaining = sorted(tied)
    for prev in range(len(history) - 1, -1, -1):
        low = min(history[prev].get(c, 0) for c in remaining)
        narrowed = [c for c in remaining if history[prev].get(c, 0) == low]
        if len(narrowed) < len(remaining):
            remaining = narrowed
            if len(remaining) == 1:
                return remaining[0], {"method": "previous_round", "tied": sorted(tied),
                                      "decided_by_round": prev + 1}
    loser = min(remaining, key=lambda c: _lot_key(seed, round_no, c))
    return loser, {"method": "lot", "tied": sorted(tied),
                   "lot_among": remaining, "seed": seed}


def pairwise_matrix(ballots: Sequence[Ballot], candidates: Sequence[str],
                    rules: Rules) -> dict[str, dict[str, int]]:
    """d[a][b] = ballots ranking a above b (ranked beats unranked).

    Only the part of each ballot the count could reach is used: ranks after an
    overvote or after a disqualifying run of skips are ignored.
    """
    d = {a: {b: 0 for b in candidates if b != a} for a in candidates}
    for ballot in ballots:
        order = usable_prefix(ballot, rules)[0]
        pos = {c: i for i, c in enumerate(order)}
        for a in order:
            for b in candidates:
                if b != a and (b not in pos or pos[a] < pos[b]):
                    d[a][b] += 1
    return d


def usable_prefix(ballot: Ballot, rules: Rules) -> tuple[list[str], str]:
    """Distinct candidates the count can reach, in rank order, plus the
    reason the ballot exhausts once all of them are eliminated."""
    order: list[str] = []
    blank_run = 0
    for i, mark in enumerate(ballot):
        if not mark:
            blank_run += 1
            if rules.max_skips is not None and blank_run > rules.max_skips:
                later = any(m for m in ballot[i + 1:])
                return order, SKIPPED if later else EXHAUSTED
            continue
        if len(mark) > 1:
            return order, OVERVOTE
        blank_run = 0
        if mark[0] not in order:
            order.append(mark[0])
    return order, EXHAUSTED


def condorcet_winner(d: dict[str, dict[str, int]]) -> str | None:
    for a, row in d.items():
        if all(row[b] > d[b][a] for b in row):
            return a
    return None


def tabulate(ballots: Iterable[Ballot], candidates: Sequence[str],
             rules: Rules = Rules()) -> Result:
    candidates = list(candidates)
    for reserved in REASONS:
        if reserved in candidates:
            raise ValueError(f"{reserved!r} is a reserved name")
    cleaned = validate(ballots, candidates)
    undervotes = sum(1 for b in cleaned if not any(b))
    counted = [b for b in cleaned if any(b)]

    continuing = set(candidates)
    history: list[dict[str, int]] = []
    rounds: list[Round] = []
    assignment = [current_choice(b, continuing, rules) for b in counted]
    winner: str | None = None

    while True:
        tallies = {c: 0 for c in candidates if c in continuing}
        exhausted = {r: 0 for r in REASONS}
        for a in assignment:
            if a in tallies:
                tallies[a] += 1
            else:
                exhausted[a] += 1
        live = sum(tallies.values())
        rnd = Round(number=len(rounds) + 1, tallies=tallies, continuing_ballots=live,
                    threshold=live // 2 + 1, exhausted=exhausted)
        rounds.append(rnd)
        history.append(tallies)

        top = max(tallies.values())
        leaders = [c for c, v in tallies.items() if v == top]
        if len(continuing) == 1:
            winner = next(iter(continuing))
            break
        if live > 0 and top * 2 > live and len(leaders) == 1:
            winner = leaders[0]
            break

        low = min(tallies.values())
        tied = [c for c, v in tallies.items() if v == low]
        if len(tied) == 1:
            loser, tb = tied[0], None
        else:
            loser, tb = break_tie(tied, history[:-1], rnd.number, rules.tiebreak_seed)
        rnd.eliminated, rnd.tiebreak = loser, tb
        continuing.discard(loser)

        transfers: dict[str, int] = {}
        for i, a in enumerate(assignment):
            if a == loser:
                nxt = current_choice(counted[i], continuing, rules)
                assignment[i] = nxt
                transfers[nxt] = transfers.get(nxt, 0) + 1
        rnd.transfers = dict(sorted(transfers.items()))

    first = rounds[0].tallies
    top1 = max(first.values()) if first else 0
    plurality = [c for c, v in first.items() if v == top1]
    d = pairwise_matrix(counted, candidates, rules)
    return Result(
        candidates=candidates, winner=winner, rounds=rounds,
        ballots_total=len(cleaned), undervotes=undervotes,
        plurality_winner=plurality[0] if len(plurality) == 1 else None,
        condorcet_winner=condorcet_winner(d) if len(candidates) > 1 else candidates[0],
        pairwise=d, rules=rules,
    )


def simple_ballots(rankings: Iterable[Sequence[str]]) -> list[list[Mark]]:
    """Convert plain ordered rankings (web ballots) to mark form."""
    return [[(c,) for c in r] for r in rankings]
