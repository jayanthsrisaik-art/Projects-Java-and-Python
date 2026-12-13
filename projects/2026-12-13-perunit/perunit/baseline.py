"""A typical scraper rule set, used as the baseline.

* "N x S unit" or "S unit x N" -> N * S
* otherwise the first mass/volume number, times a "N-pack" / "pack of N" if present
* otherwise the first counted-item number (or pack) as the count
* "oz" is always weight; bonuses and restated sizes are not understood
"""
from __future__ import annotations

import re

from .assemble import Quantity
from .candidates import extract
from .units import factor

_PACK_OF = re.compile(r"pack\s+of\s*$", re.IGNORECASE)


def baseline_parse(title: str) -> Quantity | None:
    cands = extract(title)
    size = next((c for c in cands if c.dim in ("mass", "volume") and c.value > 0), None)
    mult = 1.0
    for i, c in enumerate(cands):
        if c.dim in ("pack", "mult") or _PACK_OF.search(title[: c.start]):
            mult = c.value
            break
        if size is not None and i > 0 and cands[i - 1] is size and re.match(r"\s?[x×]\s?$", title[size.end: c.start], re.I):
            mult = c.value  # "330ml x 6"
            break
    if size is not None:
        return Quantity(size.dim, size.value * factor(size.unit) * mult)
    count = next((c for c in cands if c.dim == "count" and c.value > 0), None)
    if count is not None:
        return Quantity("count", count.value * (mult if mult != count.value else 1.0))
    if mult != 1.0:
        return Quantity("count", mult)
    return None
