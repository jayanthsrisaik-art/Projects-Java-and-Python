import pytest

from evalpair.compare import compare, gate_failed, render_text
from evalpair.io import Case, Record

SPEC = {"type": "exact"}


def cases(n, tag_of=lambda i: "t"):
    return [Case(f"c{i}", "q", "x", SPEC, (tag_of(i),)) for i in range(n)]


def recs(variant, outcomes):
    """outcomes: {case_id: [bool per sample]}"""
    return [Record(cid, variant, s, "x" if ok else "y", ok)
            for cid, oks in outcomes.items() for s, ok in enumerate(oks)]


def test_clear_improvement_is_detected_and_bucketed():
    cs = cases(30)
    a = recs("A", {c.id: [i % 3 == 0] * 3 for i, c in enumerate(cs)})
    b = recs("B", {c.id: [True] * 3 for c in cs})
    r = compare(cs, a, b)
    assert r["verdict"] == "B_BETTER"
    assert r["diff"] == pytest.approx(20 / 30, abs=1e-4)
    assert r["signflip_p"] < 0.001
    assert len(r["buckets"]["fix"]) == 20 and "regression" not in r["buckets"]
    assert not gate_failed(r)


def test_regression_fails_gate_and_is_listed():
    cs = cases(30)
    a = recs("A", {c.id: [True] * 2 for c in cs})
    b = recs("B", {c.id: [i >= 12] * 2 for i, c in enumerate(cs)})
    r = compare(cs, a, b)
    assert r["verdict"] == "B_WORSE" and gate_failed(r)
    assert r["buckets"]["regression"] == sorted(f"c{i}" for i in range(12))
    assert "regressions (A reliable pass -> B reliable fail): 12" in render_text(r)


def test_noninferiority_margin():
    cs = cases(200)
    a = recs("A", {c.id: [i % 2 == 0] for i, c in enumerate(cs)})
    b = recs("B", {c.id: [i % 2 == 0] for i, c in enumerate(cs)})
    assert compare(cs, a, b, margin=0.02)["noninferior"] is True
    few = cases(10)
    a2 = recs("A", {c.id: [i % 2 == 0] for i, c in enumerate(few)})
    b2 = recs("B", {c.id: [i % 2 == 1] for i, c in enumerate(few)})
    r = compare(few, a2, b2, margin=0.02)
    assert r["verdict"] == "NO_DETECTABLE_DIFFERENCE" and r["noninferior"] is False and gate_failed(r)


def test_flaky_and_per_tag_and_missing_cases():
    cs = cases(6, tag_of=lambda i: "even" if i % 2 == 0 else "odd")
    a = recs("A", {"c0": [True, False], "c1": [True, True], "c2": [False, False], "c3": [True, True], "c4": [True, True]})
    b = recs("B", {"c0": [True, True], "c1": [True, True], "c2": [True, True], "c3": [True, False]})
    r = compare(cs, a, b)
    assert r["n_cases"] == 4
    assert r["missing_cases"] == {"only_a": ["c4"], "neither": ["c5"]}
    assert r["flaky_cases"] == {"A": ["c0"], "B": ["c3"]}
    assert set(r["by_tag"]) == {"even", "odd"}
    assert r["by_tag"]["even"]["n_cases"] == 2 and "p_holm" in r["by_tag"]["even"]


def test_input_validation():
    cs = cases(3)
    good = recs("A", {c.id: [True] for c in cs})
    with pytest.raises(ValueError, match="exactly one variant"):
        compare(cs, good + [Record("c0", "Z", 9, "x", True)], good)
    with pytest.raises(ValueError, match="duplicate"):
        compare(cs, good + good[:1], good)
    with pytest.raises(ValueError, match="not in the case file"):
        compare(cs, good + recs("A", {"zz": [True]}), good)


def test_report_is_deterministic():
    cs = cases(40)
    a = recs("A", {c.id: [(i * 7) % 5 > 1, i % 2 == 0] for i, c in enumerate(cs)})
    b = recs("B", {c.id: [(i * 3) % 5 > 1, i % 3 == 0] for i, c in enumerate(cs)})
    assert compare(cs, a, b, seed=1) == compare(cs, a, b, seed=1)
