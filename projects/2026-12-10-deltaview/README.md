# deltaview — incrementally maintained aggregate views over SQLite

Dashboards are usually backed by summary tables such as "revenue by region and
status", built by joining a fact table to a dimension and grouping. Pipelines
keep those tables current in one of two ways, and both have problems:

* **Full refresh** (`DELETE` + `INSERT … SELECT … GROUP BY`) is always correct,
  but every run scans the whole fact table, even when only 0.25% of it changed.
* **Append-only incremental** (add the new rows' amounts to the totals) is fast,
  but wrong as soon as the feed contains updates, deletes or dimension changes.
  An order that moves from `placed` to `cancelled` stays counted, a deleted
  maximum is never forgotten, and a customer who moves region keeps their
  history in the old region.

`deltaview` maintains such views **incrementally and exactly**. It takes a small
JSON spec (fact table, optional many-to-one join, filters, group-by, aggregates)
and change batches in JSONL (upserts carry full rows, deletes carry keys). Each
batch updates the base tables and every view in one SQLite transaction.
`verify` checks the result against a from-scratch `GROUP BY`.

Supported aggregates: `count(*)`, `count(col)`, `sum`, `avg`, `min`, `max` and
`count_distinct`, under inner or left joins with `=, !=, <, <=, >, >=, in,
not_in, is_null, not_null` filters.

## Results (measured; `reports/bench.md`)

Synthetic retail data (customers dimension + orders fact; 2% of orders have no
amount, 1% reference a customer that does not exist yet). The views are the 3 in
`samples/spec.json`. About 2% of each batch is customer changes (region/segment
moves, email-only edits, new and deleted customers). The rest is 55% new
orders, 33% order updates (status, amount, SKU, customer) and 12% deletes. Each strategy gets the same
batches in its own on-disk database. After every batch, the result is compared
with a full recompute.

| orders | strategy | median ms / 1,000-change batch (3 seeds) | batches matching recompute | groups wrong at end | revenue error at end |
|---:|---|---:|---:|---:|---:|
| 20,000 | **ivm** | 22.1–23.1 | **24/24** | **0** | **0%** |
| 20,000 | full refresh | 43.7–45.2 | 24/24 | 0 | 0% |
| 20,000 | naive append-only | 17.1–23.9 | 0/24 | 525–553 of ~1,480 | +11.3 to +11.9% |
| 100,000 | **ivm** | 41.6–45.0 | **24/24** | **0** | **0%** |
| 100,000 | full refresh | 215–239 | 24/24 | 0 | 0% |
| 100,000 | naive append-only | 36.5–37.6 | 0/24 | 544–552 of ~2,950 | +2.7% |
| 400,000 | **ivm** | 71.9–78.8 | **24/24** | **0** | **0%** |
| 400,000 | full refresh | 1,322–1,408 | 24/24 | 0 | 0% |
| 400,000 | naive append-only | 61.5–74.0 | 0/24 | 548–566 of ~5,320 | +0.7% |

* With 400k orders, a 1,000-change batch costs **~17–20× less** with IVM than with
  a full refresh (16.9–19.6× across the three seeds). IVM time grows with the batch size and the number of fact rows
  it affects. Full-refresh time grows with the table size.
* The naive baseline is about as fast as IVM but wrong from the first batch on.
  Its revenue error looks small at 400k orders only because the 8 batches touch
  a smaller share of the table.

**When to stop being incremental** (200k orders, one batch on a fresh copy):

| changes in batch | fact rows affected | ivm ms | full refresh ms | full / ivm |
|---:|---:|---:|---:|---:|
| 100 | 131 | 15.4 | 396 | 25.8× |
| 1,000 | 1,313 | 57.8 | 547 | 9.5× |
| 10,000 | 12,333 | 296 | 666 | 2.2× |
| 50,000 | 52,912 | 928 | 1,061 | 1.1× |
| 200,000 | 177,340 | 4,069 | 3,379 | 0.83× |

The break-even point on this machine falls between 50k and 200k changes, i.e.
when a batch touches somewhere between 25% and 100% of the table. Above that,
recomputing is cheaper, so backfills should use `rebuild()`.

**Dimension changes** (200k orders, customer-only batches):

| batch | fact rows affected | ivm ms | full ms | naive correct? |
|---|---:|---:|---:|---|
| 100 region moves | 1,953 | 27.8 | 344 | **no** |
| 100 email-only updates | 0 | 2.1 | 363 | yes |

A region move fans out to all of that customer's orders. An email edit fans out
to none, because no view reads `email`.

Timings are wall-clock numbers from a single run on one machine (Python 3.13,
SQLite 3.53). Compare the ratios, not the absolute values. The correctness
columns are exact.

## How it works

```
 changes.jsonl ──parse/validate──▶ staging (temp) ──net per key (last wins)──▶ _net_<table>
                                                                              │
             ┌────────────────────────────────────────────────────────────────┘
             ▼
 affected fact keys  = fact rows whose *view-relevant* columns changed (or were inserted/deleted)
                     ∪ fact rows referencing a dimension row whose view-relevant columns changed
             │
             ├─▶ contributions of affected rows vs PRE-batch tables   → sign −1 ┐
             ├─▶ apply net upserts/deletes to base tables                        ├─▶ _d_<view>
             └─▶ contributions of affected rows vs POST-batch tables  → sign +1 ┘
                                                                              │
 merge per group: _count += Σsign, _s += Σsign·x, _n += Σsign·[x not null]   ◀┘
                  value multiset (group, value) → cnt += Σsign  (min/max/count_distinct)
                  drop groups with _count = 0, recompute outputs of touched groups only
```

* **Exactness.** Because the join is many-to-one, each fact row contributes at
  most one tuple. Subtracting its old tuple and adding its new one gives an
  exact delta: Δ(R⋈S) = ΔR⋈S_old + R_new⋈ΔS. This holds for inner and left
  joins, for filters, and for rows that move between groups.
* **Before-images come from the base table**, not from the feed. A feed that
  sends only after-images (most CDC sources) can't make the view subtract a
  value it never added.
* **MIN/MAX/COUNT DISTINCT under deletes** use a per-group value multiset
  (`_ms_<view>_<j>`). Deleting the current maximum picks the next one from an
  indexed lookup instead of rescanning the group.
* **Column pruning.** A change counts only if it alters a column that the view
  reads (group key, filter, aggregate argument, join key). This is why email
  edits cost nothing.
* **Atomic and idempotent.** Each batch runs in one `BEGIN IMMEDIATE`
  transaction: base tables, view state, helper tables and the batch-log row all
  commit together. A batch id defaults to the content digest. A replay is
  skipped, and a replay with different content under the same id is refused.
  Negative counts abort the batch instead of producing a wrong view.

Tables: base tables are `STRICT` and named as in the spec. View state lives in
`_mv_<view>`, and a plain SQL view `<view>` exposes only the output columns.

## Setup

Requires Python ≥ 3.11 and its bundled SQLite (≥ 3.37 for `STRICT` tables).
There are no runtime dependencies. pytest is used for tests only.

```bash
cd projects/2026-12-10-deltaview
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # pytest only
pip install -e .                       # optional: installs the `deltaview` command
```

## Usage

```bash
# build a database from the spec and the sample CSVs
python -m deltaview init demo.db --spec samples/spec.json \
    --load customers=samples/customers.csv --load orders=samples/orders.csv

# apply change batches (one transaction each), inspect, verify
python -m deltaview apply demo.db samples/batch1_orders.jsonl samples/batch2_customers.jsonl
python -m deltaview show demo.db revenue_by_region            # or --format csv|json
python -m deltaview verify demo.db                            # exit 1 on any mismatch
python -m deltaview history demo.db

python -m deltaview apply demo.db samples/bad_batch.jsonl     # exit 2: line 2 ... expects INTEGER
python -m deltaview apply demo.db samples/batch2_customers.jsonl  # {"status": "skipped", ...}

# baselines use the same CLI
python -m deltaview init full.db --strategy full  --spec samples/spec.json ...
python -m deltaview init bad.db  --strategy naive --spec samples/spec.json ...

# benchmark (several minutes); --quick finishes in about a second
python -m deltaview bench --out reports
```

Sample walkthrough (`samples/`): batch 1 deletes order 103 (15,000 cents, the
`north/delivered` maximum), cancels order 104, and inserts order 114 twice in
the same batch, where the last version wins. Order 115 is inserted and then
deleted, so it nets to nothing. Batch 2 moves customer 2 to `south`, adds
customer 6 (whose order 111 had been in the `NULL` region), deletes customer 5
(its orders move to the `NULL` region under the left join and drop out of the
inner-joined `segment_buyers`), and edits an email (no effect). The expected
outputs are in `samples/expected/` and were checked by hand. For example,
`north/delivered` falls back to a maximum of 3,100 after the 15,000 order is
deleted.

Spec format:

```json
{"name": "revenue_by_region", "from": "orders",
 "join": {"table": "customers", "on": {"customer_id": "customer_id"}, "type": "left"},
 "where": [["orders.status", "not_in", ["cancelled"]]],
 "group_by": ["customers.region", {"col": "orders.status", "as": "status"}],
 "aggregates": {"n_orders": ["count", "*"], "revenue_cents": ["sum", "orders.amount_cents"],
                "largest_cents": ["max", "orders.amount_cents"], "distinct_skus": ["count_distinct", "orders.sku"]}}
```

## Tests

```bash
python -m pytest          # 130 tests, ~3 s
```

* **Property tests:** 25 seeds × 2 strategies × 12 random batches are checked
  against a pure-Python oracle that doesn't use SQL. The random cases cover
  composite keys on both sides, REAL and TEXT arguments, NULLs everywhere,
  NULL join keys, left and inner joins, `in`/range/null filters, a view with no
  GROUP BY, and repeated keys within a batch.
* **Mutation check (manual):** each of these deliberate bugs fails 27–55
  engine tests: dropping dimension propagation, dropping the −1 pass, netting
  first-wins instead of last-wins, disabling update detection, and MIN computed
  as MAX.
* **Scenario tests:** deleting the current minimum, dimension moves and
  deletes, netting, empty-group cleanup, replay and changed-replay, rollback on
  a mid-batch failure, detection of corrupted state, and reopening a database.
  The last one is a regression test for a real bug found while writing the
  samples: the spec was stored with sorted keys, so aggregates were reordered
  on reopen.
* **CLI tests:** the sample outputs must match `samples/expected/` byte for
  byte under both `ivm` and `full`. They also cover a bad batch being rejected
  atomically with its line number, verify exit codes, and a quick benchmark
  smoke run.

## Design decisions

* **A restricted spec instead of SQL parsing.** Exactness depends on knowing
  that the join is many-to-one and that each aggregate can be decomposed. A
  JSON spec makes both checkable: the join must cover the dimension's whole
  primary key, or the spec is rejected. Parsing arbitrary SQL would require
  rejecting most of it anyway.
* **Signed contributions instead of per-operator delta rules.** The engine
  recomputes the old and new tuple of each affected fact row and lets the
  signed sums cancel. Join, filter and group moves need no special cases, and
  the same code serves the initial build, which is a +1 pass over every row.
* **Multiset helpers instead of rescanning on delete.** This costs extra
  storage (one row per distinct value per group) to make MIN/MAX/COUNT
  DISTINCT O(changed values). A "rescan dirty groups" approach would be smaller
  but degrades on large groups.
* **Group key as `json_array(...)`.** SQLite treats NULLs as distinct in
  `UNIQUE`/`PRIMARY KEY` constraints, so a composite key with a NULL region
  would never conflict. JSON encoding gives NULL groups a stable key.
* **Groups with zero rows disappear**, including a view with no GROUP BY. This
  matches `GROUP BY` semantics; the oracle uses `HAVING COUNT(*) > 0`.

## Limitations

* One fact table plus at most one many-to-one dimension per view. There are no
  fact-to-fact joins, nested views, expressions or `HAVING`.
* Sums over `REAL` columns accumulate floating-point error across batches, so
  `verify` uses a relative tolerance of 1e-9. Store money as integer cents, as
  the sample does.
* Above roughly 25–100% of the table per batch (on this machine), a full
  refresh is faster. deltaview does not switch to it automatically; call
  `rebuild()` for backfills.
* A large dimension change, such as re-mapping every customer, fans out to a
  large share of the fact table. It stays correct, but becomes as expensive as
  a refresh.
* Single writer: the transaction uses `BEGIN IMMEDIATE`, so concurrent `apply`
  calls are serialised by SQLite's lock rather than merged.
* Changes are trusted to be in order within a batch and across batches. The
  engine can't detect a stale after-image that arrives after a newer one
  (there is no per-row version column).
* The benchmark data is synthetic, and its timings come from one machine and
  one run per configuration.
