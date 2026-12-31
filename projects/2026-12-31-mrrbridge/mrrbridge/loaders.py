"""CSV loading shared by both engines.

Only *configuration* tables (plans, FX rates) are parsed strictly here: a bad
plan price or a missing rate is an operator error, so it fails the run. The
event log is the messy part; it is loaded as raw strings and validated
independently by the SQL engine and by the Python reference engine.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

EVENT_COLUMNS = [
    "event_id",
    "customer_id",
    "subscription_id",
    "event_type",
    "effective_date",
    "plan_id",
    "quantity",
    "discount_pct",
    "ingested_at",
]
PLAN_COLUMNS = ["plan_id", "billing_period", "list_price", "currency"]
FX_COLUMNS = ["month", "currency", "usd_per_unit"]

PERIOD_MONTHS = {"month": 1, "year": 12}
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_PRICE_RE = re.compile(r"^\d+(\.\d{1,2})?$")
_RATE_RE = re.compile(r"^\d+(\.\d{1,6})?$")
_CCY_RE = re.compile(r"^[A-Z]{3}$")


class ConfigError(ValueError):
    """Raised when plans, FX rates or run parameters are unusable."""


@dataclass(frozen=True)
class Plan:
    plan_id: str
    period_months: int
    price_cents: int
    currency: str


def _read(path: Path, columns: list[str]) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = [h.strip() for h in (reader.fieldnames or [])]
        missing = [c for c in columns if c not in header]
        if missing:
            raise ConfigError(f"{path}: missing columns {missing}")
        rows = []
        for raw in reader:
            row = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
            rows.append({c: row.get(c, "") for c in columns})
        return rows


def read_events(path: Path) -> list[dict[str, str]]:
    """Raw event rows (stripped strings), in file order."""
    return _read(path, EVENT_COLUMNS)


def _to_minor(text: str, decimals: int) -> int:
    whole, _, frac = text.partition(".")
    return int(whole) * 10**decimals + int((frac + "0" * decimals)[:decimals] or 0)


def read_plans(path: Path) -> dict[str, Plan]:
    plans: dict[str, Plan] = {}
    for i, row in enumerate(_read(path, PLAN_COLUMNS), start=2):
        pid = row["plan_id"]
        if not pid or pid in plans:
            raise ConfigError(f"{path}:{i}: empty or duplicate plan_id {pid!r}")
        if row["billing_period"] not in PERIOD_MONTHS:
            raise ConfigError(f"{path}:{i}: billing_period must be month or year")
        if not _PRICE_RE.match(row["list_price"]):
            raise ConfigError(f"{path}:{i}: bad list_price {row['list_price']!r}")
        if not _CCY_RE.match(row["currency"]):
            raise ConfigError(f"{path}:{i}: bad currency {row['currency']!r}")
        plans[pid] = Plan(
            pid,
            PERIOD_MONTHS[row["billing_period"]],
            _to_minor(row["list_price"], 2),
            row["currency"],
        )
    return plans


def read_fx(path: Path | None) -> dict[tuple[str, str], int]:
    """(month, currency) -> USD per unit in micro-units (1.0 == 1_000_000)."""
    rates: dict[tuple[str, str], int] = {}
    if path is None:
        return rates
    for i, row in enumerate(_read(path, FX_COLUMNS), start=2):
        key = (row["month"], row["currency"])
        if not _MONTH_RE.match(key[0]) or not _CCY_RE.match(key[1]):
            raise ConfigError(f"{path}:{i}: bad month or currency")
        if not _RATE_RE.match(row["usd_per_unit"]):
            raise ConfigError(f"{path}:{i}: bad usd_per_unit {row['usd_per_unit']!r}")
        micro = _to_minor(row["usd_per_unit"], 6)
        if micro <= 0:
            raise ConfigError(f"{path}:{i}: usd_per_unit must be positive")
        if key[1] == "USD" and micro != 1_000_000:
            raise ConfigError(f"{path}:{i}: USD rate must be 1")
        if key in rates:
            raise ConfigError(f"{path}:{i}: duplicate rate for {key}")
        rates[key] = micro
    return rates


def parse_month(text: str) -> tuple[int, int]:
    if not _MONTH_RE.match(text or ""):
        raise ConfigError(f"month must look like YYYY-MM, got {text!r}")
    return int(text[:4]), int(text[5:])


def month_add(month: str, n: int) -> str:
    y, m = parse_month(month)
    idx = y * 12 + (m - 1) + n
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def month_range(first: str, last: str) -> list[str]:
    out, cur = [], first
    while cur <= last:
        out.append(cur)
        cur = month_add(cur, 1)
    return out


def check_rates(
    rates: dict[tuple[str, str], int], currencies: set[str], months: list[str]
) -> None:
    """Fail loudly if a non-USD currency lacks a rate for a month that needs one."""
    missing = [
        f"{m}/{c}"
        for m in months
        for c in sorted(currencies)
        if c != "USD" and (m, c) not in rates
    ]
    if missing:
        raise ConfigError("missing FX rates for: " + ", ".join(missing))


def rate(rates: dict[tuple[str, str], int], month: str, currency: str) -> int:
    return 1_000_000 if currency == "USD" else rates[(month, currency)]
