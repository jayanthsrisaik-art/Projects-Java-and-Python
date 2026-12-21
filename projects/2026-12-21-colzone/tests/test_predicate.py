import pytest

from colzone.datagen import SCHEMA
from colzone.predicate import ChunkStats, Cond, PredicateError, parse_where, stats_may_match, to_sql
from colzone.schema import date_to_days


def test_parse_all_forms():
    conds = parse_where(
        "country = 'O''Neil' AND amount >= 10.5 AND user_id BETWEEN 1 AND 9 AND event_type IN ('view', 'cart') "
        "AND sku NOT IN ('A') AND amount IS NULL AND sku IS NOT NULL AND event_date < '2026-11-03' AND ts <> 5",
        SCHEMA,
    )
    assert conds == [
        Cond("country", "=", "O'Neil"),
        Cond("amount", ">=", 10.5),
        Cond("user_id", "between", (1, 9)),
        Cond("event_type", "in", ("view", "cart")),
        Cond("sku", "not_in", ("A",)),
        Cond("amount", "is_null"),
        Cond("sku", "not_null"),
        Cond("event_date", "<", date_to_days("2026-11-03")),
        Cond("ts", "!=", 5),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "nope = 1",
        "country = 3",
        "amount = 'x'",
        "event_date = 20000",
        "event_date = '2026-13-01'",
        "country = 'US' OR country = 'DE'",
        "country 'US'",
        "country = 'US' AND",
        "country = 'US' ;",
    ],
)
def test_parse_errors(bad):
    with pytest.raises(PredicateError):
        parse_where(bad, SCHEMA)


def test_empty_where_is_no_filter():
    assert parse_where(None, SCHEMA) == [] and parse_where("  ", SCHEMA) == []


S = ChunkStats(rows=100, nulls=10, min=10, max=20)
ALL_NULL = ChunkStats(rows=100, nulls=100, min=None, max=None)


@pytest.mark.parametrize(
    "cond,expected",
    [
        (Cond("x", "=", 15), True),
        (Cond("x", "=", 21), False),
        (Cond("x", "=", 9), False),
        (Cond("x", "<", 10), False),
        (Cond("x", "<=", 10), True),
        (Cond("x", ">", 20), False),
        (Cond("x", ">=", 20), True),
        (Cond("x", "between", (21, 30)), False),
        (Cond("x", "between", (0, 10)), True),
        (Cond("x", "between", (15, 12)), False),
        (Cond("x", "in", (1, 25)), False),
        (Cond("x", "in", (1, 12)), True),
        (Cond("x", "!=", 15), True),
        (Cond("x", "is_null"), True),
        (Cond("x", "not_null"), True),
    ],
)
def test_zone_map_pruning(cond, expected):
    assert stats_may_match(cond, S) is expected


def test_pruning_edge_cases():
    const = ChunkStats(rows=5, nulls=0, min=7, max=7)
    assert not stats_may_match(Cond("x", "!=", 7), const)
    assert not stats_may_match(Cond("x", "not_in", (7, 8)), const)
    assert not stats_may_match(Cond("x", "is_null"), const)
    assert not stats_may_match(Cond("x", "=", 1), ALL_NULL)
    assert not stats_may_match(Cond("x", "not_null"), ALL_NULL)
    assert stats_may_match(Cond("x", "is_null"), ALL_NULL)


def test_sql_rendering_converts_dates():
    conds = parse_where("event_date BETWEEN '2026-11-01' AND '2026-11-02' AND country IN ('US','DE')", SCHEMA)
    sql, params = to_sql(conds, SCHEMA)
    assert sql == '"event_date" BETWEEN ? AND ? AND "country" IN (?, ?)'
    assert params == ["2026-11-01", "2026-11-02", "US", "DE"]
