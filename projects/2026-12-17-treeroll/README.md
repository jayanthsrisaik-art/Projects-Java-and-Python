# treeroll: rollups over org trees that keep getting reorganised

Finance reports spend by department, and departments roll up into divisions. Then the
company reorganises: a team moves to another division on 1 March, a cost centre closes in
April, and two divisions swap groups every January. Two questions get asked about the same
data, and they have different answers:

* **as-was:** how much did the West division spend in Q1, counted with the tree as it was
  when the money was spent? (This is historical truth. Re-running last year's report must not
  change it.)
* **as-is:** how much did today's West division spend in Q1, counted with today's tree?
  (This is restated, like-for-like comparison.)

Both need an effective-dated hierarchy. The usual shortcuts break quietly: joining facts to a
bridge table without its validity dates counts facts under every parent a team ever had, and
one bad row in a parent feed (a cycle, a missing parent) can corrupt every rollup above it.

treeroll takes a feed of hierarchy change events and does three things:

1. **Validates each day's changes as one atomic batch.** Cycles, orphans, retiring a node
   that still has children, duplicates and retiring unknown nodes all reject the whole day.
2. **Maintains a closure table with validity intervals**
   `(ancestor, descendant, depth, valid_from, valid_to)` incrementally. It recomputes only the
   subtrees a day touches.
3. **Loads it into SQLite for as-was and as-is rollups.** Facts that can't be attributed are
   quarantined.

Every build can be checked against three independent references: a replay of the events, a
recursive CTE over the raw edges, and a brute-force rollup.

## Results (measured: `python -m treeroll bench`)

3 seeds. Each is a 1,500-node cost-centre tree over 3 years (2024-01-01 to 2026-12-31),
reorganised on ~210 random days and every 1 January, with ~137k daily expense facts. Full
table: [`reports/benchmark.md`](reports/benchmark.md). Times are from one machine.

| measure | mean (per seed) |
|---|---|
| closure interval rows | 12,755 |
| same information as a daily-snapshot bridge table | 10,663,163 rows (~836× more) |
| ancestor chains recomputed: incremental vs full rebuild on each change day | 2,593 vs 323,062 (~125× fewer) |
| build time: incremental vs full rebuild | 0.050 s vs 0.882 s |
| monthly as-was / as-is rollup for every node (SQLite) | 0.77 s / 0.70 s |

Correctness checks gave **0 mismatches on every seed**:
* closure vs independent event replay on 374–422 dates (every change date, the day before
  it, and 24 spread dates);
* closure vs recursive CTE on every 7th of those dates;
* as-was monthly rollup vs brute force for every (node, month) cell;
* root totals vs fact totals for every month.

What the common mistakes do to the same data:

| mistake | effect |
|---|---|
| join facts to the closure on node only, ignoring `valid_from/valid_to` | 27.2% of nodes get a wrong all-time total; summed over all nodes, totals are 30% too high; worst node 5.8× its true total |
| …and the root total? | **exactly right** (ratio 1.000). The simulator's moves keep a node's depth, so root→node pairs never get a second row. The bug hides from the one number people usually check. (`test_naive_join_double_counts_when_depth_changes` shows the root doubling once depth changes.) |
| report "this year's divisions" with as-was numbers, or the other way round | 86.4% of division-month cells differ; 7.8% of all spend sits in a different division |
| restate to the current tree without an unmapped bucket | 1.72% of spend (facts on nodes retired since) would silently vanish |

## Architecture

```
hierarchy_events.csv ──► events.py (parse, row checks)
                              │
                              ▼
                        closure.py  day-by-day sweep
                         ├─ apply the day's batch → validate → roll back on any error
                         ├─ affected = old ∪ new subtrees of changed nodes
                         ├─ recompute ancestor chains for affected nodes only
                         └─ diff old vs new chains → close / open closure intervals
                              │ ClosureRow(ancestor, descendant, depth, valid_from, valid_to)
facts.csv ──────────────────► store.py (SQLite)
                         ├─ rollup(mode="was")  facts ⋈ closure ON date ∈ [from, to)
                         ├─ rollup(mode="is", as_of)  closure valid on as_of; UNMAPPED bucket
                         ├─ quarantined_facts   node not active on the fact date
                         └─ ancestors_cte(as_of) recursive CTE from raw edges (cross-check)
                              │
                         verify.py  replay / CTE / brute-force rollup / root balance
                         bench.py   cost, storage, correctness, cost of mistakes
```

Python standard library and SQLite only. The benchmark's root-balance check uses
`FULL OUTER JOIN`, so it needs SQLite ≥ 3.39 (Python 3.12+ ships newer). Tested with
Python 3.13 / SQLite 3.53.

## Setup

```bash
cd projects/2026-12-17-treeroll
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # only pytest
python -m pytest -q               # 35 tests, < 1 s
```

## Usage

```bash
# synthetic feeds (or bring your own CSVs)
python -m treeroll simulate --out data/org                   # 1,500 nodes, 3 years
python -m treeroll simulate --dirty --out data/org-dirty     # with injected feed errors

# check a feed: exit 1 if any day would be rejected
python -m treeroll validate --events data/org-dirty/hierarchy_events.csv

# build the warehouse (refuses on errors unless --skip-bad-days)
python -m treeroll build --events data/org/hierarchy_events.csv --facts data/org/facts.csv \
    --db data/org.db --closure-csv data/closure.csv --quarantine-csv data/quarantine.csv

# rollups: as-was (historical) or as-is (restated to one date's tree)
python -m treeroll rollup --db data/org.db --mode was --grain month --node N0001 N0002
python -m treeroll rollup --db data/org.db --mode is --as-of 2026-12-31 --grain year --out is.csv

# re-check a build against the independent references; full benchmark (~50 s)
python -m treeroll verify --events data/org/hierarchy_events.csv --facts data/org/facts.csv
python -m treeroll bench --seeds 0 1 2 --out reports
```

### Input format

`hierarchy_events.csv`: `node_id,parent_id,valid_from,action`
* `set`: the node becomes active, or moves, under `parent_id` from `valid_from` on. An empty
  `parent_id` makes it a root.
* `retire`: the node stops being active from `valid_from` on. `parent_id` must be empty.
  A later `set` reactivates it.

`facts.csv`: `node_id,date,amount_cents`, with amounts as integer cents so that totals
reconcile exactly.

Dates are ISO and take effect from the start of the day. Intervals are half-open
`[valid_from, valid_to)`, and open rows end at `9999-12-31`.

### Sample inputs and expected outputs

`samples/clean/` and `samples/dirty/` are 40-node, 400-day feeds (`--seed 5`). The dirty one
adds one event of each error kind, each on its own day, plus facts on an unknown node and on
a retired node.

| file | produced by |
|---|---|
| `expected_closure.csv` | `build` on `clean/` (398 interval rows) |
| `expected_rollup_was_year.csv` | `rollup --mode was --grain year` |
| `expected_rollup_is_year.csv` | `rollup --mode is --as-of 2025-02-04 --grain year` |
| `expected_validate_dirty.txt` | `validate` on `dirty/`: cycle, orphan, retired-with-children, duplicate |
| `expected_quarantine_dirty.csv` | `build --skip-bad-days` on `dirty/`: the two unattributable facts |

`tests/test_cli.py` regenerates all five and compares them byte for byte, or row for row.

## Design decisions

* **A day is the unit of change and it is atomic.** Real reorgs arrive as batches: a team and
  its new parent are often created on the same day, and a parent and child may move together.
  Validating event by event would reject valid batches, depending on row order. Validating the
  end-of-day state accepts them (`test_parent_and_child_moving_on_the_same_day`). A bad day is
  rolled back entirely, so the closure never reflects half a reorg.
* **Rejection can cascade, and that is reported, not hidden.** If a rejected day created node
  X, a later day that puts Y under X fails as an orphan
  (`test_rejected_day_can_cascade_into_later_days`). `build` therefore refuses by default.
  `--skip-bad-days` is an explicit opt-in, and it lists the days it skipped.
* **Cycle errors name the nodes whose events closed the loop**, not every node beneath them.
* **Incremental maintenance.** When a node moves, only its subtree's ancestor chains change.
  Chains outside the affected set are reused from memory, so cost is proportional to the moved
  subtrees, not the tree. The full-rebuild mode exists as a reference: both produce identical
  rows, which is tested on 4 seeds and asserted in every benchmark run.
* **Intervals, not snapshots.** One row per (ancestor, descendant, depth) per period of
  validity: 12.8k rows instead of 10.7M for a daily snapshot bridge. A depth change opens a new
  row, so "how many levels below" stays correct for every date.
* **Both rollup modes, named explicitly.** Neither is "the" right answer, so callers must pick
  one. As-is restatement puts facts it can't map into an `__UNMAPPED__` bucket instead of
  dropping them.
* **Quarantine instead of guessing.** A fact on a node that is not active on its date (unknown
  node, already retired) is not attributed anywhere as-was. `quarantined_facts` lists it, and
  the root-balance check compares against attributable facts only.
* **Verification is independent of the builder.** The replay check rebuilds parents from the
  raw events with no shared state. The CTE check runs in SQL. The brute-force rollup walks
  parents per fact. Tests also corrupt a closure (dropping a row, stretching an interval) and
  confirm that the checks catch it.

## Limitations

* **Single-parent trees only.** Matrix organisations, or allocations that split a node across
  several parents with weights, aren't supported.
* **Day granularity.** Changes made within a day can't be ordered.
* **Events must arrive in full.** Backdated corrections (a new event with an old
  `valid_from`) need a rebuild from the full feed. A rebuild is cheap (~0.05 s for 3 years,
  1,500 nodes), but there's no in-place retroactive update.
* **Facts are attributed by node, not amount-weighted or time-apportioned.** A monthly fact is
  attributed with the tree on its date.
* **The rollup queries scan facts.** At 137k facts they take under a second. At billions,
  you'd want facts partitioned by month and pre-aggregated per (node, month) before the
  closure join.
* **Synthetic data.** The reorganisation patterns, and the fact that moves keep depth, are
  simulator choices. The cost-of-mistakes numbers illustrate the failure modes; they aren't
  estimates for any real company.
