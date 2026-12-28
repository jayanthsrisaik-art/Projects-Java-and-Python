# punchclock — timeclock punches → shifts, exceptions and overtime you can pay from

Data engineering · 2026-12-28 · Python 3.11+ standard library, SQLite (pytest for tests)

## Problem

Hourly payroll starts from a file of badge, phone and manual punches. Each row is a wall-clock time at a
site, sometimes with a UTC offset, and sometimes with an IN/OUT kind (many terminals have no buttons).
The file comes in unsorted, has double badges, and has forgotten punches. The usual spreadsheet
approach is to sort by local time, pair the rows two by two and subtract. Each of those steps breaks
on real data:

* one forgotten punch shifts every later pair, so the time *between* shifts gets paid;
* a double badge does the same;
* subtracting wall-clock times pays a night shift across the autumn clock change 1 h too little,
  and one across the spring change 1 h too much;
* a punch at 01:30 on the autumn-change night happens twice, so its instant is ambiguous;
* a Sunday-night shift that is missing a punch spills into the next pay week.

`punchclock` turns the punch file into shifts, a list of exceptions, and daily and weekly timesheets
(regular / overtime / double time). Each employee-week gets a `needs_review` gate. A week passes it
only when nothing in it was guessed.

## Architecture

```
punches.csv ──► ingest ──► SQLite punches (idempotent: one key per row, reload = no-op)
                  │            rejects (line number + reason)
                  ▼
           resolve (tz.py / core.py)  wall clock → UTC: device offset wins; DST gaps shifted
                  │                    forward and warned; overlap-hour punches pinned by their
                  │                    unambiguous neighbours, else guessed and *blocked*
                  ▼
           debounce                   same-kind (or blank) punches ≤ 3 min apart = one punch
                  ▼
           pair                       IN/OUT state machine; blank kinds inferred (an open IN is
                  │                    closed only within 14 h); orphans → exceptions
                  ▼
           shifts                     segments ≤ 2 h apart = one shift with breaks; meal-break and
                  │                    long-shift warnings; shifts near an orphan punch are blocked
                  ▼
           timesheet                  work date = local date of shift start (or split at local
                  │                    midnight, DST-aware); daily 8 h/12 h then weekly 40 h overtime,
                  │                    no pyramiding; weekly needs_review gate
                  ▼
SQLite shifts / exceptions / timesheet_daily / timesheet_weekly (replaced in one transaction)
CSV reports (hours, 2 decimals)
```

| module | role |
|---|---|
| `ingest.py` | CSV parsing (BOM, several time formats, `±HH:MM`/`Z` offsets, `I/O/IN/OUT/blank` kinds), line-numbered rejects, idempotent load |
| `tz.py` | every UTC candidate for a wall time (0 in a gap, 2 in an overlap), DST-aware local midnight |
| `core.py` | resolution, debounce, pairing, shift building, warnings, blocking rules |
| `timesheet.py` | work-date attribution, overtime engine, weekly gate |
| `oracle.py` | minute-by-minute reference for the pay rules (independent of `compute_pay`) |
| `pipeline.py` | end-to-end run: SQLite tables and CSV reports |
| `synth.py` | synthetic sites/employees with ground-truth shifts, then realistic punch noise |
| `baseline.py` | the sort-pair-subtract spreadsheet method |
| `evaluate.py` | ground-truth scoring of punchclock, the baseline and three ablations |

## Setup

```bash
cd projects/2026-12-28-punchclock
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # pytest only; the code itself is stdlib
```

## Usage

```bash
# run the pipeline on the hand-made sample
python -m punchclock run samples/punches.csv --db out/punchclock.db --out out/
#   options: --attribution split_midnight   --week-start 6 (Sunday)
#            --fail-on-review  (exit code 2 if any week needs review, for a scheduled payroll job)

# synthetic data with a ground-truth JSON next to it
python -m punchclock synth --seed 1 --season fall --out synth_punches.csv

# evaluation (held-out seeds by default)
python -m punchclock eval --seeds 11-20 --json reports/eval_heldout.json --md reports/eval_heldout.md

python -m pytest -q
```

### Input format

`employee_id,site_tz,local_time,utc_offset,kind,source` — `site_tz` is an IANA zone, `local_time` is
`YYYY-MM-DD HH:MM[:SS]` (or with `T`), `utc_offset` and `kind` may be blank.

### Sample input and expected output

[`samples/punches.csv`](samples/punches.csv) holds 42 rows written to hit each case. The expected outputs
are in [`samples/expected/`](samples/expected/) (the tests compare them byte for byte):

| employee | case | result |
|---|---|---|
| E01 | 5 day shifts with breaks, two double badges, then a 22:00→06:00 night shift across the US fall-back | 48.50 h worked: 40.00 regular, 8.50 overtime (the night shift is 9 h elapsed minus a 30 min break; wall-clock subtraction would pay 7.5 h) |
| E02 | terminal without IN/OUT buttons, forgotten OUT on Wednesday, a double badge | Wednesday IN is a `missing_out` exception, Tuesday's shift is marked `unpaired_punch_nearby`, week `needs_review` |
| E03 | London night shift with a manual `01:20` punch on the autumn-change night | pinned to 01:20 BST by the next punch's `+00:00` offset (`ambiguous_resolved`), 6.25 h |
| E04 | 13¼ h shift with no break; two bad rows (unknown zone, `25:00`) | 8 regular + 4 OT + 1.25 double time, `no_meal_break;long_shift` warnings (not blocking); both rows rejected with line numbers |
| E05 | manual `01:10` IN on the London autumn-change night, nothing to pin it | `ambiguous_guess`, week `needs_review` |

## Evaluation

`synth.py` generates true shifts as **real elapsed time** in UTC. The 60 employees per run are spread
across New York, Chicago, Los Angeles, London and Berlin, on day, evening and night patterns, with
breaks, 5- or 6-day weeks and some 12.5 h shifts. Each run covers 4 weeks around the autumn clock
changes or 5 weeks around the spring changes of both continents. The punches are then written the way
devices write them:

* local time, with an offset from phones always and from half of the badge terminals;
* blank kinds from 30% of the terminals;
* a 4% double-badge rate;
* a 1.5% forgotten-punch rate. That marks about 24% of employee-weeks as broken.

Truth pay is computed from the true shifts, and every evaluation run asserts that the pay engine
matches the minute-by-minute oracle on them.

Metrics, per employee-week:
* **clean weeks exact**: weeks with no forgotten punch whose (regular, OT, double-time) seconds equal the truth;
* **broken weeks flagged**: recall of `needs_review` on weeks with a forgotten punch, whose true pay is unknowable from the file;
* **clean weeks flagged**: the review workload that is not needed;
* **auto-approved weeks wrong**: among weeks that pass the gate, the share paid differently from the truth. This is the number that costs money;
* **over/under-paid premium hours**: the error in auto-approved weeks, weighted 1× / 1.5× / 2×.

Seeds 1–3 were used while developing (see "Design decisions" for the one rule changed after looking at
them). Seeds 11–20 were run once at the end. **Held-out results** (`reports/eval_heldout.md`, 20 runs,
5,404 employee-weeks for punchclock, 1,283 broken, 932 clean weeks containing a clock change):

| method | clean weeks exact | clean DST weeks exact | broken weeks flagged | clean weeks flagged | auto-approved weeks wrong | overpaid premium h / run | underpaid premium h / run |
|---|---|---|---|---|---|---|---|
| **punchclock** | **99.3%** (97.8–100.0) | **98.2%** (91.1–100.0) | **98.9%** (96.2–100.0) | 1.7% (0.0–3.3) | **0.4%** (0.0–1.2) | **0.1** (0.0–0.9) | **3.9** (0.0–20.3) |
| naive_pairs (baseline) | 30.4% (22.9–38.7) | 37.3% (26.7–47.7) | 55.2% (44.1–70.8) | 42.0% (31.7–48.0) | 64.6% (51.5–71.5) | 7069.1 (5082.1–9647.4) | 51.9 (21.1–88.0) |
| ablation: wall-clock math | 95.8% (93.6–97.3) | 82.4% (75.6–90.5) | 98.9% (96.2–100.0) | 1.3% (0.0–2.8) | 4.0% (1.1–6.7) | 6.5 (0.0–15.8) | 8.9 (0.0–30.8) |
| ablation: no debounce | 73.3% (67.4–79.2) | 74.0% (64.6–85.7) | 98.9% (96.3–100.0) | 42.8% (38.2–50.0) | 1.0% (0.0–3.0) | 4.4 (0.0–25.1) | 4.4 (0.0–15.1) |
| ablation: ignore punch kinds | 98.7% (96.7–99.6) | 97.8% (91.1–100.0) | 94.1% (83.0–98.3) | 2.2% (0.4–4.3) | 1.9% (0.5–4.8) | 7.3 (0.0–35.9) | 16.5 (0.0–45.6) |

Mean (min–max) over the 20 runs. Dev seeds (`reports/eval_dev.md`) give the same picture: punchclock
99.6% clean exact, 99.2% broken flagged, 0.3% auto-approved wrong.

What the numbers say:
* **The spreadsheet method is wrong for most weeks, and its errors are mostly overpayment.** One double
  badge or forgotten punch shifts all later pairs for that employee, so the gaps between shifts get paid:
  about 7,000 premium hours per 60-employee run. Its odd-count flag catches only 55% of broken weeks.
* **Time zones matter only on clock-change weeks, but there they matter a lot.** With everything else kept,
  wall-clock math gets 82.4% of clean DST weeks right versus 98.2%. Across all weeks, 4.0% of auto-approved
  weeks are wrong versus 0.4%.
* **Debounce is mainly a workload win.** Without it, double badges look like unpaired punches, so 42.8% of
  clean weeks go to review (versus 1.7%) and only 73.3% of clean weeks are exact.
* **Punch kinds help detection.** Pure alternation still pays clean weeks well (98.7%), but it notices fewer
  broken weeks (94.1% versus 98.9%), and auto-approved errors rise to 1.9%.
* **Where punchclock is still wrong:** on the held-out runs, 75 clean weeks were flagged. 48 of them were
  spill-over from a broken shift in the neighbouring week, either an orphan punch filed under this week or the
  16 h blocking window. The other 27 held an overlap-hour punch it could not pin (it flags these instead of
  guessing silently). The remaining auto-approved errors are broken weeks it cannot see from the
  punches alone. In one case both punches of a segment were lost. In the other, a lost punch on a blank-kind
  terminal paired the next two punches into a plausible 12 h shift.

## Design decisions

* **Instants, not wall times.** Durations are UTC differences. A device offset is trusted over the zone rule
  (a mismatch is kept and warned as `offset_mismatch`). For an overlap-hour punch without an offset, punchclock keeps the
  candidate that fits between the employee's unambiguous neighbouring punches. If both candidates fit, it
  records an `ambiguous_guess`, which blocks the week. A spring-gap wall time is moved forward by the gap and
  warned (`nonexistent`).
* **Block, don't guess, when pay is unknowable.** A forgotten punch makes the true pay unknowable. The
  exception is filed under the week of the orphan punch. The nearest shift on each side within
  `max_segment + break_join` (16 h) is also blocked, because the missing partner can be that far away and would
  have joined that shift. *This rule was widened after looking at dev seeds 1–3:* an orphan IN on a Sunday
  night left the rest of that shift paid, unflagged, in the next week. The first fix (a 2 h window) still
  missed it. The final rule comes from the policy limits, not from fitting the metric. Held-out seeds were run
  only after it.
* **Inferred kinds have a time limit.** A blank punch closes an open IN only within `max_segment_seconds`
  (14 h). Otherwise it starts a new segment. So a forgotten OUT becomes an exception rather than a 24 h shift.
* **Debounce keeps the first punch** of a burst. It never merges an explicit IN with an explicit OUT, so a
  real 2-minute break with labelled punches survives.
* **One overtime engine for every method.** The engine applies daily 8 h/12 h, then weekly 40 h on regular time
  only (no pyramiding). It is verified against a minute-walking oracle on 300 random policies and weeks, and on
  every evaluation run. The comparison then measures punch handling only, not pay arithmetic.
* **Compliance warnings don't block.** `no_meal_break` and `long_shift` are reported per shift and counted per week.
  Paying the hours is still correct.
* **Rerunnable.** Punches are keyed by content, so reloading a file inserts nothing. All derived tables are rebuilt in
  one transaction.

## Limitations

* The pay rules are a generic daily-then-weekly overtime model with configurable thresholds. They are not any
  jurisdiction's law: no 7th-consecutive-day rule, no shift differentials, no rounding/grace rules, no
  pay-period splitting of a single shift.
* Work-date attribution is per shift start or split at midnight. It cannot be set per employee or per site.
* An overlap-hour punch without an offset and with no informative neighbour is flagged, not resolved. A real system
  could use the terminal's stored UTC or its event order.
* Two lost punches from the same segment, or one lost punch on a terminal without kinds, can produce a plausible
  shift that no punch-only rule can catch. Schedules would be needed.
* Exact duplicate rows (same employee, minute, kind and source) are collapsed at load time. They are not counted
  as debounced.
* All results are on synthetic data with the noise model above. Real punch files will have other failure modes,
  such as devices with wrong clocks or edits by managers.
