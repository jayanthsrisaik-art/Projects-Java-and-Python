"""Incremental maintenance of aggregate join views in SQLite.

For a view  V = GROUP-BY( FILTER( fact ⋈ dim ) )  with a many-to-one join, every
fact row contributes at most one tuple. A batch of base changes therefore only
moves the contributions of the *affected* fact rows:

    affected = fact rows whose relevant columns changed
             ∪ fact rows that reference a dimension row whose relevant columns changed

For each affected fact row we emit its contribution computed against the
pre-batch tables with sign -1, apply the batch, and emit its contribution
against the post-batch tables with sign +1. Summing signed contributions per
group gives exact deltas for COUNT/SUM/AVG; MIN/MAX/COUNT DISTINCT are kept
exact under deletes with a per-group value multiset (value -> multiplicity).

Strategies (fixed per database at init time):
  ivm   - the algorithm above
  full  - apply base changes, then recompute every view with one GROUP BY query
  naive - "append-only incremental": add contributions of upserted fact rows,
          ignore deletes, before-images and dimension changes (a common bug;
          kept as a measurable baseline)
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .changes import Change
from .spec import MULTISET_FUNCS, ColRef, Spec, Table, View, parse_spec

STRATEGIES = ("ivm", "full", "naive")


class EngineError(RuntimeError):
    pass


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _key_tuple(cols: Iterable[str], alias: str | None = None) -> str:
    parts = [f"{alias}.{q(c)}" if alias else q(c) for c in cols]
    return parts[0] if len(parts) == 1 else "(" + ", ".join(parts) + ")"


class Engine:
    def __init__(self, conn: sqlite3.Connection, spec: Spec, strategy: str):
        if strategy not in STRATEGIES:
            raise EngineError(f"strategy must be one of {STRATEGIES}")
        self.conn = conn
        self.spec = spec
        self.strategy = strategy

    # ------------------------------------------------------------------ setup
    @classmethod
    def create(cls, path: str | Path, spec: Spec, strategy: str = "ivm") -> "Engine":
        conn = _connect(path)
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='_dv_meta'"
        ).fetchone()
        if exists:
            conn.close()
            raise EngineError(f"{path} is already initialised; use Engine.open()")
        eng = cls(conn, spec, strategy)
        with eng._tx():
            eng._create_schema()
        return eng

    @classmethod
    def open(cls, path: str | Path) -> "Engine":
        if str(path) != ":memory:" and not Path(path).exists():
            raise EngineError(f"{path} does not exist; run init first")
        conn = _connect(path)
        try:
            meta = dict(conn.execute("SELECT k, v FROM _dv_meta").fetchall())
        except sqlite3.OperationalError as e:
            conn.close()
            raise EngineError(f"{path} is not a deltaview database") from e
        return cls(conn, parse_spec(json.loads(meta["spec"])), meta["strategy"])

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def _tx(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    def _create_schema(self) -> None:
        c = self.conn
        c.execute("CREATE TABLE _dv_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        c.executemany(
            "INSERT INTO _dv_meta VALUES (?, ?)",
            [("spec", self.spec.to_json()), ("strategy", self.strategy), ("format", "1")],
        )
        c.execute(
            """CREATE TABLE _dv_batches (
                 batch_id TEXT PRIMARY KEY, digest TEXT NOT NULL, applied_at TEXT NOT NULL,
                 stats TEXT NOT NULL)"""
        )
        for t in self.spec.tables.values():
            cols = ", ".join(
                f"{q(n)} {typ}{' NOT NULL' if n in t.key else ''}" for n, typ in t.columns.items()
            )
            c.execute(f"CREATE TABLE {q(t.name)} ({cols}, PRIMARY KEY ({', '.join(map(q, t.key))})) STRICT")
        for v in self.spec.views:
            if v.join:
                fcols = [fc for fc, _ in v.join.on]
                ix = q(f"_ix_{v.fact}_{'_'.join(fcols)}")
                c.execute(f"CREATE INDEX IF NOT EXISTS {ix} ON {q(v.fact)} ({', '.join(map(q, fcols))})")
            self._create_view_state(v)

    def _create_view_state(self, v: View) -> None:
        c = self.conn
        gcols = [f"{q(g.name)}" for g in v.group_by]
        outs = [q(a.name) for a in v.aggregates]
        internal = []
        if self.strategy != "full":
            internal.append("_count INTEGER NOT NULL")
            for j, ref in enumerate(v.args):
                if self._numeric(ref):
                    internal.append(f"_s{j} NOT NULL DEFAULT 0")
                internal.append(f"_n{j} INTEGER NOT NULL DEFAULT 0")
            for j in self._multiset_args(v):
                c.execute(
                    f"CREATE TABLE {q(f'_ms_{v.name}_{j}')} (_gk TEXT NOT NULL, v NOT NULL, "
                    "cnt INTEGER NOT NULL, PRIMARY KEY (_gk, v)) WITHOUT ROWID"
                )
        cols = ["_gk TEXT PRIMARY KEY"] + gcols + internal + outs
        c.execute(f"CREATE TABLE {q('_mv_' + v.name)} ({', '.join(cols)})")
        c.execute(
            f"CREATE VIEW {q(v.name)} AS SELECT {', '.join(gcols + outs)} FROM {q('_mv_' + v.name)}"
        )

    # ------------------------------------------------------------- SQL helpers
    def _numeric(self, ref: ColRef) -> bool:
        return self.spec.tables[ref.table].columns[ref.column] != "TEXT"

    def _multiset_args(self, v: View) -> list[int]:
        idx = sorted({v.arg_index(a.arg) for a in v.aggregates if a.func in MULTISET_FUNCS})
        return idx

    def _from_clause(self, v: View, aff: str | None = None) -> str:
        if aff is None:
            sql = q(v.fact)
        else:
            # the affected-key table drives the join; base primary-key lookups do the rest
            on = " AND ".join(
                f"_a.{q(k)} = {q(v.fact)}.{q(k)}" for k in self.spec.tables[v.fact].key
            )
            sql = f"temp.{q(aff)} AS _a JOIN {q(v.fact)} ON {on}"
        if v.join:
            on = " AND ".join(f"{q(v.fact)}.{q(fc)} = {q(v.join.table)}.{q(dc)}" for fc, dc in v.join.on)
            kw = "LEFT JOIN" if v.join.kind == "left" else "JOIN"
            sql += f" {kw} {q(v.join.table)} ON {on}"
        return sql

    def _where(self, v: View) -> tuple[list[str], list[Any]]:
        conds: list[str] = []
        params: list[Any] = []
        sym = {"=": "=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
        for p in v.where:
            if p.op in sym:
                conds.append(f"{p.col.sql} {sym[p.op]} ?")
                params.append(p.value)
            elif p.op in ("in", "not_in"):
                kw = "IN" if p.op == "in" else "NOT IN"
                conds.append(f"{p.col.sql} {kw} ({', '.join('?' for _ in p.value)})")
                params.extend(p.value)
            elif p.op == "is_null":
                conds.append(f"{p.col.sql} IS NULL")
            else:
                conds.append(f"{p.col.sql} IS NOT NULL")
        return conds, params

    def _gk_expr(self, v: View) -> str:
        return "json_array(" + ", ".join(g.col.sql for g in v.group_by) + ")"

    def recompute_sql(self, v: View) -> tuple[str, list[Any]]:
        """Plain GROUP BY over the current base tables: the oracle and the full-refresh path."""
        sel = [f"{self._gk_expr(v)} AS _gk"] + [f"{g.col.sql} AS {q(g.name)}" for g in v.group_by]
        for a in v.aggregates:
            arg = a.arg.sql if a.arg else "*"
            expr = {
                "count": f"COUNT({arg})",
                "sum": f"SUM({arg})",
                "avg": f"AVG({arg})",
                "min": f"MIN({arg})",
                "max": f"MAX({arg})",
                "count_distinct": f"COUNT(DISTINCT {arg})",
            }[a.func]
            sel.append(f"{expr} AS {q(a.name)}")
        conds, params = self._where(v)
        sql = f"SELECT {', '.join(sel)} FROM {self._from_clause(v)}"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        if v.group_by:
            sql += " GROUP BY " + ", ".join(g.col.sql for g in v.group_by)
        sql += " HAVING COUNT(*) > 0"
        return sql, params

    def _contrib_sql(self, v: View, sign: int, aff: str | None) -> tuple[str, list[Any]]:
        """Signed contribution rows (sign, _gk, g0.., a0..) for all or only affected fact rows."""
        sel = [str(sign), f"{self._gk_expr(v)}"] + [g.col.sql for g in v.group_by] + [a.sql for a in v.args]
        frm = self._from_clause(v, aff)
        conds, params = self._where(v)
        sql = f"SELECT {', '.join(sel)} FROM {frm}"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        return sql, params

    # --------------------------------------------------------------- loading
    def load_rows(self, table: str, rows: Iterable[dict[str, Any]]) -> int:
        """Bulk-load base rows (no view maintenance); call rebuild() afterwards."""
        t = self.spec.tables[table]
        cols = list(t.columns)
        sql = f"INSERT INTO {q(t.name)} ({', '.join(map(q, cols))}) VALUES ({', '.join('?' for _ in cols)})"
        with self._tx():
            cur = self.conn.executemany(sql, ([r.get(c) for c in cols] for r in rows))
        return cur.rowcount

    def rebuild(self) -> None:
        """Recompute every view from the base tables (initial build or repair)."""
        with self._tx():
            for v in self.spec.views:
                self._rebuild_view(v)

    def _rebuild_view(self, v: View) -> None:
        mv = q("_mv_" + v.name)
        self.conn.execute(f"DELETE FROM {mv}")
        if self.strategy == "full":
            sql, params = self.recompute_sql(v)
            cols = ["_gk"] + [g.name for g in v.group_by] + [a.name for a in v.aggregates]
            self.conn.execute(f"INSERT INTO {mv} ({', '.join(map(q, cols))}) {sql}", params)
            return
        for j in self._multiset_args(v):
            self.conn.execute(f"DELETE FROM {q(f'_ms_{v.name}_{j}')}")
        d = self._make_delta_table(v)
        sql, params = self._contrib_sql(v, +1, None)
        self.conn.execute(f"INSERT INTO {q(d)} {sql}", params)
        self._merge(v, d)
        self.conn.execute(f"DROP TABLE temp.{q(d)}")

    # ---------------------------------------------------------- batch apply
    def apply_batch(self, changes: list[Change], batch_id: str | None = None) -> dict[str, Any]:
        digest = _digest(changes)
        batch_id = batch_id or digest
        t0 = time.perf_counter()
        with self._tx():
            prev = self.conn.execute(
                "SELECT digest FROM _dv_batches WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            if prev:
                if prev[0] != digest:
                    raise EngineError(
                        f"batch {batch_id!r} was already applied with different content "
                        "(refusing to apply a changed replay)"
                    )
                return {"batch_id": batch_id, "status": "skipped", "reason": "already applied"}
            stats = self._apply(changes)
            stats["ms"] = round((time.perf_counter() - t0) * 1000, 3)
            self.conn.execute(
                "INSERT INTO _dv_batches VALUES (?, ?, datetime('now'), ?)",
                (batch_id, digest, json.dumps(stats, sort_keys=True)),
            )
        stats["ms"] = round((time.perf_counter() - t0) * 1000, 3)
        return {"batch_id": batch_id, "status": "applied", **stats}

    def _apply(self, changes: list[Change]) -> dict[str, Any]:
        c = self.conn
        stats: dict[str, Any] = {"changes": len(changes), "net": {}, "relevant": {}, "views": {}}
        touched_tables = sorted({ch.table for ch in changes})
        for tname in touched_tables:
            self._stage(self.spec.tables[tname], [ch for ch in changes if ch.table == tname])
            stats["net"][tname] = c.execute(f"SELECT COUNT(*) FROM temp.{q('_net_' + tname)}").fetchone()[0]

        views_deltas: list[tuple[View, str]] = []
        if self.strategy != "full":
            for v in self.spec.views:
                if not (set(v.tables) & set(touched_tables)):
                    continue
                d = self._make_delta_table(v)
                aff = self._affected(v, touched_tables, stats)
                if aff is None:
                    c.execute(f"DROP TABLE temp.{q(d)}")
                    continue
                if self.strategy == "ivm":
                    sql, params = self._contrib_sql(v, -1, aff)
                    c.execute(f"INSERT INTO {q(d)} {sql}", params)
                views_deltas.append((v, d))

        for tname in touched_tables:
            self._apply_base(self.spec.tables[tname])

        if self.strategy == "full":
            for v in self.spec.views:
                if set(v.tables) & set(touched_tables):
                    self._rebuild_view(v)
                    stats["views"][v.name] = {"mode": "recomputed"}
        else:
            for v, d in views_deltas:
                aff = f"_aff_{v.name}"
                sql, params = self._contrib_sql(v, +1, aff)
                c.execute(f"INSERT INTO {q(d)} {sql}", params)
                vs = stats["views"].setdefault(v.name, {})
                vs["delta_rows"] = c.execute(f"SELECT COUNT(*) FROM temp.{q(d)}").fetchone()[0]
                vs.update(self._merge(v, d))
                c.execute(f"DROP TABLE temp.{q(d)}")
                c.execute(f"DROP TABLE temp.{q(aff)}")

        for tname in touched_tables:
            c.execute(f"DROP TABLE temp.{q('_stg_' + tname)}")
            c.execute(f"DROP TABLE temp.{q('_net_' + tname)}")
        return stats

    def _stage(self, t: Table, changes: list[Change]) -> None:
        c = self.conn
        stg, net = "_stg_" + t.name, "_net_" + t.name
        cols = list(t.columns)
        c.execute(f"DROP TABLE IF EXISTS temp.{q(stg)}")
        c.execute(f"DROP TABLE IF EXISTS temp.{q(net)}")
        c.execute(f"CREATE TEMP TABLE {q(stg)} (_seq INTEGER NOT NULL, _op TEXT NOT NULL, {', '.join(map(q, cols))})")
        c.executemany(
            f"INSERT INTO temp.{q(stg)} VALUES (?, ?, {', '.join('?' for _ in cols)})",
            ([ch.seq, ch.op] + [ch.row.get(col) for col in cols] for ch in changes),
        )
        # Netting: within a batch only the last change per key matters, because
        # upserts carry full after-images and the before-image comes from the base table.
        keys = ", ".join(map(q, t.key))
        c.execute(
            f"""CREATE TEMP TABLE {q(net)} AS
                SELECT _op, {', '.join(map(q, cols))} FROM (
                  SELECT *, ROW_NUMBER() OVER (PARTITION BY {keys} ORDER BY _seq DESC) AS _rn
                  FROM temp.{q(stg)}) WHERE _rn = 1"""
        )
        c.execute(f"CREATE UNIQUE INDEX temp.{q('_ix' + net)} ON {q(net)} ({keys})")

    def _relevant_cols(self, v: View, table: str) -> list[str]:
        cols: list[str] = []
        refs = [g.col for g in v.group_by] + [p.col for p in v.where] + list(v.args)
        for r in refs:
            if r.table == table and r.column not in cols:
                cols.append(r.column)
        if v.join:
            side = 0 if table == v.fact else 1
            for pair in v.join.on:
                if pair[side] not in cols:
                    cols.append(pair[side])
        return cols

    def _changed_rows_sql(self, v: View, t: Table, extra: str = "") -> str:
        """Net changes to `t` that can alter `v`: deletes of existing rows, inserts,
        and updates touching a column the view reads (group/filter/argument/join)."""
        net = q("_net_" + t.name)
        on = " AND ".join(f"b.{q(k)} = n.{q(k)}" for k in t.key)
        diff = " OR ".join(f"n.{q(col)} IS NOT b.{q(col)}" for col in self._relevant_cols(v, t.name) if col not in t.key)
        conds = [f"(n._op = 'delete' AND b.{q(t.key[0])} IS NOT NULL)", f"(n._op = 'upsert' AND b.{q(t.key[0])} IS NULL)"]
        if diff:
            conds.append(f"(n._op = 'upsert' AND ({diff}))")
        where = "(" + " OR ".join(conds) + ")" + (f" AND {extra}" if extra else "")
        return f"FROM temp.{net} AS n LEFT JOIN {q(t.name)} AS b ON {on} WHERE {where}"

    def _affected(self, v: View, touched: list[str], stats: dict) -> str | None:
        c = self.conn
        fact = self.spec.tables[v.fact]
        aff = "_aff_" + v.name
        keys = ", ".join(map(q, fact.key))
        c.execute(f"DROP TABLE IF EXISTS temp.{q(aff)}")
        c.execute(
            f"CREATE TEMP TABLE {q(aff)} ({keys}, PRIMARY KEY ({keys})) WITHOUT ROWID"
        )
        if v.fact in touched:
            # naive baseline: only upserts, and it never subtracts anything
            extra = "n._op = 'upsert'" if self.strategy == "naive" else ""
            sel = ", ".join(f"n.{q(k)}" for k in fact.key)
            sql = f"INSERT OR IGNORE INTO {q(aff)} SELECT {sel} {self._changed_rows_sql(v, fact, extra)}"
            n = c.execute(sql).rowcount
            stats["relevant"].setdefault(v.fact, {})[v.name] = n
        if v.join and v.join.table in touched and self.strategy == "ivm":
            dim = self.spec.tables[v.join.table]
            chg = "_chg_" + dim.name
            c.execute(f"DROP TABLE IF EXISTS temp.{q(chg)}")
            sel = ", ".join(f"n.{q(k)}" for k in dim.key)
            c.execute(f"CREATE TEMP TABLE {q(chg)} AS SELECT {sel} {self._changed_rows_sql(v, dim)}")
            stats["relevant"].setdefault(dim.name, {})[v.name] = c.execute(
                f"SELECT COUNT(*) FROM temp.{q(chg)}"
            ).fetchone()[0]
            on = " AND ".join(f"f.{q(fc)} = d.{q(dc)}" for fc, dc in v.join.on)
            fsel = ", ".join(f"f.{q(k)}" for k in fact.key)
            c.execute(
                f"INSERT OR IGNORE INTO {q(aff)} SELECT {fsel} FROM temp.{q(chg)} AS d "
                f"JOIN {q(v.fact)} AS f ON {on}"
            )
            c.execute(f"DROP TABLE temp.{q(chg)}")
        n_aff = c.execute(f"SELECT COUNT(*) FROM temp.{q(aff)}").fetchone()[0]
        stats["views"].setdefault(v.name, {})["affected_fact_rows"] = n_aff
        if n_aff == 0:
            c.execute(f"DROP TABLE temp.{q(aff)}")
            return None
        return aff

    def _apply_base(self, t: Table) -> None:
        c = self.conn
        net = q("_net_" + t.name)
        cols = list(t.columns)
        kt = _key_tuple(t.key)
        c.execute(
            f"DELETE FROM {q(t.name)} WHERE {kt} IN (SELECT {', '.join(map(q, t.key))} "
            f"FROM temp.{net} WHERE _op = 'delete')"
        )
        upd = ", ".join(f"{q(col)} = excluded.{q(col)}" for col in t.non_key)
        conflict = f"DO UPDATE SET {upd}" if upd else "DO NOTHING"
        c.execute(
            f"INSERT INTO {q(t.name)} ({', '.join(map(q, cols))}) "
            f"SELECT {', '.join(map(q, cols))} FROM temp.{net} WHERE _op = 'upsert' "
            f"ON CONFLICT ({', '.join(map(q, t.key))}) {conflict}"
        )

    # ---------------------------------------------------------------- merge
    def _make_delta_table(self, v: View) -> str:
        d = "_d_" + v.name
        cols = ["sign INTEGER NOT NULL", "_gk TEXT NOT NULL"]
        cols += [f"g{i}" for i in range(len(v.group_by))] + [f"a{j}" for j in range(len(v.args))]
        self.conn.execute(f"DROP TABLE IF EXISTS temp.{q(d)}")
        self.conn.execute(f"CREATE TEMP TABLE {q(d)} ({', '.join(cols)})")
        return d

    def _merge(self, v: View, d: str) -> dict[str, int]:
        c = self.conn
        mv = q("_mv_" + v.name)
        dq = f"temp.{q(d)}"
        ins = ["_gk"] + [q(g.name) for g in v.group_by] + ["_count"]
        sel = ["_gk"] + [f"g{i}" for i in range(len(v.group_by))] + ["SUM(sign)"]
        upd = ["_count = _count + excluded._count"]
        for j, ref in enumerate(v.args):
            if self._numeric(ref):
                ins.append(f"_s{j}")
                sel.append(f"COALESCE(SUM(CASE WHEN a{j} IS NOT NULL THEN sign * a{j} END), 0)")
                upd.append(f"_s{j} = _s{j} + excluded._s{j}")
            ins.append(f"_n{j}")
            sel.append(f"SUM(CASE WHEN a{j} IS NOT NULL THEN sign ELSE 0 END)")
            upd.append(f"_n{j} = _n{j} + excluded._n{j}")
        c.execute(
            f"INSERT INTO {mv} ({', '.join(ins)}) SELECT {', '.join(sel)} FROM {dq} WHERE 1 "
            f"GROUP BY _gk ON CONFLICT (_gk) DO UPDATE SET {', '.join(upd)}"
        )
        for j in self._multiset_args(v):
            ms = q(f"_ms_{v.name}_{j}")
            c.execute(
                f"INSERT INTO {ms} (_gk, v, cnt) SELECT _gk, a{j}, SUM(sign) FROM {dq} "
                f"WHERE a{j} IS NOT NULL GROUP BY _gk, a{j} "
                f"ON CONFLICT (_gk, v) DO UPDATE SET cnt = cnt + excluded.cnt"
            )
            bad = c.execute(f"SELECT COUNT(*) FROM {ms} WHERE cnt < 0").fetchone()[0]
            if bad:
                raise EngineError(f"view {v.name}: value multiset went negative (corrupt state)")
            c.execute(f"DELETE FROM {ms} WHERE cnt = 0 AND _gk IN (SELECT _gk FROM {dq})")
        bad = c.execute(f"SELECT COUNT(*) FROM {mv} WHERE _count < 0").fetchone()[0]
        if bad:
            raise EngineError(f"view {v.name}: group count went negative (corrupt state)")
        touched = c.execute(f"SELECT COUNT(DISTINCT _gk) FROM {dq}").fetchone()[0]
        removed = c.execute(
            f"DELETE FROM {mv} WHERE _count = 0 AND _gk IN (SELECT _gk FROM {dq})"
        ).rowcount
        sets = []
        for a in v.aggregates:
            if a.arg is None:
                sets.append(f"{q(a.name)} = _count")
                continue
            j = v.arg_index(a.arg)
            ms = q(f"_ms_{v.name}_{j}")
            expr = {
                "count": f"_n{j}",
                "sum": f"CASE WHEN _n{j} = 0 THEN NULL ELSE _s{j} END",
                "avg": f"CASE WHEN _n{j} = 0 THEN NULL ELSE CAST(_s{j} AS REAL) / _n{j} END",
                "min": f"(SELECT MIN(v) FROM {ms} AS m WHERE m._gk = {mv}._gk)",
                "max": f"(SELECT MAX(v) FROM {ms} AS m WHERE m._gk = {mv}._gk)",
                "count_distinct": f"(SELECT COUNT(*) FROM {ms} AS m WHERE m._gk = {mv}._gk)",
            }[a.func]
            sets.append(f"{q(a.name)} = {expr}")
        c.execute(f"UPDATE {mv} SET {', '.join(sets)} WHERE _gk IN (SELECT _gk FROM {dq})")
        return {"groups_touched": touched, "groups_removed": removed}

    # ------------------------------------------------------------- reading
    def rows(self, view: str) -> list[dict[str, Any]]:
        v = self.spec.view(view)
        cur = self.conn.execute(
            f"SELECT * FROM {q(v.name)} ORDER BY " + ", ".join(
                [q(g.name) for g in v.group_by] or ["1"]
            )
        )
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    def batches(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT batch_id, digest, applied_at, stats FROM _dv_batches ORDER BY rowid"
        ).fetchall()
        return [
            {"batch_id": b, "digest": d, "applied_at": t, "stats": json.loads(s)} for b, d, t, s in rows
        ]

    def verify(self, rel_tol: float = 1e-9) -> dict[str, Any]:
        """Compare every materialised view with a from-scratch GROUP BY and check
        internal invariants. Returns a report; report['ok'] is the verdict."""
        report: dict[str, Any] = {"ok": True, "views": {}}
        for v in self.spec.views:
            out_cols = [g.name for g in v.group_by] + [a.name for a in v.aggregates]
            sql, params = self.recompute_sql(v)
            truth = {r[0]: r[1:] for r in self.conn.execute(sql, params)}
            mat = {
                r[0]: r[1:]
                for r in self.conn.execute(
                    f"SELECT _gk, {', '.join(map(q, out_cols))} FROM {q('_mv_' + v.name)}"
                )
            }
            missing = sorted(set(truth) - set(mat))
            extra = sorted(set(mat) - set(truth))
            wrong = [
                {"group": json.loads(k), "expected": list(truth[k]), "got": list(mat[k])}
                for k in sorted(set(truth) & set(mat))
                if not _rows_equal(truth[k], mat[k], rel_tol)
            ]
            problems: list[str] = []
            if self.strategy != "full":
                mv = q("_mv_" + v.name)
                if self.conn.execute(f"SELECT COUNT(*) FROM {mv} WHERE _count <= 0").fetchone()[0]:
                    problems.append("group rows with non-positive _count")
                for j in self._multiset_args(v):
                    ms = q(f"_ms_{v.name}_{j}")
                    if self.conn.execute(f"SELECT COUNT(*) FROM {ms} WHERE cnt <= 0").fetchone()[0]:
                        problems.append(f"multiset {j} has non-positive counts")
                    orphan = self.conn.execute(
                        f"SELECT COUNT(*) FROM {ms} WHERE _gk NOT IN (SELECT _gk FROM {mv})"
                    ).fetchone()[0]
                    if orphan:
                        problems.append(f"multiset {j} has {orphan} values for vanished groups")
            ok = not (missing or extra or wrong or problems)
            report["ok"] &= ok
            report["views"][v.name] = {
                "ok": ok,
                "groups_expected": len(truth),
                "groups_materialised": len(mat),
                "missing": [json.loads(k) for k in missing[:10]],
                "extra": [json.loads(k) for k in extra[:10]],
                "wrong": wrong[:10],
                "n_missing": len(missing),
                "n_extra": len(extra),
                "n_wrong": len(wrong),
                "invariant_problems": problems,
            }
        return report


def _rows_equal(a: tuple, b: tuple, rel_tol: float) -> bool:
    for x, y in zip(a, b):
        if x is None or y is None:
            if x is not y:
                return False
        elif isinstance(x, float) or isinstance(y, float):
            if not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
                return False
            if not math.isclose(x, y, rel_tol=rel_tol, abs_tol=1e-9):
                return False
        elif x != y:
            return False
    return True


def _digest(changes: list[Change]) -> str:
    h = hashlib.sha256()
    for ch in changes:
        h.update(json.dumps([ch.table, ch.op, ch.row], sort_keys=True).encode())
        h.update(b"\n")
    return h.hexdigest()[:32]


def _connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL" if str(path) != ":memory:" else "PRAGMA journal_mode = MEMORY")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn
