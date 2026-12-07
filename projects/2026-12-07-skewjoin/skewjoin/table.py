"""Tiny table abstraction: a header plus rows of strings (``None`` = SQL NULL)."""
from __future__ import annotations

import csv
import zlib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Table:
    name: str
    header: list[str]
    rows: list[tuple]

    def col(self, column: str) -> int:
        try:
            return self.header.index(column)
        except ValueError:
            raise KeyError(f"{self.name}: no column {column!r}; have {self.header}") from None

    def __len__(self) -> int:
        return len(self.rows)


def read_csv(path: str | Path, name: str | None = None) -> Table:
    """Read a CSV; empty cells become ``None`` (NULL) so they never match in a join."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError(f"{path}: empty file (no header)") from None
        width = len(header)
        rows = []
        for lineno, rec in enumerate(reader, start=2):
            if len(rec) != width:
                raise ValueError(f"{path}:{lineno}: expected {width} fields, got {len(rec)}")
            rows.append(tuple(v if v != "" else None for v in rec))
    return Table(name or path.stem, header, rows)


def write_csv(table: Table, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(table.header)
        for r in table.rows:
            w.writerow(["" if v is None else v for v in r])


def key_hash(key: str) -> int:
    """Deterministic, process-independent hash used for partitioning (Python's
    ``hash`` of str is salted per process, which would make plans irreproducible)."""
    return zlib.crc32(key.encode("utf-8"))
