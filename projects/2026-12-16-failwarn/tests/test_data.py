import pandas as pd
import pytest

from failwarn import data


def test_roundtrip(tmp_path, fleet):
    data.save(fleet, tmp_path)
    t = data.load(tmp_path)
    assert len(t.telemetry) == len(fleet.telemetry)
    assert "cause" not in t.failures.columns  # failure cause is hidden truth
    assert t.telemetry["date"].dtype.kind == "M"


def _tables(fleet):
    return data.Tables(fleet.machines, fleet.telemetry, fleet.failures[["machine_id", "date"]],
                       fleet.maintenance)


def test_rejects_duplicates_unknown_machines_and_failure_day_telemetry(fleet):
    t = _tables(fleet)
    dup = data.Tables(t.machines, pd.concat([t.telemetry, t.telemetry.head(1)]), t.failures,
                      t.maintenance)
    with pytest.raises(data.DataError, match="duplicate telemetry"):
        data.validate(dup)
    ghost = t.failures.head(1).assign(machine_id="NOPE")
    with pytest.raises(data.DataError, match="unknown machine"):
        data.validate(data.Tables(t.machines, t.telemetry, pd.concat([t.failures, ghost]),
                                  t.maintenance))
    row = t.telemetry.iloc[[100]]
    clash = pd.DataFrame({"machine_id": row["machine_id"], "date": row["date"]})
    with pytest.raises(data.DataError, match="failure day"):
        data.validate(data.Tables(t.machines, t.telemetry, pd.concat([t.failures, clash]),
                                  t.maintenance))


def test_missing_file(tmp_path):
    with pytest.raises(data.DataError, match="missing"):
        data.load(tmp_path)
