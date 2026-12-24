# uptimeledger — SLA availability from multi-region heartbeat probes

**Category:** data engineering · **Stack:** Python 3.11+ standard library, SQLite (window functions), pytest

## Problem

Synthetic monitoring agents in several regions probe each service every minute.
Turning that log into an availability number you can sign an SLA on is harder
than it looks:

* **One region failing is not an outage.** It may be that region's network or probe agent.
* **A probe agent that goes quiet has not shown an outage.** Silence is *unknown*, not *down*.
* **Planned maintenance** shouldn't use up the error budget.
* **A single failed probe** shouldn't open an incident.
* **Real logs are messy:** duplicates, failures that disagree, mixed timezone offsets, rows out of order, malformed lines.
* **Incidents cross midnight and month boundaries**, and the daily and monthly reports must still add up to the second.

uptimeledger ingests the raw probe CSV and a maintenance calendar, then builds an
SQLite *ledger* with per-region intervals, a per-service state timeline, daily
availability facts, incidents and a monthly SLA / error-budget table.

## Architecture

```
probes.csv ─┐   ingest.py                    intervals.py                        pipeline.py
            ├─► validate / quarantine ─► probes (dedup, fail wins)
maint.csv ──┘                               │
                                            ▼  SQL gaps-and-islands (LEAD/LAG + running SUM)
                                    region_intervals  (up / down; uncovered time = unknown)
                                            │
                                            ▼  sweep line over all boundaries, quorum rule,
                                               maintenance override, blip debounce
                                    service_intervals ─► incidents (merge close down runs)
                                            │
                                            ▼  cut at UTC midnight
                                    daily_availability ─► monthly_sla (target, budget, breach)
```

| Module | Role |
|---|---|
| `timeparse.py` | Converts any ISO-8601 timestamp that carries an offset into integer UTC epoch seconds. Rejects naive timestamps. |
| `config.py` | JSON config: window, staleness, debounce, incident merge gap, unknown policy, and per service the regions, quorum and SLA target. |
| `ingest.py` | Loads the CSVs into SQLite. Bad rows go to `quarantine` with a reason. Deduplication happens in SQL. |
| `intervals.py` | The SQL islands query, sweep-line quorum, maintenance overlay, debounce, day split, incident grouping. |
| `pipeline.py` | Atomic, idempotent build (writes `<db>.tmp`, then `os.replace`) and the CSV/JSON exports. |
| `synth.py` | Deterministic synthetic scenario with ground-truth incidents (`samples/truth.json`). |
| `cli.py` | `generate` and `build` commands. |

### State semantics (precise)

* A probe sample at `ts` asserts its state over `[ts, min(next_ts, ts + stale_after_s))`.
  Time not covered by any sample is **unknown** for that region.
* Service state at an instant is **down** if at least `quorum` regions are down,
  **up** if at least `quorum` are up, and **unknown** otherwise.
* A maintenance window overrides everything and is left out of the SLA denominator.
* A **down** run shorter than `min_down_s` whose neighbouring runs are all **up**
  is a blip and becomes **up**. A short down run next to unknown time is kept.
* Incidents are maximal down runs. Runs separated by less than `incident_merge_s`
  of other time are merged; `downtime_s` counts only the down seconds.
* Availability = `up / (up + down)` with `unknown_policy: exclude`, or
  `up / (up + down + unknown)` with `unknown_policy: down`.

## Setup

```bash
cd projects/2026-12-24-uptimeledger
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # only pytest; the tool itself is stdlib
```

## Usage

```bash
# (re)generate the synthetic sample inputs (deterministic, seed 7)
python -m uptimeledger generate --out samples

# build the ledger and export reports
python -m uptimeledger build --probes samples/probes.csv \
    --maintenance samples/maintenance.csv --config samples/config.json \
    --db out/uptime.db --out out

python -m pytest
```

Output of the build on the sample (copied from a real run):

```
probes accepted=5717 quarantined=5 duplicates=57 conflicts=1
checkout   2026-03  availability=93.1485%   target=99.90%  downtime=1478s budget_left=-1456s  BREACH
checkout   2026-04  availability=96.3036%   target=99.90%  downtime=1224s budget_left=-1191s  BREACH
search     2026-03  availability=100.0000%  target=99.50%  downtime=0s budget_left=108s  ok
search     2026-04  availability=93.3944%   target=99.50%  downtime=2378s budget_left=-2198s  BREACH
incident checkout: 2026-03-31T19:10:25Z -> 2026-03-31T19:25:27Z downtime=902s regions=ap-south,eu-west,us-east
incident checkout: 2026-03-31T23:50:24Z -> 2026-04-01T00:20:24Z downtime=1800s regions=ap-south,eu-west,us-east
incident search: 2026-04-01T06:00:27Z -> 2026-04-01T06:40:05Z downtime=2378s regions=eu-west,us-east
```

The window is 16 hours, so the availability percentages are low. Each incident
is large next to such a short window.

### Inputs (`samples/`)

* `probes.csv`: `ts,service,region,ok,latency_ms`, 5,722 rows (about 250 KB). It includes 56 exact duplicates, one conflicting duplicate (57 collapsed in total), `+05:30` offsets, rows out of order and 5 malformed rows.
* `maintenance.csv`: `service,start,end`.
* `config.json`: the run configuration.
* `truth.json`: the outages injected by the generator, for evaluation.

### Expected outputs (`expected/`)

`daily_availability.csv`, `incidents.csv`, `monthly_sla.csv`,
`service_intervals.csv` and `quality.json`, all from the sample. A test
rebuilds them and compares byte for byte.

### What the sample scenario exercises

| Injected event | Expected ledger behaviour | Result |
|---|---|---|
| checkout, all regions fail 19:10–19:25 | incident | 19:10:25 → 19:25:27 |
| checkout, eu-west fails 50% of probes for 1 h | no incident (quorum) | none |
| checkout, one failed probe per region at 21:30 | blip, debounced | none |
| checkout, us-east silent 22:00–23:00 | still up (2 of 3 report) | up |
| checkout, all regions fail 23:50–00:20 | one incident split across two days and two months | 576 s in March, 1224 s in April |
| checkout, failures during 02:00–02:30 maintenance | excluded | 1800 s maintenance |
| checkout, us-east and eu-west silent 03:00–03:20 | unknown, not down | 03:01:55 → 03:20:02 unknown |
| search, us-east and eu-west fail 06:00–06:40 | incident | 06:00:27 → 06:40:05 |
| search, ap-south alone fails 07:00–08:00 | no incident | none |

Unknown time starts at 03:01:55, not 03:00. The last probe before the silence
still counts as fresh for `stale_after_s` (150 s).

## Tests (63)

* `test_oracle.py`: 24 randomized cases (8 seeds × quorum 1/2/3, random
  `min_down_s`). Each compares the SQL + sweep engine with an independent
  **per-second brute-force oracle** over a 3-hour window that crosses midnight
  and a month end. The cases include silent stretches, conflicting duplicates and
  overlapping maintenance. Daily totals must match the per-second counts exactly.
  As a check, I broke the engine on purpose twice: changing `<` to `<=` in the
  debounce rule failed 4 cases, and dropping the staleness cap in SQL failed 23.
* `test_intervals.py`: islands semantics, the quorum truth table, maintenance
  clipping, the debounce edge rules, midnight splitting, incident merging and
  affected regions.
* `test_ingest.py`: deduplication across timezone offsets, failure winning in
  conflicting duplicates, every quarantine reason, schema errors, maintenance
  validation.
* `test_end_to_end.py`:
  * Detected incidents match ground truth within ±90 s.
  * Quorum, blip and single-region events produce no incident.
  * Maintenance and silence are handled correctly.
  * Day and month splits add up, and every second of the window is accounted for.
  * Golden files match.
  * Rebuilding over an existing ledger gives identical bytes.
  * `unknown_policy=down` works.
  * The CLI works.

## Design decisions

* **SQL for the per-region islands, Python for the cross-region sweep.** Gaps-and-islands
  is natural set-based SQL and scales with the database. A quorum across N
  regions is a k-way interval merge, which is clearer and easier to verify as a
  sweep line.
* **Integer epoch seconds everywhere.** No float drift. Day and month cuts are exact
  multiples of 86,400 s in UTC.
* **Fail wins on conflicting duplicates.** For SLA reporting, under-reporting
  outages is the worse error. The count is exposed in `quality.json`.
* **Silence is unknown, with an explicit policy for how to count it.** Contracts
  differ, so `unknown_policy` makes the choice visible instead of baking it in.
* **Full rebuild into a temporary file, then atomic rename.** It is simple, idempotent and
  crash-safe. At probe-log scale (thousands of rows per service per day) a
  rebuild is cheap. I didn't add incremental builds.
* **Regions come from config, not from the data.** A region that never reported
  is still counted as unknown and can't quietly drop out of the quorum.

## Limitations

* It only rebuilds in full. There is no incremental or late-data-aware partial
  recomputation, and the whole window's probes are read into one SQLite file.
* The service state uses equal-weight region votes. It has no per-region weights,
  latency SLOs (a slow but successful probe counts as up) or partial-degradation states.
* The debounce is a single duration threshold. It doesn't implement "N of last M
  probes" alerting rules.
* Monthly SLA rows cover only the part of each month inside the configured
  window. The error budget is proportional to that part, not to the whole calendar month.
* Fractional-second timestamps are floored. Two probes in the same second collapse into one sample.
* Evaluation uses synthetic data only. Real probe fleets have clock skew beyond
  the ±3 s jitter simulated here.
