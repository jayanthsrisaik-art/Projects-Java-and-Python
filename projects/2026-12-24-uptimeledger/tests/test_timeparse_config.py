import pytest

from conftest import make_config
from uptimeledger.config import ConfigError
from uptimeledger.timeparse import TimestampError, day_of, fmt_ts, parse_ts


def test_offsets_normalise_to_same_instant():
    assert parse_ts("2026-04-01T05:30:00+05:30") == parse_ts("2026-04-01T00:00:00Z")
    assert parse_ts("2026-03-31T19:00:00-05:00") == parse_ts("2026-04-01T00:00:00+00:00")


def test_fractional_seconds_are_floored():
    assert parse_ts("2026-01-01T00:00:00.999Z") == parse_ts("2026-01-01T00:00:00Z")


@pytest.mark.parametrize("bad", ["", "2026-01-01 00:00:00", "2026-01-01T00:00:00", "yesterday"])
def test_naive_or_garbage_timestamps_rejected(bad):
    with pytest.raises(TimestampError):
        parse_ts(bad)


def test_formatting_round_trip():
    t = parse_ts("2026-03-31T23:59:59Z")
    assert fmt_ts(t) == "2026-03-31T23:59:59Z"
    assert day_of(t) == "2026-03-31" and day_of(t + 1) == "2026-04-01"


@pytest.mark.parametrize("over", [
    {"window": {"start": "2026-01-01T01:00:00Z", "end": "2026-01-01T00:00:00Z"}},
    {"unknown_policy": "optimistic"},
    {"stale_after_s": 0},
    {"services": {"api": {"regions": ["a", "b"], "quorum": 3}}},
    {"services": {"api": {"regions": ["a", "a"], "quorum": 1}}},
    {"services": {"api": {"regions": ["a"], "quorum": 1, "target": 1.0}}},
    {"services": {}},
])
def test_invalid_configs_rejected(over):
    with pytest.raises(ConfigError):
        make_config(**over)
