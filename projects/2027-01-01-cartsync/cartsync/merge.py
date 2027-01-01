"""Pure merge logic: hybrid logical clocks, operation validation and materialisation.

The list state is a pure function of the *set* of operations: the same ops in any
order, with any duplicates, give the same list. The TypeScript client
(web/src/core.ts) implements the same rules and both are checked against
samples/vectors.json.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

PT_WIDTH = 15
COUNTER_WIDTH = 5
MAX_COUNTER = 10**COUNTER_WIDTH - 1
NODE_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
ID_RE = re.compile(r"^[A-Za-z0-9_]{1,32}:[0-9]{1,12}$")
HLC_RE = re.compile(r"^([0-9]{15})-([0-9]{5})-([A-Za-z0-9_]{1,32})$")
SET_FIELDS = {"name", "note", "checked", "deleted"}
# Fields whose edit, if newer than a delete, brings the item back ("update wins").
REVIVING_FIELDS = {"name", "note"}
MAX_NAME = 200
MAX_NOTE = 500
MAX_DELTA = 99


class OpError(ValueError):
    """An operation that can never be accepted (the client should drop it)."""


# --------------------------------------------------------------------- HLC
def format_hlc(pt: int, counter: int, node: str) -> str:
    return f"{pt:0{PT_WIDTH}d}-{counter:0{COUNTER_WIDTH}d}-{node}"


def parse_hlc(s: str) -> tuple[int, int, str]:
    m = HLC_RE.match(s) if isinstance(s, str) else None
    if not m:
        raise OpError(f"bad hlc {s!r}")
    return int(m.group(1)), int(m.group(2)), m.group(3)


def hlc_key(s: str) -> tuple[int, int, str]:
    """Total order on timestamps: physical time, then counter, then node id."""
    return parse_hlc(s)


class HLC:
    """Hybrid logical clock (Kulkarni et al. 2014).

    `now()` stamps a local event, `observe()` folds in a remote timestamp so that
    anything stamped afterwards sorts after everything this node has seen.
    `offset_ms` is a correction added to the local wall clock (learned from the
    server's clock during sync).
    """

    def __init__(self, node: str, clock, offset_ms: int = 0):
        if not NODE_RE.match(node):
            raise ValueError(f"bad node id {node!r}")
        self.node = node
        self.clock = clock  # () -> int milliseconds
        self.offset_ms = offset_ms
        self.pt = 0
        self.c = 0

    def _phys(self) -> int:
        return int(self.clock()) + self.offset_ms

    def now(self) -> str:
        p = self._phys()
        if p > self.pt:
            self.pt, self.c = p, 0
        else:
            self.c += 1
            if self.c > MAX_COUNTER:  # counter exhausted: borrow the next millisecond
                self.pt, self.c = self.pt + 1, 0
        return format_hlc(self.pt, self.c, self.node)

    def observe(self, stamp: str) -> None:
        rpt, rc, _ = parse_hlc(stamp)
        p = self._phys()
        new_pt = max(self.pt, rpt, p)
        if new_pt == self.pt and new_pt == rpt:
            self.c = max(self.c, rc)
        elif new_pt == rpt:
            self.c = rc
        elif new_pt != self.pt:
            self.c = 0
        self.pt = new_pt


# -------------------------------------------------------------- validation
def validate_op(op: Any) -> dict:
    """Return a normalised copy of `op` or raise OpError."""
    if not isinstance(op, dict):
        raise OpError("op must be an object")
    kind = op.get("kind")
    for key in ("id", "item"):
        v = op.get(key)
        if not isinstance(v, str) or not ID_RE.match(v):
            raise OpError(f"bad {key} {v!r}")
    parse_hlc(op.get("hlc"))
    if op["id"].split(":")[0] != op["hlc"].split("-")[2]:
        raise OpError("op id prefix must match the hlc node")
    out = {"id": op["id"], "item": op["item"], "kind": kind, "hlc": op["hlc"]}
    if kind == "set":
        field, value = op.get("field"), op.get("value")
        if field not in SET_FIELDS:
            raise OpError(f"bad field {field!r}")
        if field == "name":
            if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME:
                raise OpError("name must be 1-200 characters")
            value = value.strip()
        elif field == "note":
            if not isinstance(value, str) or len(value) > MAX_NOTE:
                raise OpError("note must be at most 500 characters")
        elif not isinstance(value, bool):
            raise OpError(f"{field} must be true or false")
        out["field"], out["value"] = field, value
    elif kind == "add":
        delta = op.get("delta")
        if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0 or abs(delta) > MAX_DELTA:
            raise OpError("delta must be a non-zero integer in [-99, 99]")
        out["delta"] = delta
    else:
        raise OpError(f"bad kind {kind!r}")
    extra = set(op) - set(out)
    if extra:
        raise OpError(f"unknown keys {sorted(extra)}")
    return out


def canonical(op: dict) -> str:
    return json.dumps(op, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------- materialise
@dataclass
class _Item:
    first: tuple
    regs: dict  # field -> (hlc_key, value)
    qty: int = 0
    revive: tuple | None = None


def materialize(ops: Iterable[dict]) -> list[dict]:
    """Fold a set of (already validated) ops into the visible list.

    * set ops: last-writer-wins register per (item, field), ordered by HLC.
    * add ops: quantity is the sum of all deltas (concurrent +1s add up), shown
      clamped at 0.
    * deleted: an LWW register too, but a name/note/quantity edit stamped after
      the delete brings the item back (update wins); ticking it off does not.
    * an item is visible once its name is known.
    Duplicates (same id) count once; if two different ops share an id, the one
    with the smaller canonical JSON is kept so the result stays order-free.
    """
    unique: dict[str, dict] = {}
    for op in ops:
        prev = unique.get(op["id"])
        if prev is None or canonical(op) < canonical(prev):
            unique[op["id"]] = op
    items: dict[str, _Item] = {}
    for op in unique.values():
        k = hlc_key(op["hlc"])
        it = items.get(op["item"])
        if it is None:
            it = items[op["item"]] = _Item(first=k, regs={})
        elif k < it.first:
            it.first = k
        if op["kind"] == "add":
            it.qty += op["delta"]
            reviving = True
        else:
            f = op["field"]
            cur = it.regs.get(f)
            if cur is None or k > cur[0]:
                it.regs[f] = (k, op["value"])
            reviving = f in REVIVING_FIELDS
        if reviving and (it.revive is None or k > it.revive):
            it.revive = k
    out = []
    for item_id, it in sorted(items.items(), key=lambda kv: (kv[1].first, kv[0])):
        if "name" not in it.regs:
            continue
        deleted = it.regs.get("deleted")
        if deleted and deleted[1] and not (it.revive and it.revive > deleted[0]):
            continue
        out.append(
            {
                "id": item_id,
                "name": it.regs["name"][1],
                "note": it.regs.get("note", (None, ""))[1],
                "qty": max(0, it.qty),
                "checked": bool(it.regs.get("checked", (None, False))[1]),
            }
        )
    return out
