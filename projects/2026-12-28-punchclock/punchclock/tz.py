"""Wall-clock -> UTC resolution that is explicit about DST gaps and overlaps."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc


@lru_cache(maxsize=None)
def zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def is_valid_zone(name: str) -> bool:
    try:
        zone(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def candidates(naive: datetime, tz_name: str) -> list[datetime]:
    """Every UTC instant whose wall-clock time in ``tz_name`` is ``naive``.

    One element normally, two in a fall-back overlap, zero in a spring-forward gap.
    """
    z = zone(tz_name)
    out = set()
    for fold in (0, 1):
        u = naive.replace(tzinfo=z, fold=fold).astimezone(UTC)
        if u.astimezone(z).replace(tzinfo=None) == naive:
            out.add(u)
    return sorted(out)


def gap_shift_forward(naive: datetime, tz_name: str) -> datetime:
    """UTC instant for a wall time that does not exist (spring-forward gap).

    Interpreted with the pre-transition offset, which moves it forward by the gap
    (02:30 on a US spring-forward night becomes 03:30 daylight time).
    """
    return naive.replace(tzinfo=zone(tz_name), fold=0).astimezone(UTC)


def to_local(utc: datetime, tz_name: str) -> datetime:
    return utc.astimezone(zone(tz_name))


def local_midnight_utc(day, tz_name: str) -> datetime:
    """UTC instant of local 00:00 on ``day`` (first instant if 00:00 is in an overlap/gap)."""
    naive = datetime(day.year, day.month, day.day)
    c = candidates(naive, tz_name)
    if c:
        return c[0]
    # midnight skipped by a gap: the day starts at the first existing minute after it
    probe = naive
    while not c:
        probe += timedelta(minutes=1)
        c = candidates(probe, tz_name)
    return c[0]


def from_offset(naive: datetime, offset_seconds: int) -> datetime:
    return naive.replace(tzinfo=timezone(timedelta(seconds=offset_seconds))).astimezone(UTC)
