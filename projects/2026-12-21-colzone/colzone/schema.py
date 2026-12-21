"""Column types, CSV value parsing and output formatting."""

from __future__ import annotations

import datetime as _dt
import json
import math
from dataclasses import dataclass

TYPES = ("int", "float", "string", "date")
_EPOCH = _dt.date(1970, 1, 1)


class SchemaError(ValueError):
    pass


@dataclass(frozen=True)
class Column:
    name: str
    type: str


@dataclass(frozen=True)
class Schema:
    columns: tuple[Column, ...]

    def __post_init__(self) -> None:
        names = [c.name for c in self.columns]
        if not names:
            raise SchemaError("schema has no columns")
        if len(set(names)) != len(names):
            raise SchemaError("duplicate column names")
        for c in self.columns:
            if c.type not in TYPES:
                raise SchemaError(f"column {c.name!r}: unknown type {c.type!r} (use one of {TYPES})")
            if not c.name.isidentifier():
                raise SchemaError(f"column name {c.name!r} must be an identifier")

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.columns]

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise SchemaError(f"unknown column {name!r}")

    def index(self, name: str) -> int:
        return self.names.index(self.column(name).name)

    def to_json(self) -> dict:
        return {"columns": [{"name": c.name, "type": c.type} for c in self.columns]}

    @classmethod
    def from_json(cls, obj: dict) -> "Schema":
        try:
            return cls(tuple(Column(str(c["name"]), str(c["type"])) for c in obj["columns"]))
        except (KeyError, TypeError) as exc:
            raise SchemaError(f"malformed schema: {exc}") from exc

    @classmethod
    def load(cls, path: str) -> "Schema":
        with open(path, encoding="utf-8") as fh:
            return cls.from_json(json.load(fh))


def date_to_days(text: str) -> int:
    try:
        return (_dt.date.fromisoformat(text) - _EPOCH).days
    except ValueError as exc:
        raise ValueError(f"bad date {text!r} (want YYYY-MM-DD)") from exc


def days_to_date(days: int) -> str:
    return (_EPOCH + _dt.timedelta(days=days)).isoformat()


def parse_value(ctype: str, text: str):
    """Parse one CSV field. Empty field -> NULL (None) for every type."""
    if text == "":
        return None
    if ctype == "int":
        try:
            return int(text)
        except ValueError as exc:
            raise ValueError(f"bad int {text!r}") from exc
    if ctype == "float":
        try:
            v = float(text)
        except ValueError as exc:
            raise ValueError(f"bad float {text!r}") from exc
        if not math.isfinite(v):
            raise ValueError(f"non-finite float {text!r} is not supported")
        return v
    if ctype == "date":
        return date_to_days(text)
    return text


def format_value(ctype: str, value) -> str:
    if value is None:
        return ""
    if ctype == "date":
        return days_to_date(value)
    if ctype == "float":
        return repr(float(value))
    return str(value)


def to_python(ctype: str, value):
    """Typed value as exposed to callers (dates become ISO strings)."""
    if value is None or ctype != "date":
        return value
    return days_to_date(value)
