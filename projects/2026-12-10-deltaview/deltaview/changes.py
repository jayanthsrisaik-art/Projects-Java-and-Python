"""Change records: parsing and validation of a batch of base-table changes.

A batch is JSON Lines, one change per line, applied in file order:

    {"table": "orders", "op": "upsert", "row": {...all columns...}}
    {"table": "orders", "op": "delete", "key": {"order_id": 7}}

Upserts carry full row images (after-images only, like most CDC feeds); the
engine reads the before-image from the base table itself, so a replayed or
reordered "update" can never subtract a value that was never added.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .spec import Spec, Table


class ChangeError(ValueError):
    """A change record is malformed; carries the 1-based line number."""

    def __init__(self, line: int, msg: str):
        super().__init__(f"line {line}: {msg}")
        self.line = line


@dataclass(frozen=True)
class Change:
    seq: int  # position in the batch (1-based line number)
    table: str
    op: str  # "upsert" | "delete"
    row: dict[str, Any]  # full row for upsert, key columns only for delete


def _check_value(t: Table, col: str, v: Any, line: int) -> Any:
    typ = t.columns[col]
    if v is None:
        if col in t.key:
            raise ChangeError(line, f"{t.name}.{col} is a key column and cannot be null")
        return None
    if typ == "INTEGER":
        if isinstance(v, bool) or not isinstance(v, int):
            raise ChangeError(line, f"{t.name}.{col} expects INTEGER, got {v!r}")
    elif typ == "REAL":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ChangeError(line, f"{t.name}.{col} expects REAL, got {v!r}")
        v = float(v)
        if v != v or v in (float("inf"), float("-inf")):
            raise ChangeError(line, f"{t.name}.{col}: NaN/inf are not allowed")
    elif not isinstance(v, str):
        raise ChangeError(line, f"{t.name}.{col} expects TEXT, got {v!r}")
    return v


def parse_change(obj: Any, spec: Spec, line: int) -> Change:
    if not isinstance(obj, dict):
        raise ChangeError(line, "change must be a JSON object")
    extra = set(obj) - {"table", "op", "row", "key"}
    if extra:
        raise ChangeError(line, f"unknown field(s) {sorted(extra)}")
    tname = obj.get("table")
    if tname not in spec.tables:
        raise ChangeError(line, f"unknown table {tname!r}")
    t = spec.tables[tname]
    op = obj.get("op")
    if op == "upsert":
        row = obj.get("row")
        if not isinstance(row, dict):
            raise ChangeError(line, "upsert needs a 'row' object")
        unknown = set(row) - set(t.columns)
        if unknown:
            raise ChangeError(line, f"unknown column(s) for {tname}: {sorted(unknown)}")
        missing = [c for c in t.columns if c not in row]
        if missing:
            raise ChangeError(line, f"upsert must carry a full row; missing {missing}")
        clean = {c: _check_value(t, c, row[c], line) for c in t.columns}
        return Change(line, tname, op, clean)
    if op == "delete":
        key = obj.get("key", obj.get("row"))
        if not isinstance(key, dict):
            raise ChangeError(line, "delete needs a 'key' object")
        if set(key) != set(t.key):
            raise ChangeError(line, f"delete key must have exactly {list(t.key)}, got {sorted(key)}")
        clean = {c: _check_value(t, c, key[c], line) for c in t.key}
        return Change(line, tname, op, clean)
    raise ChangeError(line, f"op must be 'upsert' or 'delete', got {op!r}")


def parse_lines(lines: Iterable[str], spec: Spec) -> list[Change]:
    out: list[Change] = []
    for i, text in enumerate(lines, start=1):
        if not text.strip():
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise ChangeError(i, f"invalid JSON: {e.msg}") from e
        out.append(parse_change(obj, spec, i))
    return out


def read_changes(path: str | Path, spec: Spec) -> list[Change]:
    with open(path, encoding="utf-8") as fh:
        return parse_lines(fh, spec)


def changes_from_dicts(items: Iterable[dict], spec: Spec) -> list[Change]:
    return [parse_change(obj, spec, i) for i, obj in enumerate(items, start=1)]
