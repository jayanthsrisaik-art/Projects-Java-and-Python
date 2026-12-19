"""An idealised careful reader used to score compaction offline.

Given compacted text and a structured *probe* (the gold intent behind a question),
it answers the way a careful agent would: it uses toolslim's aggregates when they
cover the question, computes from visible records only when it has reason to believe
it sees all of them, and abstains (returns ``None``) when the text says data is missing.
It is deliberately not clever: it measures what information survived compaction,
not language understanding. ``NOT_FOUND`` is returned when a looked-up id is absent
from a result that looks complete; it is graded as a wrong answer.

Probe kinds: ``lookup`` (id, field), ``count`` (filter), ``sum`` (field, filter),
``argmax`` (field, filter). ``filter`` maps field -> value (conjunction).
"""

from __future__ import annotations

import json
from typing import Any

from .compact import OMITTED_SUFFIX, TRUNC_MARKER
from .records import is_number

NOT_FOUND = "NOT_FOUND"


def _norm(v: Any) -> Any:
    return v.lower() if isinstance(v, str) else v


def _match(rec: dict, flt: dict) -> bool:
    return all(_norm(rec.get(f)) == _norm(v) for f, v in flt.items())


def _tolerant_records(text: str, id_field: str) -> list[dict]:
    dec = json.JSONDecoder()
    out, i = [], 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return out
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict) and id_field in obj:
            out.append(obj)
            i = end
        else:
            i += 1


def _find(obj: Any, id_field: str, omitted: list) -> tuple[str, Any] | None:
    """Locate a toolslim envelope or a plain list of records containing ``id_field``."""
    if isinstance(obj, dict):
        if "_toolslim" in obj and obj["_toolslim"].get("id_field") == id_field:
            return ("envelope", obj)
        if any(k.endswith(OMITTED_SUFFIX) and v for k, v in obj.items()):
            omitted.append(True)
        for v in obj.values():
            hit = _find(v, id_field, omitted)
            if hit:
                return hit
    elif isinstance(obj, list):
        if any(isinstance(x, dict) and id_field in x for x in obj):
            if any(isinstance(x, str) and "omitted" in x for x in obj):
                omitted.append(True)
            return ("list", obj)
        for v in obj:
            hit = _find(v, id_field, omitted)
            if hit:
                return hit
    return None


def _compute(records: list[dict], probe: dict) -> Any:
    kind, flt, idf = probe["kind"], probe.get("filter", {}), probe["id_field"]
    if kind == "lookup":
        for r in records:
            if r.get(idf) == probe["id"]:
                return r.get(probe["field"]) if probe["field"] in r else None
        return NOT_FOUND
    rs = [r for r in records if _match(r, flt)]
    f = probe.get("field")
    if kind == "count":
        return len(rs)
    vals = [(r[f], r.get(idf)) for r in rs if is_number(r.get(f))]
    if kind == "sum":
        if any(f not in r for r in rs):
            return None  # field projected away
        s = sum(v for v, _ in vals)
        return round(s, 2) if isinstance(s, float) else s
    if kind == "argmax":
        if not vals or any(f not in r for r in rs):
            return None
        return max(vals, key=lambda t: t[0])[1]
    raise ValueError(kind)


def _from_envelope(env: dict, probe: dict) -> Any:
    meta = env["_toolslim"]
    items = [x for x in env.get("items", []) if isinstance(x, dict)]
    complete = meta.get("shown") == meta.get("total")
    kind, flt, f = probe["kind"], probe.get("filter", {}), probe.get("field")
    if kind == "lookup":
        got = _compute(items, probe)
        if got == NOT_FOUND and not complete:
            return None
        return got
    m = env.get("match")
    if m:
        mflt = {k: v for k, v in m.get("filter", {}).items()}
        same = set(mflt) == set(flt) and all(
            len(mflt[k]) == 1 and _norm(mflt[k][0]) == _norm(flt[k]) for k in flt
        )
        if same:
            if kind == "count" and "total" in m:
                return m["total"]
            if kind == "sum" and f in m.get("sum", {}):
                return m["sum"][f]
            if kind == "argmax" and f in m.get("max", {}):
                return m["max"][f]["id"]
            if m.get("shown") == m.get("total"):
                return _compute(items, probe)
    stats = env.get("stats", {})
    if not flt and stats:
        if kind == "count":
            return stats.get("count")
        if kind == "sum" and f in stats.get("sum", {}):
            return stats["sum"][f]
        if kind == "argmax" and f in stats.get("max", {}):
            return stats["max"][f]["id"]
    by = env.get("by", {})
    if len(flt) == 1:
        (cf, cv), = flt.items()
        if cf in by:
            groups = {_norm(k): v for k, v in by[cf].items()}
            g = groups.get(_norm(cv))
            if g is None and kind in ("count", "sum"):
                return 0  # the grouping lists every value present
            if g is not None:
                if kind == "count":
                    return g["n"]
                if kind == "sum" and f in g:
                    return g[f]
    if complete:
        return _compute(items, probe)
    return None


def answer(text: str, probe: dict) -> Any:
    """Answer ``probe`` from compacted ``text``; ``None`` means abstain."""
    idf = probe["id_field"]
    truncated = text.endswith(TRUNC_MARKER)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        obj = None
    if obj is None:
        records = _tolerant_records(text, idf)
        got = _compute(records, probe)
        # visibly broken / truncated output: only trust a direct hit
        if probe["kind"] == "lookup" and got not in (NOT_FOUND, None):
            return got
        return None
    omitted: list = []
    hit = _find(obj, idf, omitted)
    if hit is None:
        return None
    kind, node = hit
    if kind == "envelope":
        return _from_envelope(node, probe)
    records = [x for x in node if isinstance(x, dict)]
    complete = not omitted and not truncated
    got = _compute(records, probe)
    if not complete and (got == NOT_FOUND or probe["kind"] != "lookup"):
        return None
    return got


def grade(got: Any, gold: Any) -> str:
    if got is None:
        return "abstain"
    if is_number(got) and is_number(gold):
        return "correct" if abs(got - gold) <= 0.011 else "wrong"
    return "correct" if got == gold else "wrong"
