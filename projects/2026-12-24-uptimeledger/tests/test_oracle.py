"""Cross-check the interval engine against a per-second brute-force oracle."""

import bisect
import random
import sqlite3
from collections import Counter

import pytest

from conftest import make_config
from uptimeledger.ingest import create_schema
from uptimeledger.pipeline import compute
from uptimeledger.timeparse import parse_ts

START = parse_ts("2026-01-31T22:30:00Z")  # window crosses midnight and a month end
END = START + 3 * 3600


def random_log(rng):
    rows = []
    for region in "abc":
        t = START - rng.randint(0, 200)
        regime_ok, silent = True, False
        while t < END:
            if rng.random() < 0.05:
                regime_ok = not regime_ok
            if rng.random() < 0.03:
                silent = not silent
            if not silent:
                ok = regime_ok if rng.random() > 0.1 else not regime_ok
                rows.append((region, t, int(ok)))
                if rng.random() < 0.02:
                    rows.append((region, t, int(not ok)))  # conflicting duplicate
            t += rng.choice([30, 60, 60, 60, 90, 200])
    maint = []
    for _ in range(rng.randint(0, 2)):
        s = rng.randint(START - 600, END)
        maint.append((s, s + rng.randint(60, 1800)))
    return rows, maint


def oracle(rows, maint, cfg, quorum, regions="abc"):
    samples = {}
    for r, t, ok in rows:
        samples[(r, t)] = min(ok, samples.get((r, t), 1))
    per_region = {r: sorted((t, ok) for (rr, t), ok in samples.items() if rr == r) for r in regions}
    keys = {r: [t for t, _ in per_region[r]] for r in regions}

    def region_state(r, t):
        i = bisect.bisect_right(keys[r], t) - 1
        if i < 0 or t >= keys[r][i] + cfg.stale_after_s:
            return "unknown"
        return "up" if per_region[r][i][1] else "down"

    states = []
    for t in range(cfg.start, cfg.end):
        if any(s <= t < e for s, e in maint):
            states.append("maintenance")
            continue
        votes = Counter(region_state(r, t) for r in regions)
        states.append("down" if votes["down"] >= quorum else "up" if votes["up"] >= quorum else "unknown")
    # run-length encode, then debounce with the documented rule
    runs = []
    for i, st in enumerate(states):
        if runs and runs[-1][2] == st:
            runs[-1][1] = cfg.start + i + 1
        else:
            runs.append([cfg.start + i, cfg.start + i + 1, st])
    out = []
    for i, (s, e, st) in enumerate(runs):
        nb = [runs[j][2] for j in (i - 1, i + 1) if 0 <= j < len(runs)]
        if st == "down" and e - s < cfg.min_down_s and nb and all(n == "up" for n in nb):
            st = "up"
        if out and out[-1][2] == st:
            out[-1] = (out[-1][0], e, st)
        else:
            out.append((s, e, st))
    return out


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("quorum", [1, 2, 3])
def test_engine_matches_brute_force(seed, quorum):
    rng = random.Random(seed * 10 + quorum)
    cfg = make_config(
        window={"start": "2026-01-31T22:30:00Z", "end": "2026-02-01T01:30:00Z"},
        min_down_s=rng.choice([0, 90, 240]),
        services={"api": {"regions": ["a", "b", "c"], "quorum": quorum, "target": 0.99}},
    )
    rows, maint = random_log(rng)
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    conn.executemany("INSERT INTO raw_probes VALUES (0, 'api', ?, ?, ?, NULL)", rows)
    conn.execute("INSERT INTO probes SELECT service, region, ts, MIN(ok), COUNT(*), MIN(ok)<>MAX(ok) "
                 "FROM raw_probes GROUP BY 1,2,3")
    conn.executemany("INSERT INTO maintenance VALUES ('api', ?, ?)", maint)
    res = compute(conn, cfg)
    expected = oracle(rows, maint, cfg, quorum)
    assert res["timelines"]["api"] == expected
    # daily totals equal per-second counts, and every second is accounted for
    total = sum(sum(c.values()) for c in res["daily"].values())
    assert total == END - START
    by_day = Counter()
    for s, e, st in expected:
        for t in range(s, e):
            by_day[(t - t % 86_400, st)] += 1
    for (svc, day), c in res["daily"].items():
        day_start = parse_ts(f"{day}T00:00:00Z")
        for st, secs in c.items():
            assert by_day[(day_start, st)] == secs
