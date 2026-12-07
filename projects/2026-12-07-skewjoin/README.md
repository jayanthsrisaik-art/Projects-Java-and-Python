# skewjoin — skew-aware shuffle join planner

A distributed hash join is only as fast as its slowest partition. When a
join key is skewed, every row for that key hashes to one partition. Examples are
one enterprise customer with 12% of all orders, a viral campaign, or the 15% of
guest orders whose `customer_id` is NULL. That partition becomes a straggler
while the others sit idle. Spark-style fixes exist (salting, broadcast,
adaptive skew splitting), but they are usually applied by hand and per key.
Applied wrongly, they silently change the answer: splitting the wrong side of a
LEFT JOIN emits spurious NULL rows.

`skewjoin` turns this into a small, checkable planning problem:

1. **Profile** both inputs with a Bernoulli sample. A second pass then counts
   the candidate hot keys **exactly on both sides**.
2. **Plan**: estimate each key's cost (`left + right + left×right` work units).
   A key that exceeds a fraction of the fair share is cut into `s` fragments:
   one side is split round-robin and the other side is replicated. The split
   side is chosen per key, subject to join semantics. Fragments are packed onto
   partitions largest-first (LPT), on top of the estimated cold-key load.
3. **Execute** a simulated shuffle plus per-partition hash join. Load and
   timings are measured for each partition. Every result is **verified against
   a single-node SQLite join** (row count plus an order-independent digest of
   all output rows).

Only the Python standard library is used: SQLite for the reference join, and
pytest for the tests.

## Results (measured, `python -m skewjoin bench`)

These runs use 16 partitions with means over 3 seeds. The full table is in
[`reports/benchmark.md`](reports/benchmark.md) and the raw numbers are in
`reports/benchmark.json`. **Imbalance** is the slowest partition's work divided
by the mean (1.00 is perfect). All 63 runs matched the SQLite reference
exactly.

| scenario | strategy | imbalance | max partition work | shuffled rows |
|---|---|---|---|---|
| orders ⟕ customers (LEFT, 200k×40k, Zipf 1.1, 15% NULL keys) | hash | 3.27 | 89,809 | 240,000 |
| | blanket salt ×8 | 1.11 | 49,968 | 520,000 |
| | broadcast customers | 1.00 | 65,002 | 840,000 |
| | **skewjoin, 10% sample** | **1.06** | **29,084** | 240,021 |
| | skewjoin, 1% sample | 1.08 | 29,566 | 240,022 |
| | skewjoin, 10% sample, *no exact pass* (ablation) | 1.40 | 38,626 | 240,024 |
| clicks ⋈ impressions (INNER, 40k×4k, both Zipf 1.0) | hash | 10.96 | 2,477,625 | 44,000 |
| | blanket salt ×8 | 1.77 | 403,227 | 72,000 |
| | broadcast impressions | 1.06 | 242,852 | 104,000 |
| | **skewjoin, 10% sample** | **1.07** | **241,883** | 55,251 |
| uniform keys (INNER, control) | hash | 1.07 | 6,478 | 44,000 |
| | skewjoin, 10% sample | 1.07 (0 hot keys) | 6,478 | 44,000 |

What the numbers say:

* **Fact–dim LEFT join:** hash shuffle puts 3.3× the mean work on one
  partition. Part of that is the NULL keys: an engine hashes them all to one
  place even though they can never match. skewjoin brings the slowest
  partition to 1.06× while shuffling 21 extra rows. Blanket salting and
  broadcast also balance load, but they shuffle 2.2× and 3.5× as many rows,
  and their slowest partition still does 1.7× and 2.2× more work than
  skewjoin's.
* **Fact–fact INNER join:** one hot campaign multiplies output rows, giving
  hash 11× imbalance. skewjoin matches broadcasting the 4k-row side on balance
  (1.07 vs 1.06) and shuffles about half as many rows (55k vs 104k). Broadcast
  is a fine choice here only because the right side is small.
* **No skew:** the planner picks no hot keys and changes nothing.
* **The exact second pass matters.** Without it, a hot customer's single
  dimension row is missed by a 10% sample 90% of the time, so the output-cost
  estimate collapses to 0. The slowest partition then rises from 29k to 39k,
  and the planner underestimates it by 30% (vs 3% with the pass).
* The measured per-partition join time follows the work model. For the
  fact–fact case, the slowest partition takes about 0.4 s with hash vs about
  0.04 s with skewjoin. These are single-process timings and are noisy at the
  millisecond level; treat them as a straggler proxy, not as cluster
  wall-clock.

## Usage

```bash
cd projects/2026-12-07-skewjoin
python -m pip install -r requirements.txt     # pytest only; runtime is stdlib
# optional: `pip install .` adds a `skewjoin` command (same as `python -m skewjoin`)

# Plan a join from CSVs (empty cell = NULL). Explanation goes to stderr.
python -m skewjoin plan --left samples/orders.csv --left-key customer_id \
  --right samples/customers.csv --right-key customer_id \
  --join left --partitions 4 --sample-rate 1.0 --out plan.json

python -m skewjoin explain plan.json

# Execute with the plan, verify against SQLite, write the sorted joined rows
python -m skewjoin run --left samples/orders.csv --left-key customer_id \
  --right samples/customers.csv --right-key customer_id \
  --plan plan.json --verify --out joined.csv

# One step: profile + plan in memory, then run (plan explanation on stderr)
python -m skewjoin run --left samples/orders.csv --left-key customer_id \
  --right samples/customers.csv --right-key customer_id \
  --join left --partitions 4 --auto --sample-rate 0.1 --verify

# Same join with a plain hash shuffle, for comparison
python -m skewjoin run --left samples/orders.csv --left-key customer_id \
  --right samples/customers.csv --right-key customer_id \
  --join left --partitions 4 --verify

# Synthetic scenarios and the benchmark (~45 s)
python -m skewjoin gen factdim --out data/ --seed 0
python -m skewjoin bench --out reports

python -m pytest -q
```

When a plan is used, the `run` summary also reports `hot_keys`,
`est_max_partition_work` and `estimate_error`, which compares the planner's
estimate with the measured slowest partition.

**Stale plans.** Each plan records the row counts and key columns it was built
from (`inputs`). `run --plan` warns on stderr if the key column differs or a
side's row count has drifted by more than 20%. With `--strict`, it refuses to
run (exit code 3). A stale plan still produces the correct rows, because
routing never depends on the estimates, but its balance is no longer
trustworthy. Bad input gives a one-line error with exit code 2 instead of a
traceback: a missing file, a malformed plan, zero partitions, or a negative
output weight.

Expected outputs for the sample inputs are in `samples/expected/`
(`plan.json`, `explain.txt`, `run_plan.json`, `run_hash.json`, `joined.csv`),
and the tests check the CLI against them. On that 400-order sample, the plan
cuts the slowest of 4 partitions from 406 to 234 work units (imbalance 1.91 →
1.09):

```
LEFT join over 4 partitions; fair share 212 work units; est. slowest partition 237 (1.12x fair share)
50 NULL-key left rows sprayed round-robin
hot 'C000024': left~118 right~1 work~237 -> split left into 4 on partitions [0, 3, 1, 2], replicate right (+3 rows)
...
```

## Architecture

```
skewjoin/
  table.py    CSV <-> Table (NULL handling, ragged-row errors), crc32 partition hash
  plan.py     profile / profile_pair (sample + exact candidate counts), cost model,
              split-side choice, LPT fragment packing, fragment-target ladder,
              Plan JSON with input fingerprint + drift check
  execute.py  routers (hash, plan, blanket salt, broadcast) + shuffle + per-partition
              hash join with measured stats and an order-independent digest
  oracle.py   SQLite reference join (SELECT l.*, r.* FROM l [LEFT] JOIN r ON ...)
  data.py     synthetic scenarios: factdim, factfact, uniform
  bench.py    strategies x scenarios x seeds -> reports/benchmark.{md,json}
  cli.py      gen | plan | explain | run (--plan / --auto, --strict) | bench
```

## Design decisions

* **The correctness invariant comes first.** Each router guarantees that every
  matching (left, right) pair meets in exactly one partition. For a LEFT join,
  each left row also lands in exactly one partition that holds all of its
  key's right rows. That is why a LEFT join may only split the left side.
  `Plan.validate()` rejects a right-side split, and a test bypasses that check
  to show the spurious NULL rows it would produce.
* **NULL keys** are dropped before the shuffle when nothing preserves them
  (INNER, or the right side of LEFT). Left NULLs in a LEFT join are sprayed
  round-robin. The `hash` baseline keeps engine behaviour (all NULLs on one
  partition) because that skew is part of what is being measured.
* **Sample, then count exactly.** The sample only nominates candidates (keys
  seen at least `min_sample`=3 times on either side). Candidates are then
  counted exactly on both sides in one cheap pass, so the hot-key costs used
  for planning are exact. Keys below the evidence threshold are treated as an
  evenly spread background instead of being pinned to a partition with noisy
  estimates. Without that rule, one sampled row at 1% "is" 100 rows.
* **Split side by cost.** For INNER joins, the side to split is chosen per key:
  among options that get a fragment under target, pick the one that replicates
  the fewest rows. When the replicated side alone dominates, splitting stops at
  the point of diminishing returns (within 10% of the best achievable
  fragment). A test pins the bug this ranking fixes: an earlier version
  preferred "split the 1-row side", which means no split at all.
* **Fragment-target ladder.** The planner tries hot thresholds of 1/2, 1/4 and
  1/8 of the fair share. It keeps a finer threshold only when that cuts the
  estimated slowest partition by at least 5%, because finer splits replicate
  more rows.
* **The digest is per process.** The order-independent result digest sums
  Python `hash()` over the output tuples. Both the executor and the SQLite
  oracle compute it in the same process, so they compare correctly. Python
  salts string hashing per process, though, so the digest is not a stable
  cross-run checksum; the sample tests compare the CSV rows instead.
* **Deterministic.** Partitioning uses crc32 rather than Python's per-process
  salted `hash`, and both sampling and round-robin are seeded, so plans and
  sample outputs reproduce exactly.

## Limitations

* This is a **single-process simulation** of a shuffle. It models where rows go
  and how much work each partition does, but not network cost, spill, memory
  limits or real parallel wall-clock. The timing columns come from serial
  per-partition runs.
* The cost model counts rows (input + output). Row width, serialization and
  the asymmetric cost of building vs probing a hash table are ignored.
* Only equi-joins on a single key, with **INNER and LEFT** join types. RIGHT
  and FULL OUTER (which need both-side preservation rules), multi-column keys
  and non-equi joins are not supported.
* Values are compared as text, as in the SQLite reference (`"007"` ≠ `"7"`).
* Plans are static and computed before the shuffle. There is no adaptive
  re-planning from runtime partition statistics, as Spark AQE does.
* All data is synthetic Zipf data. Real skew shapes (for example, many
  medium-hot keys or temporal bursts) may need a different `min_sample` or
  fragment ladder.
