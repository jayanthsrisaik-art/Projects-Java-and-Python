"""Independent checks of a build. Each returns a count of mismatches (0 = pass)."""

from __future__ import annotations

import bisect
import datetime as dt
import sqlite3
from collections import defaultdict

from treeroll import store
from treeroll.closure import (
    ClosureRow,
    pairs_as_of_rows,
    pairs_from_parents,
    parents_as_of,
)
from treeroll.events import Event, Fact


def check_dates(events: list[Event], extra: int = 0) -> list[str]:
    """Every change date, the day before each, plus ``extra`` evenly spaced days."""
    days = sorted({e.valid_from for e in events})
    out = set(days)
    for d in days:
        out.add((dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat())
    if extra and days:
        a, b = dt.date.fromisoformat(days[0]), dt.date.fromisoformat(days[-1])
        span = (b - a).days
        for i in range(extra):
            out.add((a + dt.timedelta(days=span * i // max(1, extra - 1))).isoformat())
    return sorted(out)


def closure_vs_replay(rows: list[ClosureRow], events: list[Event], days: list[str]) -> int:
    """Closure rows valid on each day vs ancestor pairs from an independent event replay."""
    index = pairs_as_of_rows(rows)
    bad = 0
    for d in days:
        bad += len(index(d) ^ pairs_from_parents(parents_as_of(events, d)))
    return bad


def closure_vs_cte(conn: sqlite3.Connection, rows: list[ClosureRow], days: list[str]) -> int:
    index = pairs_as_of_rows(rows)
    return sum(len(index(d) ^ store.ancestors_cte(conn, d)) for d in days)


def brute_rollup_was(events: list[Event], facts: list[Fact]) -> dict[tuple[str, str], int]:
    """As-was monthly rollup by replaying the tree for every fact date (no closure table)."""
    change_days = sorted({e.valid_from for e in events})
    cache: dict[str, dict[str, str | None]] = {}
    out: dict[tuple[str, str], int] = defaultdict(int)
    for f in facts:
        i = bisect.bisect_right(change_days, f.date)
        if i == 0:
            continue
        key = change_days[i - 1]
        if key not in cache:
            cache[key] = parents_as_of(events, key)
        parents = cache[key]
        if f.node not in parents:
            continue  # quarantined
        cur, seen = f.node, set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            out[(cur, f.date[:7])] += f.amount_cents
            cur = parents.get(cur)
    return dict(out)


def rollup_vs_brute(conn: sqlite3.Connection, events: list[Event], facts: list[Fact]) -> int:
    sql = {(n, p): v for n, p, v in store.rollup(conn, "was", grain="month")}
    brute = brute_rollup_was(events, facts)
    return sum(1 for k in sql.keys() | brute.keys() if sql.get(k) != brute.get(k))


def root_totals_balance(conn: sqlite3.Connection) -> int:
    """Per month: sum over roots (as-was) == sum of attributable facts. Returns bad months."""
    return conn.execute(
        """
        WITH ok AS (
          SELECT substr(f.date,1,7) m, SUM(f.amount_cents) v FROM facts f
          WHERE EXISTS (SELECT 1 FROM closure c WHERE c.descendant=f.node_id AND c.depth=0
                        AND c.valid_from<=f.date AND f.date<c.valid_to)
          GROUP BY m),
        roots AS (
          SELECT substr(f.date,1,7) m, SUM(f.amount_cents) v
          FROM facts f JOIN closure c ON c.descendant=f.node_id
            AND c.valid_from<=f.date AND f.date<c.valid_to
          WHERE NOT EXISTS (SELECT 1 FROM closure p WHERE p.descendant=c.ancestor
                            AND p.depth=1 AND p.valid_from<=f.date AND f.date<p.valid_to)
          GROUP BY m)
        SELECT COUNT(*) FROM ok FULL OUTER JOIN roots USING (m)
        WHERE ok.v IS NOT roots.v
        """
    ).fetchone()[0]


def run_all(conn, rows, events, facts, extra_days: int = 24) -> dict[str, int]:
    days = check_dates(events, extra_days)
    return {
        "closure_vs_replay_mismatched_pairs": closure_vs_replay(rows, events, days),
        "closure_vs_recursive_cte_mismatched_pairs": closure_vs_cte(conn, rows, days[::7]),
        "was_rollup_vs_brute_force_mismatched_cells": rollup_vs_brute(conn, events, facts),
        "months_where_root_total_differs_from_facts": root_totals_balance(conn),
        "dates_checked": len(days),
    }
