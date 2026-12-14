from datetime import date

import pytest

from fiscalcal.calendar import CalendarConfig, load_config
from fiscalcal.dimension import build_rows, check_published, read_csv, validate_rows, write_csv
from conftest import ROOT

CONFIGS = sorted((ROOT / "configs").glob("*.toml"))


@pytest.mark.parametrize("path", CONFIGS, ids=lambda p: p.stem)
def test_generated_dimension_is_valid(path):
    cfg = load_config(path)
    rows = build_rows(cfg, date(2010, 1, 1), date(2031, 12, 31))
    assert validate_rows(cfg, rows) == []


def _rows():
    return build_rows(CalendarConfig(), date(2022, 6, 1), date(2025, 6, 1))


@pytest.mark.parametrize("tamper,expected", [
    (lambda rows: rows.pop(100), "not contiguous"),
    (lambda rows: rows[400].update(fiscal_week=rows[400]["fiscal_week"] + 1), "days"),
    (lambda rows: rows[10].update(comp_date_364="2021-06-13"), "different weekday"),
    (lambda rows: rows[10].update(fiscal_quarter=4), "quarter"),
    (lambda rows: next(r for r in rows if r["is_53rd_week"]).update(comp_date_364="2023-01-28"), "week 53"),
    (lambda rows: rows[50].update(is_53rd_week=1), "is_53rd_week"),
])
def test_validator_catches_tampering(tamper, expected):
    rows = _rows()
    assert validate_rows(CalendarConfig(), rows) == []
    tamper(rows)
    problems = validate_rows(CalendarConfig(), rows)
    assert any(expected in p for p in problems), problems


def test_validator_catches_wrong_pattern():
    rows = _rows()
    # Pretend the data was built for 4-4-5: the 4-5-4 rows violate it.
    problems = validate_rows(CalendarConfig(pattern=(4, 4, 5)), rows)
    assert any("pattern says" in p for p in problems)


def test_csv_roundtrip_and_sample_matches(tmp_path):
    nrf = load_config(ROOT / "configs" / "nrf_454.toml")
    rows = build_rows(nrf, date(2024, 1, 21), date(2024, 2, 10))
    text = write_csv(rows, tmp_path / "d.csv")
    assert text == (ROOT / "samples" / "expected" / "dim_date_week53.csv").read_text()
    back = read_csv(tmp_path / "d.csv")
    assert validate_rows(CalendarConfig(), back) == []
    assert [r["fiscal_week"] for r in back][:14] == ["52"] * 7 + ["53"] * 7


def test_published_calendar_check(tmp_path):
    assert check_published(CalendarConfig(), ROOT / "samples" / "nrf_published_years.csv") == []
    bad = tmp_path / "bad.csv"
    bad.write_text("fiscal_year,start,end,weeks\n2023,2023-01-29,2024-01-27,52\n2024,2024-02-04,2025-02-01,53\n")
    out = check_published(CalendarConfig(), bad)
    assert len(out) == 2 and "line 2" in out[0] and "53 weeks" in out[1]
