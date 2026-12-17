import csv

from treeroll.cli import main


def read(path):
    with open(path, newline="") as fh:
        return list(csv.reader(fh))


def test_build_and_rollups_reproduce_samples(tmp_path, samples):
    db = tmp_path / "w.db"
    closure = tmp_path / "closure.csv"
    assert main(["build", "--events", str(samples / "clean/hierarchy_events.csv"),
                 "--facts", str(samples / "clean/facts.csv"), "--db", str(db),
                 "--closure-csv", str(closure)]) == 0
    assert read(closure) == read(samples / "expected_closure.csv")
    for mode, extra, name in [("was", [], "expected_rollup_was_year.csv"),
                              ("is", ["--as-of", "2025-02-04"], "expected_rollup_is_year.csv")]:
        out = tmp_path / name
        assert main(["rollup", "--db", str(db), "--mode", mode, "--grain", "year",
                     "--out", str(out), *extra]) == 0
        assert read(out) == read(samples / name)


def test_dirty_feed_is_refused_then_built_with_skips(tmp_path, samples, capsys):
    args = ["build", "--events", str(samples / "dirty/hierarchy_events.csv"),
            "--facts", str(samples / "dirty/facts.csv"), "--db", str(tmp_path / "d.db")]
    assert main(args) == 1
    assert "refusing to build" in capsys.readouterr().out
    q = tmp_path / "q.csv"
    assert main(args + ["--skip-bad-days", "--quarantine-csv", str(q)]) == 0
    assert read(q) == read(samples / "expected_quarantine_dirty.csv")


def test_validate_output_matches_sample(samples, capsys):
    assert main(["validate", "--events", str(samples / "dirty/hierarchy_events.csv")]) == 1
    assert capsys.readouterr().out == (samples / "expected_validate_dirty.txt").read_text()
    assert main(["validate", "--events", str(samples / "clean/hierarchy_events.csv")]) == 0


def test_verify_and_input_errors(tmp_path, samples, capsys):
    assert main(["verify", "--events", str(samples / "clean/hierarchy_events.csv"),
                 "--facts", str(samples / "clean/facts.csv")]) == 0
    assert "all checks passed" in capsys.readouterr().out
    bad = tmp_path / "bad.csv"
    bad.write_text("node_id,parent_id,valid_from,action\na,,2024-01-01,explode\n")
    assert main(["validate", "--events", str(bad)]) == 2
