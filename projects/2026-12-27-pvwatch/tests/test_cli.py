import json

from pvwatch import cli


def test_cli_end_to_end(tmp_path, capsys):
    d = tmp_path / "fleet"
    db = str(tmp_path / "pv.db")
    assert cli.main(["simulate", "--out", str(d), "--seed", "3", "--sites", "4", "--regions", "1",
                     "--days", "150", "--train-days", "120"]) == 0
    capsys.readouterr()
    assert cli.main(["ingest", "--db", db, "--sites", str(d / "sites.csv"), "--weather", str(d / "weather.csv"),
                     "--telemetry", str(d / "telemetry.csv")]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["sites"] == 4 and rep["telemetry"]["inserted"] > 1000
    assert cli.main(["score", "--db", db]) == 2  # no train_end yet
    capsys.readouterr()
    assert cli.main(["score", "--db", db, "--train-end", "2025-05-01"]) == 0
    assert set(json.loads(capsys.readouterr().out)["alerts"]) == {"ml", "prior", "peer"}
    assert cli.main(["alerts", "--db", db, "--format", "json"]) == 0
    assert isinstance(json.loads(capsys.readouterr().out), list)
    assert cli.main(["sites", "--db", db]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 4
