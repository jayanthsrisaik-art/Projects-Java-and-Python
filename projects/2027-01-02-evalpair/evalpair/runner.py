"""Run one variant over every case, k samples each, and grade the outputs."""

from __future__ import annotations

from typing import Any, Iterable

from .backends import Variant
from .graders import grade
from .io import Case, Record


def run_variant(variant: Variant, cases: Iterable[Case], backend: Any, samples: int = 1) -> list[Record]:
    if samples < 1:
        raise ValueError("samples must be >= 1")
    records = []
    for case in cases:
        for s in range(samples):
            try:
                output, served_by = backend.generate(variant, case, s)
                records.append(
                    Record(case.id, variant.name, s, output, grade(output, case.expected, case.grader), served_by)
                )
            except Exception as exc:  # a failed call counts as a failed sample, visibly
                records.append(Record(case.id, variant.name, s, None, False, None, f"{type(exc).__name__}: {exc}"))
    return records


def regrade(records: Iterable[Record], cases: Iterable[Case]) -> list[Record]:
    """Re-apply the current graders to stored outputs (e.g. after a grader fix)."""
    by_id = {c.id: c for c in cases}
    out = []
    for r in records:
        case = by_id.get(r.case_id)
        passed = r.passed if case is None else grade(r.output, case.expected, case.grader)
        out.append(Record(r.case_id, r.variant, r.sample, r.output, passed, r.served_by, r.error))
    return out
