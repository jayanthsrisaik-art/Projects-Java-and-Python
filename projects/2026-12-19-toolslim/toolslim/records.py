"""Find arrays of records inside a JSON value and profile their fields."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CATEGORY_MAX = 12  # a string field with at most this many distinct values is a category
TEXT_AVG_LEN = 30  # longer strings on average are free text
TEXT_AVG_WORDS = 4
_ID_NAME = re.compile(r"(^|_)(id|key|uuid)$|^(host)?name$|^host$|^sku$|^slug$", re.I)

Path = tuple  # tuple of dict keys / list indexes from the root


@dataclass
class FieldProfile:
    name: str
    kind: str  # id | category | label | numeric | text | other
    distinct: int = 0


@dataclass
class RecordArray:
    path: Path
    records: list[dict]
    id_field: str | None
    fields: dict[str, FieldProfile] = field(default_factory=dict)

    def of_kind(self, *kinds: str) -> list[str]:
        return [f.name for f in self.fields.values() if f.kind in kinds]


def is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def find_record_arrays(obj: Any, path: Path = ()) -> list[Path]:
    """Paths of lists whose elements are (mostly) objects. Records are not searched inside."""
    out: list[Path] = []
    if isinstance(obj, list):
        if len(obj) >= 2 and sum(isinstance(x, dict) for x in obj) >= 0.8 * len(obj):
            out.append(path)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(find_record_arrays(v, path + (k,)))
    return out


def get_path(obj: Any, path: Path) -> Any:
    for p in path:
        obj = obj[p]
    return obj


def profile(records: list[dict]) -> tuple[str | None, dict[str, FieldProfile]]:
    keys: list[str] = []
    seen: set[str] = set()
    for r in records:
        for k in r:
            if k not in seen:
                seen.add(k)
                keys.append(k)
    n = len(records)
    fields: dict[str, FieldProfile] = {}
    unique_candidates: list[str] = []
    for k in keys:
        vals = [r[k] for r in records if r.get(k) is not None]
        if not vals:
            fields[k] = FieldProfile(k, "other")
            continue
        if all(is_number(v) for v in vals):
            distinct = len(set(vals))
            fields[k] = FieldProfile(k, "numeric", distinct)
            if distinct == len(vals) == n and all(isinstance(v, int) for v in vals) and _ID_NAME.search(k):
                unique_candidates.append(k)
            continue
        if all(isinstance(v, str) for v in vals):
            distinct = len(set(vals))
            avg_len = sum(map(len, vals)) / len(vals)
            avg_words = sum(len(v.split()) for v in vals) / len(vals)
            if avg_len > TEXT_AVG_LEN or avg_words >= TEXT_AVG_WORDS:
                kind = "text"
            elif distinct == len(vals) == n:
                kind = "label"
                unique_candidates.append(k)
            elif distinct <= CATEGORY_MAX:
                kind = "category"
            else:
                kind = "label"
            fields[k] = FieldProfile(k, kind, distinct)
            continue
        fields[k] = FieldProfile(k, "other")
    id_field = None
    named = [k for k in unique_candidates if _ID_NAME.search(k)]
    if named:
        id_field = named[0]
    elif unique_candidates:
        id_field = unique_candidates[0]
    if id_field is not None:
        fields[id_field].kind = "id"
    return id_field, fields


def record_arrays(obj: Any) -> list[RecordArray]:
    out = []
    for p in find_record_arrays(obj):
        recs = [r for r in get_path(obj, p) if isinstance(r, dict)]
        id_field, fields = profile(recs)
        out.append(RecordArray(p, recs, id_field, fields))
    return out
