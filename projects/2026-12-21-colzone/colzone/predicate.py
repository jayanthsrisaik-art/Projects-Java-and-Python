"""WHERE-clause parsing, zone-map / Bloom pruning, row evaluation and SQL rendering.

Grammar (conjunctions only):
    where := cond ( AND cond )*
    cond  := col op literal | col BETWEEN literal AND literal
           | col [NOT] IN ( literal, ... ) | col IS [NOT] NULL
    op    := = | != | <> | < | <= | > | >=
Literals: numbers, or 'single-quoted strings' ('' escapes a quote). Date
columns take 'YYYY-MM-DD' strings. Comparisons with NULL are false (SQL).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from .bloom import canonical
from .schema import Schema, date_to_days, days_to_date

OPS = ("=", "!=", "<", "<=", ">", ">=", "between", "in", "not_in", "is_null", "not_null")


class PredicateError(ValueError):
    pass


@dataclass(frozen=True)
class Cond:
    column: str
    op: str
    value: object = None  # scalar | (lo, hi) | tuple of scalars

    def __str__(self) -> str:
        return f"{self.column} {self.op} {self.value!r}"


_TOKEN = re.compile(
    r"\s*(?:(?P<num>-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)|(?P<str>'(?:[^']|'')*')"
    r"|(?P<op><=|>=|!=|<>|=|<|>)|(?P<punct>[(),])|(?P<word>[A-Za-z_][A-Za-z0-9_]*))"
)
_KEYWORDS = {"AND", "BETWEEN", "IN", "IS", "NOT", "NULL", "OR"}


def _tokenize(text: str) -> list[tuple[str, object]]:
    pos = 0
    toks: list[tuple[str, object]] = []
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise PredicateError(f"unexpected character at {pos}: {text[pos:pos + 10]!r}")
        pos = m.end()
        if m.group("num") is not None:
            s = m.group("num")
            toks.append(("lit", float(s) if any(c in s for c in ".eE") else int(s)))
        elif m.group("str") is not None:
            toks.append(("lit", m.group("str")[1:-1].replace("''", "'")))
        elif m.group("op") is not None:
            op = m.group("op")
            toks.append(("op", "!=" if op == "<>" else op))
        elif m.group("punct") is not None:
            toks.append((m.group("punct"), None))
        else:
            w = m.group("word")
            toks.append(("kw", w.upper()) if w.upper() in _KEYWORDS else ("id", w))
    return toks


def parse_where(text: str | None, schema: Schema) -> list[Cond]:
    if text is None or not text.strip():
        return []
    toks = _tokenize(text)
    i = 0

    def peek(kind=None, val=None):
        if i >= len(toks):
            return False
        k, v = toks[i]
        return (kind is None or k == kind) and (val is None or v == val)

    def take(kind, val=None, what=""):
        nonlocal i
        if not peek(kind, val):
            got = toks[i] if i < len(toks) else ("end", None)
            raise PredicateError(f"expected {what or val or kind}, got {got[1] if got[1] is not None else got[0]!r}")
        i += 1
        return toks[i - 1][1]

    conds: list[Cond] = []
    while True:
        col = take("id", what="column name")
        ctype = schema.column(col).type if col in schema.names else None
        if ctype is None:
            raise PredicateError(f"unknown column {col!r}")
        if peek("op"):
            op = take("op")
            conds.append(Cond(col, op, coerce(ctype, take("lit", what="literal"))))
        elif peek("kw", "BETWEEN"):
            take("kw", "BETWEEN")
            lo = coerce(ctype, take("lit", what="literal"))
            take("kw", "AND")
            hi = coerce(ctype, take("lit", what="literal"))
            conds.append(Cond(col, "between", (lo, hi)))
        elif peek("kw", "IN") or peek("kw", "NOT"):
            neg = False
            if peek("kw", "NOT"):
                take("kw", "NOT")
                neg = True
            take("kw", "IN")
            take("(")
            vals = [coerce(ctype, take("lit", what="literal"))]
            while peek(","):
                take(",")
                vals.append(coerce(ctype, take("lit", what="literal")))
            take(")")
            conds.append(Cond(col, "not_in" if neg else "in", tuple(vals)))
        elif peek("kw", "IS"):
            take("kw", "IS")
            if peek("kw", "NOT"):
                take("kw", "NOT")
                take("kw", "NULL")
                conds.append(Cond(col, "not_null"))
            else:
                take("kw", "NULL")
                conds.append(Cond(col, "is_null"))
        else:
            raise PredicateError(f"expected an operator after {col!r}")
        if i == len(toks):
            return conds
        if peek("kw", "OR"):
            raise PredicateError("OR is not supported (conjunctions only); run separate scans")
        take("kw", "AND")


def coerce(ctype: str, lit):
    if ctype == "date":
        if not isinstance(lit, str):
            raise PredicateError("date columns compare with 'YYYY-MM-DD' strings")
        try:
            return date_to_days(lit)
        except ValueError as exc:
            raise PredicateError(str(exc)) from exc
    if ctype in ("int", "float"):
        if isinstance(lit, str):
            raise PredicateError(f"{ctype} column compared with string {lit!r}")
        return lit
    if not isinstance(lit, str):
        raise PredicateError(f"string column compared with number {lit!r}; quote it")
    return lit


# ---------------------------------------------------------------- pruning
@dataclass
class ChunkStats:
    rows: int
    nulls: int
    min: object
    max: object
    bloom: Callable[[], object] | None = None  # lazy loader -> Bloom


def stats_may_match(c: Cond, s: ChunkStats) -> bool:
    """False only if no row in the chunk can satisfy `c` according to min/max/null counts."""
    nn = s.rows - s.nulls
    if c.op == "is_null":
        return s.nulls > 0
    if c.op == "not_null":
        return nn > 0
    if nn == 0:
        return False
    lo, hi = s.min, s.max
    v = c.value
    if c.op == "=":
        return lo <= v <= hi
    if c.op == "!=":
        return not (lo == hi == v)
    if c.op == "<":
        return lo < v
    if c.op == "<=":
        return lo <= v
    if c.op == ">":
        return hi > v
    if c.op == ">=":
        return hi >= v
    if c.op == "between":
        a, b = v
        return a <= b and hi >= a and lo <= b
    if c.op == "in":
        return any(lo <= x <= hi for x in v)
    if c.op == "not_in":
        return not (lo == hi and lo in v)
    raise PredicateError(f"unknown op {c.op}")


def bloom_may_match(c: Cond, ctype: str, bloom, stats: ChunkStats) -> bool:
    if c.op == "=":
        cands = [c.value]
    elif c.op == "in":
        cands = [x for x in c.value if stats.min <= x <= stats.max]
    else:
        return True
    for x in cands:
        key = canonical(ctype, x)
        if key is not None and bloom.might_contain(key):
            return True
    return False


# ---------------------------------------------------------------- row evaluation
def row_test(c: Cond) -> Callable[[object], bool]:
    v = c.value
    op = c.op
    if op == "is_null":
        return lambda x: x is None
    if op == "not_null":
        return lambda x: x is not None
    if op == "=":
        return lambda x: x is not None and x == v
    if op == "!=":
        return lambda x: x is not None and x != v
    if op == "<":
        return lambda x: x is not None and x < v
    if op == "<=":
        return lambda x: x is not None and x <= v
    if op == ">":
        return lambda x: x is not None and x > v
    if op == ">=":
        return lambda x: x is not None and x >= v
    if op == "between":
        a, b = v
        return lambda x: x is not None and a <= x <= b
    if op == "in":
        s = set(v)
        return lambda x: x is not None and x in s
    if op == "not_in":
        s = set(v)
        return lambda x: x is not None and x not in s
    raise PredicateError(f"unknown op {op}")


# ---------------------------------------------------------------- SQL (oracle)
def to_sql(conds: list[Cond], schema: Schema) -> tuple[str, list]:
    if not conds:
        return "1", []
    parts: list[str] = []
    params: list = []

    def p(ctype, x):
        return days_to_date(x) if ctype == "date" else x

    for c in conds:
        t = schema.column(c.column).type
        q = f'"{c.column}"'
        if c.op in ("=", "!=", "<", "<=", ">", ">="):
            parts.append(f"{q} {c.op} ?")
            params.append(p(t, c.value))
        elif c.op == "between":
            parts.append(f"{q} BETWEEN ? AND ?")
            params += [p(t, c.value[0]), p(t, c.value[1])]
        elif c.op in ("in", "not_in"):
            kw = "IN" if c.op == "in" else "NOT IN"
            parts.append(f"{q} {kw} ({', '.join('?' * len(c.value))})")
            params += [p(t, x) for x in c.value]
        elif c.op == "is_null":
            parts.append(f"{q} IS NULL")
        elif c.op == "not_null":
            parts.append(f"{q} IS NOT NULL")
    return " AND ".join(parts), params
