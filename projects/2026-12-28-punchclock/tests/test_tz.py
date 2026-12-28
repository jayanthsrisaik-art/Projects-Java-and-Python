from datetime import date, datetime

from punchclock.tz import candidates, gap_shift_forward, local_midnight_utc


def test_normal_time_has_one_candidate():
    c = candidates(datetime(2026, 7, 1, 9, 0), "America/New_York")
    assert [x.isoformat() for x in c] == ["2026-07-01T13:00:00+00:00"]


def test_fall_back_hour_has_two_candidates():
    c = candidates(datetime(2026, 11, 1, 1, 30), "America/New_York")
    assert [x.hour for x in c] == [5, 6]  # 01:30 EDT and 01:30 EST


def test_spring_forward_gap_has_none_and_shifts_forward():
    naive = datetime(2026, 3, 8, 2, 30)
    assert candidates(naive, "America/New_York") == []
    assert gap_shift_forward(naive, "America/New_York").isoformat() == "2026-03-08T07:30:00+00:00"  # 03:30 EDT


def test_local_midnight_utc_on_dst_days():
    assert local_midnight_utc(date(2026, 11, 1), "America/New_York").hour == 4  # still EDT at midnight
    assert local_midnight_utc(date(2026, 11, 2), "America/New_York").hour == 5
    # a zone whose spring-forward skips midnight itself (America/Santiago, 2026-09-06)
    m = local_midnight_utc(date(2026, 9, 6), "America/Santiago")
    assert m.isoformat() == "2026-09-06T04:00:00+00:00"  # first existing minute is 01:00 -03
