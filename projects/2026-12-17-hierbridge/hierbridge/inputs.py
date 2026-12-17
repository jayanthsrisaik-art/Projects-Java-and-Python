"""Parse and validate the two input files: hierarchy changes and postings.

Row-level problems (bad dates, unknown status, self-parenting, malformed
amounts, conflicting duplicates) are rejected here with line numbers.
Problems that depend on the state of the hierarchy on a given date
(unknown parent, cycles, closing a node that still has children) are
detected later by :mod:`hierbridge.timeline`.
"""
from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

CHANGE_COLUMNS = (
    "change_id", "node_id", "parent_id", "name", "status",
    "merged_into", "effective_date", "recorded_date",
)
POSTING_COLUMNS = ("posting_id", "node_id", "posting_date", "amount")


@dataclass(frozen=True)
class Change:
    change_id: str
    node_id: str
    parent_id: str | None  # None = root (only meaningful for status=active)
    name: str              # "" = keep existing name
    status: str            # "active" | "closed"
    merged_into: str | None
    effective_date: str    # ISO date, change applies from this day (inclusive)
    recorded_date: str     # ISO date the change was recorded / arrived
    line_no: int

    def content(self) -> tuple:
        """Everything that determines the effect of the change."""
        return (self.node_id, self.parent_id, self.name, self.status,
                self.merged_into, self.effective_date)


@dataclass(frozen=True)
class Posting:
    posting_id: str
    node_id: str
    posting_date: str
    amount_cents: int
    line_no: int

    def content(self) -> tuple:
        return (self.node_id, self.posting_date, self.amount_cents)


@dataclass(frozen=True)
class Reject:
    source: str      # "changes" | "postings"
    row_ref: str     # change_id / posting_id
    line_no: int
    reason: str
    detail: str = ""


def _iso_date(value: str) -> str | None:
    try:
        return dt.date.fromisoformat(value.strip()).isoformat() if len(value.strip()) == 10 else None
    except ValueError:
        return None


def _read_rows(path: Path, expected: tuple[str, ...]):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in expected if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        for idx, row in enumerate(reader, start=2):  # line 1 is the header
            yield idx, {k: (row.get(k) or "").strip() for k in expected}


def parse_changes(rows) -> tuple[list[Change], list[Reject]]:
    """Validate change rows. ``rows`` yields (line_no, dict)."""
    accepted: list[Change] = []
    rejects: list[Reject] = []
    seen_ids: set[str] = set()
    for line_no, r in rows:
        ref = r["change_id"] or f"line{line_no}"

        def bad(reason: str, detail: str = "") -> None:
            rejects.append(Reject("changes", ref, line_no, reason, detail))

        if not r["change_id"]:
            bad("missing_change_id"); continue
        if r["change_id"] in seen_ids:
            bad("duplicate_change_id"); continue
        seen_ids.add(r["change_id"])
        if not r["node_id"]:
            bad("missing_node_id"); continue
        status = r["status"].lower()
        if status not in ("active", "closed"):
            bad("bad_status", r["status"]); continue
        eff = _iso_date(r["effective_date"])
        if eff is None:
            bad("bad_effective_date", r["effective_date"]); continue
        rec = _iso_date(r["recorded_date"]) if r["recorded_date"] else eff
        if rec is None:
            bad("bad_recorded_date", r["recorded_date"]); continue
        parent = r["parent_id"] or None
        merged = r["merged_into"] or None
        if status == "active":
            if parent == r["node_id"]:
                bad("self_parent"); continue
            if merged:
                bad("merge_on_active_row", merged); continue
        else:
            if parent:
                bad("parent_on_closed_row", parent); continue
            if merged == r["node_id"]:
                bad("self_merge"); continue
        accepted.append(Change(r["change_id"], r["node_id"], parent, r["name"],
                               status, merged, eff, rec, line_no))

    # Several rows for the same node and effective date: identical content is
    # a harmless duplicate; different content is a correction and the row
    # recorded last wins. If the latest recorded date is shared by rows with
    # different content we cannot tell which is right -> reject them all.
    groups: dict[tuple[str, str], list[Change]] = {}
    for c in accepted:
        groups.setdefault((c.node_id, c.effective_date), []).append(c)
    result: list[Change] = []
    for key in sorted(groups):
        rows_ = sorted(groups[key], key=lambda c: (c.recorded_date, c.line_no))
        if len(rows_) == 1:
            result.append(rows_[0]); continue
        latest = rows_[-1].recorded_date
        top = [c for c in rows_ if c.recorded_date == latest]
        if len({c.content() for c in top}) > 1:
            for c in rows_:
                rejects.append(Reject("changes", c.change_id, c.line_no, "conflicting_duplicate",
                                      f"{key[0]}@{key[1]} has different rows recorded on {latest}"))
            continue
        winner = top[0]
        result.append(winner)
        for c in rows_:
            if c is winner:
                continue
            reason = "duplicate" if c.content() == winner.content() else "superseded_by_later_record"
            rejects.append(Reject("changes", c.change_id, c.line_no, reason,
                                  f"kept {winner.change_id}"))
    return result, rejects


def parse_postings(rows) -> tuple[list[Posting], list[Reject]]:
    accepted: dict[str, Posting] = {}
    rejects: list[Reject] = []
    conflicted: set[str] = set()
    for line_no, r in rows:
        ref = r["posting_id"] or f"line{line_no}"

        def bad(reason: str, detail: str = "") -> None:
            rejects.append(Reject("postings", ref, line_no, reason, detail))

        if not r["posting_id"]:
            bad("missing_posting_id"); continue
        if not r["node_id"]:
            bad("missing_node_id"); continue
        d = _iso_date(r["posting_date"])
        if d is None:
            bad("bad_posting_date", r["posting_date"]); continue
        try:
            amount = Decimal(r["amount"])
        except InvalidOperation:
            bad("bad_amount", r["amount"]); continue
        if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
            bad("bad_amount", r["amount"]); continue
        p = Posting(r["posting_id"], r["node_id"], d, int(amount * 100), line_no)
        prev = accepted.get(p.posting_id)
        if p.posting_id in conflicted:
            bad("conflicting_duplicate"); continue
        if prev is None:
            accepted[p.posting_id] = p
        elif prev.content() == p.content():
            bad("duplicate", f"same as line {prev.line_no}")
        else:
            conflicted.add(p.posting_id)
            del accepted[p.posting_id]
            rejects.append(Reject("postings", prev.posting_id, prev.line_no, "conflicting_duplicate"))
            bad("conflicting_duplicate")
    return list(accepted.values()), rejects


def load_changes(path: str | Path):
    return parse_changes(_read_rows(Path(path), CHANGE_COLUMNS))


def load_postings(path: str | Path):
    return parse_postings(_read_rows(Path(path), POSTING_COLUMNS))
