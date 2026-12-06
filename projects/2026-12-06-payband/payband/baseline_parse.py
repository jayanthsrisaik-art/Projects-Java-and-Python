"""The naive parser most scrapers start with: first two numbers, commas stripped, "k" means
thousand, everything is annual USD. Used only as a benchmark baseline."""

from __future__ import annotations

import re

from .salary_parse import ParsedSalary

_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?([kK])?")


def naive_parse(text: str | None, country: str | None = None) -> ParsedSalary:
    if not text:
        return ParsedSalary(status="undisclosed")
    nums = []
    for m in _NUM.finditer(text):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        nums.append(v * (1000 if m.group(2) else 1))
    if not nums:
        return ParsedSalary(status="undisclosed")
    lo, hi = (nums[0], nums[1]) if len(nums) > 1 else (nums[0], nums[0])
    lo, hi = min(lo, hi), max(lo, hi)
    return ParsedSalary(
        status="parsed",
        kind="range" if len(nums) > 1 else "single",
        min=lo,
        max=hi,
        currency="USD",
        period="year",
        annual_usd_min=lo,
        annual_usd_max=hi,
        annual_usd_mid=(lo + hi) / 2,
        confidence=1.0,
    )
