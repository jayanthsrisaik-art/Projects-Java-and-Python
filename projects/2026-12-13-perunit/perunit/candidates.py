"""Find every number in a title and the unit (if any) attached to it.

Each number becomes a *candidate*. The model later decides what role each
candidate plays (pack multiplier, package size, item count, bonus, or noise).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .units import UNIT_ALTERNATION, canonical_unit, dimension

# words that may sit between a count and its unit: "12 Mega Rolls", "18 Large Eggs"
MODIFIERS = r"mega|double|triple|family|jumbo|giant|super|huge|large|regular|big|value"
# 1,000 (thousands) | 1,5 (European decimal) | 1.5 | 12 | .5
_NUM = r"(?:\d{1,3}(?:,\d{3})+(?![\d,])|\d+(?:[.,]\d+)?|\.\d+)"
_CANDIDATE = re.compile(
    rf"(?<![\d.,])(?P<num>{_NUM})"
    rf"(?:(?P<sep>\s?-\s?|\s)?(?:(?P<mod>{MODIFIERS})\s+)?(?P<unit>{UNIT_ALTERNATION})(?!(?!x\s?\d)[a-z]))?",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"[a-z]+|\d+(?:[.,]\d+)?|[^\sa-z\d]", re.IGNORECASE)


@dataclass(frozen=True)
class Candidate:
    index: int
    num_start: int  # char offset of the number (used to align synthetic labels)
    start: int
    end: int
    num_text: str
    value: float
    unit_text: str
    unit: str  # canonical unit, "" when the number stands alone
    dim: str  # mass | volume | count | pack | mult | pct | strength | none


def parse_number(text: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", text):
        return float(text.replace(",", ""))
    return float(text.replace(",", "."))


def extract(title: str) -> list[Candidate]:
    out: list[Candidate] = []
    for m in _CANDIDATE.finditer(title):
        unit_text = m.group("unit") or ""
        sep = m.group("sep") or ""
        canon = canonical_unit(unit_text) if unit_text else None
        # "12-12 oz" style: a hyphen after a number followed by another number is not a unit link
        if canon is None and sep:
            unit_text = ""
        if m.group("mod") and (canon is None or dimension(canon) != "count"):
            # a modifier only links a number to a counted-item unit; re-read without it
            canon, unit_text = None, ""
        value = parse_number(m.group("num"))
        out.append(
            Candidate(
                index=len(out),
                num_start=m.start("num"),
                start=m.start(),
                end=m.end() if canon else m.end("num"),
                num_text=m.group("num"),
                value=value,
                unit_text=unit_text,
                unit=canon or "",
                dim=dimension(canon),
            )
        )
    return out


def tokens(text: str) -> list[str]:
    """Lower-cased tokens with numbers collapsed to <n> (for context features)."""
    out = []
    for t in _TOKEN.findall(text.lower()):
        out.append("<n>" if t[0].isdigit() else t)
    return out
