"""Boolean trigram queries: ALL (match everything), NONE, TRI, AND, OR."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable


@dataclass(frozen=True)
class Query:
    op: str  # "all" | "none" | "tri" | "and" | "or"
    tri: str = ""
    args: tuple["Query", ...] = ()

    # ------------------------------------------------------------ constructors
    @staticmethod
    def trigram(t: str) -> "Query":
        assert len(t) == 3, t
        return Query("tri", tri=t)

    def __str__(self) -> str:  # human-readable, deterministic
        if self.op == "all":
            return "ALL"
        if self.op == "none":
            return "NONE"
        if self.op == "tri":
            return repr(self.tri)
        sep = " & " if self.op == "and" else " | "
        return "(" + sep.join(str(a) for a in self.args) + ")"

    # -------------------------------------------------------------- evaluation
    def eval(self, has: Callable[[str], bool]) -> bool:
        """Evaluate against a single document's trigram membership test."""
        if self.op == "all":
            return True
        if self.op == "none":
            return False
        if self.op == "tri":
            return has(self.tri)
        if self.op == "and":
            return all(a.eval(has) for a in self.args)
        return any(a.eval(has) for a in self.args)

    def trigrams(self) -> set[str]:
        if self.op == "tri":
            return {self.tri}
        out: set[str] = set()
        for a in self.args:
            out |= a.trigrams()
        return out


ALL = Query("all")
NONE = Query("none")


def and_(*qs: Query) -> Query:
    return _combine("and", qs)


def or_(*qs: Query) -> Query:
    return _combine("or", qs)


def _combine(op: str, qs: Iterable[Query]) -> Query:
    absorb, ident = (NONE, ALL) if op == "and" else (ALL, NONE)
    flat: list[Query] = []
    seen: set[Query] = set()
    for q in qs:
        if q == absorb:
            return absorb
        if q == ident:
            continue
        parts = q.args if q.op == op else (q,)
        for p in parts:
            if p not in seen:
                seen.add(p)
                flat.append(p)
    if not flat:
        return ident
    if op == "or":
        flat = _drop_subsumed_or(flat)
    else:
        flat = _drop_subsumed_and(flat)
    if len(flat) == 1:
        return flat[0]
    flat.sort(key=str)
    return Query(op, args=tuple(flat))


def _conj(q: Query) -> frozenset[str] | None:
    """Trigram set if q is a pure conjunction of trigrams (or one trigram)."""
    if q.op == "tri":
        return frozenset((q.tri,))
    if q.op == "and" and all(a.op == "tri" for a in q.args):
        return frozenset(a.tri for a in q.args)
    return None


def _drop_subsumed_or(qs: list[Query]) -> list[Query]:
    # (A & B) | A  ==  A : a weaker disjunct absorbs a stronger one.
    sets = [_conj(q) for q in qs]
    keep = []
    for i, q in enumerate(qs):
        si = sets[i]
        dominated = si is not None and any(
            j != i and sj is not None and sj < si for j, sj in enumerate(sets)
        )
        if not dominated:
            keep.append(q)
    return keep


def _drop_subsumed_and(qs: list[Query]) -> list[Query]:
    # A & (A | B)  ==  A
    tris = {q.tri for q in qs if q.op == "tri"}
    keep = []
    for q in qs:
        if q.op == "or" and any(a.op == "tri" and a.tri in tris for a in q.args):
            continue
        keep.append(q)
    return keep


def trigrams_of(s: str) -> list[str]:
    return [s[i : i + 3] for i in range(len(s) - 2)]


def string_query(s: str) -> Query:
    """Documents containing ``s`` contain all of its trigrams."""
    if len(s) < 3:
        return ALL
    return and_(*(Query.trigram(t) for t in trigrams_of(s)))


def set_query(strings: Iterable[str]) -> Query:
    """Documents containing at least one of ``strings``."""
    strings = list(strings)
    if not strings:
        return NONE
    return or_(*(string_query(s) for s in strings))
