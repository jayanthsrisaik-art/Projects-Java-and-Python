"""Input validation, stale-plan detection and the one-step --auto run."""
import json
from pathlib import Path

import pytest

from skewjoin.cli import main
from skewjoin.execute import BlanketSaltRouter, HashRouter
from skewjoin.plan import Plan, build_plan, profile, profile_pair
from skewjoin.table import Table

S = Path(__file__).resolve().parents[1] / "samples"
ORDERS, CUSTOMERS = str(S / "orders.csv"), str(S / "customers.csv")
JOIN = ["--left", ORDERS, "--left-key", "customer_id", "--right", CUSTOMERS, "--right-key", "customer_id"]
SWAPPED = ["--left", CUSTOMERS, "--left-key", "customer_id", "--right", ORDERS, "--right-key", "customer_id"]


@pytest.mark.parametrize("bad", [0, -3])
def test_routers_reject_non_positive_partitions(bad):
    with pytest.raises(ValueError, match="partitions"):
        HashRouter(bad, "inner")


def test_blanket_salt_rejects_zero_salts():
    with pytest.raises(ValueError, match="salts"):
        BlanketSaltRouter(4, "inner", 0)


@pytest.mark.parametrize("kwargs, msg", [({"output_weight": -1}, "output_weight"),
                                         ({"fragment_target": 0}, "fragment_target"),
                                         ({"fragment_target": 1.5}, "fragment_target")])
def test_build_plan_rejects_bad_tuning(kwargs, msg):
    p = profile(Table("t", ["k"], [("a",)]), "k", 1.0)
    with pytest.raises(ValueError, match=msg):
        build_plan(p, p, 4, "inner", **kwargs)


@pytest.mark.parametrize("text", ["not json", "[1, 2]", '{"partitions": 4}',
                                  '{"partitions": 4, "join_type": "inner", "output_weight": 1, '
                                  '"target": 1, "hot": [{"key": "a"}]}'])
def test_malformed_plan_json_gives_clear_error(text):
    with pytest.raises(ValueError, match="not a valid skewjoin plan"):
        Plan.from_json(text)


def test_plan_without_fingerprint_still_loads_and_skips_drift_check():
    plan = Plan.from_json('{"partitions": 4, "join_type": "left", "output_weight": 1, "target": 1}')
    assert plan.inputs == {} and plan.check_inputs(10, "k", 10, "k") == []


def test_check_inputs_flags_key_and_row_drift():
    left = Table("l", ["k", "j"], [("a", "x")] * 100)
    right = Table("r", ["k"], [("a",)] * 10)
    plan = build_plan(*profile_pair(left, "k", right, "k", 1.0), 4, "inner")
    assert plan.inputs == {"left": {"rows": 100, "key": "k"}, "right": {"rows": 10, "key": "k"}}
    assert plan.check_inputs(110, "k", 9, "k") == []          # within 20%
    problems = plan.check_inputs(200, "j", 10, "k")
    assert any("left key is 'j'" in p for p in problems)
    assert any("+100%" in p for p in problems)


def test_cli_missing_file_is_a_clean_error(capsys):
    assert main(["run", "--left", "nope.csv", "--left-key", "a",
                 "--right", CUSTOMERS, "--right-key", "customer_id"]) == 2
    err = capsys.readouterr().err
    assert "No such file" in err and "Traceback" not in err


def test_cli_zero_partitions_is_a_clean_error(capsys):
    assert main(["run", *JOIN, "--partitions", "0"]) == 2
    assert "partitions" in capsys.readouterr().err


def test_stale_plan_warns_and_strict_refuses(capsys):
    plan = str(S / "expected" / "plan.json")
    # swapped inputs: still a correct join (routing never depends on estimates) ...
    assert main(["run", *SWAPPED, "--plan", plan, "--verify"]) == 0
    captured = capsys.readouterr()
    assert "warning: stale plan" in captured.err
    assert json.loads(captured.out)["verified_against_sqlite"] is True
    # ... but --strict refuses to use it
    assert main(["run", *SWAPPED, "--plan", plan, "--strict"]) == 3


def test_auto_run_plans_in_memory_and_reports_estimate(capsys):
    assert main(["run", *JOIN, "--join", "left", "--partitions", "4", "--auto",
                 "--sample-rate", "1.0", "--verify"]) == 0
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    saved = json.loads((S / "expected" / "run_plan.json").read_text())
    assert out == saved  # same plan as `plan --sample-rate 1.0` + `run --plan`
    assert out["verified_against_sqlite"] and abs(out["estimate_error"]) < 0.05
    assert "hot 'C000024'" in captured.err


def test_auto_and_plan_are_mutually_exclusive(capsys):
    assert main(["run", *JOIN, "--auto", "--plan", str(S / "expected" / "plan.json")]) == 2
