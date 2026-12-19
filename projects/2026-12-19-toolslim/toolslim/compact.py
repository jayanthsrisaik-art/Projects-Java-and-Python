"""Compaction strategies. Each takes (tool_result, question, budget) and returns text.

``slim`` is toolslim itself; ``truncate``, ``head`` and ``head_noted`` are the
baselines agents commonly use; ``full`` ignores the budget (reader ceiling).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any, Callable

from .query import QueryTerms, extract_terms, matches
from .records import RecordArray, get_path, is_number, record_arrays
from .tokens import count_tokens, dumps

TRUNC_MARKER = "…[truncated]"
OMITTED_SUFFIX = "__omitted"
LONG_STRING = 200  # strings outside record arrays longer than this are shortened


# --------------------------------------------------------------------------- baselines
def full(obj: Any, question: str = "", budget: int | None = None) -> str:
    return dumps(obj)


def truncate(obj: Any, question: str, budget: int) -> str:
    """Cut the serialised JSON and append a marker (the usual 'output truncated')."""
    return truncate_text(dumps(obj), budget)


def truncate_text(text: str, budget: int) -> str:
    """Longest prefix of ``text`` that fits ``budget`` together with the marker."""
    if count_tokens(text) <= budget:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if count_tokens(text[:mid] + TRUNC_MARKER) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + TRUNC_MARKER


def _set_path(root: Any, path: tuple, value: Any) -> Any:
    if not path:
        return value
    get_path(root, path[:-1])[path[-1]] = value
    return root


def _head(obj: Any, budget: int, noted: bool) -> str:
    text = dumps(obj)
    if count_tokens(text) <= budget:
        return text
    arrays = record_arrays(obj)
    if not arrays:
        return truncate(obj, "", budget)

    def build(frac: float) -> str:
        out = copy.deepcopy(obj)
        for arr in arrays:
            original = get_path(obj, arr.path)
            k = int(math.floor(frac * len(original)))
            kept = list(original[:k])
            omitted = len(original) - k
            if noted and omitted:
                if arr.path and isinstance(get_path(out, arr.path[:-1]), dict):
                    _set_path(out, arr.path, kept)
                    get_path(out, arr.path[:-1])[str(arr.path[-1]) + OMITTED_SUFFIX] = omitted
                    continue
                kept.append(f"... {omitted} more items omitted")
            out = _set_path(out, arr.path, kept)
        return dumps(out)

    lo, hi = 0.0, 1.0
    best = build(0.0)
    if count_tokens(best) > budget:
        return truncate(obj, "", budget)
    for _ in range(30):
        mid = (lo + hi) / 2
        cand = build(mid)
        if count_tokens(cand) <= budget:
            best, lo = cand, mid
        else:
            hi = mid
    return best


def head(obj: Any, question: str, budget: int) -> str:
    """Keep the first k records of each array that fit. Valid JSON, silent about the rest."""
    return _head(obj, budget, noted=False)


def head_noted(obj: Any, question: str, budget: int) -> str:
    """Like ``head`` but records how many items were omitted next to the array."""
    return _head(obj, budget, noted=True)


# --------------------------------------------------------------------------- toolslim
@dataclass
class _Section:
    priority: int
    arr_idx: int
    kind: str
    payload: Any = None
    items: list = field(default_factory=list)  # for item sections: [(record, tokens)]


def _r(x: float) -> float | int:
    return round(x, 2) if isinstance(x, float) else x


def _aggregates(records: list[dict], numeric: list[str], id_field: str | None) -> dict:
    out: dict[str, dict] = {"sum": {}, "max": {}, "min": {}}
    for f in numeric:
        vals = [(r[f], r.get(id_field)) for r in records if is_number(r.get(f))]
        if not vals:
            continue
        out["sum"][f] = _r(float(sum(v for v, _ in vals))) if any(isinstance(v, float) for v, _ in vals) else sum(v for v, _ in vals)
        mx = max(vals, key=lambda t: t[0])
        mn = min(vals, key=lambda t: t[0])
        out["max"][f] = {"value": _r(mx[0]), "id": mx[1]}
        out["min"][f] = {"value": _r(mn[0]), "id": mn[1]}
    return {k: v for k, v in out.items() if v}


def _shorten_strings(obj: Any, limit: int = LONG_STRING) -> Any:
    if isinstance(obj, str) and len(obj) > limit:
        return obj[:limit] + f"…(+{len(obj) - limit} chars)"
    if isinstance(obj, list):
        return [_shorten_strings(x, limit) for x in obj]
    if isinstance(obj, dict):
        return {k: _shorten_strings(v, limit) for k, v in obj.items()}
    return obj


@dataclass
class SlimReport:
    tokens: int
    arrays: list[dict]


def slim(
    obj: Any,
    question: str,
    budget: int,
    *,
    use_match: bool = True,
    use_stats: bool = True,
    use_projection: bool = True,
    report: list | None = None,
) -> str:
    """Compact ``obj`` to at most ``budget`` tokens, keeping what ``question`` needs.

    Every record array is replaced by an envelope::

        {"_toolslim": {"total", "shown", "omitted", "id_field"},
         "match": {"filter", "total", "shown", "sum", "max", "min"},   # records the question names
         "stats": {"count", "sum", "max", "min"},                        # over all records
         "by": {category: {value: {"n", <numeric sums>}}},
         "items": [...]}                                                 # pinned, matched, then others

    Aggregates are computed over *all* records before anything is dropped, so totals
    stay exact however few items fit.
    """
    text = dumps(obj)
    if count_tokens(text) <= budget:
        return text
    arrays = record_arrays(obj)
    if not arrays:
        short = dumps(_shorten_strings(obj))
        return short if count_tokens(short) <= budget else truncate(_shorten_strings(obj), "", budget)

    sections: list[_Section] = []
    envelopes: list[dict] = []
    arr_meta: list[dict] = []
    for i, arr in enumerate(sorted(arrays, key=lambda a: -len(a.records))):
        terms = extract_terms(question, arr) if use_match else QueryTerms()
        numeric = arr.of_kind("numeric")
        cats = arr.of_kind("category")
        idf = arr.id_field
        n = len(arr.records)
        env: dict = {"_toolslim": {"total": n, "shown": 0, "omitted": n, "id_field": idf}}
        envelopes.append(env)
        meta = {"path": list(arr.path), "total": n, "filter": {}, "pinned": 0, "matched": 0}
        arr_meta.append(meta)

        # which fields to keep on non-pinned items
        keep = []
        for name, prof in arr.fields.items():
            if not use_projection or prof.kind in ("id", "category", "label", "numeric") or name in terms.mentioned:
                keep.append(name)

        def project(r: dict, keep=keep) -> dict:
            return _shorten_strings({k: r[k] for k in keep if k in r})

        pinned_ids = terms.values.get(idf, set()) if idf else set()
        pinned = [r for r in arr.records if idf and r.get(idf) in pinned_ids]
        flt = terms.filter_for(exclude=idf)
        matched = [r for r in arr.records if matches(r, flt)] if flt else []
        meta.update(pinned=len(pinned), matched=len(matched), filter={k: sorted(map(str, v)) for k, v in flt.items()})

        if flt:
            mblock: dict = {"filter": {k: sorted(v, key=str) for k, v in flt.items()}, "total": len(matched), "shown": 0}
            if use_stats:
                mblock.update(_aggregates(matched, numeric, idf))
            sections.append(_Section(1, i, "match", mblock))
        if pinned:
            pinned_items = [_shorten_strings(r, 1000) for r in pinned]
            sections.append(_Section(2, i, "pinned", items=[(r, count_tokens(dumps(r)) + 1) for r in pinned_items]))
        if use_stats:
            stats = {"count": n, **_aggregates(arr.records, numeric, idf)}
            sections.append(_Section(3, i, "stats", stats))
            if cats:
                by_n = {c: {} for c in cats}
                by_sum = {c: {} for c in cats}
                for c in cats:
                    groups: dict = {}
                    for r in arr.records:
                        groups.setdefault(r.get(c), []).append(r)
                    for v, rs in groups.items():
                        if v is None:
                            continue
                        by_n[c][str(v)] = {"n": len(rs)}
                        by_sum[c][str(v)] = {
                            f: _r(float(sum(r[f] for r in rs if is_number(r.get(f)))))
                            if any(isinstance(r.get(f), float) for r in rs)
                            else sum(r[f] for r in rs if is_number(r.get(f)))
                            for f in numeric
                        }
                sections.append(_Section(4, i, "by", by_n))
                sections.append(_Section(6, i, "by_sum", by_sum))
        pinned_set = {id(r) for r in pinned}
        rest_matched = [r for r in matched if id(r) not in pinned_set]
        if rest_matched:
            sections.append(_Section(5, i, "matched", items=[(project(r), count_tokens(dumps(project(r))) + 1) for r in rest_matched]))
        matched_set = pinned_set | {id(r) for r in matched}
        others = [r for r in arr.records if id(r) not in matched_set]
        if terms.values:
            # partial matches (e.g. right customer, wrong status) before unrelated records
            def score(r):
                return sum(1 for f, vals in terms.values.items() if matches(r, {f: vals}))

            others = sorted(others, key=lambda r: -score(r))  # stable: original order within ties
        if others:
            sections.append(_Section(7, i, "others", items=[(project(r), count_tokens(dumps(project(r))) + 1) for r in others]))

    # skeleton: non-array content (long strings shortened) with envelopes in place
    skeleton = _shorten_strings(copy.deepcopy(obj))
    arrays_sorted = sorted(arrays, key=lambda a: -len(a.records))
    for arr, env in zip(arrays_sorted, envelopes):
        skeleton = _set_path(skeleton, arr.path, env)

    def render() -> str:
        return dumps(skeleton)

    used = count_tokens(render())
    if used > budget:
        return truncate(skeleton, "", budget)

    sections.sort(key=lambda s: (s.priority, s.arr_idx))
    item_lists: list[list[dict]] = [[] for _ in envelopes]
    for s in sections:
        env = envelopes[s.arr_idx]
        if s.kind in ("pinned", "matched", "others"):
            if "items" not in env:
                env["items"] = []
                new_used = count_tokens(render())
                if new_used > budget:
                    del env["items"]
                    continue
                used = new_used
            for rec, tok in s.items:
                if used + tok > budget:
                    break
                env["items"].append(rec)
                item_lists[s.arr_idx].append(rec)
                used += tok
            continue
        if s.kind == "by_sum":
            by = env.get("by")
            if by is None:
                continue
            trial = copy.deepcopy(by)
            for c, vals in s.payload.items():
                for v, sums in vals.items():
                    trial[c][v].update(sums)
            old = env["by"]
            env["by"] = trial
            new_used = count_tokens(render())
            if new_used > budget:
                env["by"] = old
            else:
                used = new_used
            continue
        env[s.kind] = s.payload
        # keep a stable key order: _toolslim, match, stats, by, items
        order = ["_toolslim", "match", "stats", "by", "items"]
        reordered = {k: env[k] for k in order if k in env}
        env.clear()
        env.update(reordered)
        new_used = count_tokens(render())
        if new_used > budget:
            del env[s.kind]
        else:
            used = new_used

    # fill in counts, then make sure the final text is within budget
    def finalize() -> None:
        for env, meta, arr_items in zip(envelopes, arr_meta, item_lists):
            items = env.get("items", [])
            env["_toolslim"]["shown"] = len(items)
            env["_toolslim"]["omitted"] = env["_toolslim"]["total"] - len(items)
            if "match" in env:
                mf = env["match"]["filter"]
                env["match"]["shown"] = sum(1 for r in items if matches(r, {k: set(v) for k, v in mf.items()}))

    finalize()
    out = render()
    while count_tokens(out) > budget:
        # drop the last item of the array with most items, then whole sections by
        # ascending priority; the bare envelope was checked to fit above
        target = max(envelopes, key=lambda e: len(e.get("items", [])))
        if target.get("items"):
            target["items"].pop()
        else:
            for key in ("items", "by", "stats", "match"):
                env = next((e for e in envelopes if key in e), None)
                if env is not None:
                    del env[key]
                    break
            else:
                return truncate(skeleton, "", budget)
        finalize()
        out = render()
    if report is not None:
        for env, meta in zip(envelopes, arr_meta):
            meta["shown"] = env["_toolslim"]["shown"]
            meta["sections"] = [k for k in env if k != "_toolslim"]
        report.extend(arr_meta)
    return out


def slim_no_match(obj, question, budget):
    return slim(obj, question, budget, use_match=False)


def slim_no_stats(obj, question, budget):
    return slim(obj, question, budget, use_stats=False)


def slim_no_projection(obj, question, budget):
    return slim(obj, question, budget, use_projection=False)


STRATEGIES: dict[str, Callable[[Any, str, int], str]] = {
    "full": full,
    "truncate": truncate,
    "head": head,
    "head_noted": head_noted,
    "toolslim": slim,
    "toolslim-no-match": slim_no_match,
    "toolslim-no-stats": slim_no_stats,
    "toolslim-no-projection": slim_no_projection,
}
