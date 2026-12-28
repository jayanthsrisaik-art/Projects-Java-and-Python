from punchclock import ingest
from punchclock.evaluate import evaluate, run_method, score, truth_pay
from punchclock.model import Policy
from punchclock.synth import generate, to_csv_text
from punchclock.timesheet import week_start


def test_generator_is_deterministic():
    assert generate(5, "fall", 10).rows == generate(5, "fall", 10).rows


def test_noise_free_data_is_paid_exactly_when_auto_approved():
    pol = Policy()
    for season in ("fall", "spring"):
        data = generate(3, season, 40, p_drop=0.0, p_double=0.0)
        punches, rejects = ingest.parse_rows(to_csv_text(data))
        assert not rejects
        tw = truth_pay(data.truth, pol)
        pred, flagged = run_method("punchclock", punches, pol)
        s = score(tw, set(), set(), pred, flagged)
        assert s["auto_approved_wrong_rate"] == 0.0
        assert s["clean_review_rate"] < 0.05  # only unresolvable overlap-hour guesses are flagged


def test_broken_weeks_are_flagged_and_baselines_are_worse():
    report = evaluate(seeds=(4,), seasons=("fall", "spring"), n_employees=40)
    s = report["summary"]
    assert s["punchclock"]["broken_recall"]["mean"] >= 0.9
    assert s["punchclock"]["auto_approved_wrong_rate"]["mean"] < s["naive_pairs"]["auto_approved_wrong_rate"]["mean"]
    assert s["punchclock"]["clean_dst_exact_rate"]["mean"] > s["ablation_wall_clock"]["clean_dst_exact_rate"]["mean"]
    assert s["punchclock"]["clean_review_rate"]["mean"] < s["ablation_no_debounce"]["clean_review_rate"]["mean"]


def test_truth_broken_flags_match_dropped_punches():
    data = generate(2, "fall", 30, p_drop=0.0)
    assert not any(t.broken for t in data.truth)
    data = generate(2, "fall", 30, p_drop=0.2)
    assert sum(t.broken for t in data.truth) > 0
    assert {week_start(t.work_date, Policy()) for t in data.truth}
