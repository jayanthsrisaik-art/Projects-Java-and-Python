"""Turn a regex AST into a sound trigram query (after Russ Cox, 2012).

For every sub-expression ``e`` the planner tracks:

* ``emptyable`` – ``e`` can match the empty string;
* ``exact``     – the complete set of strings ``e`` matches, if small, else None;
* ``prefix``    – every non-empty match of ``e`` starts with one of these;
* ``suffix``    – every non-empty match of ``e`` ends with one of these;
* ``match``     – a trigram query that every document containing a match of
                  ``e`` satisfies.

Each rule only ever *weakens* information, so the final query is a necessary
condition for a match.  Sets are capped; when a set grows too big its trigrams
are folded into ``match`` before the strings are shortened.
"""

from __future__ import annotations

from dataclasses import dataclass

from .parse import Node, Unsupported, parse
from .query import ALL, Query, and_, or_, set_query

MAX_EXACT = 24
MAX_SET = 24
MAX_REPEAT_COPIES = 3


@dataclass(frozen=True)
class Info:
    emptyable: bool
    exact: frozenset | None
    prefix: frozenset
    suffix: frozenset
    match: Query

    def any_prefix(self) -> frozenset:
        return self.exact if self.exact is not None else self.prefix

    def any_suffix(self) -> frozenset:
        return self.exact if self.exact is not None else self.suffix


_BLANK = frozenset(("",))
EMPTY_INFO = Info(True, _BLANK, _BLANK, _BLANK, ALL)
ANY_INFO = Info(False, None, _BLANK, _BLANK, ALL)
STAR_INFO = Info(True, None, _BLANK, _BLANK, ALL)


def cross(a: frozenset, b: frozenset) -> frozenset:
    return frozenset(x + y for x in a for y in b)


def _simplify(info: Info) -> Info:
    exact, prefix, suffix, match = info.exact, info.prefix, info.suffix, info.match
    if exact is not None and len(exact) > MAX_EXACT:
        match = and_(match, set_query(exact))  # sound: "" in exact makes it ALL
        prefix = suffix = exact
        exact = None
    if exact is None:
        if len(prefix) > MAX_SET or len(suffix) > MAX_SET:
            if not info.emptyable:
                match = and_(match, set_query(prefix), set_query(suffix))
            prefix = _trim(prefix, keep_start=True)
            suffix = _trim(suffix, keep_start=False)
    return Info(info.emptyable, exact, prefix, suffix, match)


def _trim(strings: frozenset, keep_start: bool) -> frozenset:
    n = max((len(s) for s in strings), default=0)
    while len(strings) > MAX_SET and n > 0:
        n -= 1
        strings = frozenset(s[:n] if keep_start else s[len(s) - n :] if n else "" for s in strings)
    return strings


def _concat(x: Info, y: Info) -> Info:
    emptyable = x.emptyable and y.emptyable
    match = and_(x.match, y.match)
    if x.exact is not None and y.exact is not None and len(x.exact) * len(y.exact) <= MAX_EXACT:
        return _simplify(Info(emptyable, cross(x.exact, y.exact), _BLANK, _BLANK, match))
    # One side has no exact set: keep what we know about each side.
    if x.exact is not None and not emptyable:
        match = and_(match, set_query(x.exact))
    if y.exact is not None and not emptyable:
        match = and_(match, set_query(y.exact))

    if x.exact is not None:
        tail = y.any_prefix() | (_BLANK if y.emptyable else frozenset())
        prefix = cross(x.exact, tail) if len(x.exact) * len(tail) <= MAX_SET else x.exact
    elif x.emptyable:
        prefix = x.prefix | y.any_prefix()
    else:
        prefix = x.prefix

    if y.exact is not None:
        head = x.any_suffix() | (_BLANK if x.emptyable else frozenset())
        suffix = cross(head, y.exact) if len(head) * len(y.exact) <= MAX_SET else y.exact
    elif y.emptyable:
        suffix = y.suffix | x.any_suffix()
    else:
        suffix = y.suffix

    # Strings that straddle the boundary (only when both sides are non-empty).
    if not x.emptyable and not y.emptyable:
        left, right = x.any_suffix(), y.any_prefix()
        if len(left) * len(right) <= MAX_SET:
            match = and_(match, set_query(cross(left, right)))
    return _simplify(Info(emptyable, None, prefix, suffix, match))


def _alt(x: Info, y: Info) -> Info:
    emptyable = x.emptyable or y.emptyable
    match = or_(x.match, y.match)
    if x.exact is not None and y.exact is not None:
        return _simplify(Info(emptyable, x.exact | y.exact, _BLANK, _BLANK, match))
    # Mixed: fold each side's exact strings into its own branch of the OR.
    xm = x.match if x.exact is None else and_(x.match, set_query(x.exact))
    ym = y.match if y.exact is None else and_(y.match, set_query(y.exact))
    match = or_(xm, ym)
    prefix = x.any_prefix() | y.any_prefix()
    suffix = x.any_suffix() | y.any_suffix()
    return _simplify(Info(emptyable, None, prefix, suffix, match))


def _plus(x: Info) -> Info:
    # x+ : every match contains a match of x, starts with a prefix of x
    # (or, if the leading copies are empty, of a later copy) and ends likewise.
    match = x.match
    if x.exact is not None and not x.emptyable:
        match = and_(match, set_query(x.exact))
    return _simplify(Info(x.emptyable, None, x.any_prefix(), x.any_suffix(), match))


def analyze(node: Node) -> Info:
    k = node.kind
    if k == "empty":
        return EMPTY_INFO
    if k == "any":
        return ANY_INFO
    if k == "unknown":
        return STAR_INFO
    if k == "chars":
        return _simplify(Info(False, node.chars, _BLANK, _BLANK, ALL))
    if k == "cat":
        info = analyze(node.kids[0])
        for kid in node.kids[1:]:
            info = _concat(info, analyze(kid))
        return info
    if k == "alt":
        info = analyze(node.kids[0])
        for kid in node.kids[1:]:
            info = _alt(info, analyze(kid))
        return info
    if k == "rep":
        x = analyze(node.kids[0])
        lo, hi = node.lo, node.hi
        if hi == 0:
            return EMPTY_INFO
        if lo == 0:
            return _alt(x, EMPTY_INFO) if hi == 1 else STAR_INFO
        if hi == 1:
            return x
        # x{lo,hi} with lo >= 1: x^(j-1) x+  where j = min(lo, cap); sound because
        # every repetition count k >= lo >= j is covered.
        j = min(lo, MAX_REPEAT_COPIES)
        if hi is not None and hi == j:
            info = x
            for _ in range(j - 1):
                info = _concat(info, x)
            return info
        info = _plus(x)
        for _ in range(j - 1):
            info = _concat(x, info)
        return info
    raise AssertionError(k)


def final_query(info: Info) -> Query:
    if info.emptyable:
        return ALL
    if info.exact is not None:
        return and_(info.match, set_query(info.exact))
    return and_(info.match, set_query(info.prefix), set_query(info.suffix))


@dataclass(frozen=True)
class Plan:
    pattern: str
    ignorecase: bool
    query: Query
    reason: str  # "planned" | "unsupported: ..." | "matches empty string"


def plan(pattern: str, ignorecase: bool = False) -> Plan:
    try:
        node = parse(pattern, ignorecase)
    except Unsupported as exc:
        return Plan(pattern, ignorecase, ALL, f"unsupported: {exc}")
    info = analyze(node)
    q = final_query(info)
    reason = "matches empty string" if info.emptyable else "planned"
    return Plan(pattern, ignorecase, q, reason)
