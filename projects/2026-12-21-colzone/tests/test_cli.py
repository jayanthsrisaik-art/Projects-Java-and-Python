import json
import os
import subprocess
import sys

import pytest

from colzone.cli import main

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "..", "samples")


@pytest.fixture(scope="module")
def sample_czn(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("cli") / "events.czn")
    rc = main(["write", os.path.join(SAMPLES, "events.csv"), p, "--schema", os.path.join(SAMPLES, "schema.json"),
               "--row-group-size", "250", "--bloom", "user_id,sku"])
    assert rc == 0
    return p


def load_queries():
    with open(os.path.join(SAMPLES, "queries.json"), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.mark.parametrize("q", load_queries(), ids=lambda q: q["name"])
def test_sample_queries_match_expected_outputs(sample_czn, q, capsys):
    args = ["scan", sample_czn]
    if q.get("where"):
        args += ["--where", q["where"]]
    if q.get("select"):
        args += ["--select", q["select"]]
    assert main(args) == 0
    out = capsys.readouterr().out
    with open(os.path.join(SAMPLES, "expected", q["name"] + ".csv"), encoding="utf-8") as fh:
        assert out == fh.read()


@pytest.mark.parametrize("q", load_queries(), ids=lambda q: q["name"])
def test_sample_queries_agree_with_sqlite(sample_czn, q, capsys):
    rc = main(["verify", sample_czn, os.path.join(SAMPLES, "events.csv"), "--where", q.get("where") or ""])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["match"] is True


def test_count_and_inspect(sample_czn, capsys):
    assert main(["count", sample_czn]) == 0
    assert capsys.readouterr().out.strip() == "2000"
    assert main(["inspect", sample_czn]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["rows"] == 2000 and info["row_groups"] == 8
    assert info["columns"]["event_id"]["encodings"] == {"DELTA": 8}


def test_errors_exit_2(sample_czn, tmp_path, capsys):
    assert main(["scan", sample_czn, "--where", "country = 1"]) == 2
    bad = tmp_path / "bad.csv"
    bad.write_text("event_id,ts,event_date,user_id,country,event_type,sku,amount\n1,x,2026-11-01,1,US,view,,\n")
    assert main(["write", str(bad), str(tmp_path / "o.czn"), "--schema", os.path.join(SAMPLES, "schema.json")]) == 2
    assert "bad.csv:2" in capsys.readouterr().err
    assert not (tmp_path / "o.czn").exists()


def test_module_entrypoint(sample_czn):
    r = subprocess.run([sys.executable, "-m", "colzone", "count", sample_czn, "--where", "country = 'IS'"],
                       capture_output=True, text=True, cwd=os.path.join(HERE, ".."))
    assert r.returncode == 0 and r.stdout.strip().isdigit()
