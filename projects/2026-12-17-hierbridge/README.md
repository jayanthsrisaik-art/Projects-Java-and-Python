# hierbridge

Turn an **effective-dated org / cost-centre hierarchy** (a feed of "node X reports to Y from date D" rows) into a validated, time-versioned **bridge table** in SQLite. Use it to roll up postings two ways:

- **as-was**: every posting rolls up through the hierarchy that was valid on its posting date (what the org looked like at the time);
- **as-is**: all history is restated onto the hierarchy on a report date. Postings on merged or closed cost centres follow their merge chain, and anything that cannot be placed goes into an explicit `UNMAPPED` row, so totals still reconcile.

Python standard library + SQLite only. Data engineering project, 2026-12-17.

## Problem

Finance and HR reports roll amounts up a hierarchy: team → department → division → group. That hierarchy keeps changing. Teams move, departments merge, new divisions appear, and the feed describing those changes is messy:

- changes arrive **late** (recorded weeks after their effective date) and out of order;
- a change is sometimes recorded wrong and **corrected** later for the same effective date;
- a reorg arrives as a **batch of rows on one day**: move the teams, then close the old department;
- bad rows happen: parents that don't exist, moves that would create a **cycle**, closing a department that still has teams.

The usual shortcuts give wrong numbers:

- applying today's hierarchy to all history;
- snapshotting the hierarchy at month end;
- loading changes as SCD2 rows stamped with their arrival date;
- replaying the feed without validation.

The benchmark below measures how wrong each one is.

## Architecture

```
changes.csv ─► inputs.parse_changes ──► timeline.build_timeline ──► bridge_rows / node_rows ─┐
               (row checks, dedupe,     (group by effective date,                            │
                corrections)             validate day as a unit,                             ▼
                                         reject to a fixed point)                 SQLite warehouse
postings.csv ─► inputs.parse_postings ─► screen: node active on posting date ─►  dim_node (SCD2)
                                                                                 bridge (ancestor, descendant,
                                                                                         depth, valid_from, valid_to)
                                                                                 node_close (merge chains)
                                                                                 postings, rejects, meta
                                                                                        │
                  check(): invariants + recursive-CTE cross-check  ◄────────────────────┤
                  rollup(as-was | as-is), path_at(), reconcile()   ◄────────────────────┘
```

| Module | Role |
|---|---|
| `hierbridge/inputs.py` | CSV parsing. Row-level rejects with line numbers. Exact-cent amounts (`Decimal`, ≤ 2 dp). Per (node, effective date): identical rows are deduplicated, the **latest recorded** correction wins, and a tie between different rows rejects all of them. |
| `hierbridge/timeline.py` | Replays changes in effective-date order, applying each day's changes **together**. Rejects `unknown_parent`, `close_inactive`, `bad_merge_target`, `close_with_children` and `cycle`, then repeats until nothing else is rejected, because rejecting one row can invalidate another. Builds coalesced bridge rows and the SCD2 node dimension (name, parent, level, path). |
| `hierbridge/warehouse.py` | Atomic build (temp file + `os.replace`), invariant checks, an independent recursive-CTE cross-check, as-was / as-is rollups, merge-chain resolution, path lookup and reconciliation. |
| `hierbridge/cli.py` | `build`, `check`, `rollup`, `path`, `rejects`. |
| `hierbridge/synth.py` | Synthetic two-year org history. The generator tracks its own day-by-day parent map as ground truth and injects known faults. |
| `hierbridge/bench.py` | Compares hierbridge and four shortcuts against the generator's ground truth. |

### Bridge table

`bridge(ancestor_id, descendant_id, depth, valid_from, valid_to)` has one row per (ancestor, descendant, depth) for each run of days on which that relation holds. `valid_from` is inclusive and `valid_to` is exclusive; open rows end on `9999-12-31`. Each node has a depth-0 row for itself, so a posting joins on

```sql
b.descendant_id = p.node_id AND b.valid_from <= p.posting_date AND p.posting_date < b.valid_to
```

and `GROUP BY ancestor_id` gives totals at every level in one pass. Rows are coalesced: renaming a node adds a `dim_node` version but no bridge rows. A move rewrites only the moved subtree's rows. On the synthetic data, 147 hierarchy versions × ~120 active nodes fit in 854–917 bridge rows.

## Input format

`changes.csv`

| column | meaning |
|---|---|
| `change_id` | unique row id |
| `node_id` | node being changed |
| `parent_id` | new parent. Empty = root. Must be empty for `closed` rows. |
| `name` | new name. Empty = keep the current name. |
| `status` | `active` (create / move / rename / reactivate) or `closed` |
| `merged_into` | for `closed` rows: the successor that inherits the history in as-is reports. Optional. |
| `effective_date` | ISO date the change takes effect (inclusive) |
| `recorded_date` | ISO date the row was recorded. Used only to choose between corrections. |

`postings.csv`: `posting_id, node_id, posting_date, amount` (decimal with at most 2 places).

## Setup

```bash
cd projects/2026-12-17-hierbridge
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # only pytest; the package itself is stdlib-only
# optional: pip install .   -> provides the `hierbridge` command
```

Requires Python 3.11+.

## Usage

```bash
python -m hierbridge build samples/changes.csv samples/postings.csv --db wh.db   # prints a JSON summary
python -m hierbridge rollup --db wh.db --mode as-was --from 2026-01-01 --to 2026-06-30
python -m hierbridge rollup --db wh.db --mode as-is  --from 2026-01-01 --to 2026-06-30 --report-date 2026-12-31
python -m hierbridge path --db wh.db --node ML --date 2026-03-15
#   Acme Co (CO) > Product (PROD) > Data (DATA) > Machine Learning (ML)
python -m hierbridge rejects --db wh.db      # every rejected row with line number and reason
python -m hierbridge check --db wh.db        # invariants + cross-check; exit 1 on failure
python -m hierbridge.bench --out reports     # regenerate reports/benchmark.{md,json} (~7 s)
```

`rollup` writes CSV to stdout and a reconciliation line to stderr. It exits with code 1 if the per-node direct amounts, plus `UNMAPPED`, do not add up to the posting total.

### Sample data and expected outputs

`samples/changes.csv` describes a small company. Data moves from Engineering to a new Product unit, a backdated ML team is added, and EMEA/AMER are regrouped under Global Sales. The first, wrong regrouping rows are corrected two days later; a swap in them would have formed a cycle. QA is merged into Platform. The file also contains one invalid row for each main rule.

Expected results are committed in `samples/expected_*.csv/json`, and `tests/test_cli_samples.py` checks that the CLI reproduces them exactly. Excerpts:

```
as-was, Jan–Jun 2026                         as-is on 2026-12-31
CO/ENG            rolled 2220.00             CO/ENG/PLAT   direct 1720.00   (QA's 120.00 follows the merge)
CO/PROD/DATA      rolled 1290.50             CO/PROD       rolled 1290.50   (DATA's January 500.00 restated)
CO/PROD           rolled  790.50             CO/SALES/GLOBAL rolled 1000.00 (EMEA's February 300.00 restated)
```

In the as-was view, Data's January posting of 500.00 stays under Engineering, where Data sat at the time.

## Validation rules

| Reason | Level | Meaning |
|---|---|---|
| `bad_status`, `bad_effective_date`, `self_parent`, `self_merge`, `parent_on_closed_row`, `merge_on_active_row`, `missing_*`, `duplicate_change_id` | row | malformed row |
| `duplicate` / `superseded_by_later_record` / `conflicting_duplicate` | (node, effective date) | identical copy / older version of a correction / different rows recorded on the same latest date |
| `unknown_parent` | day | parent not active on that date, after applying the day's other accepted changes |
| `cycle` | day | the change moved a node onto a parent cycle. Only changed edges are rejected, so a rename of a node on the cycle is kept. |
| `close_with_children` / `close_inactive` / `bad_merge_target` | day | closing a node that still has active children / isn't active / merging into an inactive node |
| `unknown_node`, `node_inactive_on_posting_date`, `bad_amount`, `bad_posting_date` | posting | posting cannot be placed |

### Checks run on every build (and by `hierbridge check`)

- no overlapping `dim_node` versions and no overlapping bridge rows;
- every bridge row lies inside both its ancestor's and its descendant's lifetime;
- at every version start, each active node has exactly one self row, and its depths run 0..level with no gaps or duplicates;
- every posting is covered by exactly one self row;
- **cross-check**: for every version, the closure is recomputed in SQL with a recursive CTE over `dim_node.parent_id`, independently of the Python ancestor walk that built the bridge. It is compared with the bridge rows in both directions using `EXCEPT`.

If a check fails, the build raises an error and the previous warehouse file is left untouched.

## Benchmark (measured, `reports/benchmark.md`)

Each of seeds 0, 1 and 2 generates a two-year history:

- 127 starting nodes (1 group, 6 divisions, 24 departments, 96 teams);
- ~146 reorg events: team/department moves, team merges, same-day department merges, new teams, renames;
- 30% of rows recorded late, 10% of them backdated 15–90 days;
- 10–14 wrong-then-corrected rows;
- 26 injected invalid rows;
- 40,000 valid postings plus 20 postings on closed nodes.

The generator keeps its own parent map as ground truth. A posting is **misrouted** if a method gives it a different ancestor chain than the truth, or none at all.

| As-was method (seeds 0 / 1 / 2) | misrouted amount % | division × month cells off by >1% |
|---|---|---|
| **hierbridge** | **0.000 / 0.000 / 0.000** | **0 / 0 / 0** |
| current hierarchy for all history | 71.8 / 61.9 / 72.6 | 161 / 155 / 163 of ~168 |
| month-end snapshot | 6.66 / 4.57 / 4.49 | 98 / 101 / 98 |
| processing-time SCD2 (changes take effect when recorded; validated) | 3.69 / 1.59 / 3.18 | 68 / 78 / 57 |
| effective-date replay without validation | 41.0 / 20.2 / 15.3 | 95 / 87 / 93 |

| As-is on the last day (seeds 0 / 1 / 2) | misrouted amount % | unmapped postings |
|---|---|---|
| **hierbridge (follows merge chains)** | **0.000 / 0.000 / 0.000** | **0 / 0 / 0** |
| restate without merge chains | 18.5 / 13.3 / 9.9 | 7,683 / 5,212 / 4,064 |

On every seed:

- the reject counts by reason exactly match the injected faults;
- shuffling the rows of `changes.csv` gives an identical warehouse (compared as a hash of every table, ignoring reject line numbers);
- a full build (parse, validate, write, all checks) of ~360 changes and 40,020 postings takes 0.45–0.49 s on this machine.

What this shows: hierbridge agrees with an independent implementation of the same rules (the generator). Each shortcut is wrong in a different way. Unvalidated replay misroutes so much because one accepted cycle or orphaning close corrupts a whole subtree until that subtree's next change.

The 0.000 is a consistency result on synthetic data whose rules match hierbridge's. It is not a claim about real feeds whose semantics differ.

## Design decisions

- **Validate a day as a unit.** Real reorgs are batches. Applying rows one at a time would reject "close the department" when it comes before "move its teams" in the file. Grouping by effective date makes the result independent of file order, which the tests and benchmark check.
- **Reject to a fixed point instead of failing the whole load.** Each bad row is quarantined with a reason and line number, and everything else is applied. Rows that depended on a rejected row are rejected in turn (`unknown_parent` cascades).
- **Reject only changed edges on a cycle.** Yesterday's hierarchy was acyclic, so a cycle can only be created by an edge that changed today.
- **Corrections: latest `recorded_date` wins; ties between different rows are rejected.** Picking one of two contradictory rows silently would be a guess.
- **Postings are screened, not reassigned.** A posting on a node that was not active on its date is rejected rather than guessed into a parent.
- **As-is restatement uses explicit merge chains** (`closed` + `merged_into`). Nodes closed without a successor go to `UNMAPPED` with a reason, so totals still reconcile.
- **Bridge table instead of recursive queries at read time.** Rollups become one indexed range join. The recursive CTE is still used, but only as a build-time cross-check.
- **Coalesced intervals.** Bridge size grows with structural change, not with the number of versions × nodes.
- **Full rebuild, atomic swap.** The bridge is a pure function of the change feed, so a rebuild is simple, deterministic and fast at this scale.

## Limitations

- Single-parent trees and forests only. No multi-parent / weighted allocations, such as a team split 60/40 between two cost centres.
- Daily granularity. Two different states of the same node on the same day are a conflict; there are no intra-day timestamps.
- Not bitemporal. The warehouse reflects the latest knowledge. It cannot answer "what did we report on 2026-03-05, before the backdated change arrived?" Use `recorded_date` filtering on the input to rebuild an earlier view.
- Full rebuild only (no incremental maintenance). This is fine for thousands of nodes and hundreds of thousands of postings, but not tuned for millions of nodes.
- As-was rollups over a period that spans a move list a node once, labelled with its latest path in the period. Use monthly periods if you need per-period paths.
- The benchmark uses synthetic data whose rules were written by the same author as the validator. It shows internal consistency and the size of the shortcut errors, not accuracy on a real HR or finance feed.

## Tests

```bash
python -m pytest -q      # 31 tests, ~1.3 s
```

The tests cover:

- row parsing, deduplication and corrections;
- every day-level rule, including cascades, same-day create/close/move batches, reactivation and order independence;
- bridge coalescing;
- as-was and as-is rollups with hand-computed amounts, reconciliation, and merge chains;
- detection of deliberately corrupted bridge rows, atomic failed rebuilds and determinism;
- CLI output against the committed expected files;
- a small benchmark run against ground truth.
