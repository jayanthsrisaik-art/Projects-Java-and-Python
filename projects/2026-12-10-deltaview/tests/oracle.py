"""Pure-Python reference implementation of the view semantics (independent of SQL)."""
from __future__ import annotations

from typing import Any

from deltaview.spec import Spec, View


def _pred(op: str, x: Any, val: Any) -> bool:
    # SQL three-valued logic: any comparison with NULL is unknown -> row filtered out
    if op == "is_null":
        return x is None
    if op == "not_null":
        return x is not None
    if x is None:
        return False
    if op == "in":
        return x in val
    if op == "not_in":
        return x not in val
    return {"=": x == val, "!=": x != val, "<": x < val, "<=": x <= val, ">": x > val, ">=": x >= val}[op]


def evaluate(spec: Spec, v: View, tables: dict[str, dict[tuple, dict]]) -> dict[tuple, dict]:
    """tables: name -> {key tuple: row}. Returns {group tuple: {output: value}}."""
    groups: dict[tuple, list[dict]] = {}
    dim_index = tables[v.join.table] if v.join else None
    for row in tables[v.fact].values():
        ctx = {v.fact: row}
        if v.join:
            dkey = tuple(row[fc] for fc, _ in sorted(v.join.on, key=lambda p: spec.tables[v.join.table].key.index(p[1])))
            drow = None if any(k is None for k in dkey) else dim_index.get(dkey)
            if drow is None:
                if v.join.kind == "inner":
                    continue
                drow = {c: None for c in spec.tables[v.join.table].columns}
            ctx[v.join.table] = drow
        if not all(_pred(p.op, ctx[p.col.table][p.col.column], p.value) for p in v.where):
            continue
        g = tuple(ctx[gc.col.table][gc.col.column] for gc in v.group_by)
        groups.setdefault(g, []).append(ctx)
    out: dict[tuple, dict] = {}
    for g, ctxs in groups.items():
        res = {}
        for a in v.aggregates:
            if a.arg is None:
                res[a.name] = len(ctxs)
                continue
            vals = [c[a.arg.table][a.arg.column] for c in ctxs]
            nn = [x for x in vals if x is not None]
            res[a.name] = {
                "count": lambda: len(nn),
                "sum": lambda: sum(nn) if nn else None,
                "avg": lambda: (sum(nn) / len(nn)) if nn else None,
                "min": lambda: min(nn) if nn else None,
                "max": lambda: max(nn) if nn else None,
                "count_distinct": lambda: len(set(nn)),
            }[a.func]()
        out[g] = res
    return out
