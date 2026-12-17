"""Sweep hierarchy events day by day, validate each day, and maintain an interval closure.

Each change date is applied as one atomic batch: if any rule fails, the whole day is rolled
back and reported (nothing half-applied leaks into the closure). Rules checked after applying
a day's batch:

* duplicate      the same node has two events on one day
* unknown-node   retire of a node that is not active
* noop           set to the parent the node already has (warning only, applied as nothing)
* orphan         an active node's parent is not active (missing, retired, never created)
* retired-with-children  a node is retired while it still has active children
* cycle          a node becomes its own ancestor

Closure rows are (ancestor, descendant, depth, valid_from, valid_to), self pairs included
with depth 0. ``valid_to`` is exclusive; open rows end at 9999-12-31.

The incremental builder recomputes ancestor chains only for the subtrees touched by a day's
changes (the moved/created/retired nodes and everything under them, before and after), and
diffs them against the previous chains. ``rebuild_full`` recomputes every active node on
every change date; it exists as a reference and for the benchmark.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import groupby

from treeroll.events import OPEN_END, Event

ERRORS = {"duplicate", "unknown-node", "orphan", "retired-with-children", "cycle"}


@dataclass(frozen=True)
class Issue:
    date: str
    node: str
    kind: str
    detail: str
    line: int = 0

    @property
    def is_error(self) -> bool:
        return self.kind in ERRORS


@dataclass(frozen=True, order=True)
class ClosureRow:
    ancestor: str
    descendant: str
    depth: int
    valid_from: str
    valid_to: str


@dataclass
class BuildResult:
    rows: list[ClosureRow]
    issues: list[Issue]
    rejected_days: list[str]
    change_days: int
    recomputed_chains: int  # ancestor chains recomputed (work measure)
    final_parent: dict[str, str | None] = field(default_factory=dict)


class _Tree:
    def __init__(self) -> None:
        self.parent: dict[str, str | None] = {}
        self.children: dict[str, set[str]] = defaultdict(set)

    def subtree(self, node: str) -> list[str]:
        out, stack = [], [node]
        seen = set()
        while stack:
            n = stack.pop()
            if n in seen:  # only reachable through a cycle, which validation reports
                continue
            seen.add(n)
            out.append(n)
            stack.extend(self.children.get(n, ()))
        return out

    def set_parent(self, node: str, parent: str | None) -> None:
        old = self.parent.get(node)
        if node in self.parent and old is not None:
            self.children[old].discard(node)
        self.parent[node] = parent
        if parent is not None:
            self.children[parent].add(node)

    def remove(self, node: str) -> None:
        old = self.parent.pop(node, None)
        if old is not None:
            self.children[old].discard(node)


def _chain(tree: _Tree, node: str, memo: dict[str, tuple[str, ...]],
           fixed: dict[str, tuple[str, ...]]) -> tuple[tuple[str, ...] | None, str]:
    """Ancestor chain (node, parent, grandparent, ...) and a status: "ok", "cycle" or
    "dangling" (some ancestor's parent is not active). ``fixed`` holds chains of nodes
    outside the affected set, which did not change this day."""
    path: list[str] = []
    on_path: set[str] = set()
    cur: str | None = node
    tail: tuple[str, ...] = ()
    while cur is not None:
        if cur in memo:
            tail = memo[cur]
            break
        if cur in fixed:
            tail = fixed[cur]
            break
        if cur in on_path:
            return None, "cycle"
        if cur not in tree.parent:
            return None, "dangling"
        on_path.add(cur)
        path.append(cur)
        cur = tree.parent[cur]
    chain = tail
    for n in reversed(path):
        chain = (n,) + chain
        memo[n] = chain
    return chain, "ok"


def _apply_day(tree: _Tree, day: str, events: list[Event]) -> tuple[list[Issue], set[str], dict]:
    """Apply one day's events. Returns (issues, affected nodes, undo log)."""
    issues: list[Issue] = []
    by_node: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        by_node[e.node].append(e)
    undo: dict[str, tuple[bool, str | None]] = {}
    changed: list[Event] = []
    for node, evs in by_node.items():
        if len(evs) > 1:
            lines = ", ".join(str(e.line) for e in evs)
            issues.append(Issue(day, node, "duplicate", f"{len(evs)} events (lines {lines})",
                                evs[0].line))
            continue
        e = evs[0]
        if e.action == "retire":
            if node not in tree.parent:
                issues.append(Issue(day, node, "unknown-node", "retire of inactive node", e.line))
                continue
        elif node in tree.parent and tree.parent[node] == e.parent:
            issues.append(Issue(day, node, "noop", f"already under {e.parent}", e.line))
            continue
        changed.append(e)

    affected: set[str] = set()
    for e in changed:  # old subtrees, before anything moves
        if e.node in tree.parent:
            affected.update(tree.subtree(e.node))
    for e in changed:
        undo.setdefault(e.node, (e.node in tree.parent, tree.parent.get(e.node)))
        if e.action == "retire":
            tree.remove(e.node)
        else:
            tree.set_parent(e.node, e.parent)
    for e in changed:  # new subtrees
        if e.node in tree.parent:
            affected.update(tree.subtree(e.node))
        affected.add(e.node)

    for e in changed:
        if e.action == "retire":
            kids = sorted(tree.children.get(e.node, ()))
            if kids:
                issues.append(Issue(day, e.node, "retired-with-children",
                                    f"active children: {', '.join(kids[:5])}", e.line))
        elif e.parent is not None and e.parent not in tree.parent:
            issues.append(Issue(day, e.node, "orphan", f"parent {e.parent} is not active",
                                e.line))
    return issues, affected, undo


def _undo(tree: _Tree, undo: dict) -> None:
    for node, (was_active, old_parent) in undo.items():
        tree.remove(node)
    for node, (was_active, old_parent) in undo.items():
        if was_active:
            tree.set_parent(node, old_parent)


def build_closure(events: list[Event], full: bool = False) -> BuildResult:
    """Sweep events in date order. ``full=True`` recomputes all chains on every change day."""
    tree = _Tree()
    chains: dict[str, tuple[str, ...]] = {}
    open_rows: dict[tuple[str, str], tuple[int, str]] = {}
    rows: list[ClosureRow] = []
    issues: list[Issue] = []
    rejected: list[str] = []
    work = 0
    ordered = sorted(events, key=lambda e: (e.valid_from, e.line))
    days = 0
    for day, group in groupby(ordered, key=lambda e: e.valid_from):
        days += 1
        batch = list(group)
        line_of = {e.node: e.line for e in batch}
        day_issues, affected, undo = _apply_day(tree, day, batch)
        if full:
            affected = set(tree.parent) | set(chains)
            fixed: dict[str, tuple[str, ...]] = {}
        else:
            fixed = {n: c for n, c in chains.items() if n not in affected}
        memo: dict[str, tuple[str, ...]] = {}
        new_chains: dict[str, tuple[str, ...] | None] = {}
        root_cause_known = any(i.is_error for i in day_issues)
        for n in sorted(affected):
            if n not in tree.parent:
                new_chains[n] = None
                continue
            c, status = _chain(tree, n, memo, fixed)
            new_chains[n] = c
            if status == "cycle" and n in line_of:  # report the nodes that closed the loop
                day_issues.append(Issue(day, n, "cycle", "node is its own ancestor",
                                        line_of.get(n, 0)))
            elif status == "dangling" and not root_cause_known:
                day_issues.append(Issue(day, n, "orphan", "an ancestor is not active"))
        if any(new_chains.get(n) is None and n in tree.parent for n in affected) and not any(
            i.is_error for i in day_issues
        ):  # defensive: never emit a closure for a day with unresolved chains
            day_issues.append(Issue(day, "-", "cycle", "unresolved ancestor chain"))
        work += len(affected)
        errors = [i for i in day_issues if i.is_error]
        issues.extend(day_issues)
        if errors:
            _undo(tree, undo)
            rejected.append(day)
            continue

        for n in affected:
            old = chains.get(n)
            new = new_chains[n]
            old_pairs = {(a, d) for d, a in enumerate(old)} if old else set()
            new_pairs = {(a, d) for d, a in enumerate(new)} if new else set()
            for a, d in old_pairs - new_pairs:
                depth, start = open_rows.pop((a, n))
                rows.append(ClosureRow(a, n, depth, start, day))
            for a, d in new_pairs - old_pairs:
                open_rows[(a, n)] = (d, day)
            if new is None:
                chains.pop(n, None)
            else:
                chains[n] = new
    for (a, n), (d, start) in open_rows.items():
        rows.append(ClosureRow(a, n, d, start, OPEN_END))
    rows.sort(key=lambda r: (r.descendant, r.depth, r.valid_from))
    return BuildResult(rows, issues, rejected, days, work, dict(tree.parent))


def parents_as_of(events: list[Event], day: str) -> dict[str, str | None]:
    """Independent replay used for verification: each node's latest event on or before
    ``day`` decides whether it is active and under whom. No validation."""
    latest: dict[str, Event] = {}
    for e in sorted(events, key=lambda e: (e.valid_from, e.line)):
        if e.valid_from <= day:
            latest[e.node] = e
    return {n: e.parent for n, e in latest.items() if e.action == "set"}


def pairs_from_parents(parents: dict[str, str | None]) -> set[tuple[str, str, int]]:
    out = set()
    for n in parents:
        cur, d, seen = n, 0, set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            out.add((cur, n, d))
            cur = parents.get(cur)
            d += 1
    return out


def pairs_valid_on(rows: list[ClosureRow], day: str) -> set[tuple[str, str, int]]:
    return {(r.ancestor, r.descendant, r.depth) for r in rows
            if r.valid_from <= day < r.valid_to}


def pairs_as_of_rows(rows: list[ClosureRow]):
    """Fast 'pairs valid on day' lookup for many days (sorted sweep by start date)."""
    starts = sorted(rows, key=lambda r: r.valid_from)
    keys = [r.valid_from for r in starts]
    import bisect

    def at(day: str) -> set[tuple[str, str, int]]:
        i = bisect.bisect_right(keys, day)
        return {(r.ancestor, r.descendant, r.depth) for r in starts[:i] if day < r.valid_to}

    return at
