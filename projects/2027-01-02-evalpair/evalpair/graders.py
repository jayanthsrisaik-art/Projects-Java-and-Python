"""Deterministic graders: turn (model output, expected answer, grader spec) into pass/fail.

Every grader is tolerant of harmless formatting (case, surrounding prose, code fences,
thousands separators) and strict about content. A grader that is too lenient makes two
variants look equal; one that is too strict turns formatting drift into fake regressions.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

_NUM_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?|[-+]?\.\d+")
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class GraderError(ValueError):
    """Raised for an invalid grader spec (not for a failing output)."""


def normalize_text(s: str) -> str:
    s = s.strip().lower()
    s = re.sub(r"^(the\s+)?(final\s+)?answer\s*(is|:)\s*", "", s)
    s = s.strip().strip(".!\"'`").strip()
    return re.sub(r"\s+", " ", s)


def _numbers(text: str) -> list[float]:
    out = []
    for m in _NUM_RE.findall(text):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            continue
    return out


def grade_exact(output: str, expected: Any, spec: dict) -> bool:
    return normalize_text(output) == normalize_text(str(expected))


def grade_numeric(output: str, expected: Any, spec: dict) -> bool:
    """The *last* number in the output must match (answers usually end with it)."""
    nums = _numbers(output)
    if not nums:
        return False
    target = float(expected)
    tol = float(spec.get("abs_tol", 1e-6))
    rel = float(spec.get("rel_tol", 0.0))
    return abs(nums[-1] - target) <= max(tol, rel * abs(target))


def grade_choice(output: str, expected: Any, spec: dict) -> bool:
    """Exactly one of the allowed labels must appear as a whole word, and it must be expected."""
    labels = spec.get("choices")
    if not labels:
        raise GraderError("choice grader needs 'choices'")
    text = output.lower()
    found = {lab for lab in labels if re.search(rf"\b{re.escape(lab.lower())}\b", text)}
    return found == {str(expected)}


def grade_contains_all(output: str, expected: Any, spec: dict) -> bool:
    if not isinstance(expected, list):
        raise GraderError("contains_all expects a list of required strings")
    text = output.lower()
    return all(str(item).lower() in text for item in expected)


def grade_regex(output: str, expected: Any, spec: dict) -> bool:
    return re.search(str(expected), output, flags=re.IGNORECASE | re.MULTILINE) is not None


def extract_json(output: str) -> Any:
    """Parse the JSON object in an output: a fenced block, the whole text, or the first {...}."""
    m = _FENCE_RE.search(output)
    candidates = [m.group(1)] if m else []
    candidates.append(output)
    start, end = output.find("{"), output.rfind("}")
    if 0 <= start < end:
        candidates.append(output[start : end + 1])
    for c in candidates:
        try:
            return json.loads(c.strip())
        except (json.JSONDecodeError, ValueError):
            continue
    return None


def _field_equal(got: Any, want: Any) -> bool:
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        try:
            return abs(float(str(got).replace(",", "")) - float(want)) <= 1e-6
        except (TypeError, ValueError):
            return False
    if isinstance(want, str):
        return isinstance(got, (str, int, float)) and normalize_text(str(got)) == normalize_text(want)
    return got == want


def grade_json_fields(output: str, expected: Any, spec: dict) -> bool:
    if not isinstance(expected, dict):
        raise GraderError("json_fields expects a dict of field -> value")
    obj = extract_json(output)
    if not isinstance(obj, dict):
        return False
    return all(k in obj and _field_equal(obj[k], v) for k, v in expected.items())


GRADERS: dict[str, Callable[[str, Any, dict], bool]] = {
    "exact": grade_exact,
    "numeric": grade_numeric,
    "choice": grade_choice,
    "contains_all": grade_contains_all,
    "regex": grade_regex,
    "json_fields": grade_json_fields,
}


def grade(output: str | None, expected: Any, spec: dict) -> bool:
    kind = spec.get("type")
    if kind not in GRADERS:
        raise GraderError(f"unknown grader type {kind!r}; known: {sorted(GRADERS)}")
    if output is None:
        return False
    return bool(GRADERS[kind](output, expected, spec))
