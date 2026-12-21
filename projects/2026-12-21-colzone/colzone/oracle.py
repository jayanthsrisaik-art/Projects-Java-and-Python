"""Independent reference: load the same typed rows into SQLite and run the WHERE there."""

from __future__ import annotations

import sqlite3

from .predicate import Cond, to_sql
from .schema import Schema, days_to_date

_SQL_TYPES = {"int": "INTEGER", "float": "REAL", "string": "TEXT", "date": "TEXT"}


class SqliteOracle:
    def __init__(self, schema: Schema, rows: list[list]):
        self.schema = schema
        self.db = sqlite3.connect(":memory:")
        cols = ", ".join(f'"{c.name}" {_SQL_TYPES[c.type]}' for c in schema.columns)
        self.db.execute(f"CREATE TABLE t (__rowid INTEGER PRIMARY KEY, {cols})")
        dates = [i for i, c in enumerate(schema.columns) if c.type == "date"]

        def conv(r):
            r = list(r)
            for i in dates:
                if r[i] is not None:
                    r[i] = days_to_date(r[i])
            return r

        ph = ", ".join("?" * len(schema.columns))
        self.db.executemany(f"INSERT INTO t VALUES (NULL, {ph})", (conv(r) for r in rows))

    def query(self, conds: list[Cond], columns: list[str] | None = None) -> list[tuple]:
        cols = columns or self.schema.names
        where, params = to_sql(conds, self.schema)
        sel = ", ".join(f'"{c}"' for c in cols)
        return [tuple(r) for r in self.db.execute(f"SELECT {sel} FROM t WHERE {where}", params)]
