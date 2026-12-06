from payband.evaluate import parser_scores
from payband.baseline_parse import naive_parse
from payband.generate import _fmt_indian, generate
from payband.salary_parse import parse_salary


def test_indian_grouping():
    assert _fmt_indian(1800000) == "18,00,000"
    assert _fmt_indian(150000) == "1,50,000"
    assert _fmt_indian(999) == "999"


def test_generator_is_deterministic():
    a, _ = generate(50, seed=5)
    b, _ = generate(50, seed=5)
    assert a == b


def test_truth_is_not_in_postings():
    postings, truth = generate(50, seed=5)
    assert set(truth) == {p["posting_id"] for p in postings}
    assert not any("job_id" in p for p in postings)


def test_parser_matches_ground_truth_on_unseen_seed():
    postings, truth = generate(600, seed=41)
    ours = parser_scores(postings, truth, parse_salary)
    naive = parser_scores(postings, truth, naive_parse)
    assert ours["exact_field_accuracy"] >= 0.99
    assert ours["undisclosed_correctly_abstained"] == 1.0
    assert naive["annual_mid_within_1pct"] < 0.6
