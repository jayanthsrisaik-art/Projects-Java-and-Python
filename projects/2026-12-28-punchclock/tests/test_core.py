from punchclock.core import process
from punchclock.model import Policy

from helpers import P

POL = Policy()


def worked(res):
    return [s.worked_seconds / 3600 for s in res.shifts]


def test_double_badge_is_collapsed_and_first_time_kept():
    res = process([P("A", "2026-06-01 09:00", "IN"), P("A", "2026-06-01 09:02", "IN"),
                   P("A", "2026-06-01 17:00", "OUT"), P("A", "2026-06-01 17:01", None)], POL)
    assert res.stats["debounced"] == 2 and not res.exceptions
    assert worked(res) == [8.0]


def test_blank_kinds_inferred_and_breaks_join_into_one_shift():
    res = process([P("A", "2026-06-01 09:00"), P("A", "2026-06-01 12:00"), P("A", "2026-06-01 12:30"),
                   P("A", "2026-06-01 17:30"), P("A", "2026-06-02 09:00"), P("A", "2026-06-02 17:00")], POL)
    assert worked(res) == [8.0, 8.0]
    assert res.shifts[0].break_seconds == 1800 and len(res.shifts[0].segments) == 2
    assert res.stats["inferred_kinds"] == 6


def test_forgotten_out_with_blank_kinds_becomes_exception_not_a_24h_shift():
    res = process([P("A", "2026-06-01 09:00"), P("A", "2026-06-02 09:00"), P("A", "2026-06-02 17:00")], POL)
    assert worked(res) == [8.0]
    assert [e.kind for e in res.exceptions] == ["missing_out"]
    assert res.exceptions[0].punch.punch.local_time.day == 1


def test_explicit_kinds_missing_in_and_too_long():
    res = process([P("A", "2026-06-01 17:00", "OUT"), P("A", "2026-06-02 06:00", "IN"),
                   P("A", "2026-06-02 22:00", "OUT")], POL)
    assert worked(res) == []
    assert sorted(e.kind for e in res.exceptions) == ["missing_in", "missing_in", "missing_out"]


def test_overnight_shift_across_fall_back_is_paid_in_real_time():
    res = process([P("A", "2026-10-31 22:00", "IN"), P("A", "2026-11-01 06:00", "OUT")], POL)
    assert worked(res) == [9.0]  # 22:00 EDT -> 06:00 EST
    res = process([P("A", "2026-03-07 22:00", "IN"), P("A", "2026-03-08 06:00", "OUT")], POL)
    assert worked(res) == [7.0]  # 22:00 EST -> 06:00 EDT


def test_ambiguous_punch_resolved_by_neighbour_with_offset():
    tz = "Europe/London"
    res = process([P("A", "2026-10-24 22:00", "IN", tz), P("A", "2026-10-25 01:20", "OUT", tz),
                   P("A", "2026-10-25 01:05", "IN", tz, offset=0), P("A", "2026-10-25 04:00", "OUT", tz)], POL)
    assert [r.tz_status for r in res.resolved] == ["ok", "ambiguous_resolved", "offset", "ok"]
    assert worked(res) == [6.25]


def test_unresolvable_ambiguity_is_a_guess_that_blocks():
    res = process([P("A", "2026-11-01 01:10", "IN"), P("A", "2026-11-01 05:00", "OUT")], POL)
    assert res.shifts[0].warnings == ["ambiguous_guess"]


def test_offset_that_contradicts_the_zone_is_flagged_but_used():
    res = process([P("A", "2026-06-01 09:00", "IN", offset=-5 * 3600), P("A", "2026-06-01 17:00", "OUT")], POL)
    assert res.resolved[0].tz_status == "offset_mismatch"
    assert worked(res) == [7.0]
    assert "offset_mismatch" in res.shifts[0].warnings


def test_nonexistent_time_shifted_forward_and_warned():
    res = process([P("A", "2026-03-08 02:30", "IN"), P("A", "2026-03-08 10:30", "OUT")], POL)
    assert worked(res) == [7.0] and "nonexistent" in res.shifts[0].warnings


def test_unpaired_punch_blocks_neighbour_shift_in_next_week():
    # Sunday-night shift whose first OUT was lost: the orphan IN is on Sunday, the
    # remaining segment starts after midnight on Monday (next work week).
    res = process([P("A", "2026-04-05 21:24", "IN", "America/Chicago"),
                   P("A", "2026-04-06 02:06", "IN", "America/Chicago"),
                   P("A", "2026-04-06 06:57", "OUT", "America/Chicago")], POL)
    assert res.shifts[0].work_date.isoformat() == "2026-04-06"
    assert "unpaired_punch_nearby" in res.shifts[0].warnings


def test_meal_and_long_shift_warnings():
    res = process([P("A", "2026-06-01 06:00", "IN"), P("A", "2026-06-01 19:30", "OUT")], POL)
    assert res.shifts[0].warnings == ["no_meal_break", "long_shift"]


def test_debounce_can_be_disabled():
    ps = [P("A", "2026-06-01 09:00", "IN"), P("A", "2026-06-01 09:01", "IN"), P("A", "2026-06-01 17:00", "OUT")]
    assert process(ps, POL, use_debounce=False).exceptions
