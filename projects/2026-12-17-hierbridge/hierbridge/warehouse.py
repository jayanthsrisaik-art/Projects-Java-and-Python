"""SQLite warehouse: effective-dated node dimension, bridge table, postings,
rejects; invariant checks, an independent recursive-CTE cross-check and
as-was / as-is rollups."""
from __future__ import annotations

import bisect
import json
import os
import sqlite3
from pathlib import Path

from .inputs import Posting, Reject, load_changes, load_postings
from .timeline import OPEN_END, Timeline, bridge_rows, build_timeline, node_rows

SCHEMA = """
CREATE TABLE dim_node (
  node_id TEXT NOT NULL, name TEXT NOT NULL, parent_id TEXT, level INTEGER NOT NULL,
  path TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT NOT NULL,
  PRIMARY KEY (node_id, valid_from), CHECK (valid_from < valid_to));
CREATE TABLE bridge (
  ancestor_id TEXT NOT NULL, descendant_id TEXT NOT NULL, depth INTEGER NOT NULL,
  valid_from TEXT NOT NULL, valid_to TEXT NOT NULL,
  PRIMARY KEY (descendant_id, ancestor_id, valid_from), CHECK (valid_from < valid_to));
CREATE INDEX bridge_by_desc ON bridge (descendant_id, valid_from, valid_to);
CREATE TABLE node_close (node_id TEXT NOT NULL, closed_on TEXT NOT NULL, merged_into TEXT,
  PRIMARY KEY (node_id, closed_on));
CREATE TABLE postings (posting_id TEXT PRIMARY KEY, node_id TEXT NOT NULL,
  posting_date TEXT NOT NULL, amount_cents INTEGER NOT NULL);
CREATE TABLE rejects (source TEXT, row_ref TEXT, line_no INTEGER, reason TEXT, detail TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


class ActiveIndex:
    """node -> sorted active intervals, for 'was node X active on day D?'."""

    def __init__(self, dim_rows):
        spans: dict[str, list[tuple[str, str]]] = {}
        for node, _name, _parent, _lvl, _path, vf, vt in dim_rows:
            spans.setdefault(node, []).append((vf, vt))
        self.starts = {}
        self.ends = {}
        for node, iv in spans.items():
            iv.sort()
            merged: list[list[str]] = []
            for a, b in iv:
                if merged and merged[-1][1] == a:
                    merged[-1][1] = b
                else:
                    merged.append([a, b])
            self.starts[node] = [m[0] for m in merged]
            self.ends[node] = [m[1] for m in merged]

    def active(self, node: str, day: str) -> bool:
        st = self.starts.get(node)
        if not st:
            return False
        i = bisect.bisect_right(st, day) - 1
        return i >= 0 and day < self.ends[node][i]


def screen_postings(postings: list[Posting], index: ActiveIndex):
    ok, rejects = [], []
    for p in postings:
        if index.active(p.node_id, p.posting_date):
            ok.append(p)
        elif p.node_id not in index.starts:
            rejects.append(Reject("postings", p.posting_id, p.line_no, "unknown_node", p.node_id))
        else:
            rejects.append(Reject("postings", p.posting_id, p.line_no, "node_inactive_on_posting_date",
                                  f"{p.node_id} on {p.posting_date}"))
    return ok, rejects


def build(changes_csv, postings_csv, db_path) -> dict:
    """Full, deterministic rebuild. Writes to a temp file, then swaps it in."""
    changes, rej_c = load_changes(changes_csv)
    timeline = build_timeline(changes)
    postings, rej_p = load_postings(postings_csv)
    dims = node_rows(timeline)
    postings, rej_p2 = screen_postings(postings, ActiveIndex(dims))
    rejects = rej_c + timeline.rejects + rej_p + rej_p2
    db_path = Path(db_path)
    tmp = db_path.with_name(db_path.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    try:
        con.executescript(SCHEMA)
        write_timeline(con, timeline, dims)
        con.executemany("INSERT INTO postings VALUES (?,?,?,?)",
                        sorted((p.posting_id, p.node_id, p.posting_date, p.amount_cents) for p in postings))
        con.executemany("INSERT INTO rejects VALUES (?,?,?,?,?)",
                        sorted(((r.source, r.row_ref, r.line_no, r.reason, r.detail) for r in rejects),
                               key=lambda r: (r[0], r[2], r[1])))
        con.commit()
        problems = check(con)
        if problems:
            raise RuntimeError("invariant check failed: " + "; ".join(problems))
        summary = summarize(con, timeline)
        con.execute("INSERT INTO meta VALUES ('summary', ?)", (json.dumps(summary, sort_keys=True),))
        con.commit()
    finally:
        con.close()
    os.replace(tmp, db_path)
    return summary


def write_timeline(con: sqlite3.Connection, timeline: Timeline, dims=None) -> None:
    dims = dims if dims is not None else node_rows(timeline)
    con.executemany("INSERT INTO dim_node VALUES (?,?,?,?,?,?,?)", dims)
    con.executemany("INSERT INTO bridge VALUES (?,?,?,?,?)", bridge_rows(timeline))
    con.executemany("INSERT INTO node_close VALUES (?,?,?)", timeline.closes)


def summarize(con, timeline: Timeline) -> dict:
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    reasons = {f"{s}:{r}": n for s, r, n in q(
        "SELECT source, reason, COUNT(*) FROM rejects GROUP BY 1,2 ORDER BY 1,2")}
    return {
        "versions": len(timeline.versions),
        "first_version": timeline.versions[0].valid_from if timeline.versions else None,
        "changes_applied": timeline.applied,
        "dim_node_rows": q("SELECT COUNT(*) FROM dim_node")[0][0],
        "bridge_rows": q("SELECT COUNT(*) FROM bridge")[0][0],
        "nodes_ever": q("SELECT COUNT(DISTINCT node_id) FROM dim_node")[0][0],
        "merges": len(timeline.merges),
        "postings_loaded": q("SELECT COUNT(*) FROM postings")[0][0],
        "postings_total_cents": q("SELECT COALESCE(SUM(amount_cents),0) FROM postings")[0][0],
        "rejects": reasons,
    }


# ---------------------------------------------------------------- checks

def check(con: sqlite3.Connection) -> list[str]:
    """Invariants that must hold for any build. Returns human-readable problems."""
    problems = []

    def none(sql: str, label: str):
        rows = con.execute(sql).fetchall()
        if rows:
            problems.append(f"{label}: {len(rows)} rows, e.g. {rows[0]}")

    none("""SELECT a.node_id, a.valid_from FROM dim_node a JOIN dim_node b
            ON a.node_id=b.node_id AND a.valid_from < b.valid_from AND b.valid_from < a.valid_to""",
         "overlapping dim_node versions")
    none("""SELECT a.descendant_id, a.ancestor_id FROM bridge a JOIN bridge b
            ON a.descendant_id=b.descendant_id AND a.ancestor_id=b.ancestor_id
            AND a.valid_from < b.valid_from AND b.valid_from < a.valid_to""",
         "overlapping bridge rows")
    # Every bridge row lies inside the lifetime of its descendant and ancestor.
    for col in ("descendant_id", "ancestor_id"):
        none(f"""SELECT b.{col}, b.valid_from FROM bridge b WHERE NOT EXISTS (
                 SELECT 1 FROM dim_node d WHERE d.node_id=b.{col}
                 AND d.valid_from <= b.valid_from AND b.valid_from < d.valid_to)""",
             f"bridge {col} not active at row start")
    # At each version boundary: one self row per active node; depths 0..level
    # contiguous and unique; the top ancestor is a root.
    none("""WITH days AS (SELECT DISTINCT valid_from AS d FROM dim_node),
            live AS (SELECT days.d, n.node_id, n.level FROM days JOIN dim_node n
                     ON n.valid_from <= days.d AND days.d < n.valid_to),
            br AS (SELECT days.d, b.descendant_id, COUNT(*) c, COUNT(DISTINCT depth) dc,
                          MAX(depth) mx, SUM(depth=0 AND ancestor_id=descendant_id) selfs
                   FROM days JOIN bridge b ON b.valid_from <= days.d AND days.d < b.valid_to
                   GROUP BY 1,2)
            SELECT live.d, live.node_id FROM live LEFT JOIN br
              ON br.d=live.d AND br.descendant_id=live.node_id
            WHERE br.c IS NULL OR br.c <> live.level+1 OR br.dc <> br.c
               OR br.mx <> live.level OR br.selfs <> 1""",
         "bridge does not match node levels")
    none("""SELECT p.posting_id FROM postings p
            WHERE (SELECT COUNT(*) FROM bridge b WHERE b.descendant_id=p.node_id
                   AND b.depth=0 AND b.valid_from <= p.posting_date AND p.posting_date < b.valid_to) <> 1""",
         "posting not covered by exactly one self row")
    problems.extend(cross_check(con))
    return problems


def cross_check(con: sqlite3.Connection) -> list[str]:
    """Recompute the closure for every version with a recursive CTE over
    dim_node.parent_id (independent of the Python walk that built the bridge)
    and compare it with the bridge rows valid on that day, both directions."""
    sql = """
    WITH RECURSIVE days AS (SELECT DISTINCT valid_from AS d FROM dim_node),
    edges AS (SELECT days.d, n.node_id, n.parent_id FROM days JOIN dim_node n
              ON n.valid_from <= days.d AND days.d < n.valid_to),
    clo(d, anc, des, depth) AS (
       SELECT d, node_id, node_id, 0 FROM edges
       UNION ALL
       SELECT clo.d, e.parent_id, clo.des, clo.depth+1 FROM clo
       JOIN edges e ON e.d=clo.d AND e.node_id=clo.anc AND e.parent_id IS NOT NULL
       WHERE clo.depth < 1000),
    br AS (SELECT days.d, b.ancestor_id anc, b.descendant_id des, b.depth FROM days
           JOIN bridge b ON b.valid_from <= days.d AND days.d < b.valid_to)
    SELECT 'missing', * FROM (SELECT * FROM clo EXCEPT SELECT * FROM br)
    UNION ALL
    SELECT 'extra', * FROM (SELECT * FROM br EXCEPT SELECT * FROM clo)
    LIMIT 5"""
    rows = con.execute(sql).fetchall()
    return [f"cross-check mismatch: {rows}"] if rows else []


# ---------------------------------------------------------------- queries

def resolve_successor(con, node: str, report_date: str) -> tuple[str | None, str]:
    """Map ``node`` to the node that carries its history on ``report_date``.

    Active nodes map to themselves; closed nodes follow their merge chain.
    Returns (node or None, reason)."""
    seen = set()
    cur = node
    while True:
        if cur in seen:
            return None, "successor_cycle"
        seen.add(cur)
        live = con.execute("SELECT 1 FROM dim_node WHERE node_id=? AND valid_from<=? AND ?<valid_to",
                           (cur, report_date, report_date)).fetchone()
        if live:
            return cur, "active" if cur == node else "merged"
        row = con.execute("SELECT merged_into FROM node_close WHERE node_id=? AND closed_on<=? "
                          "ORDER BY closed_on DESC LIMIT 1", (cur, report_date)).fetchone()
        if row is None:
            return None, "not_active_on_report_date"
        if row[0] is None:
            return None, "closed_without_successor"
        cur = row[0]


def rollup(con, mode: str, date_from: str, date_to: str, report_date: str | None = None):
    """Totals per node for postings with date_from <= posting_date <= date_to.

    mode="as-was": each posting rolls up through the hierarchy valid on its
                   posting date (what the org looked like at the time).
    mode="as-is":  every posting is restated onto the hierarchy valid on
                   report_date; closed nodes follow their merge chain and
                   postings that cannot be mapped land in an UNMAPPED row.
    Returns list of dicts sorted by path."""
    if mode == "as-was":
        label_day = date_to
        rows = con.execute("""
            SELECT b.ancestor_id, SUM(p.amount_cents), COUNT(*),
                   SUM(CASE WHEN b.depth=0 THEN p.amount_cents ELSE 0 END)
            FROM postings p JOIN bridge b ON b.descendant_id=p.node_id
             AND b.valid_from <= p.posting_date AND p.posting_date < b.valid_to
            WHERE p.posting_date BETWEEN ? AND ? GROUP BY b.ancestor_id""",
                           (date_from, date_to)).fetchall()
        unmapped = []
    elif mode == "as-is":
        if not report_date:
            raise ValueError("as-is rollups need report_date")
        label_day = report_date
        con.execute("DROP TABLE IF EXISTS temp.mapping")
        con.execute("CREATE TEMP TABLE mapping (node_id TEXT PRIMARY KEY, mapped TEXT, reason TEXT)")
        nodes = [r[0] for r in con.execute(
            "SELECT DISTINCT node_id FROM postings WHERE posting_date BETWEEN ? AND ?", (date_from, date_to))]
        con.executemany("INSERT INTO temp.mapping VALUES (?,?,?)",
                        [(n, *resolve_successor(con, n, report_date)) for n in nodes])
        rows = con.execute("""
            SELECT b.ancestor_id, SUM(p.amount_cents), COUNT(*),
                   SUM(CASE WHEN b.depth=0 THEN p.amount_cents ELSE 0 END)
            FROM postings p JOIN temp.mapping m ON m.node_id=p.node_id
            JOIN bridge b ON b.descendant_id=m.mapped AND b.valid_from <= ? AND ? < b.valid_to
            WHERE p.posting_date BETWEEN ? AND ? GROUP BY b.ancestor_id""",
                           (report_date, report_date, date_from, date_to)).fetchall()
        unmapped = con.execute("""
            SELECT m.reason, SUM(p.amount_cents), COUNT(*) FROM postings p
            JOIN temp.mapping m ON m.node_id=p.node_id
            WHERE m.mapped IS NULL AND p.posting_date BETWEEN ? AND ? GROUP BY m.reason""",
                               (date_from, date_to)).fetchall()
    else:
        raise ValueError("mode must be 'as-was' or 'as-is'")
    out = []
    for node, rolled, cnt, direct in rows:
        lab = con.execute("""SELECT name, level, path FROM dim_node WHERE node_id=? AND valid_from<=?
                             ORDER BY valid_from DESC LIMIT 1""", (node, label_day)).fetchone()
        if lab is None:  # node only existed after label day (as-was with odd range)
            lab = con.execute("SELECT name, level, path FROM dim_node WHERE node_id=? "
                              "ORDER BY valid_from LIMIT 1", (node,)).fetchone()
        out.append({"node_id": node, "name": lab[0], "level": lab[1], "path": lab[2],
                    "direct_cents": direct, "rolled_cents": rolled, "postings": cnt})
    out.sort(key=lambda r: r["path"])
    for reason, amt, cnt in unmapped:
        out.append({"node_id": "UNMAPPED", "name": reason, "level": 0, "path": "~UNMAPPED/" + reason,
                    "direct_cents": amt, "rolled_cents": amt, "postings": cnt})
    return out


def path_at(con, node: str, day: str) -> list[dict]:
    rows = con.execute("""SELECT b.depth, b.ancestor_id, d.name FROM bridge b
        JOIN dim_node d ON d.node_id=b.ancestor_id AND d.valid_from<=? AND ?<d.valid_to
        WHERE b.descendant_id=? AND b.valid_from<=? AND ?<b.valid_to ORDER BY b.depth DESC""",
                       (day, day, node, day, day)).fetchall()
    return [{"depth": d, "node_id": a, "name": n} for d, a, n in rows]


def reconcile(con, rows: list[dict], date_from: str, date_to: str) -> dict:
    """Totals at the roots (level 0) plus UNMAPPED must equal all postings."""
    total = con.execute("SELECT COALESCE(SUM(amount_cents),0) FROM postings WHERE posting_date BETWEEN ? AND ?",
                        (date_from, date_to)).fetchone()[0]
    direct = sum(r["direct_cents"] for r in rows)
    return {"postings_cents": total, "sum_direct_cents": direct, "ok": total == direct}


def connect(db_path) -> sqlite3.Connection:
    if not Path(db_path).exists():
        raise FileNotFoundError(db_path)
    return sqlite3.connect(db_path)


__all__ = ["build", "check", "cross_check", "rollup", "path_at", "resolve_successor",
           "reconcile", "connect", "OPEN_END"]
