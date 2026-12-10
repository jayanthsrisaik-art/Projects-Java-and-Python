import json
from pathlib import Path

import pytest

from deltaview.cli import main
from deltaview.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "samples"
VIEWS = ["revenue_by_region", "daily_sku", "segment_buyers"]


@pytest.fixture(params=["ivm", "full"])
def db(tmp_path, request):
    path = str(tmp_path / "s.db")
    rc = main(["init", path, "--spec", str(S / "spec.json"), "--strategy", request.param,
               "--load", f"customers={S / 'customers.csv'}", "--load", f"orders={S / 'orders.csv'}"])
    assert rc == 0
    return path


def show(db, view, capsys):
    capsys.readouterr()
    assert main(["show", db, view, "--format", "csv"]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("view", VIEWS)
def test_initial_and_post_batch_views_match_expected_files(db, view, capsys):
    assert show(db, view, capsys) == (S / "expected" / f"initial_{view}.csv").read_text()
    assert main(["apply", db, str(S / "batch1_orders.jsonl"), str(S / "batch2_customers.jsonl")]) == 0
    assert show(db, view, capsys) == (S / "expected" / f"after_batches_{view}.csv").read_text()


def test_bad_batch_rejected_atomically_with_line_number(db, capsys):
    before = show(db, "daily_sku", capsys)
    assert main(["apply", db, str(S / "bad_batch.jsonl")]) == 2
    err = capsys.readouterr().err
    assert "line 2" in err and "expects INTEGER" in err
    assert show(db, "daily_sku", capsys) == before  # line 1 was not applied either


def test_replay_skipped_and_verify_passes(db, capsys):
    assert main(["apply", db, str(S / "batch1_orders.jsonl")]) == 0
    capsys.readouterr()
    assert main(["apply", db, str(S / "batch1_orders.jsonl")]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "skipped"
    assert main(["verify", db]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert main(["history", db]) == 0
    assert capsys.readouterr().out.count("changes=") == 1


def test_verify_exit_code_on_tampered_view(db, capsys):
    eng = Engine.open(db)
    eng.conn.execute('UPDATE "_mv_daily_sku" SET units = units + 1')
    eng.close()
    assert main(["verify", db]) == 1


def test_errors_exit_2(tmp_path, capsys):
    assert main(["show", str(tmp_path / "nope.db"), "x"]) == 2
    bad = tmp_path / "spec.json"
    bad.write_text('{"tables": {}}')
    assert main(["init", str(tmp_path / "a.db"), "--spec", str(bad)]) == 2
    assert "non-empty 'tables'" in capsys.readouterr().err


def test_csv_header_mismatch(tmp_path, capsys):
    csv = tmp_path / "c.csv"
    csv.write_text("customer_id,region\n1,north\n")
    rc = main(["init", str(tmp_path / "a.db"), "--spec", str(S / "spec.json"), "--load", f"customers={csv}"])
    assert rc == 2 and "header" in capsys.readouterr().err


def test_quick_bench_runs_and_reports(tmp_path, capsys):
    assert main(["bench", "--quick", "--out", str(tmp_path)]) == 0
    res = json.loads((tmp_path / "bench.json").read_text())
    ss = res["steady_state"][0]
    assert ss["ivm"]["batches_matching_recompute"] == ss["batches"]
    assert ss["full"]["batches_matching_recompute"] == ss["batches"]
    assert ss["naive"]["batches_matching_recompute"] < ss["batches"]
    dim = res["dimension_fanout"]
    assert all(r["ivm_ok"] for r in dim)
    assert dim[1]["affected_rows"] == 0  # email-only updates fan out to nothing
    assert (tmp_path / "bench.md").read_text().startswith("# deltaview benchmark")
