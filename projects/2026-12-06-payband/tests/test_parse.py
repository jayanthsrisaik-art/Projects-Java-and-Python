import json

import pytest

from conftest import SAMPLES
from payband.baseline_parse import naive_parse
from payband.salary_parse import parse_number, parse_salary

LABELED = [json.loads(l) for l in (SAMPLES / "salary_strings_labeled.jsonl").read_text(encoding="utf-8").splitlines()]


def _matches(p, e):
    if e["status"] != "parsed":
        return p.status == e["status"]
    if p.status != "parsed":
        return False
    for k in ("kind", "currency", "period"):
        if getattr(p, k) != e[k]:
            return False
    for k in ("min", "max"):
        got, want = getattr(p, k), e[k]
        if (got is None) != (want is None) or (want is not None and abs(got - want) > 1e-6):
            return False
    return True


@pytest.mark.parametrize("row", LABELED, ids=[r["text"][:40] or "<empty>" for r in LABELED])
def test_hand_labeled_strings(row):
    p = parse_salary(row["text"], row["country"])
    assert _matches(p, row["expected"]), p


def test_naive_baseline_gets_most_hand_labeled_strings_wrong():
    ok = sum(_matches(naive_parse(r["text"], r["country"]), r["expected"]) for r in LABELED)
    assert ok <= len(LABELED) // 2


@pytest.mark.parametrize("s,v", [
    ("120,000", 120000), ("55.000", 55000), ("55 000", 55000), ("1,20,000", 120000),
    ("12.50", 12.5), ("55,5", 55.5), ("1.234,56", 1234.56), ("1,234.56", 1234.56), ("18,00,000", 1800000),
])
def test_parse_number_locales(s, v):
    assert parse_number(s) == pytest.approx(v)


def test_401k_is_not_a_salary():
    p = parse_salary("$80,000 - $95,000 + 401(k) match", "US")
    assert (p.min, p.max) == (80000, 95000)
    assert "ignored_non_pay_number" in p.notes


def test_hours_per_week_is_not_a_period_or_amount():
    p = parse_salary("$22/hr, 40 hrs/week", "US")
    assert (p.kind, p.min, p.period) == ("single", 22, "hour")
    assert p.annual_usd_mid == pytest.approx(22 * 2080)


def test_shared_suffix_applies_to_both_ends():
    p = parse_salary("120-150K USD", "US")
    assert (p.min, p.max) == (120000, 150000)


def test_bare_dollar_follows_country():
    assert parse_salary("$90k-$110k", "CA").currency == "CAD"
    assert parse_salary("$90k-$110k", "AU").currency == "AUD"
    assert parse_salary("$90k-$110k", "US").currency == "USD"


def test_lakh_amount_without_period_is_annual():
    p = parse_salary("₹5L - ₹6L", "IN")
    assert p.period == "year" and "implausible_amount" not in p.notes


def test_period_inferred_from_magnitude_lowers_confidence():
    p = parse_salary("$25-30", "US")
    assert p.period == "hour" and "period_inferred" in p.notes and p.confidence < 1.0


def test_implausible_amount_is_flagged_low_confidence():
    p = parse_salary("$50 - $60 per year", "US")
    assert "implausible_amount" in p.notes and p.confidence <= 0.3


@pytest.mark.parametrize("text", ["", None, "Competitive", "DOE", "Salary negotiable"])
def test_undisclosed(text):
    assert parse_salary(text, "US").status == "undisclosed"


def test_bounds():
    up = parse_salary("Up to £70k", "GB")
    assert (up.kind, up.min, up.max, up.annual_usd_mid) == ("up_to", None, 70000, None)
    fr = parse_salary("$90k+", "US")
    assert (fr.kind, fr.min, fr.max) == ("from", 90000, None)
