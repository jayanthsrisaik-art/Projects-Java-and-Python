import pytest

from flaketriage.junit import JUnitError, module_of_path, module_of_test, parse_junit
from flaketriage.store import IngestConflict, connect, flaky_tests, ingest, load_repo

from conftest import SAMPLES

PROPS = """<properties>
  <property name="repo" value="r"/><property name="run_id" value="run-1"/>
  <property name="commit" value="abc"/><property name="seq" value="3"/>
  <property name="runner" value="ci-1"/>
  <property name="changed_paths" value="src/billing/a.py, src/cart/b.py"/>
</properties>"""


def test_parse_pytest_style_report():
    xml = f"""<testsuite name="pytest">{PROPS}
      <testcase classname="tests.test_billing" name="test_ok" time="0.5"/>
      <testcase classname="tests.test_billing.TestRefund" name="test_bad" time="1.25">
        <failure message="AssertionError: boom">traceback...</failure></testcase>
      <testcase classname="tests.test_cart" name="test_err" time="0.1">
        <error>ConnectionError: refused
more</error></testcase>
      <testcase classname="tests.test_cart" name="test_skip"><skipped/></testcase>
    </testsuite>"""
    run = parse_junit(xml)
    assert (run.run_id, run.attempt, run.seq, run.runner) == ("run-1", 1, 3, "ci-1")
    assert run.changed_paths == ["src/billing/a.py", "src/cart/b.py"]
    by_id = {r.test_id: r for r in run.results}
    assert by_id["tests/test_billing.py::test_ok"].status == "pass"
    bad = by_id["tests/test_billing.py::TestRefund::test_bad"]
    assert (bad.status, bad.duration, bad.message) == ("fail", 1.25, "AssertionError: boom")
    assert by_id["tests/test_cart.py::test_err"].message == "ConnectionError: refused"
    assert by_id["tests/test_cart.py::test_skip"].status == "skip"


@pytest.mark.parametrize("xml,err", [
    ("<testsuites><oops", "well-formed"),
    ("<html/>", "unexpected root"),
    ("<testsuites><testsuite/></testsuites>", "missing run properties"),
    (f"<testsuites>{PROPS.replace('value=\"3\"', 'value=\"x\"')}</testsuites>", "integers"),
    (f"<testsuites>{PROPS}<testsuite><testcase name='a' file='t.py'/>"
     f"<testcase name='a' file='t.py'/></testsuite></testsuites>", "duplicate"),
])
def test_parse_rejects_bad_reports(xml, err):
    with pytest.raises(JUnitError, match=err):
        parse_junit(xml)


def test_module_mapping():
    assert module_of_test("tests/test_billing.py::test_x") == "billing"
    assert module_of_test("tests/api/orders_test.py::T::test_y") == "orders"
    assert module_of_path("src/billing/refunds.py") == "billing"
    assert module_of_path("cart.py") == "cart"


def test_ingest_is_idempotent_and_detects_conflicts(tmp_path):
    conn = connect(tmp_path / "db.sqlite")
    xml = f"<testsuites>{PROPS}<testsuite><testcase name='a' file='t.py'/></testsuite></testsuites>"
    assert ingest(conn, parse_junit(xml)) is True
    assert ingest(conn, parse_junit(xml)) is False
    changed = xml.replace("<testcase name='a' file='t.py'/>",
                          "<testcase name='a' file='t.py'><failure message='x'/></testcase>")
    with pytest.raises(IngestConflict):
        ingest(conn, parse_junit(changed))
    other_repo = xml.replace('value="r"', 'value="other"').replace(
        'name="seq" value="3"', 'name="seq" value="3"/><property name="attempt" value="2"')
    with pytest.raises(IngestConflict, match="another repo"):
        ingest(conn, parse_junit(other_repo))
    assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 1


def test_load_repo_orders_by_seq_and_attempt(sample_db):
    runs = load_repo(sample_db, "shop")
    keys = [(r.seq, r.attempt) for r in runs]
    assert keys == sorted(keys) and len(runs) == 27
    assert load_repo(sample_db, "shop", max_seq=6)[-1].attempt == 2


def test_flaky_tests_sql(sample_db):
    rows = flaky_tests(sample_db, "shop")
    assert rows == [{
        "test_id": "tests/test_search.py::test_query_live_index", "runs": 24, "failures": 4,
        "failure_rate": round(4 / 24, 4), "passed_on_retry": 3, "failed_on_retry": 0,
    }]


def test_sample_files_parse():
    for path in sorted((SAMPLES / "junit").glob("*.xml")):
        assert parse_junit(path.read_bytes()).repo == "shop"
