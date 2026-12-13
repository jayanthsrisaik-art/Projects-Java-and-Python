"""Turn per-candidate roles into a total quantity, a dimension and a unit price."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .candidates import Candidate
from .units import FLOZ_PER_OZ_MASS, factor

ROLES = ("PACK", "SIZE", "SIZE_FLOZ", "COUNT", "BONUS", "IGNORE")

# Which roles a candidate may take, given the dimension of its unit.
_ALLOWED: dict[str, set[str]] = {
    "mass": {"SIZE", "IGNORE"},
    "volume": {"SIZE", "IGNORE"},
    "count": {"COUNT", "PACK", "IGNORE"},
    "pack": {"PACK", "IGNORE"},
    "mult": {"PACK", "IGNORE"},
    "none": {"PACK", "COUNT", "IGNORE"},
    "pct": {"BONUS", "IGNORE"},
    "strength": {"IGNORE"},
}


def allowed_roles(c: Candidate) -> set[str]:
    roles = set(_ALLOWED[c.dim])
    if c.unit == "oz":
        roles.add("SIZE_FLOZ")
    return roles


@dataclass(frozen=True)
class Quantity:
    dim: str  # mass | volume | count
    total: float  # grams, millilitres or items

    def unit_price(self, price: float) -> tuple[float, str]:
        """Price per 100 g, per 100 ml, or per item."""
        if self.dim == "mass":
            return price / self.total * 100.0, "per 100 g"
        if self.dim == "volume":
            return price / self.total * 100.0, "per 100 ml"
        return price / self.total, "per item"


def _dedupe(values: list[float]) -> list[float]:
    """The same pack size is often stated twice ("6-Pack, 6 x 330 ml")."""
    out: list[float] = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def assemble(cands: list[Candidate], roles: list[str], scores: list[float] | None = None) -> Quantity | None:
    """Combine candidate roles. Returns None when no package quantity can be formed."""
    if scores is None:
        scores = [1.0] * len(cands)
    packs = _dedupe([c.value for c, r in zip(cands, roles) if r == "PACK" and c.value > 0])
    pack_mult = math.prod(packs) if packs else 1.0
    bonus = sum(c.value for c, r in zip(cands, roles) if r == "BONUS")

    sizes = [(s, c, r) for c, r, s in zip(cands, roles, scores) if c.value > 0 and ((r == "SIZE" and c.dim in ("mass", "volume")) or (r == "SIZE_FLOZ" and c.unit == "oz"))]
    if sizes:
        # Several sizes usually restate one quantity in two systems ("500 ml (16.9 fl oz)").
        # Prefer the first-written size unless a later one is clearly more likely.
        best = max(s for s, _, _ in sizes)
        _, c, r = next(t for t in sizes if t[0] >= best - 0.05)
        if r == "SIZE_FLOZ":
            dim, per = "volume", FLOZ_PER_OZ_MASS
        else:
            dim, per = c.dim, factor(c.unit)
        total = c.value * per * pack_mult
    else:
        counts = _dedupe([c.value for c, r in zip(cands, roles) if r == "COUNT" and c.value > 0])
        if not counts and not packs:
            return None
        dim = "count"
        total = (math.prod(counts) if counts else 1.0) * pack_mult
    total *= 1.0 + bonus / 100.0
    if total <= 0:
        return None
    return Quantity(dim=dim, total=total)


def same_quantity(a: Quantity | None, b: Quantity | None, rel_tol: float = 0.005) -> bool:
    if a is None or b is None:
        return False
    return a.dim == b.dim and math.isclose(a.total, b.total, rel_tol=rel_tol)
