"""Turn free-text salary strings into (min, max, currency, period) and annual USD.

Handles the formats that break simple regexes:
  * shared suffixes:          "120-150K", "18 - 22 Lakhs", "18-22 LPA"
  * separators by locale:     "120,000", "55.000", "55 000", "1,20,000" (Indian grouping), "12.50"
  * periods:                  /hr, an hour, per day, pcm, p.a., brutto/Jahr, par an, ...
  * bounds:                   "Up to £70k", "From $25/hr", "$90k+", "bis zu 70.000 €"
  * bare "$" resolved by the posting's country (US / CA / AU)
  * traps that look like pay: "401(k)", "10% bonus", "40 hrs/week", "3+ years", "IR35"
When the period is missing it is inferred from magnitude and the result is marked as such.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .fx import (
    CURRENCY_BY_COUNTRY,
    DOLLAR_BY_COUNTRY,
    PERIODS_PER_YEAR,
    PLAUSIBLE_ANNUAL_USD,
    USD_PER_UNIT,
    annual_usd,
    min_annual_usd,
)


@dataclass
class ParsedSalary:
    status: str  # parsed | undisclosed | unparseable
    kind: str | None = None  # range | single | up_to | from
    min: float | None = None  # in `currency` per `period`
    max: float | None = None
    currency: str | None = None
    period: str | None = None
    annual_usd_min: float | None = None
    annual_usd_max: float | None = None
    annual_usd_mid: float | None = None
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_UNDISCLOSED_RE = re.compile(
    r"competitive|\bdoe\b|depending on experience|negotiable|\btbd\b|not disclosed|attractive|"
    r"market rate|nach vereinbarung|selon profil"
)

_TRAPS = [
    re.compile(r"401\s*\(?k\)?"),
    re.compile(r"\bir\s?35\b"),
    re.compile(r"\d+(?:[.,]\d+)?\s*%"),
    # quantities, not money: "40 hrs/week", "3+ years", "25 days holiday"
    re.compile(
        r"\b\d+\+?\s*(?:hours|hrs|days|weeks|months|years|yrs|people|employees)\b"
        r"(?:\s*(?:/|per|a)\s*(?:week|wk|day|month|year))?"
    ),
]

_PERIOD_PATTERNS = {
    "year": re.compile(
        r"per\s+(?:annum|year|yr)\b|\ba\s+year\b|/\s*(?:yr|year|annum|jahr)\b|(?<![a-z])p\.?\s?a\.?(?![a-z])"
        r"|\bannually\b|\byearly\b|\bannual\b|\blpa\b|\bpar\s+an\b|jährlich"
    ),
    "month": re.compile(
        r"per\s+month\b|\ba\s+month\b|/\s*(?:mo|month|monat|mois)\b|\bmonthly\b|\bpcm\b"
        r"|(?<![a-z])p\.?m\.?(?![a-z])|\bpar\s+mois\b|monatlich"
    ),
    "week": re.compile(r"per\s+week\b|\ba\s+week\b|/\s*(?:wk|week)\b|\bweekly\b"),
    "day": re.compile(r"per\s+day\b|\ba\s+day\b|/\s*(?:day|d)\b|\bdaily\b|\bday\s+rate\b|\bp/d\b"),
    "hour": re.compile(
        r"per\s+(?:hour|hr)\b|\ban\s+hour\b|/\s*(?:hr|hour|h)\b|\bhourly\b|\bp/h\b|\bph\b|stunde"
    ),
}

_CURRENCY_PATTERNS = [
    ("CAD", re.compile(r"(?<![a-z])(?:ca|c)\$|\bcad\b")),
    ("AUD", re.compile(r"(?<![a-z])(?:au|a)\$|\baud\b")),
    ("USD", re.compile(r"(?<![a-z])us\$|\busd\b")),
    ("GBP", re.compile(r"£|\bgbp\b")),
    ("EUR", re.compile(r"€|\beur\b|\beuros?\b")),
    ("INR", re.compile(r"₹|\binr\b|\brs\.?(?=\s|\d)|\blpa\b|\blakhs?\b|\blacs?\b|\bcrores?\b")),
]

# digits with optional grouping separators; a space only counts when followed by exactly 3 digits
_NUM = r"\d+(?:(?:[.,]|[ ](?=\d{3}(?!\d)))\d+)*"
_AMOUNT_RE = re.compile(
    rf"(?<![a-z\d])(?P<num>{_NUM})\s?(?P<mult>k|thousand|mn|m|million|lpa|lakhs?|lacs?|l|cr|crores?)?(?![a-z])"
)
_MULT = {
    "k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6,
    "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "lpa": 1e5,
    "cr": 1e7, "crore": 1e7, "crores": 1e7,
}
_RANGE_GAP_RE = re.compile(r"^[^\d]{0,12}?(?:-|\bto\b|\band\b|\bbis\b|\bà\b)[^\d]{0,12}$")
_UP_TO_RE = re.compile(r"\bup\s+to\b|\bmax(?:imum)?\b|\bbis\s+zu\b|\bjusqu")
_FROM_RE = re.compile(r"\bfrom\b|\bstarting\s+(?:at|from)\b|\bab\b|\bmin(?:imum)?\b|\bat\s+least\b")


def parse_number(s: str) -> float:
    """Parse a number whose grouping/decimal separators depend on locale."""
    s = s.replace(" ", "")
    if re.fullmatch(r"\d{1,2}(?:,\d{2})+,\d{3}", s):  # Indian lakh grouping 1,20,000
        return float(s.replace(",", ""))
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        return float(s.replace(thou, "").replace(dec, "."))
    for sep in (",", "."):
        if sep in s:
            parts = s.split(sep)
            if len(parts) > 2 or len(parts[1]) == 3:
                return float(s.replace(sep, ""))
            return float(s.replace(sep, "."))
    return float(s)


def _clean(text: str) -> str:
    t = text.lower()
    for ch in (" ", " ", " "):
        t = t.replace(ch, " ")
    for ch in ("–", "—", "‒", "−", "~"):
        t = t.replace(ch, "-")
    return re.sub(r"\s+", " ", t).strip()


def _detect_currency(t: str, country: str | None, notes: list[str]) -> str | None:
    for code, pat in _CURRENCY_PATTERNS:
        if pat.search(t):
            return code
    if "$" in t:
        if country in DOLLAR_BY_COUNTRY:
            if country != "US":
                notes.append("dollar_from_country")
            return DOLLAR_BY_COUNTRY[country]
        notes.append("dollar_assumed_usd")
        return "USD"
    if country in CURRENCY_BY_COUNTRY:
        notes.append("currency_from_country")
        return CURRENCY_BY_COUNTRY[country]
    return None


def _detect_period(t: str, notes: list[str]) -> str | None:
    hits = []
    for period, pat in _PERIOD_PATTERNS.items():
        m = pat.search(t)
        if m:
            hits.append((m.start(), period))
    if not hits:
        return None
    hits.sort()
    if len({p for _, p in hits}) > 1:
        notes.append("period_conflict")
    return hits[0][1]


def _infer_period(per_unit_usd: float, currency: str) -> str:
    """Guess the pay period of a bare amount from its size in USD.

    Ordered rules: anything that is a plausible annual salary in that currency's market is
    annual (so "₹5L" = $6k a year, not a month), then monthly, daily, hourly."""
    if per_unit_usd >= min_annual_usd(currency):
        return "year"
    if per_unit_usd >= 700:
        return "month"
    if per_unit_usd >= 120:
        return "day"
    return "hour"


def parse_salary(text: str | None, country: str | None = None) -> ParsedSalary:
    """Parse one salary string. `country` (ISO-2) resolves bare "$" and missing currencies."""
    if text is None or not text.strip():
        return ParsedSalary(status="undisclosed", notes=["empty"])
    notes: list[str] = []
    t = _clean(text)
    for trap in _TRAPS:
        t2 = trap.sub(" ", t)
        if t2 != t:
            notes.append("ignored_non_pay_number")
            t = t2
    amounts = []
    for m in _AMOUNT_RE.finditer(t):
        try:
            value = parse_number(m.group("num"))
        except ValueError:
            continue
        if value <= 0:
            continue
        end = m.end("mult") if m.group("mult") else m.end("num")
        amounts.append([value, m.group("mult"), m.start(), end])
    if not amounts:
        if _UNDISCLOSED_RE.search(t) or not re.search(r"\d", t):
            return ParsedSalary(status="undisclosed", notes=notes + ["no_amount"])
        return ParsedSalary(status="unparseable", notes=notes + ["no_amount"])

    # shared suffix: "120-150k", "18 - 22 lakhs"
    if len(amounts) >= 2 and amounts[0][1] is None and amounts[1][1] is not None:
        gap = t[amounts[0][3] : amounts[1][2]]
        if _RANGE_GAP_RE.match(gap) and amounts[0][0] <= amounts[1][0]:
            amounts[0][1] = amounts[1][1]
            notes.append("shared_multiplier")
    values = [a[0] * _MULT.get(a[1] or "", 1.0) for a in amounts]

    currency = _detect_currency(t, country, notes)
    if currency is None:
        notes.append("currency_unknown_assumed_usd")
        currency = "USD"
    period = _detect_period(t, notes)
    if any(a[1] == "lpa" for a in amounts):
        period = "year"

    is_range = len(values) >= 2 and bool(_RANGE_GAP_RE.match(t[amounts[0][3] : amounts[1][2]]))
    plus_after_first = t[amounts[0][3] : amounts[0][3] + 1] == "+"
    if _UP_TO_RE.search(t) and not is_range:
        kind, lo, hi = "up_to", None, values[0]
    elif (_FROM_RE.search(t) or plus_after_first) and not is_range:
        kind, lo, hi = "from", values[0], None
    elif is_range:
        kind, lo, hi = "range", values[0], values[1]
        if lo > hi:
            lo, hi = hi, lo
            notes.append("swapped_bounds")
        if len(values) > 2:
            notes.append("extra_amounts_ignored")
    else:
        kind, lo, hi = "single", values[0], values[0]
        if len(values) > 1:
            notes.append("extra_amounts_ignored")

    confidence = 1.0
    if period is None:
        ref = hi if hi is not None else lo
        period = _infer_period(ref * USD_PER_UNIT[currency], currency)
        notes.append("period_inferred")
        if period != "year":  # a bare five/six-figure number is unambiguous; a small one is not
            confidence -= 0.2
    if any(n in notes for n in ("currency_from_country", "currency_unknown_assumed_usd", "dollar_assumed_usd")):
        confidence -= 0.1
    if "period_conflict" in notes or "extra_amounts_ignored" in notes:
        confidence -= 0.2

    a_lo = annual_usd(lo, currency, period) if lo is not None else None
    a_hi = annual_usd(hi, currency, period) if hi is not None else None
    a_mid = (a_lo + a_hi) / 2 if (a_lo is not None and a_hi is not None) else None
    ref_annual = a_mid if a_mid is not None else (a_hi if a_hi is not None else a_lo)
    if not (min_annual_usd(currency) <= ref_annual <= PLAUSIBLE_ANNUAL_USD[1]):
        notes.append("implausible_amount")
        confidence = min(confidence, 0.3)
    return ParsedSalary(
        status="parsed",
        kind=kind,
        min=lo,
        max=hi,
        currency=currency,
        period=period,
        annual_usd_min=_r(a_lo),
        annual_usd_max=_r(a_hi),
        annual_usd_mid=_r(a_mid),
        confidence=round(max(confidence, 0.0), 2),
        notes=notes,
    )


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


assert set(PERIODS_PER_YEAR) == set(_PERIOD_PATTERNS)
