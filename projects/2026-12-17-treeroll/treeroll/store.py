"""SQLite warehouse: closure intervals + facts, rollups, and a recursive-CTE cross-check.

Rollup modes
* was  (as-was / historical truth): a fact counts toward the ancestors its node had on the
        fact's date. Totals for a department never change when the tree is reorganised later.
* is   (as-is / restated): every fact counts toward the ancestors its node has on one
        reference date (``as_of``). Good for comparing periods "like for like" in today's
        structure; facts on nodes no longer active on ``as_of`` land in an UNMAPPED bucket.

Facts whose node is not active on the fact date are quarantined (they cannot be attributed
as-was) and listed by ``quarantined_facts``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from treeroll.closure import ClosureRow
from treeroll.events import Event, Fact

SCHEMA = """
CREATE TABLE closure (
  ancestor TEXT NOT NULL, descendant TEXT NOT NULL, depth INTEGER NOT NULL,
  valid_from TEXT NOT NULL, valid_to TEXT NOT NULL,
  CHECK (valid_from < valid_to),
  PRIMARY KEY (descendant, ancestor, valid_from)
);
CREATE INDEX closure_anc ON closure(ancestor, valid_from);
CREATE TABLE facts (
  fact_id INTEGER PRIMARY KEY, node_id TEXT NOT NULL, date TEXT NOT NULL,
  amount_cents INTEGER NOT NULL
);
CREATE INDEX facts_node ON facts(node_id, date);
CREATE TABLE edges (
  node_id TEXT NOT NULL, parent_id TEXT, valid_from TEXT NOT NULL, action TEXT NOT NULL,
  PRIMARY KEY (node_id, valid_from)
);
"""

UNMAPPED = "__UNMAPPED__"


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    p = Path(path) if path != ":memory:" else None
    if p is not None and p.exists():
        p.unlink()  # a build always starts from scratch: idempotent re-runs
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    return conn


def load(conn: sqlite3.Connection, rows: list[ClosureRow], facts: list[Fact],
         events: list[Event], rejected_days: list[str] = ()) -> None:
    with conn:
        conn.executemany(
            "INSERT INTO closure VALUES (?,?,?,?,?)",
            ((r.ancestor, r.descendant, r.depth, r.valid_from, r.valid_to) for r in rows),
        )
        conn.executemany(
            "INSERT INTO facts(node_id, date, amount_cents) VALUES (?,?,?)",
            ((f.node, f.date, f.amount_cents) for f in facts),
        )
        rej = set(rejected_days)
        conn.executemany(
            "INSERT INTO edges VALUES (?,?,?,?)",
            ((e.node, e.parent, e.valid_from, e.action) for e in events
             if e.valid_from not in rej),
        )


def quarantined_facts(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        """
        SELECT f.fact_id, f.node_id, f.date, f.amount_cents
        FROM facts f
        WHERE NOT EXISTS (
          SELECT 1 FROM closure c
          WHERE c.descendant = f.node_id AND c.depth = 0
            AND c.valid_from <= f.date AND f.date < c.valid_to)
        ORDER BY f.fact_id
        """
    ).fetchall()


def rollup(conn: sqlite3.Connection, mode: str, as_of: str | None = None,
           grain: str = "month") -> list[tuple[str, str, int]]:
    """(node, period, amount_cents) for every node, including its own facts."""
    period = {"month": "substr(f.date, 1, 7)", "year": "substr(f.date, 1, 4)",
              "day": "f.date", "all": "'all'"}[grain]
    if mode == "was":
        sql = f"""
          SELECT c.ancestor, {period} AS period, SUM(f.amount_cents)
          FROM facts f JOIN closure c
            ON c.descendant = f.node_id AND c.valid_from <= f.date AND f.date < c.valid_to
          GROUP BY c.ancestor, period
        """
        params: tuple = ()
    elif mode == "is":
        if not as_of:
            raise ValueError("mode 'is' needs as_of")
        sql = f"""
          SELECT COALESCE(c.ancestor, '{UNMAPPED}'), {period} AS period, SUM(f.amount_cents)
          FROM facts f LEFT JOIN closure c
            ON c.descendant = f.node_id AND c.valid_from <= ? AND ? < c.valid_to
          GROUP BY 1, period
        """
        params = (as_of, as_of)
    else:
        raise ValueError(f"unknown mode {mode!r}")
    return sorted(conn.execute(sql + " ORDER BY 1, 2", params).fetchall())


def naive_rollup(conn: sqlite3.Connection, grain: str = "all") -> list[tuple[str, str, int]]:
    """The classic bug: join facts to the closure table on node only, ignoring validity.
    Every fact is counted once per historical version of each ancestor pair."""
    period = {"month": "substr(f.date, 1, 7)", "all": "'all'"}[grain]
    return sorted(conn.execute(f"""
        SELECT c.ancestor, {period} AS period, SUM(f.amount_cents)
        FROM facts f JOIN closure c ON c.descendant = f.node_id
        GROUP BY c.ancestor, period ORDER BY 1, 2""").fetchall())


def ancestors_cte(conn: sqlite3.Connection, as_of: str) -> set[tuple[str, str, int]]:
    """Closure as of one date computed from raw edges with a recursive CTE (cross-check)."""
    rows = conn.execute(
        """
        WITH RECURSIVE
        ranked AS (
          SELECT node_id, parent_id, action,
                 ROW_NUMBER() OVER (PARTITION BY node_id ORDER BY valid_from DESC) AS rn
          FROM edges WHERE valid_from <= :d
        ),
        active AS (SELECT node_id, parent_id FROM ranked WHERE rn = 1 AND action = 'set'),
        anc(ancestor, descendant, depth) AS (
          SELECT node_id, node_id, 0 FROM active
          UNION ALL
          SELECT a.parent_id, anc.descendant, anc.depth + 1
          FROM anc JOIN active a ON a.node_id = anc.ancestor
          WHERE a.parent_id IS NOT NULL AND anc.depth < 1000
        )
        SELECT ancestor, descendant, depth FROM anc
        """,
        {"d": as_of},
    ).fetchall()
    return set(rows)
