import csv
import shutil
from datetime import date, timedelta

import pytest

from fiscalcal import warehouse
from fiscalcal.calendar import CalendarConfig
from conftest import ROOT

S = ROOT / "samples"
NRF = CalendarConfig()


@pytest.fixture()
def con():
    c = warehouse.connect(":memory:")
    warehouse.load(c, NRF, S / "stores.csv", S / "sales.csv")
    yield c
    c.close()


def _read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def reference_comps(method, all_stores=False):
    """Pure-Python recomputation from the raw CSVs and SQL-independent windows."""
    stores = {r["store_id"]: r for r in _read(S / "stores.csv")}
    sales = {(r["store_id"], r["date"]): float(r["sales"]) for r in _read(S / "sales.csv")}
    out = {}
    for w in _read(S / "expected" / f"comps_{method}.csv"):
        def total(a, b, ids):
            d, s = date.fromisoformat(a), 0.0
            while d <= date.fromisoformat(b):
                s += sum(sales.get((i, d.isoformat()), 0.0) for i in ids)
                d += timedelta(days=1)
            return s
        ids = [i for i, st in stores.items()
               if all_stores or (st["open_date"] <= w["prev_start"]
                                 and (not st["close_date"] or st["close_date"] > w["cur_end"]))]
        out[w["label"]] = total(w["cur_start"], w["cur_end"], ids) / total(w["prev_start"], w["prev_end"], ids) - 1
    return out


@pytest.mark.parametrize("method", warehouse.METHODS)
def test_comps_match_expected_sample_output(con, method):
    got = warehouse.comps(con, method)
    exp = _read(S / "expected" / f"comps_{method}.csv")
    assert [r["label"] for r in got] == [r["label"] for r in exp]
    for g, e in zip(got, exp):
        for k in ("cur_start", "cur_end", "prev_start", "prev_end"):
            assert g[k] == e[k]
        assert g["stores"] == int(e["stores"])
        assert g["growth"] == pytest.approx(float(e["growth"]), abs=1e-6)


@pytest.mark.parametrize("method", warehouse.METHODS)
@pytest.mark.parametrize("all_stores", [False, True])
def test_sql_matches_python_reference(con, method, all_stores):
    ref = reference_comps(method, all_stores)
    got = {r["label"]: r["growth"] for r in warehouse.comps(con, method, all_stores=all_stores)}
    assert got.keys() == ref.keys()
    for k in ref:
        assert got[k] == pytest.approx(ref[k], rel=1e-9, abs=1e-12)


def test_window_shapes(con):
    rows = [dict(r) for r in con.execute("SELECT * FROM comp_window")]
    for w in rows:
        cs, ce = date.fromisoformat(w["cur_start"]), date.fromisoformat(w["cur_end"])
        ps, pe = date.fromisoformat(w["prev_start"]), date.fromisoformat(w["prev_end"])
        if w["method"] in ("fiscal_restated", "fiscal_year_restated"):
            assert (cs - ps).days == 364 and (ce - pe).days == 364
            assert ps.weekday() == cs.weekday()
        if w["method"] == "calendar_month":
            assert cs.day == 1 and ps.day == 1 and (ce + timedelta(days=1)).day == 1
    p12 = {w["label"]: w for w in rows if w["method"] == "fiscal_unrestated" and w["label"].endswith("P12")}
    w = p12["FY2023-P12"]
    assert (date.fromisoformat(w["cur_end"]) - date.fromisoformat(w["cur_start"])).days + 1 == 35
    restated = {w["label"]: w for w in rows if w["method"] == "fiscal_restated"}
    assert restated["FY2023-P12"]["cur_end"] == "2024-01-27"   # week 53 excluded
    assert restated["FY2024-P01"]["prev_start"] == "2023-02-05"  # shifted one week


def test_comp_store_rule(con):
    by = {r["label"]: r for r in warehouse.comps(con, "fiscal_restated")}
    allst = {r["label"]: r for r in warehouse.comps(con, "fiscal_restated", all_stores=True)}
    # S003 opened 2022-04-29: not comp in FY2023-P03 (prior window starts 2022-04-03), comp in P04.
    assert by["FY2023-P03"]["stores"] == 4 and by["FY2023-P04"]["stores"] == 5
    # S006 opened 2023-05-03 and closed 2024-06-23: comp only in FY2024-P04
    # (prior window starts 2023-05-07, current window ends 2024-06-01).
    assert [k for k, r in by.items() if r["stores"] == 6] == ["FY2024-P04"]
    assert allst["FY2023-P03"]["stores"] == 6


def test_only_windows_covered_by_sales_are_reported(con):
    labels = [r["label"] for r in warehouse.comps(con, "fiscal_restated")]
    assert labels[0] == "FY2023-P01" and labels[-1] == "FY2024-P12"


def test_reload_is_idempotent_and_failed_load_leaves_warehouse_unchanged(tmp_path):
    db = tmp_path / "w.sqlite"
    c = warehouse.connect(db)
    warehouse.load(c, NRF, S / "stores.csv", S / "sales.csv")
    first = warehouse.comps(c, "fiscal_restated")
    warehouse.load(c, NRF, S / "stores.csv", S / "sales.csv")
    assert warehouse.comps(c, "fiscal_restated") == first
    with pytest.raises(warehouse.LoadError) as err:
        warehouse.load(c, NRF, S / "stores.csv", S / "bad_sales.csv")
    assert len(err.value.problems) == 6
    assert c.execute("SELECT COUNT(*) FROM fact_sales").fetchone()[0] == 5823
    assert warehouse.comps(c, "fiscal_restated") == first
    c.close()


def test_store_file_validation(tmp_path):
    p = tmp_path / "stores.csv"
    p.write_text("store_id,open_date,close_date\nA,2023-01-01,2022-01-01\nA,2023-01-01,\n,2023-01-01,\n")
    with pytest.raises(warehouse.LoadError) as err:
        warehouse.read_stores(p)
    text = str(err.value)
    assert "not after" in text and "duplicate" in text and "empty store_id" in text
    q = tmp_path / "missing.csv"
    q.write_text("store_id,open\nA,2023-01-01\n")
    with pytest.raises(warehouse.LoadError):
        warehouse.read_stores(q)


def test_unknown_method_rejected(con):
    with pytest.raises(ValueError):
        warehouse.comps(con, "weekly")
