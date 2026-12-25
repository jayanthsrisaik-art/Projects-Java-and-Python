"""Pure scheduling logic: the fairness ledger and the planners.

Fairness model
--------------
Every completed chore occurrence of ``w`` minutes creates an *obligation* of
``w`` minutes that is split among the members who could have done it that day
(member that day -- joined and not yet left -- not away, not excluded from the chore), in proportion to their
``share``.  The member who actually did it is *credited* ``w`` minutes.

    balance = credit - obligation

Balances always sum to zero.  A positive balance means "has done more than
their fair share"; negative means "owes minutes".  Time away and chores a
member is excluded from never create debt.

The balanced planner walks future occurrences in date order and gives each one
to the eligible member whose *projected* balance would be lowest after taking
it.  Pinned assignments (accepted swaps, claims) are respected and simply
enter the projection, so a swap is paid back automatically by later plans.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Mapping, Optional

Key = tuple[int, date]  # (chore_id, day)

DONE = "done"
SKIPPED = "skipped"


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    share: float = 1.0
    joined: Optional[date] = None  # owes nothing before this day
    left: Optional[date] = None  # owes nothing from this day on (inactive)

    @property
    def active(self) -> bool:
        return self.left is None

    def member_on(self, day: date) -> bool:
        return (self.joined is None or day >= self.joined) and (self.left is None or day < self.left)


@dataclass(frozen=True)
class Chore:
    id: int
    name: str
    minutes: int
    every_days: int
    start: date
    excluded: frozenset[int] = field(default_factory=frozenset)

    def occurs_on(self, day: date) -> bool:
        return day >= self.start and (day - self.start).days % self.every_days == 0


@dataclass(frozen=True)
class Away:
    member_id: int
    start: date
    end: date  # inclusive

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass(frozen=True)
class Record:
    """A settled occurrence: done (by ``done_by``) or skipped."""

    chore_id: int
    day: date
    status: str
    assignee: Optional[int] = None
    done_by: Optional[int] = None


@dataclass(frozen=True)
class Assignment:
    chore_id: int
    day: date
    assignee: Optional[int]
    minutes: int
    pinned: bool = False
    note: str = ""


@dataclass
class House:
    members: list[Member]
    chores: list[Chore]
    aways: list[Away] = field(default_factory=list)

    def member(self, member_id: int) -> Member:
        for m in self.members:
            if m.id == member_id:
                return m
        raise KeyError(member_id)

    def chore(self, chore_id: int) -> Chore:
        for c in self.chores:
            if c.id == chore_id:
                return c
        raise KeyError(chore_id)


def is_available(house: House, member_id: int, day: date) -> bool:
    return not any(a.member_id == member_id and a.covers(day) for a in house.aways)


def eligible(house: House, chore: Chore, day: date) -> list[int]:
    """Members who could do ``chore`` on ``day``, sorted by id."""
    return sorted(
        m.id
        for m in house.members
        if m.member_on(day)
        and m.share > 0
        and m.id not in chore.excluded
        and is_available(house, m.id, day)
    )


def split_obligation(house: House, minutes: float, elig: Iterable[int]) -> dict[int, float]:
    elig = list(elig)
    total = sum(house.member(i).share for i in elig)
    if total <= 0:
        return {}
    return {i: minutes * house.member(i).share / total for i in elig}


@dataclass
class Ledger:
    credit: dict[int, float]
    obligation: dict[int, float]

    @property
    def balance(self) -> dict[int, float]:
        return {i: self.credit[i] - self.obligation[i] for i in self.credit}

    def max_abs(self) -> float:
        return max((abs(v) for v in self.balance.values()), default=0.0)


def empty_ledger(house: House) -> Ledger:
    ids = [m.id for m in house.members]
    return Ledger({i: 0.0 for i in ids}, {i: 0.0 for i in ids})


def apply_done(house: House, led: Ledger, chore: Chore, day: date, doer: int) -> None:
    for i, share in split_obligation(house, chore.minutes, eligible(house, chore, day)).items():
        led.obligation[i] += share
    led.credit[doer] = led.credit.get(doer, 0.0) + chore.minutes
    led.obligation.setdefault(doer, 0.0)


def ledger(house: House, records: Iterable[Record]) -> Ledger:
    """Ledger of settled history. Skipped occurrences have no effect."""
    led = empty_ledger(house)
    for r in records:
        if r.status == DONE and r.done_by is not None:
            apply_done(house, led, house.chore(r.chore_id), r.day, r.done_by)
    return led


def occurrences(house: House, start: date, days: int) -> list[tuple[Chore, date]]:
    """All chore occurrences in [start, start+days), date order, longest chore first."""
    out = []
    for k in range(days):
        day = start + timedelta(days=k)
        todays = [c for c in house.chores if c.occurs_on(day)]
        todays.sort(key=lambda c: (-c.minutes, c.id))
        out.extend((c, day) for c in todays)
    return out


def plan_balanced(
    house: House,
    records: Iterable[Record],
    start: date,
    days: int,
    pins: Optional[Mapping[Key, int]] = None,
    previous: Optional[Mapping[Key, Optional[int]]] = None,
    stickiness: float = 0.0,
    **_: object,
) -> list[Assignment]:
    """Greedy minimum-projected-balance plan.

    ``stickiness`` (minutes): keep the previously planned assignee if their
    projected balance is within this many minutes of the best candidate.
    It trades a little fairness for plans that do not reshuffle every time
    something changes.
    """
    records = list(records)
    pins = pins or {}
    previous = previous or {}
    settled = {(r.chore_id, r.day) for r in records}
    led = ledger(house, records)
    bal = led.balance
    out: list[Assignment] = []
    for chore, day in occurrences(house, start, days):
        key = (chore.id, day)
        if key in settled:
            continue
        elig = eligible(house, chore, day)
        if not elig:
            out.append(Assignment(chore.id, day, None, chore.minutes, note="nobody available"))
            continue
        ob = split_obligation(house, chore.minutes, elig)
        pinned = pins.get(key)
        note = ""
        if pinned is not None and pinned in elig:
            choice, is_pin = pinned, True
        else:
            if pinned is not None:
                note = "pin dropped: member unavailable"
            post = {i: bal[i] + chore.minutes - ob[i] for i in elig}
            best = min(elig, key=lambda i: (post[i], i))
            choice, is_pin = best, False
            prev = previous.get(key)
            if prev is not None and prev in post and post[prev] <= post[best] + stickiness:
                choice = prev
        for i, v in ob.items():
            bal[i] -= v
        bal[choice] += chore.minutes
        out.append(Assignment(chore.id, day, choice, chore.minutes, is_pin, note))
    return out


def project(house: House, records: Iterable[Record], plan: Iterable[Assignment]) -> Ledger:
    """Ledger if everything in ``plan`` gets done as assigned."""
    led = ledger(house, records)
    for a in plan:
        if a.assignee is not None:
            apply_done(house, led, house.chore(a.chore_id), a.day, a.assignee)
    return led


# ---------------------------------------------------------------- baselines


def plan_round_robin(
    house: House,
    records: Iterable[Record],
    start: date,
    days: int,
    pins: Optional[Mapping[Key, int]] = None,
    **_: object,
) -> list[Assignment]:
    """Per-chore rotation: next eligible member after the last assignee."""
    records = sorted(records, key=lambda r: r.day)
    pins = pins or {}
    settled = {(r.chore_id, r.day) for r in records}
    order = [m.id for m in house.members]
    last: dict[int, int] = {}
    for r in records:
        if r.assignee is not None:
            last[r.chore_id] = r.assignee
    out = []
    for chore, day in occurrences(house, start, days):
        key = (chore.id, day)
        if key in settled:
            continue
        elig = set(eligible(house, chore, day))
        if not elig:
            out.append(Assignment(chore.id, day, None, chore.minutes, note="nobody available"))
            continue
        pinned = pins.get(key)
        if pinned is not None and pinned in elig:
            out.append(Assignment(chore.id, day, pinned, chore.minutes, True))
            continue  # a swap does not move the rotation pointer
        pos = order.index(last[chore.id]) + 1 if chore.id in last else 0
        choice = next(order[(pos + k) % len(order)] for k in range(len(order)) if order[(pos + k) % len(order)] in elig)
        last[chore.id] = choice
        out.append(Assignment(chore.id, day, choice, chore.minutes))
    return out


def plan_wheel(
    house: House,
    records: Iterable[Record],
    start: date,
    days: int,
    pins: Optional[Mapping[Key, int]] = None,
    epoch: Optional[date] = None,
    **_: object,
) -> list[Assignment]:
    """Classic paper chore wheel: chore j belongs to member (j + week) mod n.

    If the owner is away or excluded, the next member around the wheel covers it.
    """
    pins = pins or {}
    settled = {(r.chore_id, r.day) for r in records}
    order = [m.id for m in house.members]
    chore_ids = [c.id for c in house.chores]
    epoch = epoch or min(c.start for c in house.chores)
    out = []
    for chore, day in occurrences(house, start, days):
        key = (chore.id, day)
        if key in settled:
            continue
        elig = set(eligible(house, chore, day))
        if not elig:
            out.append(Assignment(chore.id, day, None, chore.minutes, note="nobody available"))
            continue
        pinned = pins.get(key)
        if pinned is not None and pinned in elig:
            out.append(Assignment(chore.id, day, pinned, chore.minutes, True))
            continue
        week = (day - epoch).days // 7
        pos = (chore_ids.index(chore.id) + week) % len(order)
        choice = next(order[(pos + k) % len(order)] for k in range(len(order)) if order[(pos + k) % len(order)] in elig)
        out.append(Assignment(chore.id, day, choice, chore.minutes))
    return out


PLANNERS = {
    "balanced": plan_balanced,
    "round_robin": plan_round_robin,
    "wheel": plan_wheel,
}
