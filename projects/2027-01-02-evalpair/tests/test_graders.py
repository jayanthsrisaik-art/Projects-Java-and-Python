import pytest

from evalpair.graders import GraderError, extract_json, grade


def test_numeric_takes_last_number_and_strips_commas():
    spec = {"type": "numeric", "abs_tol": 0.5}
    assert grade("First 12 boxes... so the total comes to 2,980.", 2980, spec)
    assert not grade("2980 minus the 4 broken = 2976", 2980, spec)
    assert not grade("no idea", 2980, spec)


def test_numeric_relative_tolerance():
    assert grade("1010", 1000, {"type": "numeric", "rel_tol": 0.02})
    assert not grade("1030", 1000, {"type": "numeric", "rel_tol": 0.02})


def test_exact_ignores_answer_prefix_case_and_trailing_period():
    spec = {"type": "exact"}
    assert grade("The answer is 2026-03-04.", "2026-03-04", spec)
    assert grade("  ANSWER: Paris ", "paris", spec)
    assert not grade("2026-04-03", "2026-03-04", spec)


def test_choice_requires_exactly_one_label():
    spec = {"type": "choice", "choices": ["billing", "bug", "account"]}
    assert grade("Category: BILLING", "billing", spec)
    assert not grade("billing or maybe account", "billing", spec)  # hedging is not an answer
    assert not grade("debugging", "bug", spec)  # whole words only


def test_contains_all_and_regex():
    assert grade("teal, crimson and ochre", ["crimson", "teal"], {"type": "contains_all"})
    assert not grade("teal only", ["crimson", "teal"], {"type": "contains_all"})
    assert grade("ID: AB-123", r"\bAB-\d{3}\b", {"type": "regex"})


def test_json_fields_from_fenced_block_with_tolerant_number_compare():
    out = 'Sure:\n```json\n{"vendor": "Acme Ltd", "total": "1,250.50", "extra": 1}\n```'
    assert grade(out, {"vendor": "acme ltd", "total": 1250.5}, {"type": "json_fields"})
    assert not grade(out, {"vendor": "Acme", "total": 1250.5}, {"type": "json_fields"})
    assert not grade("not json", {"vendor": "Acme"}, {"type": "json_fields"})
    assert extract_json('prefix {"a": 1} suffix') == {"a": 1}


def test_none_output_fails_and_bad_spec_raises():
    assert not grade(None, 1, {"type": "numeric"})
    with pytest.raises(GraderError):
        grade("x", 1, {"type": "nope"})
    with pytest.raises(GraderError):
        grade("x", "a", {"type": "choice"})
