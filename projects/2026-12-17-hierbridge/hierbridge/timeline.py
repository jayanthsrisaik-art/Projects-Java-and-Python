"""Replay validated changes in effective-date order into hierarchy versions.

All changes sharing an effective date are applied together, so a parent and
its new child may be created on the same day and a team may be moved before
its old parent is closed. The day's changes that would leave the hierarchy
invalid are rejected one rule at a time until the rest are consistent:

* ``unknown_parent``      parent is not an active node on that date
* ``close_inactive``      closing a node that is not active
* ``bad_merge_target``    merge target is not an active node on that date
* ``close_with_children`` closing a node that would still have active children
* ``cycle``               the change would put a node on a parent cycle

Rejecting a change can invalidate another (a child whose new parent was
rejected), so validation repeats until nothing more is rejected.
The result depends only on effective dates, never on file order.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .inputs import Change, Reject

OPEN_END = "9999-12-31"


@dataclass
class NodeState:
    parent: str | None
    name: str
    active: bool
    merged_into: str | None = None


@dataclass(frozen=True)
class Version:
    valid_from: str
    valid_to: str
    # active node -> (parent, name)
    nodes: dict[str, tuple[str | None, str]]


@dataclass
class Timeline:
    versions: list[Version]
    merges: list[tuple[str, str, str]]           # (node, closed_on, merged_into)
    closes: list[tuple[str, str, str | None]]    # (node, closed_on, merged_into or None)
    rejects: list[Reject] = field(default_factory=list)
    applied: int = 0

    def version_at(self, day: str) -> Version | None:
        for v in self.versions:
            if v.valid_from <= day < v.valid_to:
                return v
        return None


def _apply(state: dict[str, NodeState], changes: list[Change]) -> dict[str, NodeState]:
    out = {k: NodeState(v.parent, v.name, v.active, v.merged_into) for k, v in state.items()}
    for c in changes:
        cur = out.get(c.node_id)
        if c.status == "active":
            name = c.name or (cur.name if cur else c.node_id)
            out[c.node_id] = NodeState(c.parent_id, name, True, None)
        else:
            out[c.node_id] = NodeState(cur.parent if cur else None,
                                       c.name or (cur.name if cur else c.node_id),
                                       False, c.merged_into)
    return out


def _cycle_nodes(state: dict[str, NodeState]) -> set[str]:
    """Active nodes that lie on (not just under) a parent cycle."""
    on_cycle: set[str] = set()
    done: set[str] = set()
    for start in state:
        if not state[start].active or start in done:
            continue
        path: list[str] = []
        pos: dict[str, int] = {}
        node: str | None = start
        while node is not None and node not in done and node in state and state[node].active:
            if node in pos:
                on_cycle.update(path[pos[node]:])
                break
            pos[node] = len(path)
            path.append(node)
            node = state[node].parent
        done.update(path)
    return on_cycle


def _validate_day(state, day_changes):
    pending = list(day_changes)
    rejected: list[tuple[Change, str, str]] = []
    while True:
        tent = _apply(state, pending)
        bad: dict[int, tuple[str, str]] = {}
        for i, c in enumerate(pending):
            if c.status == "active":
                p = c.parent_id
                if p is not None and (p not in tent or not tent[p].active):
                    bad[i] = ("unknown_parent", f"parent {p} not active on {c.effective_date}")
            else:
                prev = state.get(c.node_id)
                if prev is None or not prev.active:
                    bad[i] = ("close_inactive", f"{c.node_id} not active before {c.effective_date}")
                elif c.merged_into is not None and (
                        c.merged_into not in tent or not tent[c.merged_into].active):
                    bad[i] = ("bad_merge_target", f"{c.merged_into} not active on {c.effective_date}")
                else:
                    kids = sorted(n for n, s in tent.items() if s.active and s.parent == c.node_id)
                    if kids:
                        bad[i] = ("close_with_children", "still parent of " + ",".join(kids[:5]))
        if not bad:
            cyc = _cycle_nodes(tent)
            for i, c in enumerate(pending):
                prev = state.get(c.node_id)
                moved = prev is None or not prev.active or prev.parent != c.parent_id
                # Only edges that changed today can close a cycle (yesterday's
                # hierarchy was acyclic); a rename of a node on the cycle stays.
                if c.status == "active" and c.node_id in cyc and moved:
                    bad[i] = ("cycle", "cycle through " + ",".join(sorted(cyc)[:6]))
        if not bad:
            return tent, pending, rejected
        for i in sorted(bad):
            rejected.append((pending[i], *bad[i]))
        pending = [c for i, c in enumerate(pending) if i not in bad]


def build_timeline(changes: list[Change]) -> Timeline:
    by_day: dict[str, list[Change]] = {}
    for c in changes:
        by_day.setdefault(c.effective_date, []).append(c)
    state: dict[str, NodeState] = {}
    starts: list[tuple[str, dict]] = []
    merges, closes, rejects = [], [], []
    applied = 0
    for day in sorted(by_day):
        day_changes = sorted(by_day[day], key=lambda c: c.node_id)
        state, ok, bad = _validate_day(state, day_changes)
        for c, reason, detail in bad:
            rejects.append(Reject("changes", c.change_id, c.line_no, reason, detail))
        applied += len(ok)
        for c in ok:
            if c.status == "closed":
                closes.append((c.node_id, day, c.merged_into))
                if c.merged_into:
                    merges.append((c.node_id, day, c.merged_into))
        snap = {n: (s.parent, s.name) for n, s in state.items() if s.active}
        if not starts or starts[-1][1] != snap:
            starts.append((day, snap))
    versions = []
    for i, (start, snap) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else OPEN_END
        versions.append(Version(start, end, snap))
    rejects.sort(key=lambda r: r.line_no)
    return Timeline(versions, merges, closes, rejects, applied)


def ancestors(nodes: dict[str, tuple[str | None, str]], node: str) -> list[str]:
    """[node, parent, grandparent, ..., root] in a valid version."""
    chain = [node]
    while (p := nodes[chain[-1]][0]) is not None:
        chain.append(p)
    return chain


def bridge_rows(timeline: Timeline):
    """Coalesced (ancestor, descendant, depth, valid_from, valid_to) rows.

    A row covers the longest run of consecutive versions in which the same
    ancestor sits at the same depth above the descendant.
    """
    open_rows: dict[tuple[str, str, int], str] = {}
    out: list[tuple[str, str, int, str, str]] = []
    for v in timeline.versions:
        current: set[tuple[str, str, int]] = set()
        memo: dict[str, list[str]] = {}
        for node in v.nodes:
            parent = v.nodes[node][0]
            chain = [node] + (memo[parent] if parent in memo else (ancestors(v.nodes, parent) if parent else []))
            memo[node] = chain
            for depth, anc in enumerate(chain):
                current.add((anc, node, depth))
        for key in [k for k in open_rows if k not in current]:
            out.append((*key, open_rows.pop(key), v.valid_from))
        for key in current:
            open_rows.setdefault(key, v.valid_from)
    end = timeline.versions[-1].valid_to if timeline.versions else OPEN_END
    for key, start in open_rows.items():
        out.append((*key, start, end))
    out.sort(key=lambda r: (r[1], r[3], r[2]))
    return out


def node_rows(timeline: Timeline):
    """SCD2 node dimension: (node, name, parent, level, path, valid_from, valid_to)."""
    open_rows: dict[tuple, str] = {}
    out = []
    for v in timeline.versions:
        current = set()
        for node, (parent, name) in v.nodes.items():
            chain = ancestors(v.nodes, node)
            current.add((node, name, parent, len(chain) - 1, "/".join(reversed(chain))))
        for key in [k for k in open_rows if k not in current]:
            out.append((*key, open_rows.pop(key), v.valid_from))
        for key in current:
            open_rows.setdefault(key, v.valid_from)
    end = timeline.versions[-1].valid_to if timeline.versions else OPEN_END
    for key, start in open_rows.items():
        out.append((*key, start, end))
    out.sort(key=lambda r: (r[0], r[5]))
    return out
