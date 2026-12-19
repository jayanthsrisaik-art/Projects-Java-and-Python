"""Work out which records and fields a question is about.

A question refers to records by quoting their values: an order id, a customer name,
a status. toolslim looks for every distinct id / category / label value of a record
array in the question text. Matches need word boundaries, underscores and hyphens may
also be written as spaces (``in_progress`` matches "in progress"), case is ignored, and
when two matches overlap the longer one wins, so role ``web`` is not taken from inside
the hostname ``web-eu-03`` while ``high`` is still found in "high-priority".
"""

from __future__ import annotations

import re
from functools import lru_cache
from dataclasses import dataclass, field

from .records import RecordArray

_SEP = re.compile(r"[_\-\s]+")


def _forms(value: str) -> set[str]:
    v = value.strip().lower()
    out = {v}
    spaced = _SEP.sub(" ", v).strip()
    if spaced:
        out.add(spaced)
    return {f for f in out if f}


@lru_cache(maxsize=65536)
def _pattern(form: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(form) + r"(?!\w)")


@dataclass
class QueryTerms:
    values: dict[str, set] = field(default_factory=dict)  # field -> set of original values
    mentioned: set[str] = field(default_factory=set)  # field names mentioned in the question

    def filter_for(self, exclude: str | None = None) -> dict[str, set]:
        return {f: v for f, v in self.values.items() if f != exclude}


def mentioned_fields(question: str, names: list[str]) -> set[str]:
    q = " " + _SEP.sub(" ", question.lower()) + " "
    out = set()
    for name in names:
        base = _SEP.sub(" ", name.lower()).strip()
        cands = {base, base.rstrip("s"), base + "s"}
        if any(re.search(r"(?<!\w)" + re.escape(c) + r"(?!\w)", q) for c in cands if c):
            out.add(name)
    return out


def extract_terms(question: str, arr: RecordArray) -> QueryTerms:
    q = question.lower()
    candidates: list[tuple[int, int, str, object]] = []  # start, end, field, value
    for fname in arr.of_kind("id", "category", "label"):
        values = {r.get(fname) for r in arr.records}
        for v in values:
            if v is None:
                continue
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                pat = re.compile(r"(?<![\w.-])" + re.escape(str(v)) + r"(?![\w.])")
                for m in pat.finditer(q):
                    candidates.append((m.start(), m.end(), fname, v))
                continue
            if not isinstance(v, str) or len(v.strip()) < 2:
                continue
            for form in _forms(v):
                for m in _pattern(form).finditer(q):
                    candidates.append((m.start(), m.end(), fname, v))
    # longest match wins; drop matches overlapping an accepted longer one
    candidates.sort(key=lambda c: (-(c[1] - c[0]), c[0]))
    taken: list[tuple[int, int]] = []
    terms = QueryTerms()
    for s, e, fname, v in candidates:
        if any(s < te and ts < e for ts, te in taken):
            # same span, same length, another field: keep both (genuinely ambiguous)
            if not any((s, e) == (ts, te) for ts, te in taken):
                continue
        taken.append((s, e))
        terms.values.setdefault(fname, set()).add(v)
    terms.mentioned = mentioned_fields(question, list(arr.fields))
    return terms


def matches(record: dict, flt: dict[str, set]) -> bool:
    for f, vals in flt.items():
        rv = record.get(f)
        if not any(_eq(rv, v) for v in vals):
            return False
    return True


def _eq(a, b) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    return a == b
