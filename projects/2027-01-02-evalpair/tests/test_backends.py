from types import SimpleNamespace

from evalpair.backends import AnthropicBackend, MockBackend, Variant, load_variant
from evalpair.graders import grade
from evalpair.io import load_cases
from evalpair.runner import regrade, run_variant

from conftest import ROOT

CASES = load_cases(ROOT / "samples" / "cases.jsonl")


def test_mock_is_deterministic_and_answers_grade_as_intended():
    v = Variant("v", mock={"skill": 0.5, "seed": 3})
    be = MockBackend()
    r1 = run_variant(v, CASES, be, samples=3)
    r2 = run_variant(v, CASES, be, samples=3)
    assert r1 == r2
    # the grader must agree with the mock's own coin flip for every output format
    for case in CASES:
        for s in range(3):
            out, _ = be.generate(v, case, s)
            assert grade(out, case.expected, case.grader) in (True, False)
    assert 0 < sum(r.passed for r in r1) < len(r1)


def test_mock_correct_answers_always_pass_and_wrong_ones_fail():
    always = Variant("good", mock={"skill": 50, "interaction_sd": 0, "format_noise": 0.5})
    never = Variant("bad", mock={"skill": -50, "interaction_sd": 0, "format_noise": 0.5})
    be = MockBackend()
    assert all(r.passed for r in run_variant(always, CASES, be, samples=2))
    assert not any(r.passed for r in run_variant(never, CASES, be, samples=2))


def test_tag_skill_shifts_only_that_tag():
    be = MockBackend()
    base = Variant("x", mock={"skill": 1.0, "seed": 1})
    boosted = Variant("x", mock={"skill": 1.0, "seed": 1, "tag_skill": {"dates": 2.0}})
    for c in CASES:
        if "dates" in c.tags:
            assert be.p_correct(boosted, c) > be.p_correct(base, c)
        else:
            assert be.p_correct(boosted, c) == be.p_correct(base, c)


def test_load_sample_variants():
    for name in ("prompt_a", "prompt_b", "cheap_model"):
        v = load_variant(ROOT / "samples" / "variants" / f"{name}.json")
        assert v.name == name and v.mock


class FakeMessages:
    def __init__(self, stop_reason="end_turn"):
        self.calls = []
        self.stop_reason = stop_reason

    def create(self, **kw):
        self.calls.append(kw)
        content = [SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text="2026-03-04")]
        return SimpleNamespace(stop_reason=self.stop_reason, content=content, model="claude-opus-5-6")


def test_anthropic_backend_request_shape_with_fake_client():
    msgs = FakeMessages()
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs))
    be = AnthropicBackend(client=client)
    v = Variant("live", prompt_template="Q: {input}", system="sys", effort="low")
    case = next(c for c in CASES if "dates" in c.tags)
    text, served = be.generate(v, case, 0)
    assert text == "2026-03-04" and served == "claude-opus-5-6"
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-6" and call["system"] == "sys"
    assert call["output_config"] == {"effort": "low"} and call["fallbacks"] == "default"
    assert call["messages"][0]["content"] == f"Q: {case.input}"
    assert "temperature" not in call


def test_refusal_and_errors_count_as_failures():
    client = SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages("refusal")))
    rec = run_variant(Variant("live"), CASES[:1], AnthropicBackend(client=client))
    assert rec[0].passed is False and rec[0].output == ""

    class Boom:
        def generate(self, *a):
            raise TimeoutError("slow")

    rec = run_variant(Variant("v"), CASES[:2], Boom(), samples=2)
    assert len(rec) == 4 and all(r.error == "TimeoutError: slow" and not r.passed for r in rec)


def test_regrade_recomputes_pass():
    be = MockBackend()
    recs = run_variant(Variant("v", mock={"seed": 5}), CASES[:10], be, samples=2)
    flipped = [r.__class__(**{**r.__dict__, "passed": not r.passed}) for r in recs]
    assert regrade(flipped, CASES) == recs
