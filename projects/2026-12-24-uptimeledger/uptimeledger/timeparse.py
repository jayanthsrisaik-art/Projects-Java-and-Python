"""Strict timestamp handling: every instant becomes integer UTC epoch seconds."""

from __future__ import annotations

from datetime import datetime, timezone


class TimestampError(ValueError):
    pass


def parse_ts(text: str) -> int:
    """Parse an ISO-8601 timestamp that carries an offset (or 'Z').

    Naive timestamps are rejected: a probe log mixing agents in several
    timezones cannot be interpreted safely without an explicit offset.
    Fractional seconds are floored to whole seconds.
    """
    raw = (text or "").strip()
    if not raw:
        raise TimestampError("empty timestamp")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise TimestampError(f"unparseable timestamp {raw!r}") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise TimestampError(f"timestamp without UTC offset {raw!r}")
    ts = dt.timestamp()
    return int(ts // 1)


def fmt_ts(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_of(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d")


def month_of(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m")
