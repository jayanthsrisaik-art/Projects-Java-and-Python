"""Synthetic org-hierarchy history with known ground truth.

The generator keeps its own parent map day by day (independent of
hierbridge's code) and writes:

* changes.csv  - effective-dated changes, some recorded late (backdated),
                 some first recorded wrong and corrected later, plus
                 injected invalid rows with known expected reject reasons
* postings.csv - postings on nodes that are active on their posting date,
                 plus a few postings on inactive/unknown nodes
* truth.json   - day-by-day parent snapshots, closes with successors and
                 expected reject counts
"""
from __future__ import annotations

import csv
import datetime as dt
import bisect
import json
import random
from pathlib import Path

START = dt.date(2025, 1, 1)
DAYS = 730


class Org:
    def __init__(self):
        self.parent: dict[str, str | None] = {}
        self.name: dict[str, str] = {}
        self.level: dict[str, int] = {}
        self.closed: dict[str, list[tuple[str, str | None]]] = {}

    def active(self):
        return sorted(self.parent)

    def children(self, node):
        return sorted(n for n, p in self.parent.items() if p == node)

    def subtree(self, node):
        out, stack = set(), [node]
        while stack:
            n = stack.pop()
            out.add(n)
            stack.extend(self.children(n))
        return out

    def depth(self, node):
        d = 0
        while self.parent[node] is not None:
            node = self.parent[node]
            d += 1
        return d


def generate(out_dir, seed: int = 0, n_postings: int = 40_000, events_per_month: float = 6.0):
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    org = Org()
    rows: list[dict] = []
    seq = [0]
    expected_rejects: dict[str, int] = {}
    counter = {"n": 0}

    def new_id(prefix):
        counter["n"] += 1
        return f"{prefix}{counter['n']:04d}"

    def emit(node, parent, name, status, merged, eff: dt.date, lag_days=None, recorded=None):
        seq[0] += 1
        if recorded is None:
            if lag_days is None:
                r = rng.random()
                lag_days = 0 if r < 0.70 else rng.randint(1, 5) if r < 0.90 else rng.randint(15, 90)
            recorded = eff + dt.timedelta(days=lag_days)
        rows.append({"change_id": f"ch{seq[0]:06d}", "node_id": node, "parent_id": parent or "",
                     "name": name, "status": status, "merged_into": merged or "",
                     "effective_date": eff.isoformat(), "recorded_date": recorded.isoformat()})

    def upsert(node, parent, name, day):
        org.parent[node] = parent
        org.name[node] = name
        # The initial bulk load arrives on time; later events may be late.
        emit(node, parent, name, "active", None, day, lag_days=0 if day == START else None)

    # Initial tree: root > 6 divisions > 4 departments > 4 teams.
    upsert("ROOT", None, "Group", START)
    for _ in range(6):
        dv = new_id("DV")
        upsert(dv, "ROOT", f"Division {dv}", START)
        for _ in range(4):
            dp = new_id("DP")
            upsert(dp, dv, f"Dept {dp}", START)
            for _ in range(4):
                tm = new_id("TM")
                upsert(tm, dp, f"Team {tm}", START)

    snapshots = [(START.isoformat(), dict(org.parent))]
    used_days = {START}
    n_events = int(events_per_month * DAYS / 30)
    # One event per day so no node gets two different rows for the same effective date.
    event_days = sorted(START + dt.timedelta(days=k) for k in rng.sample(range(1, DAYS), n_events))

    def at_depth(d):
        return [n for n in org.active() if org.depth(n) == d]

    for day in event_days:
        used_days.add(day)
        kind = rng.choices(["move_team", "move_dept", "new_team", "merge_team", "rename",
                            "merge_dept", "correction"], [30, 12, 15, 15, 10, 8, 10])[0]
        teams, depts, divs = at_depth(3), at_depth(2), at_depth(1)
        if kind == "move_team" and teams:
            t = rng.choice(teams)
            target = rng.choice([d for d in depts if d != org.parent[t]] or depts)
            upsert(t, target, org.name[t], day)
        elif kind == "move_dept" and len(divs) > 1:
            d = rng.choice(depts)
            target = rng.choice([v for v in divs if v != org.parent[d]])
            upsert(d, target, org.name[d], day)
        elif kind == "new_team" and depts:
            upsert(new_id("TM"), rng.choice(depts), "New team", day)
        elif kind == "merge_team" and len(teams) > 2:
            a, b = rng.sample(teams, 2)
            del org.parent[a]
            org.closed.setdefault(a, []).append((day.isoformat(), b))
            emit(a, None, org.name[a], "closed", b, day)
        elif kind == "rename":
            n = rng.choice(teams + depts)
            org.name[n] = org.name[n] + "*"
            emit(n, org.parent[n], org.name[n], "active", None, day)
        elif kind == "merge_dept" and len(depts) > 2:
            # Same-day group: move every team, then close the department.
            a, b = rng.sample(depts, 2)
            for t in org.children(a):
                upsert(t, b, org.name[t], day)
            del org.parent[a]
            org.closed.setdefault(a, []).append((day.isoformat(), b))
            emit(a, None, org.name[a], "closed", b, day)
        elif kind == "correction" and teams:
            # First recorded with the wrong parent, corrected a few days later.
            t = rng.choice(teams)
            wrong, right = rng.sample([d for d in depts if d != org.parent[t]] or depts, 2) \
                if len(depts) > 2 else (depts[0], depts[-1])
            emit(t, wrong, org.name[t], "active", None, day, lag_days=0)
            org.parent[t] = right
            emit(t, right, org.name[t], "active", None, day, lag_days=rng.randint(2, 20))
            expected_rejects["superseded_by_later_record"] = expected_rejects.get("superseded_by_later_record", 0) + 1
        if snapshots[-1][0] == day.isoformat():
            snapshots[-1] = (day.isoformat(), dict(org.parent))
        else:
            snapshots.append((day.isoformat(), dict(org.parent)))

    # Invalid rows on days with no valid event, so the expected reason is unambiguous.
    def free_day():
        while True:
            d = START + dt.timedelta(days=rng.randint(1, DAYS - 1))
            if d not in used_days:
                used_days.add(d)
                return d

    def truth_at(day):
        best = snapshots[0][1]
        for s_day, snap in snapshots:
            if s_day <= day.isoformat():
                best = snap
        return best

    for _ in range(8):
        d = free_day()
        emit(new_id("TM"), "NOPE999", "Orphan", "active", None, d)
        expected_rejects["unknown_parent"] = expected_rejects.get("unknown_parent", 0) + 1
    for _ in range(8):
        d = free_day()
        snap = truth_at(d)
        dept = rng.choice(sorted(n for n, p in snap.items() if p is not None and snap.get(p) == "ROOT"))
        kids = sorted(n for n, p in snap.items() if p == dept)
        if not kids:
            continue
        emit(dept, rng.choice(kids), "cycle attempt", "active", None, d)
        expected_rejects["cycle"] = expected_rejects.get("cycle", 0) + 1
    for _ in range(6):
        d = free_day()
        snap = truth_at(d)
        dept = rng.choice(sorted(n for n in snap if any(p == n for p in snap.values()) and n != "ROOT"))
        emit(dept, None, "close attempt", "closed", None, d)
        expected_rejects["close_with_children"] = expected_rejects.get("close_with_children", 0) + 1
    for _ in range(4):
        d = free_day()
        t = rng.choice(sorted(truth_at(d)))
        emit(t, t, "self", "active", None, d)
        expected_rejects["self_parent"] = expected_rejects.get("self_parent", 0) + 1

    # File order = recorded order (how a feed would deliver it).
    rows.sort(key=lambda r: (r["recorded_date"], r["change_id"]))
    with open(out / "changes.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    # Postings on nodes active on the posting day (weighted to teams).
    snap_days = [s[0] for s in snapshots]
    postings = []
    for i in range(n_postings):
        day = START + dt.timedelta(days=rng.randrange(DAYS))
        snap = snapshots[bisect.bisect_right(snap_days, day.isoformat()) - 1][1]
        nodes = sorted(snap)
        weights = [8 if n.startswith("TM") else 1 for n in nodes]
        node = rng.choices(nodes, weights)[0]
        cents = int(rng.lognormvariate(10, 1.2))
        postings.append({"posting_id": f"p{i:07d}", "node_id": node, "posting_date": day.isoformat(),
                         "amount": f"{cents // 100}.{cents % 100:02d}"})
    n_bad = 0
    for node, closes in sorted(org.closed.items())[:20]:
        day = dt.date.fromisoformat(closes[0][0]) + dt.timedelta(days=3)
        if node in truth_at(day):  # reactivated (generator never does this, defensive)
            continue
        postings.append({"posting_id": f"pbad{n_bad:04d}", "node_id": node, "posting_date": day.isoformat(),
                         "amount": "1.00"})
        n_bad += 1
    expected_rejects["node_inactive_on_posting_date"] = n_bad
    with open(out / "postings.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(postings[0]))
        w.writeheader()
        w.writerows(postings)

    truth = {"seed": seed, "start": START.isoformat(), "end": (START + dt.timedelta(days=DAYS - 1)).isoformat(),
             "snapshots": snapshots, "closed": org.closed, "expected_rejects": expected_rejects}
    (out / "truth.json").write_text(json.dumps(truth))
    return truth
