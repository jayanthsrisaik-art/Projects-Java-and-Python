"""Synthetic organisation: a cost-centre tree that is reorganised over three years.

Day 0 builds a tree of departments (root -> divisions -> departments -> teams -> cost
centres). Afterwards, on random days: subtrees move to a new parent (never into their own
subtree), new leaves are created, empty leaves retire, and on each 1 January a larger
reorganisation moves many subtrees at once. Facts are daily expenses in integer cents on
active nodes, mostly leaves.

``dirty=True`` appends broken events and facts of the kinds real feeds contain, for the
validation demo: a cycle, a move under a node that does not exist, retiring a node that
still has children, a duplicate event, and facts on unknown / retired nodes.
"""

from __future__ import annotations

import datetime as dt
import random

from treeroll.events import Event, Fact


def _d(start: dt.date, offset: int) -> str:
    return (start + dt.timedelta(days=offset)).isoformat()


def simulate(n_nodes: int = 1500, days: int = 1096, seed: int = 0,
             fact_rate: float = 0.12, start: str = "2024-01-01",
             dirty: bool = False) -> tuple[list[Event], list[Fact]]:
    rng = random.Random(seed)
    s = dt.date.fromisoformat(start)
    events: list[Event] = []
    line = 2
    parent: dict[str, str | None] = {"N0000": None}
    children: dict[str, set[str]] = {"N0000": set()}
    events.append(Event("N0000", None, _d(s, 0), "set", line))
    nodes = ["N0000"]
    next_id = 1

    def new_id() -> str:
        nonlocal next_id
        nid = f"N{next_id:04d}"
        next_id += 1
        return nid

    def add(node: str, par: str, day: int) -> None:
        nonlocal line
        line += 1
        parent[node] = par
        children[node] = set()
        children[par].add(node)
        events.append(Event(node, par, _d(s, day), "set", line))

    # initial tree: breadth-first with shrinking fan-out
    frontier = ["N0000"]
    fanout = [6, 5, 4, 4, 3, 3]
    level = 0
    while len(parent) < n_nodes and frontier:
        nxt = []
        for p in frontier:
            for _ in range(rng.randint(2, fanout[min(level, len(fanout) - 1)] + 1)):
                if len(parent) >= n_nodes:
                    break
                nid = new_id()
                add(nid, p, 0)
                nxt.append(nid)
        frontier = nxt
        level += 1

    def subtree(n: str) -> set[str]:
        out, stack = set(), [n]
        while stack:
            x = stack.pop()
            out.add(x)
            stack.extend(children[x])
        return out

    def depth(n: str) -> int:
        d = 0
        while parent[n] is not None:
            n = parent[n]
            d += 1
        return d

    retired: dict[str, int] = {}

    def move(day: int, used: set[str]) -> None:
        nonlocal line
        cands = [n for n in parent if parent[n] is not None and n not in used]
        n = rng.choice(cands)
        sub = subtree(n)
        if sub & used:
            return
        d = depth(n)
        targets = [p for p in parent if p not in sub and depth(p) == d - 1
                   and p != parent[n] and p not in used]
        if not targets:
            return
        p = rng.choice(targets)
        children[parent[n]].discard(n)
        parent[n] = p
        children[p].add(n)
        line += 1
        events.append(Event(n, p, _d(s, day), "set", line))
        used.add(n)

    for day in range(1, days):
        date = s + dt.timedelta(days=day)
        used: set[str] = set()
        if date.month == 1 and date.day == 1:
            for _ in range(rng.randint(20, 40)):
                move(day, used)
            continue
        r = rng.random()
        if r < 0.10:
            for _ in range(rng.randint(1, 3)):
                move(day, used)
        elif r < 0.16:
            p = rng.choice([n for n in parent if depth(n) <= 3])
            add(new_id(), p, day)
        elif r < 0.20:
            leaves = [n for n in parent if not children[n] and parent[n] is not None]
            n = rng.choice(leaves)
            line += 1
            events.append(Event(n, None, _d(s, day), "retire", line))
            children[parent[n]].discard(n)
            del parent[n]
            retired[n] = day

    # facts: replay events to know which nodes are active on each day
    by_day: dict[str, list[Event]] = {}
    for e in events:
        by_day.setdefault(e.valid_from, []).append(e)
    active: dict[str, bool] = {}
    kids: dict[str, int] = {}
    cur_parent: dict[str, str | None] = {}
    facts: list[Fact] = []
    fline = 1
    for day in range(days):
        ds = _d(s, day)
        for e in by_day.get(ds, []):
            old = cur_parent.get(e.node)
            if old is not None:
                kids[old] -= 1
            if e.action == "set":
                cur_parent[e.node] = e.parent
                active[e.node] = True
                if e.parent is not None:
                    kids[e.parent] = kids.get(e.parent, 0) + 1
            else:
                cur_parent.pop(e.node, None)
                active[e.node] = False
        for n, on in active.items():
            if not on:
                continue
            leaf = kids.get(n, 0) == 0
            if rng.random() < (fact_rate if leaf else fact_rate / 10):
                fline += 1
                facts.append(Fact(n, ds, rng.randint(500, 250_000), fline))

    if dirty:
        busy = {e.valid_from for e in events}
        free = [o for o in range(days - 1, days // 2, -1) if _d(s, o) not in busy]
        o_cycle, o_orphan, o_retire, o_dup = sorted(free[:4])
        late = _d(s, o_cycle)
        internal = [n for n in parent if children[n] and parent[n] is not None]
        a = rng.choice(internal)
        b = rng.choice(sorted(subtree(a) - {a}))
        extra = [
            Event(a, b, late, "set"),                          # cycle
            Event(rng.choice(sorted(parent)), "N9999", _d(s, o_orphan), "set"),  # orphan
            Event(rng.choice(internal), None, _d(s, o_retire), "retire"),  # has children
        ]
        dup = rng.choice(sorted(n for n in parent if parent[n] is not None))
        extra += [Event(dup, "N0000", _d(s, o_dup), "set"),
                  Event(dup, rng.choice(internal), _d(s, o_dup), "set")]
        for e in extra:
            line += 1
            events.append(Event(e.node, e.parent, e.valid_from, e.action, line))
        gone, gone_day = next(iter(retired.items()))
        facts.append(Fact("N9999", _d(s, 100), 1234, fline + 1))
        facts.append(Fact(gone, _d(s, min(days - 1, gone_day + 3)), 999, fline + 2))
    return events, facts
