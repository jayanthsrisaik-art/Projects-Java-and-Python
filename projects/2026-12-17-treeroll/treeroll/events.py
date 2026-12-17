"""Hierarchy change events and facts: CSV I/O and basic row validation.

hierarchy_events.csv: node_id, parent_id, valid_from, action
  action = set     node becomes active (or moves) under parent_id from valid_from on;
                   an empty parent_id makes it a root
  action = retire  node stops being active from valid_from on (parent_id must be empty)
facts.csv: node_id, date, amount_cents   (integer cents: rollups must add up exactly)

Dates are ISO YYYY-MM-DD, effective from the start of the day. Intervals are [from, to).
"""

from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass
from pathlib import Path

OPEN_END = "9999-12-31"


class InputError(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    node: str
    parent: str | None
    valid_from: str
    action: str
    line: int = 0


@dataclass(frozen=True)
class Fact:
    node: str
    date: str
    amount_cents: int
    line: int = 0


def _check_date(value: str, where: str) -> str:
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        raise InputError(f"{where}: bad date {value!r}") from None


def read_events(path: str | Path) -> list[Event]:
    out = []
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        need = {"node_id", "parent_id", "valid_from", "action"}
        if not need <= set(reader.fieldnames or []):
            raise InputError(f"{path}: need columns {sorted(need)}")
        for i, row in enumerate(reader, start=2):
            where = f"{Path(path).name}:{i}"
            node = (row["node_id"] or "").strip()
            parent = (row["parent_id"] or "").strip() or None
            action = (row["action"] or "").strip().lower()
            if not node:
                raise InputError(f"{where}: empty node_id")
            if action not in ("set", "retire"):
                raise InputError(f"{where}: action must be set or retire, got {action!r}")
            if action == "retire" and parent:
                raise InputError(f"{where}: retire events must not name a parent")
            if parent == node:
                raise InputError(f"{where}: node {node} cannot be its own parent")
            out.append(Event(node, parent, _check_date(row["valid_from"].strip(), where),
                             action, i))
    return out


def write_events(path: str | Path, events: list[Event]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["node_id", "parent_id", "valid_from", "action"])
        for e in events:
            w.writerow([e.node, e.parent or "", e.valid_from, e.action])


def read_facts(path: str | Path) -> list[Fact]:
    out = []
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        need = {"node_id", "date", "amount_cents"}
        if not need <= set(reader.fieldnames or []):
            raise InputError(f"{path}: need columns {sorted(need)}")
        for i, row in enumerate(reader, start=2):
            where = f"{Path(path).name}:{i}"
            try:
                amount = int(row["amount_cents"])
            except ValueError:
                raise InputError(f"{where}: amount_cents must be an integer") from None
            out.append(Fact(row["node_id"].strip(), _check_date(row["date"].strip(), where),
                            amount, i))
    return out


def write_facts(path: str | Path, facts: list[Fact]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["node_id", "date", "amount_cents"])
        for f in facts:
            w.writerow([f.node, f.date, f.amount_cents])
