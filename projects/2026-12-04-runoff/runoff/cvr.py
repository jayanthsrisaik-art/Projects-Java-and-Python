"""Cast-vote-record (CVR) CSV reader for paper ballots.

Format::

    ballot_id,rank1,rank2,rank3
    p-0001,Alder,,Birch          <- rank 2 skipped
    p-0002,Alder|Birch,Cedar,    <- overvote at rank 1

An empty cell is a skipped ranking, ``|`` separates candidates marked at the
same rank (an overvote). Names are stripped of surrounding whitespace.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from .tabulate import Mark


def parse_cvr(text: str) -> tuple[list[str], list[list[Mark]]]:
    """Return (ballot_ids, ballots)."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("empty CVR file") from None
    header = [h.strip().lower() for h in header]
    if not header or header[0] != "ballot_id" or len(header) < 2:
        raise ValueError("CVR header must be ballot_id,rank1,rank2,...")
    for i, h in enumerate(header[1:], start=1):
        if h != f"rank{i}":
            raise ValueError(f"column {i + 1} must be rank{i}, got {h!r}")
    ids: list[str] = []
    ballots: list[list[Mark]] = []
    seen_ids: set[str] = set()
    for line_no, row in enumerate(reader, start=2):
        if not row or all(not c.strip() for c in row):
            continue
        if len(row) > len(header):
            raise ValueError(f"line {line_no}: {len(row)} columns, header has {len(header)}")
        row = row + [""] * (len(header) - len(row))
        bid = row[0].strip()
        if not bid:
            raise ValueError(f"line {line_no}: missing ballot_id")
        if bid in seen_ids:
            raise ValueError(f"line {line_no}: duplicate ballot_id {bid!r}")
        seen_ids.add(bid)
        marks: list[Mark] = []
        for cell in row[1:]:
            names = [n.strip() for n in cell.split("|") if n.strip()]
            marks.append(tuple(names))
        ids.append(bid)
        ballots.append(marks)
    return ids, ballots


def read_cvr(path: str | Path) -> tuple[list[str], list[list[Mark]]]:
    return parse_cvr(Path(path).read_text(encoding="utf-8-sig"))


def candidates_in(ballots: list[list[Mark]]) -> list[str]:
    names: set[str] = set()
    for b in ballots:
        for m in b:
            names.update(m)
    return sorted(names)
