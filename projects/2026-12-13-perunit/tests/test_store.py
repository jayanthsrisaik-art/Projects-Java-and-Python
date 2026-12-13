import pytest

from perunit import store
from perunit.model import RoleModel

ROWS = [
    {"store": "a", "sku": "1", "observed_at": "2026-12-01", "title": "Coffee Beans 1kg", "price": "20.00", "group": "coffee"},
    {"store": "a", "sku": "2", "observed_at": "2026-12-01", "title": "Ground Coffee 500g", "price": "8.00", "group": "coffee"},
    {"store": "b", "sku": "9", "observed_at": "2026-12-01", "title": "Coffee Pods 4 x 10 Pods", "price": "10.00", "group": "coffee"},
    {"store": "b", "sku": "3", "observed_at": "2026-12-01", "title": "Espresso Beans 2 x 250g", "price": "6.00", "group": "coffee"},
]


@pytest.fixture
def con(tmp_path):
    return store.connect(tmp_path / "t.db")


def test_ingest_is_idempotent(con, small_model):
    r1 = store.ingest_rows(con, ROWS, "f.csv", small_model)
    assert (r1.inserted, r1.parsed, r1.rejected) == (4, 4, 0)
    r2 = store.ingest_rows(con, ROWS, "f.csv", small_model)
    assert (r2.inserted, r2.updated, r2.unchanged, r2.parsed) == (0, 0, 4, 0)
    assert con.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 4


def test_invalid_rows_are_rejected_with_reasons(con, small_model):
    bad = [
        {"store": "a", "sku": "x", "observed_at": "d", "title": "", "price": "1", "group": "g"},
        {"store": "a", "sku": "y", "observed_at": "d", "title": "Cola 2 L", "price": "free", "group": "g"},
        {"store": "a", "sku": "z", "observed_at": "d", "title": "Cola 2 L", "price": "0", "group": "g"},
        {"store": "a", "sku": "w", "observed_at": "d", "title": "Cola 2 L", "price": "nan", "group": "g"},
    ]
    rep = store.ingest_rows(con, bad, "bad.csv", small_model)
    assert rep.rejected == 4 and rep.inserted == 0
    reasons = [r[0] for r in con.execute("SELECT reason FROM rejects ORDER BY line")]
    assert reasons[0] == "missing title"
    assert "not a number" in reasons[1] and "positive" in reasons[2] and "positive" in reasons[3]


def test_changed_listing_is_updated_and_reparsed(con, small_model):
    store.ingest_rows(con, ROWS, "f.csv", small_model)
    changed = [dict(ROWS[0], title="Coffee Beans 2kg")]
    rep = store.ingest_rows(con, changed, "f2.csv", small_model)
    assert (rep.updated, rep.parsed) == (1, 1)
    total = con.execute("SELECT total FROM parsed WHERE store='a' AND sku='1'").fetchone()[0]
    assert total == pytest.approx(2000.0)


def test_new_model_version_triggers_reparse(con, small_model, tmp_path):
    store.ingest_rows(con, ROWS, "f.csv", small_model)
    other = RoleModel.load(_save(small_model, tmp_path))
    other.threshold = 0.42  # changes the fingerprint
    assert store.reparse(con, other) == 4
    assert store.reparse(con, other) == 0


def _save(m, tmp_path):
    p = tmp_path / "m.pkl"
    m.save(p)
    return p


def test_compare_ranks_by_unit_price_and_excludes_other_dimensions(con, small_model):
    store.ingest_rows(con, ROWS, "f.csv", small_model)
    res = store.compare(con, "coffee")
    assert res["dimension"] == "mass" and res["basis"] == "per 100 g"
    # per 100 g: sku 3 = 6.00 / 500 g = 1.20, sku 2 = 8.00 / 500 g = 1.60, sku 1 = 20.00 / 1 kg = 2.00
    assert [r["sku"] for r in res["ranked"]] == ["3", "2", "1"]
    assert [r["unit_price"] for r in res["ranked"]] == [1.2, 1.6, 2.0]
    assert [r["unit_price"] for r in res["ranked"]] == sorted(r["unit_price"] for r in res["ranked"])
    assert res["excluded"] == [{
        "store": "b", "sku": "9", "title": "Coffee Pods 4 x 10 Pods", "price": 10.0, "dim": "count",
        "confidence": res["excluded"][0]["confidence"], "excluded_reason": "sold by count, not comparable",
    }]


def test_compare_uses_latest_observation_and_skips_review(con, small_model):
    store.ingest_rows(con, ROWS, "f.csv", small_model)
    newer = [dict(ROWS[0], observed_at="2026-12-08", price="5.00")]
    store.ingest_rows(con, newer, "f2.csv", small_model)
    res = store.compare(con, "coffee")
    first = res["ranked"][0]
    assert (first["sku"], first["price"]) == ("1", 5.0)
    assert sum(r["sku"] == "1" for r in res["ranked"]) == 1
    con.execute("UPDATE parsed SET needs_review = 1 WHERE sku = '2'")
    res = store.compare(con, "coffee")
    assert "2" not in [r["sku"] for r in res["ranked"]]
    assert {"sku": "2", "reason": "needs review"} in [{"sku": r["sku"], "reason": r["excluded_reason"]} for r in res["excluded"]]
    assert [r["sku"] for r in store.review_queue(con)] == ["2"]


def test_missing_columns_are_an_error(con, small_model):
    with pytest.raises(ValueError, match="missing columns"):
        store.ingest_csv_text(con, "store,sku\na,1\n", "x.csv", small_model)
