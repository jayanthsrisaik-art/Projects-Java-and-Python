"""Load eval cases and run records (JSONL)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .graders import GRADERS


@dataclass(frozen=True)
class Case:
    id: str
    input: str
    expected: Any
    grader: dict
    tags: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Record:
    """One sampled model output for one case under one variant."""

    case_id: str
    variant: str
    sample: int
    output: str | None
    passed: bool
    served_by: str | None = None
    error: str | None = None


def _read_jsonl(path: str | Path) -> Iterable[tuple[int, dict]]:
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                yield lineno, json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc


def load_cases(path: str | Path) -> list[Case]:
    cases, seen = [], set()
    for lineno, row in _read_jsonl(path):
        for key in ("id", "input", "expected", "grader"):
            if key not in row:
                raise ValueError(f"{path}:{lineno}: case missing {key!r}")
        cid = str(row["id"])
        if cid in seen:
            raise ValueError(f"{path}:{lineno}: duplicate case id {cid!r}")
        if row["grader"].get("type") not in GRADERS:
            raise ValueError(f"{path}:{lineno}: unknown grader {row['grader'].get('type')!r}")
        seen.add(cid)
        cases.append(Case(cid, row["input"], row["expected"], dict(row["grader"]), tuple(row.get("tags", []))))
    if not cases:
        raise ValueError(f"{path}: no cases")
    return cases


def load_records(path: str | Path) -> list[Record]:
    out = []
    for lineno, row in _read_jsonl(path):
        try:
            out.append(
                Record(
                    case_id=str(row["case_id"]),
                    variant=str(row["variant"]),
                    sample=int(row["sample"]),
                    output=row.get("output"),
                    passed=bool(row["passed"]),
                    served_by=row.get("served_by"),
                    error=row.get("error"),
                )
            )
        except KeyError as exc:
            raise ValueError(f"{path}:{lineno}: record missing {exc}") from exc
    if not out:
        raise ValueError(f"{path}: no records")
    return out


def write_records(path: str | Path, records: Iterable[Record]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r.__dict__, ensure_ascii=False, sort_keys=True) + "\n")
