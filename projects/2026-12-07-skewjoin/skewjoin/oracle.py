"""Single-node reference join in SQLite, used to verify every distributed run."""
from __future__ import annotations

import sqlite3

from .execute import MASK
from .table import Table


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sqlite_join(left: Table, left_key: str, right: Table, right_key: str, join_type: str,
                materialize: bool = False):
    """Return (row_count, digest, rows|None) for ``SELECT l.*, r.* FROM l <join> r ON key``."""
    if join_type not in ("inner", "left"):
        raise ValueError(join_type)
    left.col(left_key), right.col(right_key)  # validate
    con = sqlite3.connect(":memory:")
    try:
        for alias, t in (("l", left), ("r", right)):
            cols = ", ".join(f"{_quote(c)} TEXT" for c in t.header)
            con.execute(f"CREATE TABLE {alias} ({cols})")
            marks = ", ".join("?" for _ in t.header)
            con.executemany(f"INSERT INTO {alias} VALUES ({marks})", t.rows)
        sql = (f"SELECT l.*, r.* FROM l {'LEFT ' if join_type == 'left' else ''}JOIN r "
               f"ON l.{_quote(left_key)} = r.{_quote(right_key)}")
        count, digest, rows = 0, 0, [] if materialize else None
        for row in con.execute(sql):
            count += 1
            digest += hash(row)
            if rows is not None:
                rows.append(row)
        return count, digest & MASK, rows
    finally:
        con.close()
