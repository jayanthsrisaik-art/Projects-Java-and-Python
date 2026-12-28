"""Punches -> resolved instants -> debounced stream -> segments -> shifts + exceptions."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field

from .model import Exception_, Policy, Punch, ResolvedPunch, Segment, Shift
from .tz import candidates, from_offset, gap_shift_forward, to_local

# warnings that block automatic payment: an instant we had to guess, or an unpaired punch
# right next to the shift (the shift is probably missing a piece)
BLOCKING_TZ = {"ambiguous_guess", "unpaired_punch_nearby"}


@dataclass
class CoreResult:
    shifts: list[Shift] = field(default_factory=list)
    exceptions: list[Exception_] = field(default_factory=list)
    resolved: list[ResolvedPunch] = field(default_factory=list)
    debounced: list[ResolvedPunch] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


# ---------------------------------------------------------------- time resolution

def resolve_employee(punches: list[Punch]) -> list[ResolvedPunch]:
    """Resolve wall-clock punches of one employee to UTC instants.

    Device offsets win. Overlap-hour punches without an offset take the only candidate
    that keeps the stream between its unambiguous neighbours; when both fit, the earlier
    instant is used and the punch is marked ``ambiguous_guess``.
    """
    items: list[tuple[Punch, list]] = []
    for p in punches:
        if p.utc_offset_seconds is not None:
            u = from_offset(p.local_time, p.utc_offset_seconds)
            cands = candidates(p.local_time, p.site_tz)
            status = "offset" if (not cands or u in cands) else "offset_mismatch"
            items.append((p, [u], status))
            continue
        cands = candidates(p.local_time, p.site_tz)
        if len(cands) == 1:
            items.append((p, cands, "ok"))
        elif not cands:
            items.append((p, [gap_shift_forward(p.local_time, p.site_tz)], "nonexistent"))
        else:
            items.append((p, cands, "ambiguous"))
    items.sort(key=lambda it: (it[1][0], it[0].line))

    fixed = [it[1][0] if it[2] != "ambiguous" else None for it in items]
    out: list[ResolvedPunch] = []
    for i, (p, cands, status) in enumerate(items):
        if status != "ambiguous":
            out.append(ResolvedPunch(p, cands[0], status))
            continue
        lo = next((fixed[j] for j in range(i - 1, -1, -1) if fixed[j] is not None), None)
        hi = next((fixed[j] for j in range(i + 1, len(items)) if fixed[j] is not None), None)
        fits = [c for c in cands if (lo is None or c >= lo) and (hi is None or c <= hi)]
        if len(fits) == 1:
            out.append(ResolvedPunch(p, fits[0], "ambiguous_resolved"))
        else:
            out.append(ResolvedPunch(p, (fits or cands)[0], "ambiguous_guess"))
    out.sort(key=lambda r: (r.utc, r.punch.line))
    return out


# ---------------------------------------------------------------- debounce

def debounce(stream: list[ResolvedPunch], policy: Policy) -> tuple[list[ResolvedPunch], int]:
    """Collapse double badges: a punch within ``debounce_seconds`` of the last kept punch
    with the same (or an unknown) kind is the same action. The first time is kept."""
    kept: list[ResolvedPunch] = []
    dropped = 0
    for r in stream:
        if kept:
            last = kept[-1]
            close = (r.utc - last.utc).total_seconds() <= policy.debounce_seconds
            same = r.punch.kind is None or last.punch.kind is None or r.punch.kind == last.punch.kind
            if close and same:
                if last.punch.kind is None and r.punch.kind is not None:
                    last.punch = _with_kind(last.punch, r.punch.kind)
                dropped += 1
                continue
        kept.append(r)
    return kept, dropped


def _with_kind(p: Punch, kind: str) -> Punch:
    return Punch(p.punch_key, p.employee_id, p.site_tz, p.local_time, p.utc_offset_seconds, kind, p.source, p.line)


# ---------------------------------------------------------------- pairing

def pair(stream: list[ResolvedPunch], policy: Policy) -> tuple[list[Segment], list[Exception_], ResolvedPunch | None]:
    """IN/OUT state machine. Unknown kinds are inferred: an unknown punch closes an open
    IN only if it is within ``max_segment_seconds``; otherwise it starts a new segment."""
    segments: list[Segment] = []
    exceptions: list[Exception_] = []
    open_: ResolvedPunch | None = None
    for r in stream:
        elapsed = (r.utc - open_.utc).total_seconds() if open_ else None
        kind = r.punch.kind
        if kind is None:
            r.inferred = True
            kind = "OUT" if (open_ is not None and elapsed <= policy.max_segment_seconds) else "IN"
        r.kind = kind
        if kind == "IN":
            if open_ is not None:
                exceptions.append(Exception_(r.employee_id, "missing_out", open_,
                                             "IN followed by another IN"))
            open_ = r
        else:  # OUT
            if open_ is None:
                exceptions.append(Exception_(r.employee_id, "missing_in", r, "OUT without an open IN"))
            elif elapsed > policy.max_segment_seconds:
                exceptions.append(Exception_(r.employee_id, "missing_out", open_,
                                             f"no OUT within {policy.max_segment_seconds // 3600} h"))
                exceptions.append(Exception_(r.employee_id, "missing_in", r,
                                             f"OUT {elapsed / 3600:.1f} h after the open IN"))
                open_ = None
            elif elapsed <= 0:
                exceptions.append(Exception_(r.employee_id, "missing_in", r, "zero-length segment"))
                open_ = None
            else:
                segments.append(Segment(r.employee_id, open_, r))
                open_ = None
    return segments, exceptions, open_


# ---------------------------------------------------------------- shifts

def build_shifts(segments: list[Segment], policy: Policy) -> list[Shift]:
    shifts: list[Shift] = []
    group: list[Segment] = []
    for seg in segments:
        if group and (seg.start.utc - group[-1].end.utc).total_seconds() > policy.break_join_seconds:
            shifts.append(_make_shift(group, policy))
            group = []
        group.append(seg)
    if group:
        shifts.append(_make_shift(group, policy))
    return shifts


def _make_shift(group: list[Segment], policy: Policy) -> Shift:
    first = group[0].start
    tz_name = first.punch.site_tz
    work_date = to_local(first.utc, tz_name).date()
    sid = hashlib.sha1(f"{first.employee_id}|{first.utc.isoformat()}".encode()).hexdigest()[:10]
    shift = Shift(first.employee_id, sid, tz_name, list(group), work_date)
    gaps = [(b.start.utc - a.end.utc).total_seconds() for a, b in zip(group, group[1:])]
    if shift.worked_seconds > policy.meal_after_seconds and not any(g >= policy.meal_min_seconds for g in gaps):
        shift.warnings.append("no_meal_break")
    if shift.worked_seconds > policy.long_shift_seconds:
        shift.warnings.append("long_shift")
    statuses = {p.tz_status for s in group for p in (s.start, s.end)}
    for st in sorted(statuses & {"ambiguous_guess", "ambiguous_resolved", "nonexistent", "offset_mismatch"}):
        shift.warnings.append(st)
    return shift


def mark_nearby(shifts: list[Shift], exceptions: list[Exception_], policy: Policy) -> None:
    """Block the shifts an unpaired punch may have broken.

    The punch's missing partner lies within ``max_segment_seconds`` of it, and a segment
    within ``break_join_seconds`` of a shift would have joined that shift. So the nearest
    shift on each side, if it is within the sum, may be incomplete. The exception is filed
    under the week of its own punch; this also blocks the neighbouring shift, which can sit
    in another week when a night shift crosses a week boundary."""
    window = policy.max_segment_seconds + policy.break_join_seconds
    for ex in exceptions:
        t = ex.punch.utc
        before = [s for s in shifts if s.end <= t and (t - s.end).total_seconds() <= window]
        after = [s for s in shifts if s.start >= t and (s.start - t).total_seconds() <= window]
        inside = [s for s in shifts if s.start < t < s.end]
        targets = inside + ([max(before, key=lambda s: s.end)] if before else []) + (
            [min(after, key=lambda s: s.start)] if after else [])
        for sh in targets:
            if "unpaired_punch_nearby" not in sh.warnings:
                sh.warnings.append("unpaired_punch_nearby")


# ---------------------------------------------------------------- driver

def process(punches: list[Punch], policy: Policy, *, use_debounce: bool = True) -> CoreResult:
    by_emp: dict[str, list[Punch]] = defaultdict(list)
    for p in punches:
        by_emp[p.employee_id].append(p)
    res = CoreResult()
    dropped_total = 0
    open_count = 0
    for emp in sorted(by_emp):
        resolved = resolve_employee(by_emp[emp])
        res.resolved.extend(resolved)
        stream, dropped = debounce(resolved, policy) if use_debounce else (resolved, 0)
        dropped_total += dropped
        res.debounced.extend(stream)
        segments, exceptions, open_ = pair(stream, policy)
        if open_ is not None:
            # the last IN of the extract may be a shift still in progress: report it, do not pay it
            exceptions.append(Exception_(emp, "open_at_end", open_, "IN with no OUT before the end of the extract"))
            open_count += 1
        res.exceptions.extend(exceptions)
        shifts = build_shifts(segments, policy)
        mark_nearby(shifts, exceptions, policy)
        res.shifts.extend(shifts)
    statuses = defaultdict(int)
    for r in res.resolved:
        statuses[r.tz_status] += 1
    res.stats = {
        "punches": len(punches),
        "employees": len(by_emp),
        "debounced": dropped_total,
        "inferred_kinds": sum(1 for r in res.debounced if r.inferred),
        "tz_status": dict(sorted(statuses.items())),
        "segments": sum(len(s.segments) for s in res.shifts),
        "shifts": len(res.shifts),
        "exceptions": len(res.exceptions),
        "open_at_end": open_count,
    }
    return res
