import numpy as np
import pandas as pd
import pytest

from sumcast.hierarchy import DataError, Hierarchy, panel_from_frame


def test_summing_matrix_structure(hier):
    s = hier.summing_matrix()
    assert s.shape == (1 + 2 + 5, 5)
    assert hier.nodes == ["total", "a", "b", "s1", "s2", "s3", "s4", "s5"]
    np.testing.assert_array_equal(s[0], np.ones(5))
    np.testing.assert_array_equal(s[1], [1, 1, 0, 0, 0])
    np.testing.assert_array_equal(s[2], [0, 0, 1, 1, 1])
    np.testing.assert_array_equal(s[3:], np.eye(5))
    assert hier.parents[:4] == [None, "total", "total", "a"]


def test_aggregate_matches_manual_sums(hier):
    b = np.array([[1.0, 2, 3, 4, 5], [0, 0, 1, 0, 0]])
    a = hier.aggregate(b)
    np.testing.assert_allclose(a[:, 0], [15, 1])
    np.testing.assert_allclose(a[:, 1], [3, 0])
    np.testing.assert_allclose(a[:, 2], [12, 1])


def test_store_in_two_regions_rejected():
    with pytest.raises(DataError, match="appears in regions"):
        Hierarchy.from_pairs([("a", "s1"), ("b", "s1")])


def test_name_clash_rejected():
    with pytest.raises(DataError, match="share a name"):
        Hierarchy.from_pairs([("a", "a")])
    with pytest.raises(DataError, match="reserved"):
        Hierarchy.from_pairs([("total", "s1")])


def _frame(rows):
    return pd.DataFrame(rows, columns=["date", "region", "store", "sales"])


def test_missing_rows_become_zero_and_are_counted():
    df = _frame([
        ("2024-01-01", "a", "s1", 5), ("2024-01-02", "a", "s1", 6), ("2024-01-03", "a", "s1", 7),
        ("2024-01-03", "b", "s2", 2),  # s2 opens on day 3
    ])
    p = panel_from_frame(df)
    assert p.filled_zero_rows == 2
    np.testing.assert_allclose(p.bottom, [[5, 0], [6, 0], [7, 2]])
    np.testing.assert_allclose(p.all_series[:, 0], [5, 6, 9])


@pytest.mark.parametrize(
    "rows, match",
    [
        ([("2024-01-01", "a", "s1", -1)], "non-negative"),
        ([("2024-01-01", "a", "s1", 1), ("2024-01-01", "a", "s1", 2)], "duplicate"),
        ([("01/02/2024", "a", "s1", 1)], "YYYY-MM-DD"),
        ([("2024-01-01", "a", "s1", "x")], "non-numeric"),
        ([("2024-01-01", "a", "", 1)], "empty store"),
    ],
)
def test_bad_input_rejected(rows, match):
    with pytest.raises(DataError, match=match):
        panel_from_frame(_frame(rows))


def test_missing_column_rejected():
    with pytest.raises(DataError, match="missing columns"):
        panel_from_frame(pd.DataFrame({"date": ["2024-01-01"], "store": ["s1"], "sales": [1]}))
