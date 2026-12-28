import pytest

from punchclock import ingest

HEADER = "employee_id,site_tz,local_time,utc_offset,kind,source\n"


def test_rejects_carry_line_numbers_and_reasons():
    text = HEADER + ("E1,America/New_York,2026-10-26 09:00,,IN,badge\n"
                     ",America/New_York,2026-10-26 09:00,,IN,badge\n"
                     "E1,Nowhere/City,2026-10-26 09:00,,IN,badge\n"
                     "E1,America/New_York,2026-10-26 9am,,IN,badge\n"
                     "E1,America/New_York,2026-10-26 09:00,+5,IN,badge\n"
                     "E1,America/New_York,2026-10-26 09:00,,LUNCH,badge\n")
    punches, rejects = ingest.parse_rows(text)
    assert len(punches) == 1
    assert [r.line for r in rejects] == [3, 4, 5, 6, 7]
    assert "employee_id" in rejects[0].reason and "site_tz" in rejects[1].reason
    assert "local_time" in rejects[2].reason and "utc_offset" in rejects[3].reason and "kind" in rejects[4].reason


def test_offsets_kinds_and_bom():
    text = "\ufeff" + HEADER + ("E1,Europe/London,2026-10-25T01:30:00,+00:00,o,mobile\n"
                                "E1,Europe/London,2026-10-25 02:30,Z,,badge\n"
                                "E1,Asia/Kolkata,2026-10-25 09:00,+0530,I,\n")
    punches, rejects = ingest.parse_rows(text)
    assert not rejects
    assert [p.kind for p in punches] == ["OUT", None, "IN"]
    assert [p.utc_offset_seconds for p in punches] == [0, 0, 19800]
    assert punches[2].source == "unknown"


def test_missing_required_column_is_an_error():
    with pytest.raises(ValueError, match="site_tz"):
        ingest.parse_rows("employee_id,local_time\nE1,2026-01-01 09:00\n")


def test_reloading_a_file_is_a_no_op(tmp_path):
    text = HEADER + "E1,America/New_York,2026-10-26 09:00,,IN,badge\nE1,America/New_York,2026-10-26 17:00,,OUT,badge\n"
    punches, rejects = ingest.parse_rows(text)
    conn = ingest.connect(tmp_path / "p.db")
    first = ingest.load(conn, punches, rejects, "a.csv")
    second = ingest.load(conn, punches, rejects, "a.csv")
    assert first["inserted"] == 2 and second["inserted"] == 0
    assert len(ingest.read_punches(conn)) == 2
