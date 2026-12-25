"""Day-by-day household simulation comparing planners.

Each simulated day:
  1. trips announced today become known (lead time 0-10 days, some start today),
  2. occasionally someone swaps one of their upcoming chores to a housemate (pinned),
  3. the plan for the next 14 days is recomputed; churn is measured on the
     next 7 days against yesterday's plan (excluding the swapped occurrence),
  4. today's chores get done by the planned assignee, or 5% of the time covered
     by another eligible housemate.

All planners see the same events. The yardstick is the ledger in core.py plus an
independent load-spread metric (minutes done per day at home, compared across
the unrestricted full-share members only).
"""
from __future__ import annotations

import random
import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from .core import (
    DONE,
    PLANNERS,
    Away,
    Chore,
    House,
    Member,
    Record,
    eligible,
    is_available,
    ledger,
)

START = date(2026, 1, 5)  # a Monday
PLAN_DAYS = 14
CHURN_DAYS = 7


def synthetic_house(rng: random.Random, weeks: int) -> tuple[House, list[tuple[date, Away]]]:
    members = [
        Member(1, "Ana"),
        Member(2, "Ben"),
        Member(3, "Chi"),
        Member(4, "Dev"),
        Member(5, "Eli", share=0.5),  # teenager / part-time housemate
    ]
    spec = [
        ("cook dinner", 45, 1, {5}),
        ("dishes", 20, 1, set()),
        ("plants", 5, 2, set()),
        ("trash", 10, 3, set()),
        ("laundry", 40, 3, set()),
        ("vacuum", 30, 7, set()),
        ("bathroom", 35, 7, set()),
        ("groceries", 60, 7, {5}),
        ("deep clean kitchen", 50, 14, set()),
    ]
    chores = [
        Chore(i + 1, name, mins, every, START + timedelta(days=rng.randrange(every)), frozenset(exc))
        for i, (name, mins, every, exc) in enumerate(spec)
    ]
    horizon = weeks * 7
    trips: list[tuple[date, Away]] = []
    for m in members:
        for _ in range(2):
            length = rng.randint(3, 10)
            first = START + timedelta(days=rng.randrange(7, horizon - length))
            lead = rng.choice([0, 0, 1, 3, 5, 10])
            trips.append((first - timedelta(days=lead), Away(m.id, first, first + timedelta(days=length - 1))))
    return House(members, chores, []), trips


@dataclass
class RunResult:
    planner: str
    seed: int
    final_max_abs: float
    mean_max_abs: float
    load_spread: float
    churn: float
    unassigned: int


def simulate(planner: str, seed: int, weeks: int = 26, stickiness: float = 0.0,
             swap_rate: float = 0.10, cover_rate: float = 0.05) -> RunResult:
    rng = random.Random(seed)
    house, trips = synthetic_house(rng, weeks)
    events = random.Random(seed * 7919 + 1)  # same event stream for every planner
    plan_fn = PLANNERS[planner]
    records: list[Record] = []
    pins: dict = {}
    previous: dict = {}
    max_abs_series = []
    changed = compared = 0
    unassigned = 0
    for k in range(weeks * 7):
        today = START + timedelta(days=k)
        house.aways.extend(a for announced, a in trips if announced == today)
        swapped = None
        if events.random() < swap_rate and previous:
            upcoming = sorted(key for key in previous if today <= key[1] < today + timedelta(days=CHURN_DAYS)
                              and previous[key] is not None)
            if upcoming:
                key = events.choice(upcoming)
                chore = house.chore(key[0])
                others = [i for i in eligible(house, chore, key[1]) if i != previous[key]]
                if others:
                    pins[key] = events.choice(others)
                    swapped = key
        plan = plan_fn(house, records, today, PLAN_DAYS, pins=pins, previous=previous,
                       stickiness=stickiness, epoch=START)
        current = {(a.chore_id, a.day): a.assignee for a in plan}
        for key, who in current.items():
            if key[1] < today + timedelta(days=CHURN_DAYS) and key in previous and key != swapped:
                compared += 1
                changed += previous[key] != who
        previous = current
        cover_roll = events.random()
        cover_pick = events.random()
        for a in plan:
            if a.day != today:
                continue
            if a.assignee is None:
                unassigned += 1
                continue
            doer = a.assignee
            if cover_roll < cover_rate:
                others = [i for i in eligible(house, house.chore(a.chore_id), today) if i != doer]
                if others:
                    doer = others[int(cover_pick * len(others))]
            records.append(Record(a.chore_id, today, DONE, a.assignee, doer))
        max_abs_series.append(ledger(house, records).max_abs())
    led = ledger(house, records)
    days = weeks * 7
    per_home_day = []
    unrestricted = [m for m in house.members
                    if m.share == 1.0 and not any(m.id in c.excluded for c in house.chores)]
    for m in unrestricted:
        home = sum(is_available(house, m.id, START + timedelta(days=k)) for k in range(days))
        per_home_day.append(led.credit[m.id] / home)
    return RunResult(
        planner=planner if not stickiness else f"{planner}+sticky{stickiness:g}",
        seed=seed,
        final_max_abs=led.max_abs(),
        mean_max_abs=statistics.fmean(max_abs_series),
        load_spread=max(per_home_day) / min(per_home_day),
        churn=changed / compared if compared else 0.0,
        unassigned=unassigned,
    )


CONFIGS = [("wheel", 0.0), ("round_robin", 0.0), ("balanced", 0.0), ("balanced", 15.0), ("balanced", 30.0)]


def run(seeds: list[int], weeks: int = 26) -> list[RunResult]:
    return [simulate(p, s, weeks, stickiness=st) for p, st in CONFIGS for s in seeds]


def summarize(results: list[RunResult]) -> list[dict]:
    rows = []
    for name in dict.fromkeys(r.planner for r in results):
        rs = [r for r in results if r.planner == name]
        rows.append({
            "planner": name,
            "final_max_abs": statistics.fmean(r.final_max_abs for r in rs),
            "worst_final_max_abs": max(r.final_max_abs for r in rs),
            "mean_max_abs": statistics.fmean(r.mean_max_abs for r in rs),
            "load_spread": statistics.fmean(r.load_spread for r in rs),
            "churn": statistics.fmean(r.churn for r in rs),
            "unassigned": statistics.fmean(r.unassigned for r in rs),
        })
    return rows


def report(seeds: list[int], weeks: int = 26) -> str:
    rows = summarize(run(seeds, weeks))
    lines = [
        f"# chorewheel benchmark ({len(seeds)} seeds: {seeds[0]}..{seeds[-1]}, {weeks} weeks, 5 members, 9 chores)",
        "",
        "Means over seeds. Balance = minutes done minus fair share of chores the member could do.",
        "Load spread = max/min of minutes done per day at home among the 4 unrestricted full-share members (1.00 = even);",
        "it does not use the ledger, so it is an independent check.",
        "Churn = share of next-7-day assignments that changed since the previous day's plan.",
        "",
        "| planner | final max abs balance (min) | worst seed | mean max abs balance over time | load spread | churn | unassigned |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['planner']} | {r['final_max_abs']:.1f} | {r['worst_final_max_abs']:.1f} | "
            f"{r['mean_max_abs']:.1f} | {r['load_spread']:.3f} | {r['churn']:.1%} | {r['unassigned']:.1f} |"
        )
    return "\n".join(lines) + "\n"
