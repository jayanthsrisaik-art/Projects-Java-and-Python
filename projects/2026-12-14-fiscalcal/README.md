# fiscalcal: retail fiscal calendars and comp sales that handle the 53rd week

Data engineering · 2026-12-14 · Python 3.11+ standard library, SQLite (pytest for tests)

## Problem

Retailers don't report by calendar month. They use a **52/53-week fiscal calendar**: every
year ends on the same weekday (NRF: the Saturday nearest 31 January), so each "month" is
exactly 4 or 5 whole weeks (a 4-5-4, 4-4-5 or 5-4-4 pattern). Comparing Saturday with
Saturday cancels out the weekday mix. The catch is that 364 days is 1.24 days short of a
year, so every 5 or 6 years the calendar gains a **53rd week**. FY2023 in the NRF calendar
ran from 29 Jan 2023 to 3 Feb 2024.

Warehouses often get this wrong in a few ways:

* the date dimension is a hand-filled spreadsheet that nobody checks;
* "same period last year" joins on `(fiscal_year - 1, fiscal_period)`, so the 5-week
  January of a 53-week year is compared with a 4-week January (+25%), and every period of
  the next year is compared with a window shifted by one week;
* new and closed stores are left in, so "growth" includes store openings.

`fiscalcal` generates and validates the calendar, loads it with store and sales data into
SQLite, computes comparable-store sales under several conventions in plain SQL, and
**measures how wrong each convention is** on synthetic data where the true like-for-like
growth is known.

## Architecture

```
configs/*.toml ──> calendar.py ──> dimension.py ──(validate)──> dim_date
                   year ends, periods,      24 columns,              │
                   comp dates               structural checks        │
stores.csv ┐                                                         ▼
sales.csv  ┴──> warehouse.py: line-numbered validation ──> SQLite (schema.sql)
                                   one transaction, full refresh     │
                                                                     ▼
                         sql/windows.sql  ──> comp_window (5 conventions, from dim_date only)
                         sql/comps.sql    ──> growth per window, comp-store rule
                                                                     │
synth.py (known trend) ──> experiment.py ──> reports/benchmark.md ◄──┘
```

| module | role |
|---|---|
| `fiscalcal/calendar.py` | `CalendarConfig` (pattern, year-end month, weekday, `last`/`nearest` rule, year label); year boundaries; per-day fiscal attributes, including two comparable dates |
| `fiscalcal/dimension.py` | builds `dim_date` rows, `validate_rows` (contiguity, 7-day weeks, 52/53 weeks, pattern per period, quarter/period consistency, comp dates same weekday, no comp for week 53), CSV I/O, check against a published calendar |
| `fiscalcal/holidays.py` | Easter (Meeus/Jones/Butcher), Thanksgiving and other US retail events |
| `fiscalcal/warehouse.py` | strict CSV readers, atomic idempotent load, runs the SQL |
| `sql/schema.sql`, `sql/windows.sql`, `sql/comps.sql` | warehouse tables, comparison windows, comp sales |
| `fiscalcal/synth.py` | multi-store daily sales = scale × shared trend × weekday × season × events × noise, with store openings and closures |
| `fiscalcal/experiment.py` | benchmark: runs the real load+SQL path and compares each reported growth with the true trend growth |
| `fiscalcal/cli.py` | `years`, `lookup`, `build-dim`, `check`, `synth`, `load`, `comps`, `bench` |

### Comp conventions (`--method`)

| method | current window | compared with |
|---|---|---|
| `calendar_month` | Gregorian month | same month last year |
| `fiscal_unrestated` | whole fiscal period, including week 53 | the same period number last year |
| `fiscal_restated` | fiscal period without week 53 | the same days shifted back 364 days (same weekdays; in the year after a 53-week year this is weeks 2–53 of the prior year) |
| `fiscal_year_unrestated` | whole fiscal year (52 or 53 weeks) | whole prior year |
| `fiscal_year_restated` | the 52 weeks without week 53 | the same days shifted back 364 days |

The **comp-store rule**: a store counts for a window only if it was open on the first day
of the prior window and is still open on the last day of the current one. `--all-stores`
turns it off (shown as `+all_stores` in the benchmark).

## Setup

```bash
cd projects/2026-12-14-fiscalcal
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt   # only pytest; the package uses the standard library
```

## Usage

```bash
# Year boundaries (default config: NRF 4-5-4)
python -m fiscalcal years 2022 2025
python -m fiscalcal years --config configs/sep_last_sat_445.toml 2022 2025

# Fiscal attributes of a date
python -m fiscalcal lookup 2024-02-03 2024-02-04

# Validated date dimension as CSV (fails with a list of problems if any check fails)
python -m fiscalcal build-dim --start 2015-01-01 --end 2030-12-31 --out dim_date.csv

# Compare generated boundaries with a published calendar
python -m fiscalcal check samples/nrf_published_years.csv

# Load the sample stores and sales, then report comps
python -m fiscalcal load --db wh.sqlite --stores samples/stores.csv --sales samples/sales.csv
python -m fiscalcal comps --db wh.sqlite --method fiscal_restated
python -m fiscalcal comps --db wh.sqlite --method fiscal_year_unrestated

# A bad file is rejected with line numbers and the warehouse is left unchanged
python -m fiscalcal load --db wh.sqlite --stores samples/stores.csv --sales samples/bad_sales.csv

# Re-run the benchmark (about 90 s): writes reports/benchmark.md, bench_summary.json, bench_windows.csv
python -m fiscalcal bench --seeds 5 --stores 20

# Tests
python -m pytest
```

Configs are small TOML files:

```toml
[calendar]
name = "nrf-454"
pattern = "4-5-4"          # weeks per period within each quarter
year_end_month = 1
end_weekday = "saturday"
rule = "nearest"           # or "last"
label = "start"            # FY named after the year it starts in ("end" = year it ends in)
period_names = ["Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan"]
```

### Sample inputs and expected outputs

| file | what it is |
|---|---|
| `samples/stores.csv`, `samples/sales.csv` | 6 synthetic stores (one opens late, one opens and closes), daily sales FY2022–FY2024 (`synth --seed 7`) |
| `samples/bad_sales.csv` | one duplicate, an impossible date, a sale before a store opened, an unknown store, a negative and a non-numeric amount |
| `samples/nrf_published_years.csv` | NRF 4-5-4 year boundaries FY2018–FY2025 |
| `samples/expected/years_2022_2025.csv` | output of `years 2022 2025` |
| `samples/expected/dim_date_week53.csv` | dimension rows 21 Jan–10 Feb 2024 (weeks 52, 53, then FY2024 week 1) |
| `samples/expected/comps_<method>.csv` | output of `comps` for each method on the sample warehouse |
| `samples/expected/bad_sales_rejection.txt` | the loader's rejection message for `bad_sales.csv` |

The sample shows the 53rd-week problem directly (`comps_fiscal_year_*.csv`): FY2023 grew
**2.21%** unrestated (371 days vs 364) against **0.52%** restated, and FY2024 grew
**0.47%** unrestated (364 days vs 371) against **2.20%** restated.

## Results (measured)

`python -m fiscalcal bench`: NRF 4-5-4 calendar, 5 seeds, 20 stores each, daily sales
1 Feb 2015 – 31 Jan 2026 with per-year true growth drawn from U(−2%, +8%). Comp windows
FY2016–FY2025 (two 53-week years: FY2017 and FY2023). Error = reported comp growth minus
true like-for-like growth, in percentage points. Table for 5% daily noise per store
(`reports/benchmark.md` also has the noise-free run, which gives nearly the same numbers):

| method | windows | MAE | max | in 53-week years and the year after | windows with no holiday move |
|---|---|---|---|---|---|
| calendar_month | 600 | 1.78 | 7.96 | – | 1.50 (n=500) |
| fiscal_unrestated | 600 | 1.74 | **28.01** | 2.86 (n=240) | 0.42 (n=280) |
| **fiscal_restated** | 600 | **0.87** | 6.15 | **0.69** (n=240) | 0.42 (n=280) |
| fiscal_restated, all stores | 600 | 4.73 | 23.41 | 4.44 (n=240) | 4.90 (n=280); bias +2.26 |
| fiscal_year_unrestated | 50 | 0.83 | 2.26 | 1.85 (n=20) | 0.15 (n=30) |
| **fiscal_year_restated** | 50 | **0.14** | 0.49 | **0.13** (n=20) | 0.15 (n=30) |

What the numbers say:

* **Restating halves the period error** (MAE 1.74 → 0.87 pp) and removes the worst case:
  without restatement, January (P12) of a 53-week year is off by +25.7 to +28.0 pp
  (35 days vs 28), and the next January by −18.2 to −19.8 pp. Annual comps go from 0.83 to
  0.14 pp MAE; the unrestated annual number is off by 1.6–2.3 pp in both a 53-week year and
  the year after.
* **Fiscal periods beat calendar months** even outside 53-week years: with no holiday moving
  between windows, calendar months are still off by 1.50 pp on average (weekday mix,
  leap day) vs 0.42 pp for fiscal periods.
* **What restatement can't fix is moving holidays.** Its 19 largest errors (4.2–6.2 pp) are
  all periods where Easter weekend crosses a period boundary between years (MAE 3.36 pp on
  those 80 windows). Christmas/New Year days that fall on the other side of the
  period-11/12 boundary give 2.40 pp (n=20). These need a holiday adjustment on top of the
  calendar.
* **The comp-store rule matters more than the calendar:** with every store included,
  reported growth is +2.26 pp too high on average because of store openings in this
  synthetic chain.

These numbers come from a synthetic model with one growth trend shared by all stores. They
show how large each kind of error is relative to the others; they are not estimates for a
real retailer.

## Tests

61 tests (`python -m pytest`, about 4 s):

* year ends match a brute-force oracle for every month × weekday × rule, 1990–2060;
  years tile time; every 400-year Gregorian cycle has exactly 71 53-week years
  (146,097 days = 20,871 weeks = 400 × 52 + 71) for both rules; never two 53-week years
  in a row;
* NRF boundaries match the published list; known 4-5-4 period dates; December year ends that
  cross New Year; `label=end`;
* every day 2015–2030: restated comp is exactly 364 days back in the prior fiscal year (none
  for week 53), and the unrestated comp has the same week number and weekday;
* the dimension validator passes for every shipped config over 2010–2031 and catches six
  kinds of tampering and a wrong pattern;
* **SQL comps equal a pure-Python recomputation** from the raw CSVs for all 5 methods with
  and without the comp-store rule, and equal the committed expected outputs;
* window shapes (364-day shift, whole months, week 53 excluded, 35-day period), comp-store
  eligibility at the exact open/close dates, coverage filtering;
* loads are idempotent; a rejected load reports all 6 problems in `bad_sales.csv` and
  leaves the warehouse unchanged; store-file validation;
* a small benchmark run checks the directional claims above, and the CLI is tested end to end.

## Design decisions

* **One source of truth for comparability.** `dim_date` carries `comp_date_364` and
  `comp_date_week`; `windows.sql` builds every comparison window from `dim_date` alone, so
  BI tools and the benchmark use the same SQL.
* **Restated = 364 days back, week 53 excluded.** In the year after a 53-week year this
  compares week *n* with prior-year week *n+1*, so the same time of year is compared
  (NRF-style restatement). Week 53 has no comparable and is left out of comps, and
  `fiscal_period`/`fiscal_year` still include it for absolute reporting.
* **Validate the dimension from its rows**, not by re-running the generator, so the same
  check works on an exported or hand-edited CSV, and the loader refuses to write an invalid
  one.
* **Fail closed on input**: every bad line is reported with its line number and nothing
  is written; a load is a full refresh in one transaction, so reruns are idempotent.
* **Truth from the generator, estimates from the production path.** The benchmark writes
  CSVs and goes through the same validation, SQLite load and SQL as a real user, so it
  measures the code that ships.
* Standard library only: the problem is calendar arithmetic and SQL, not something that
  needs pandas.

## Limitations

* The 53rd week always goes into period 12. Some companies put it in another quarter or
  restate quarters differently; that isn't configurable yet.
* Only Gregorian 52/53-week calendars with a 4-4-5 style pattern. 13×4-week calendars and
  ISO-week calendars aren't supported (ISO year/week are included as columns).
* Moving holidays are tagged in the benchmark but not adjusted. `retail_event` is only a
  flag in `dim_date`.
* The comp-store rule is the simple "open for both whole windows" rule. Real policies
  often require 13+ months open, exclude remodels and relocations, and handle temporary
  closures; missing days for an eligible store aren't imputed (`cur_rows`/`prev_rows` are
  reported so gaps are visible).
* Synthetic data only: one growth trend shared by all stores, multiplicative effects, and
  holiday sizes I chose. The relative size of the errors depends on those choices.
* The published-calendar check covers year boundaries only (FY2018–FY2025, typed in from
  the NRF convention); period boundaries are checked against the pattern, not an external
  source.
