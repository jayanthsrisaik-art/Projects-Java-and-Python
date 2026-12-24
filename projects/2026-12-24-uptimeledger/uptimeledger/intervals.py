"""Interval engine.

1. Per (service, region): SQL gaps-and-islands turns probe samples into
   maximal up/down intervals. A sample at ``ts`` asserts its state over
   ``[ts, min(next_ts, ts + stale_after_s))``; time no sample covers is
   *unknown* (the probe agent was silent, which is not evidence of an outage).
2. Per service: a sweep line over every region boundary applies the quorum
   rule, then maintenance windows override the result.
3. Down runs shorter than ``min_down_s`` surrounded by up time are blips and
   are absorbed into up time.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from .config import Config, ServiceConfig

UP, DOWN, UNKNOWN, MAINT = "up", "down", "unknown", "maintenance"
DAY = 86_400

Interval = tuple[int, int, str]

REGION_ISLANDS_SQL = """
WITH sampled AS (
    SELECT service, region, ts, ok,
           LEAD(ts) OVER (PARTITION BY service, region ORDER BY ts) AS next_ts
    FROM probes
    WHERE ts >= :start - :stale AND ts < :end
),
seg AS (
    SELECT service, region,
           MAX(ts, :start) AS s,
           MIN(COALESCE(next_ts, ts + :stale), ts + :stale, :end) AS e,
           CASE ok WHEN 1 THEN 'up' ELSE 'down' END AS state
    FROM sampled
),
live AS (SELECT * FROM seg WHERE e > s),
flagged AS (
    SELECT *,
           CASE WHEN LAG(state) OVER w = state AND LAG(e) OVER w = s THEN 0 ELSE 1 END AS new_island
    FROM live
    WINDOW w AS (PARTITION BY service, region ORDER BY s)
),
grouped AS (
    SELECT *,
           SUM(new_island) OVER (PARTITION BY service, region ORDER BY s
                                 ROWS UNBOUNDED PRECEDING) AS island
    FROM flagged
)
SELECT service, region, MIN(s) AS start_ts, MAX(e) AS end_ts, state, COUNT(*) AS samples
FROM grouped
GROUP BY service, region, island
ORDER BY service, region, start_ts
"""


def region_intervals(conn: sqlite3.Connection, cfg: Config) -> dict[tuple[str, str], list[Interval]]:
    out: dict[tuple[str, str], list[Interval]] = {}
    rows = conn.execute(
        REGION_ISLANDS_SQL, {"start": cfg.start, "end": cfg.end, "stale": cfg.stale_after_s}
    ).fetchall()
    for service, region, s, e, state, _n in rows:
        out.setdefault((service, region), []).append((s, e, state))
    return out


def merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def coalesce(runs: Iterable[Interval]) -> list[Interval]:
    out: list[Interval] = []
    for s, e, st in runs:
        if e <= s:
            continue
        if out and out[-1][2] == st and out[-1][1] == s:
            out[-1] = (out[-1][0], e, st)
        else:
            out.append((s, e, st))
    return out


def quorum_state(states: Iterable[str], quorum: int) -> str:
    states = list(states)
    if states.count(DOWN) >= quorum:
        return DOWN
    if states.count(UP) >= quorum:
        return UP
    return UNKNOWN


class _Cursor:
    """Walks a sorted, non-overlapping interval list with monotone queries."""

    def __init__(self, ivs: list[Interval]):
        self.ivs, self.i = ivs, 0

    def state_at(self, t: int, default: str) -> str:
        while self.i < len(self.ivs) and self.ivs[self.i][1] <= t:
            self.i += 1
        if self.i < len(self.ivs) and self.ivs[self.i][0] <= t:
            return self.ivs[self.i][2]
        return default


def debounce(runs: list[Interval], min_down_s: int) -> list[Interval]:
    """Absorb short down runs whose existing neighbours are all up."""
    out = []
    for i, (s, e, st) in enumerate(runs):
        if st == DOWN and e - s < min_down_s:
            neighbours = [runs[j][2] for j in (i - 1, i + 1) if 0 <= j < len(runs)]
            if neighbours and all(n == UP for n in neighbours):
                st = UP
        out.append((s, e, st))
    return coalesce(out)


def service_timeline(
    region_ivs: dict[str, list[Interval]],
    svc: ServiceConfig,
    maintenance: list[tuple[int, int]],
    start: int,
    end: int,
    min_down_s: int,
) -> list[Interval]:
    maint = [(max(s, start), min(e, end)) for s, e in merge_spans(maintenance) if e > start and s < end]
    bounds = {start, end}
    for region in svc.regions:
        for s, e, _ in region_ivs.get(region, []):
            bounds.update((s, e))
    for s, e in maint:
        bounds.update((s, e))
    points = sorted(b for b in bounds if start <= b <= end)
    cursors = {r: _Cursor(region_ivs.get(r, [])) for r in svc.regions}
    mcur = _Cursor([(s, e, MAINT) for s, e in maint])
    runs = []
    for a, b in zip(points, points[1:]):
        if mcur.state_at(a, "") == MAINT:
            st = MAINT
        else:
            st = quorum_state((cursors[r].state_at(a, UNKNOWN) for r in svc.regions), svc.quorum)
        runs.append((a, b, st))
    return debounce(coalesce(runs), min_down_s)


def split_days(runs: Iterable[Interval]) -> Iterable[tuple[int, int, int, str]]:
    """Yield (day_start, s, e, state) pieces cut at UTC midnight."""
    for s, e, st in runs:
        while s < e:
            day_start = s - s % DAY
            cut = min(e, day_start + DAY)
            yield day_start, s, cut, st
            s = cut


def incidents(
    runs: list[Interval], merge_s: int, region_ivs: dict[str, list[Interval]]
) -> list[dict]:
    groups: list[list[Interval]] = []
    for run in runs:
        if run[2] != DOWN:
            continue
        if groups and run[0] - groups[-1][-1][1] < merge_s:
            groups[-1].append(run)
        else:
            groups.append([run])
    out = []
    for g in groups:
        s, e = g[0][0], g[-1][1]
        affected = sorted(
            r for r, ivs in region_ivs.items()
            if any(st == DOWN and rs < e and re > s for rs, re, st in ivs)
        )
        out.append({
            "start_ts": s,
            "end_ts": e,
            "downtime_s": sum(b - a for a, b, _ in g),
            "span_s": e - s,
            "down_runs": len(g),
            "regions_affected": affected,
        })
    return out
