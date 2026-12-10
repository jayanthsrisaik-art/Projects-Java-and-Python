"""View specification: parsing and validation.

A spec declares base tables (with primary keys and column types) and aggregate
views over one fact table, optionally joined many-to-one to one dimension table.
Everything is validated up front so the SQL compiler never sees an unknown name.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TYPES = ("INTEGER", "REAL", "TEXT")
AGG_FUNCS = ("count", "sum", "avg", "min", "max", "count_distinct")
#: aggregates whose maintenance needs a per-group multiset of values
MULTISET_FUNCS = ("min", "max", "count_distinct")
WHERE_OPS = ("=", "!=", "<", "<=", ">", ">=", "in", "not_in", "is_null", "not_null")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SpecError(ValueError):
    """Raised when a spec is structurally or semantically invalid."""


def _ident(name: Any, what: str) -> str:
    if not isinstance(name, str) or not _IDENT.match(name):
        raise SpecError(f"{what} must be an identifier ([A-Za-z_][A-Za-z0-9_]*), got {name!r}")
    if name.startswith("_"):
        raise SpecError(f"{what} {name!r}: names starting with '_' are reserved")
    return name


@dataclass(frozen=True)
class Table:
    name: str
    key: tuple[str, ...]
    columns: dict[str, str]  # column -> SQLite type, in declaration order

    @property
    def non_key(self) -> list[str]:
        return [c for c in self.columns if c not in self.key]


@dataclass(frozen=True)
class ColRef:
    table: str
    column: str

    @property
    def sql(self) -> str:
        return f'"{self.table}"."{self.column}"'

    def __str__(self) -> str:
        return f"{self.table}.{self.column}"


@dataclass(frozen=True)
class Join:
    table: str
    on: tuple[tuple[str, str], ...]  # (fact column, dim column)
    kind: str  # "inner" | "left"


@dataclass(frozen=True)
class Predicate:
    col: ColRef
    op: str
    value: Any = None


@dataclass(frozen=True)
class Aggregate:
    name: str
    func: str
    arg: ColRef | None  # None only for count(*)


@dataclass(frozen=True)
class GroupCol:
    name: str  # output column name
    col: ColRef


@dataclass
class View:
    name: str
    fact: str
    join: Join | None
    where: list[Predicate]
    group_by: list[GroupCol]
    aggregates: list[Aggregate]
    # distinct argument columns, in first-use order; index = position in delta rows
    args: list[ColRef] = field(default_factory=list)

    def arg_index(self, ref: ColRef) -> int:
        return self.args.index(ref)

    @property
    def tables(self) -> list[str]:
        return [self.fact] + ([self.join.table] if self.join else [])


@dataclass
class Spec:
    tables: dict[str, Table]
    views: list[View]
    raw: dict

    def view(self, name: str) -> View:
        for v in self.views:
            if v.name == name:
                return v
        raise KeyError(f"unknown view {name!r}; known: {[v.name for v in self.views]}")

    def to_json(self) -> str:
        # Declaration order is meaningful (output column order, internal argument
        # slots), so it must survive the round trip: never sort keys here.
        return json.dumps(self.raw)


def _parse_table(name: str, body: Any) -> Table:
    _ident(name, "table name")
    if not isinstance(body, dict):
        raise SpecError(f"table {name!r}: expected an object")
    cols = body.get("columns")
    if not isinstance(cols, dict) or not cols:
        raise SpecError(f"table {name!r}: 'columns' must be a non-empty object")
    columns: dict[str, str] = {}
    for c, t in cols.items():
        _ident(c, f"column of {name}")
        if not isinstance(t, str) or t.upper() not in TYPES:
            raise SpecError(f"{name}.{c}: type must be one of {TYPES}, got {t!r}")
        columns[c] = t.upper()
    key = body.get("key")
    if isinstance(key, str):
        key = [key]
    if not isinstance(key, list) or not key:
        raise SpecError(f"table {name!r}: 'key' must be a column or a non-empty list")
    for k in key:
        if k not in columns:
            raise SpecError(f"table {name!r}: key column {k!r} not in columns")
    if len(set(key)) != len(key):
        raise SpecError(f"table {name!r}: duplicate key column")
    return Table(name, tuple(key), columns)


def _colref(text: Any, view: str, tables: dict[str, Table], allowed: list[str]) -> ColRef:
    if not isinstance(text, str) or text.count(".") != 1:
        raise SpecError(f"view {view!r}: column reference must look like 'table.column', got {text!r}")
    t, c = text.split(".")
    if t not in allowed:
        raise SpecError(f"view {view!r}: {text!r} refers to table {t!r}, which the view does not read")
    if c not in tables[t].columns:
        raise SpecError(f"view {view!r}: unknown column {text!r}")
    return ColRef(t, c)


def _parse_view(body: Any, tables: dict[str, Table]) -> View:
    if not isinstance(body, dict):
        raise SpecError("each view must be an object")
    name = _ident(body.get("name"), "view name")
    fact = body.get("from")
    if fact not in tables:
        raise SpecError(f"view {name!r}: 'from' must name a declared table, got {fact!r}")
    join = None
    if body.get("join") is not None:
        j = body["join"]
        if not isinstance(j, dict):
            raise SpecError(f"view {name!r}: 'join' must be an object")
        dim = j.get("table")
        if dim not in tables:
            raise SpecError(f"view {name!r}: join table {dim!r} is not declared")
        if dim == fact:
            raise SpecError(f"view {name!r}: self-joins are not supported")
        on = j.get("on")
        if not isinstance(on, dict) or not on:
            raise SpecError(f"view {name!r}: join 'on' must map fact columns to dimension columns")
        for fc, dc in on.items():
            if fc not in tables[fact].columns:
                raise SpecError(f"view {name!r}: join column {fact}.{fc} does not exist")
            if dc not in tables[dim].columns:
                raise SpecError(f"view {name!r}: join column {dim}.{dc} does not exist")
        # Many-to-one is what makes per-fact-row deltas exact: each fact row
        # matches at most one dimension row, so it contributes at most one tuple.
        if sorted(on.values()) != sorted(tables[dim].key):
            raise SpecError(
                f"view {name!r}: join must cover exactly the primary key of {dim!r} "
                f"{list(tables[dim].key)} (many-to-one joins only)"
            )
        kind = j.get("type", "inner")
        if kind not in ("inner", "left"):
            raise SpecError(f"view {name!r}: join type must be 'inner' or 'left'")
        join = Join(dim, tuple(on.items()), kind)
    allowed = [fact] + ([join.table] if join else [])

    where: list[Predicate] = []
    for p in body.get("where", []) or []:
        if not isinstance(p, list) or len(p) not in (2, 3):
            raise SpecError(f"view {name!r}: predicate must be [column, op] or [column, op, value]")
        col = _colref(p[0], name, tables, allowed)
        op = p[1]
        if op not in WHERE_OPS:
            raise SpecError(f"view {name!r}: unsupported operator {op!r}; use one of {WHERE_OPS}")
        if op in ("is_null", "not_null"):
            if len(p) != 2:
                raise SpecError(f"view {name!r}: {op} takes no value")
            where.append(Predicate(col, op))
            continue
        if len(p) != 3:
            raise SpecError(f"view {name!r}: operator {op!r} needs a value")
        val = p[2]
        if op in ("in", "not_in"):
            if not isinstance(val, list) or not val:
                raise SpecError(f"view {name!r}: {op} needs a non-empty list")
            if any(v is None or isinstance(v, (list, dict)) for v in val):
                raise SpecError(f"view {name!r}: {op} values must be scalars")
            val = tuple(val)
        elif val is None or isinstance(val, (list, dict)):
            raise SpecError(f"view {name!r}: comparison value must be a scalar (use is_null/not_null)")
        where.append(Predicate(col, op, val))

    group_by: list[GroupCol] = []
    for g in body.get("group_by", []) or []:
        if isinstance(g, dict):
            ref = _colref(g.get("col"), name, tables, allowed)
            out = _ident(g.get("as", ref.column), f"group column alias in {name}")
        else:
            ref = _colref(g, name, tables, allowed)
            out = _ident(ref.column, f"group column in {name}")
        group_by.append(GroupCol(out, ref))

    aggs_raw = body.get("aggregates")
    if not isinstance(aggs_raw, dict) or not aggs_raw:
        raise SpecError(f"view {name!r}: 'aggregates' must be a non-empty object")
    aggregates: list[Aggregate] = []
    args: list[ColRef] = []
    for out, spec in aggs_raw.items():
        _ident(out, f"aggregate name in {name}")
        if not isinstance(spec, list) or len(spec) != 2:
            raise SpecError(f"view {name!r}: aggregate {out!r} must be [func, column]")
        func, arg = spec
        if func not in AGG_FUNCS:
            raise SpecError(f"view {name!r}: unknown aggregate {func!r}; use one of {AGG_FUNCS}")
        if arg == "*":
            if func != "count":
                raise SpecError(f"view {name!r}: only count accepts '*'")
            aggregates.append(Aggregate(out, func, None))
            continue
        ref = _colref(arg, name, tables, allowed)
        if func in ("sum", "avg") and tables[ref.table].columns[ref.column] == "TEXT":
            raise SpecError(f"view {name!r}: {func} over TEXT column {ref} is not supported")
        if ref not in args:
            args.append(ref)
        aggregates.append(Aggregate(out, func, ref))

    names = [g.name for g in group_by] + [a.name for a in aggregates]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise SpecError(f"view {name!r}: duplicate output column(s) {dupes}; use 'as' aliases")
    return View(name, fact, join, where, group_by, aggregates, args)


def parse_spec(data: dict) -> Spec:
    if not isinstance(data, dict):
        raise SpecError("spec must be a JSON object")
    traw = data.get("tables")
    if not isinstance(traw, dict) or not traw:
        raise SpecError("spec needs a non-empty 'tables' object")
    tables = {n: _parse_table(n, b) for n, b in traw.items()}
    vraw = data.get("views")
    if not isinstance(vraw, list) or not vraw:
        raise SpecError("spec needs a non-empty 'views' list")
    views = [_parse_view(v, tables) for v in vraw]
    vnames = [v.name for v in views]
    clash = sorted(set(vnames) & set(tables)) + sorted({n for n in vnames if vnames.count(n) > 1})
    if clash:
        raise SpecError(f"view names must be unique and differ from table names: {clash}")
    return Spec(tables, views, data)


def load_spec(path: str | Path) -> Spec:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SpecError(f"{path}: invalid JSON: {e}") from e
    return parse_spec(data)
