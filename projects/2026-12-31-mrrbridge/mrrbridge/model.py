"""Result types shared by the SQL engine and the Python reference engine."""

from __future__ import annotations

from dataclasses import dataclass, field

CATEGORIES = ("new", "expansion", "contraction", "churn", "reactivation")
BRIDGE_COLUMNS = (
    "month",
    "opening",
    *CATEGORIES,
    "fx",
    "closing",
    "customers_open",
    "customers_close",
)


@dataclass
class Result:
    """All money values are integer USD cents."""

    rejects: list[tuple[int, str, str]] = field(default_factory=list)
    # (month, customer_id, category, opening, delta, fx, closing); category may be "flat"
    movements: list[tuple[str, str, str, int, int, int, int]] = field(default_factory=list)
    # dicts keyed by BRIDGE_COLUMNS
    bridge: list[dict[str, object]] = field(default_factory=list)
    accepted_events: int = 0
