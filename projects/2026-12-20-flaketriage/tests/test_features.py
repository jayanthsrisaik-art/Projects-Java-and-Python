import json
import math

import pytest

from flaketriage.features import FEATURES, FeatureBuilder, build_features, message_kind, signature
from flaketriage.junit import Run, TestResult
from flaketriage.service import failure_rows_for_run
from flaketriage.store import load_repo

from conftest import SAMPLES


def run(seq, attempt=1, results=(), changed=(), runner="r1", repo="x"):
    return Run(run_id=f"{repo}-{seq}", attempt=attempt, repo=repo, commit=f"c{seq}", seq=seq,
               runner=runner, changed_paths=list(changed),
               results=[TestResult(t, s, d, m) for t, s, d, m in results])


P = lambda t, d=1.0: (t, "pass", d, "")  # noqa: E731
F = lambda t, m="AssertionError: x", d=1.0: (t, "fail", d, m)  # noqa: E731


@pytest.mark.parametrize("msg,kind", [
    ("Failed: Timeout >30.0s", "timeout"),
    ("requests.exceptions.ConnectionError: Max retries exceeded", "network"),
    ("OSError: [Errno 28] No space left on device", "resource"),
    ("AssertionError: assert 1 == 2", "assertion"),
    ("KeyError: 'x'", "exception"),
    ("", "other"),
])
def test_message_kind(msg, kind):
    assert message_kind(msg) == kind


def test_signature_ignores_numbers_and_quoted_values():
    assert signature("AssertionError: assert 3 == 17") == signature("AssertionError: assert 5 == 12")
    assert signature("KeyError: 'field_3'") == signature("KeyError: 'other'")
    assert signature("Timeout >30.0s") != signature("AssertionError: assert 1 == 2")


def test_hand_computed_history_features():
    fb = FeatureBuilder("x")
    fb.feed(run(1, results=[P("tests/test_a.py::t", 2.0)], changed=["src/b/x.py"]))
    rows = fb.feed(run(2, results=[F("tests/test_a.py::t", "Failed: Timeout", 30.0)]))
    assert len(rows) == 1
    fb.feed(run(2, attempt=2, results=[P("tests/test_a.py::t")]))
    fb.feed(run(3, results=[P("tests/test_a.py::t", 2.0)], changed=["src/a/y.py"]))
    rows = fb.feed(run(4, results=[F("tests/test_a.py::t", "Failed: Timeout", 30.0),
                                   F("tests/test_a.py::u")], changed=["src/a/z.py"]))
    assert [r.test_id for r in rows] == ["tests/test_a.py::t", "tests/test_a.py::u"]
    row = rows[0]
    f = row.features
    assert f["log_hist_runs"] == pytest.approx(math.log1p(3))
    assert f["hist_fail_rate"] == pytest.approx(1 / 3)
    assert f["hist_flip_rate"] == pytest.approx(1.0)       # pass->fail->pass
    assert f["log_retry_pass"] == pytest.approx(math.log1p(1))
    assert f["retry_pass_frac"] == 1.0
    assert f["prev_failed"] == 0.0
    assert f["touches_module"] == 1.0
    assert f["log_other_failures"] == pytest.approx(math.log1p(1))
    assert f["same_module_failures"] == 1.0
    assert f["log_duration_ratio"] == pytest.approx(math.log(30.01 / 2.01))
    assert f["log_sig_seen"] == pytest.approx(math.log1p(1))
    assert f["sig_retry_pass_frac"] == 1.0
    assert f["msg_timeout"] == 1.0
    assert set(f) == set(FEATURES)


def test_retry_of_current_run_never_leaks_into_its_features():
    base = [run(1, results=[P("tests/test_a.py::t")]),
            run(2, results=[F("tests/test_a.py::t")])]
    with_pass = build_features(base + [run(2, attempt=2, results=[P("tests/test_a.py::t")])])
    with_fail = build_features(base + [run(2, attempt=2, results=[F("tests/test_a.py::t")])])
    assert with_pass[0].features == with_fail[0].features
    assert (with_pass[0].retry_status, with_fail[0].retry_status) == ("pass", "fail")


def test_features_do_not_change_when_future_runs_are_added(small_world):
    """Point-in-time check on real simulated data: truncating history at seq k gives the
    same features for every failure at or before k."""
    conn, _, rows_by_repo, _ = small_world
    repo = sorted(rows_by_repo)[0]
    full = {(r.run_id, r.test_id): r.features for r in rows_by_repo[repo]}
    cut = build_features(load_repo(conn, repo, max_seq=120))
    assert len(cut) > 50
    for r in cut:
        assert r.features == full[(r.run_id, r.test_id)]


def test_feed_rejects_out_of_order_runs():
    fb = FeatureBuilder("x")
    fb.feed(run(5))
    with pytest.raises(ValueError):
        fb.feed(run(4))
    with pytest.raises(ValueError):
        fb.feed(run(6, repo="y"))


def test_sample_features_match_expected(sample_db):
    expected = json.loads((SAMPLES / "expected" / "features_shop-run-0024.json").read_text())
    rows = failure_rows_for_run(sample_db, "shop-run-0024")
    got = [{"test_id": r.test_id, "features": {k: round(v, 6) for k, v in r.features.items()},
            "evidence": r.evidence} for r in rows]
    assert got == expected
