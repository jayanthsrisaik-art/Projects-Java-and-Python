# mrrbridge: an MRR bridge that ties out, built from a messy subscription log

Data engineering · 2026-12-31 · Python 3.11+ standard library, SQLite window functions (pytest for tests)

## Problem

Every SaaS finance team reports the **MRR bridge** (also called the MRR waterfall) each month:

```
opening MRR + new + expansion + contraction + churn + reactivation + FX = closing MRR
```

The input is usually a billing export of subscription events, and it is messy:

* the same webhook delivered twice, or re-sent later with a new ingestion time;
* corrections keyed in weeks after the fact, **backdated** to the real effective date, which silently changes months already reported;
* annual plans that must be normalised to a monthly amount, plus discounts and seat counts;
* subscriptions billed in EUR or GBP, where an exchange-rate move looks like expansion or churn unless it is split out;
* rows with impossible dates (`2026-02-30`), unknown plans, zero seats, or one subscription id that belongs to two customers.

Spreadsheet bridges built on top of this rarely tie out. When they do, nobody can say why March changed after it was published. `mrrbridge` builds the bridge as set-based SQL with a fixed set of rules. A separate Python engine implements the same rules, and the two are checked against each other. It also checks that the bridge ties out exactly, to the cent, and it can tell you which published numbers a late event restated.

## What it produces

| file | contents |
|---|---|
| `bridge.csv` | one row per month: opening, new, expansion, contraction, churn, reactivation, fx, closing, customer counts (USD) |
| `customer_movements.csv` | one row per customer per month, with that customer's category and its opening / delta / fx / closing (sums to the bridge) |
| `rejects.csv` | every input row that was not used, with its file row number and the first rule it broke |

`restate` lists every bridge cell that differs between the bridge as published (only events ingested before a cut-off) and the bridge as it stands now.

## Architecture

```
events.csv ─┐                         ┌─ ev_checked   first failing rule per row
plans.csv  ─┼─► loaders (strict for ──►├─ ev_accepted  valid, de-duplicated, conflict-free, MRR in local cents
fx.csv     ─┘   plans & FX, raw text   ├─ sub_month    each subscription's state at every month end
                for events)            ├─ cust_ccy     customer × currency × month local MRR
                                       ├─ movements    opening / base / closing → category, delta, fx
                                       └─ bridge       monthly totals             (sql_engine.py, SQLite)

                same contract as plain Python loops                               (reference.py)
                └── tests require identical rejects, movements and bridge from both engines
```

* `mrrbridge/sql_engine.py` is the production path. Each stage is a table, and `--db stages.db` keeps them so you can inspect a run in the `sqlite3` shell.
* `mrrbridge/reference.py` implements the same rules with dicts and loops. It shares only the config loaders with the SQL engine.
* `mrrbridge/report.py` writes the CSVs, checks the invariants and computes restatement diffs.
* `mrrbridge/synth.py` generates seeded synthetic logs with duplicates, late backdated changes, malformed rows and a subscription-ownership conflict.

## Rules (the contract both engines implement)

1. **Visibility.** With `--as-of T`, rows ingested after `T` are ignored. They are not rejected. This reproduces what was known when a month was closed.
2. **Validation.** Each row gets the first failing rule, in this order: `missing_event_id`, `bad_event_type` (must be start/change/cancel), `bad_effective_date` (a real `YYYY-MM-DD`), `bad_ingested_at` (`YYYY-MM-DDTHH:MM:SS`, UTC), `missing_ids`, `unknown_plan`, `bad_quantity` (integer 1..1,000,000), `bad_discount` (integer 0..100). Cancels need no plan or quantity.
3. **Duplicates.** Among valid rows with the same `event_id`, the latest `ingested_at` wins, then the later file row. The others are rejected as `superseded_duplicate`.
4. **Ownership.** A subscription that maps to more than one customer is quarantined entirely (`subscription_customer_conflict`). Guessing the owner would move MRR between customers.
5. **State.** Every start or change event carries the subscription's full state (plan, seats, discount) from its effective date. A cancel sets it to zero. When several events share a date, the latest ingestion wins, so a correction keyed in later replaces the original regardless of file order.
6. **MRR.** `price × seats × (100 − discount%) / (100 × months in billing period)` in local cents, rounded half-up once per subscription state.
7. **Snapshot.** MRR is measured at each **month end**.
8. **Valuation.** Opening is valued at last month's rate and closing at this month's rate. `base` = closing local MRR at *last* month's rate. `base − opening` is the business movement and `closing − base` is the FX effect. Rounding is per customer and currency, in integer cents, so `opening + delta + fx = closing` holds exactly.
9. **Category.** Each customer gets one category per month:
   * inactive → active: `new`, or `reactivation` if the customer had MRR at any earlier month end (history before the report range is included);
   * active → inactive: `churn`;
   * otherwise the sign of `delta`: `expansion` or `contraction` (or `flat`).
10. **Missing FX rates fail the run.** If a currency with MRR lacks a rate for a month that needs one, the run stops with an error rather than guessing.

## Setup

```bash
cd projects/2026-12-31-mrrbridge
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt      # only pytest; the tool itself is stdlib
```

## Usage

```bash
# bridge for Jan–Apr 2026 from the sample, also running the reference engine as a cross-check
python -m mrrbridge run --events samples/input/events.csv --plans samples/input/plans.csv \
    --fx samples/input/fx.csv --start 2026-01 --end 2026-04 --out out --cross-check

# what changed in Jan–Feb since they were published on 3 March?
python -m mrrbridge restate --events samples/input/events.csv --plans samples/input/plans.csv \
    --fx samples/input/fx.csv --start 2026-01 --end 2026-02 --published-as-of 2026-03-03T00:00:00

# a bigger synthetic log
python -m mrrbridge synth --out syn --customers 5000 --seed 11
python -m mrrbridge run --events syn/events.csv --plans syn/plans.csv --fx syn/fx.csv \
    --start 2026-01 --end 2026-06 --out syn/out --db syn/stages.db
```

Exit codes: `0` ok, `1` bad input or config (bad month, missing FX rate), `2` an invariant failed, `3` the two engines disagree.

### Sample input and expected output

`samples/input/` is a 19-row log written to cover each case once: a seat expansion, a later same-day correction of that expansion, an annual plan, a EUR customer with a rate move and then a discount, a churn followed by a reactivation, a start and cancel inside one month, a backdated start ingested a month late, a duplicate delivery, four malformed rows and a subscription used by two customers. `samples/expected/` holds the output, which was checked by hand:

```
month    opening   new     expansion contraction churn    reactivation fx     closing
2026-01  200.00    232.00  0.00      0.00        -100.00  0.00         0.00   332.00
2026-02  332.00    0.00    100.00    0.00        0.00     0.00         12.00  444.00
2026-03  444.00    0.00    0.00      0.00        0.00     50.00        0.00   494.00
2026-04  494.00    0.00    0.00      -36.00      0.00     0.00         -4.50  453.50
```

How the numbers come out:

* **January.** bolt cancels its annual plan (−100.00 churn). cora starts 3 seats × €40 = €120, valued at 1.10 (+132.00 new). dune (+50) and fern (+50) are also new. fern's start was ingested on 14 Feb but backdated to 10 Jan.
* **February.** acme goes from 2 to 5 seats, and a correction ingested on 15 Mar fixes that to 4 (+100.00 expansion, not +150). EUR moves from 1.10 to 1.20, so cora's unchanged €120 shows **+12.00 FX** and no expansion. eve starts and cancels within the month and never appears.
* **March.** bolt comes back on a monthly plan: +50.00 **reactivation**, not new, because bolt had MRR before.
* **April.** cora gets a 25% discount: €90 at last month's rate 1.20 is 108, so −36.00 contraction. Then 1.20 → 1.15 gives −4.50 FX.

`restate` for Jan–Feb published on 3 March reports `2026-02 expansion 150.00 -> 100.00` and `closing 494.00 -> 444.00`. That is the late correction (`samples/expected/restate_feb.txt`).

## Tests

```bash
python -m pytest -q
```

59 tests, all passing on Python 3.13 / SQLite 3.55 / pytest 9.1 in this run:

* `test_scenarios.py` has 12 hand-computed scenarios, each run against **both** engines (24 tests): each category, reactivation that depends on history before the report range, annual normalisation with half-up rounding, a start and cancel within one month, the FX split, same-day corrections in either file order, duplicate ids, every validation reason, ownership conflicts, `as_of`, missing FX rates and an empty log.
* `test_properties.py` runs on five seeded synthetic logs (30 tests):
  * the SQL and reference engines give identical rejects, movements and bridge;
  * a guard confirms that every category, FX and the main reject reasons actually occur, so agreement is not trivial;
  * the invariants hold (opening + movements + FX = closing, opening = previous closing, customer rows sum to the bridge);
  * shuffling the input changes nothing;
  * a sub-range equals the same months of a full run;
  * a restatement only touches months on or after the earliest late event.
* `test_cli.py` (5 tests) checks that the CLI reproduces `samples/expected/` byte for byte, the restate text, the reference engine and the error exits.

To check that the tests catch real bugs, I made one-line mutations to the SQL engine and ran the suite against each: a reversed tie-break caused 3 failures, valuing `base` at the closing rate caused 8, and dropping half-up rounding caused 6. One mutation survived: `h.month < bm.prev` in place of `h.month < u.month` for reactivation history. That mutation is equivalent: the check only runs when the customer was inactive last month, so both conditions select the same months.

### Measured performance

Synthetic log with 5,000 customers (17,520 rows, 1,260 rejected), bridge for Jan–Jun 2026, on a 4-vCPU cloud container: the SQL engine takes **0.59 s** end to end (`time`, including CSV read and write). The same run with `--cross-check` takes **0.88 s**. Before indexing `cust_active (customer_id, month)` and giving the reference engine a per-customer index, these were 4.4 s and 36.6 s.

## Design decisions

* **Two engines instead of one plus a few asserts.** Invariants catch arithmetic slips but not a wrong rule applied consistently, like valuing `base` at the wrong rate. A second implementation in a different style catches that kind of mistake.
* **Integer cents and micro-unit FX rates.** Floats make a bridge off by a cent. Integer half-up rounding is defined identically in SQLite and Python, so the engines match exactly and the bridge ties out.
* **Rejects carry a reason.** No row disappears silently, and the reason order is part of the contract, so both engines report the same reason for each row.
* **Full-state events.** Treating `change` as "the state from this date" rather than a delta makes the result independent of event order and makes a backdated correction a simple replacement.
* **`as_of` replaces snapshots.** Restatement needs no stored copy of last month's output: the published bridge is recomputed from the same log filtered by ingestion time.
* **Strict config, lenient events.** A bad plan price or a missing FX rate stops the run. Bad events are quarantined so the rest of the month can still close.

## Limitations

* **Month-end snapshot.** Subscriptions that start and cancel inside one month never appear. This is the common convention, but it understates gross new and churn.
* **No proration or invoices.** The tool measures contracted MRR. It does not compute what was billed, and it does not model trials, pauses, usage-based charges or credits.
* **One category per customer per month.** A customer who expands one subscription and cancels another nets out into a single category, the usual "customer-level" bridge. A subscription-level bridge would need another grain.
* **Ambiguous same-key duplicates.** If two copies of the same `event_id` have the same `ingested_at` but different payloads, the later file row wins. That depends on file order, though shuffling exact duplicates does not change results.
* **FX source.** One rate per currency per month, supplied by you. There is no rate fetching and no daily or average-rate convention.
* **Scale.** The SQL engine is single-process SQLite. The `sub_month` stage joins every event to every later month end, so very long histories should first be compacted to one state per subscription per month.
* **Synthetic data only.** The data in this repo is synthetic or hand-written. Real billing exports need a mapping step into the event schema.
