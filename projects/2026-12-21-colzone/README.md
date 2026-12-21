# colzone: a small columnar file format with zone maps, Bloom filters and predicate pushdown

Most analytical queries over an event log touch a few columns and a small slice of rows:
"yesterday's purchases", "everything from one user", "refunds over $50". Over CSV, every one of
those queries parses the whole file. Columnar formats such as Parquet and ORC avoid that by
storing each column separately in row groups, with per-chunk statistics that let a reader skip data.

colzone is a compact, readable implementation of those ideas in the Python standard library, so
you can see how much each one saves:

* **Column chunks per row group**, each encoded with whichever of PLAIN / DICT / RLE / DELTA / FOR
  is smallest for that chunk, plus optional zlib when it saves at least 10%.
* **Zone maps**: min, max and null count for every chunk, kept in the footer. A reader skips a row
  group when the statistics show no row can match.
* **Bloom filters** (opt-in per column) for equality and `IN` lookups on high-cardinality columns
  whose values are spread across the whole min–max range.
* **Projection pushdown**: only the needed byte ranges are read. **Late materialisation**: filter
  columns are read one at a time and the scan stops on a row group as soon as no rows remain. Other
  projected columns are read only for row groups that still have matches.
* **Integrity**: magic bytes at both ends, a CRC32 per chunk and per Bloom block, checks on every
  footer reference, and atomic writes (temp file + `os.replace`).
* **A SQLite oracle**: `colzone verify` and the benchmark run the same `WHERE` in SQLite over the
  source rows and compare results row for row.

## Architecture

```
CSV ──read_csv (typed, line-numbered errors)──▶ [optional sort_by] ──▶ row groups of N rows
                                                                      │
          per column chunk: validity bitmap + values ─ choose smallest encoding ─ zlib?
                                                                      ▼
  "CZN1" │ chunk │ chunk │ bloom │ chunk │ … │ footer JSON │ u32 footer length │ "CZN1"
                                                   │
          schema, rows, per-chunk {offset, length, crc32, encoding, codec, nulls, min, max, bloom}

scan(where, select):
  read footer ─▶ for each row group:
      zone maps say impossible? ─▶ skip          (pruned_by_stats)
      Bloom says absent?        ─▶ skip          (pruned_by_bloom; reads only the Bloom block)
      read + decode filter columns one at a time, narrowing the surviving rows; stop when none remain
      read + decode the remaining projected columns ─▶ emit rows
```

| module | role |
|---|---|
| `colzone/bits.py` | varints, zigzag, little-endian bit packing |
| `colzone/encodings.py` | the five encodings, the size-based chooser, chunk framing with null bitmaps |
| `colzone/bloom.py` | Bloom filter (BLAKE2b double hashing), canonical value keys |
| `colzone/predicate.py` | `WHERE` parser, zone-map pruning rules, row tests, SQL rendering for the oracle |
| `colzone/fileformat.py` | writer, reader, scan, count and inspect |
| `colzone/oracle.py` | SQLite reference implementation |
| `colzone/datagen.py` | deterministic synthetic clickstream |
| `colzone/cli.py` | `write`, `scan`, `count`, `inspect`, `verify`, `gen` |
| `bench.py` | measured benchmark plus randomised differential check → `reports/bench.md` |

Types: `int` (signed 64-bit), `float` (finite doubles), `string` (UTF-8) and `date` (stored as days
since 1970-01-01). An empty CSV field is NULL.

## Setup

Requires Python 3.11+. The library has no runtime dependencies. Tests need pytest.

```bash
cd projects/2026-12-21-colzone
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
```

## Usage

```bash
# Convert the bundled sample (2,000 events) using 250-row row groups and Bloom filters on two columns
python -m colzone write samples/events.csv /tmp/events.czn --schema samples/schema.json \
    --row-group-size 250 --bloom user_id,sku

# Filter and project; --stats prints what was skipped and read
python -m colzone scan /tmp/events.czn \
    --where "event_date = '2026-11-10' AND event_type = 'purchase'" \
    --select event_id,ts,user_id,sku,amount --stats
# stderr: {"row_groups": 8, "pruned_by_stats": 7, ..., "chunks_read": 7, "bytes_read": 1905, "rows_matched": 6}

python -m colzone count /tmp/events.czn --where "amount < -50"
python -m colzone inspect /tmp/events.czn          # encodings, bytes per column, Bloom sizes
python -m colzone verify /tmp/events.czn samples/events.csv --where "sku IN ('SKU-00772')"   # vs SQLite

# Other write options
#   --sort-by country,ts    cluster rows before splitting into row groups
#   --encodings PLAIN       restrict the chooser (ablation)
#   --no-compress / --no-stats

# Generate a larger synthetic dataset, then run the benchmark (about 3 minutes for 200k rows)
python -m colzone gen /tmp/big.csv --rows 200000
python bench.py                      # writes reports/bench.md
```

`WHERE` grammar: conditions joined by `AND`. Each condition is `col op literal`
(`= != <> < <= > >=`), `col BETWEEN a AND b`, `col [NOT] IN (...)`, or `col IS [NOT] NULL`.
Strings and dates are single-quoted. As in SQL, a comparison with NULL is false.

### Sample inputs and expected outputs

* `samples/events.csv`, `samples/schema.json`: 2,000 synthetic events (`colzone gen --rows 2000 --seed 7`).
* `samples/queries.json`: five queries.
* `samples/expected/*.csv`: their outputs from a file written with `--row-group-size 250 --bloom user_id,sku`.

`tests/test_cli.py` checks that each query reproduces its expected file byte for byte. It also checks
the same queries against SQLite, because the expected files were produced by colzone itself.

## Results (measured)

Full tables: [`reports/bench.md`](reports/bench.md). The data is 200,000 synthetic events covering
30 days. Events arrive roughly in time order with up to 15 minutes of jitter, as in a real log.
There are 20 row groups of 10,000 rows, and timings are the median of 3 runs on one machine.
**Every result in the benchmark matched SQLite**, and 300 random conjunctive `WHERE` clauses across
all 5 layouts (1,500 scans) had 0 mismatches.

**Size.** CSV is 10.47 MB and gzip −6 brings it to 2.58 MB. Encoded colzone is 1.44 MB (0.138×
CSV). Encodings alone account for most of that: PLAIN-only with no zlib is 10.17 MB. Zone maps cost
755 bytes. Bloom filters on `user_id` and `sku` add 261 KB (+18%). Sorting by `country,ts` grows the
file to 2.03 MB, because `ts` loses its near-sorted DELTA encoding inside each country.

**Bytes read per query** (zone maps + Bloom layout in natural arrival order, unless noted):

| query | rows | CSV | colzone | row groups read | why |
|---|---:|---:|---:|---:|---|
| one day, 3 columns (`ts BETWEEN …`) | 6,665 | 10.47 MB | 99.6 KB (0.95%) | 2/20 | `ts` is naturally clustered; zone maps skip 18 groups |
| `amount > 1000` | 0 | 10.47 MB | 26.0 KB (0.25%) | 0/20 | the footer alone answers it |
| point lookup `user_id = 16352` | 2 | 10.47 MB | 325 KB (3.1%) | 2/20 | user ids span every group's min–max; Bloom skips 18 |
| `event_type = 'purchase'` → `amount` | 16,104 | 10.47 MB | 146 KB (1.4%) | 20/20 | no pruning possible; projection reads 2 of 8 columns |
| `country = 'IS'`, all columns | 103 | 10.47 MB | 1.45 MB (13.8%) | 20/20 | country is unclustered |
| same, file sorted by `country,ts` | 103 | 10.47 MB | 128 KB (1.2%) | 1/20 | clustering makes the zone map selective |
| one-day query on the `country,ts`-sorted file | 6,665 | 10.47 MB | 811 KB (7.8%) | 13/20 | …at the cost of the time-range query |
| `sku = 'SKU-01234' AND purchase` | 7 | 10.47 MB | 886 KB (8.5%) | 18/20 | Bloom barely helps: this sku appears in most row groups |

Wall time follows bytes read but is not the same thing. For the pruned one-day query colzone took
15 ms, against 334 ms to parse the CSV in Python. Unpruned scans of a few columns can be faster on the PLAIN
file than on the encoded one, even though they read about 5× more bytes (one-day query: 23 ms vs 61 ms), because pure-Python decoding of
bit-packed and zlib data costs CPU. On a disk or object store, the byte counts are what matter.

## Design decisions

* **Per-chunk encoding choice by actual size.** Each chunk tries every encoding valid for its
  type and keeps the smallest. The chosen encodings follow the data: DELTA for `event_id`/`ts`,
  RLE for `event_date`, FOR for `user_id` and DICT for strings. This needs no tuning per column.
* **Nulls live outside the encoding** in a 1-bit validity bitmap. Encodings only see non-null
  values, and the bitmap is omitted when a chunk has no nulls.
* **Pruning is conservative and three-valued.** A rule only answers "cannot match". An all-NULL
  chunk satisfies nothing except `IS NULL`. `!=` and `NOT IN` prune only when min = max and that
  value is excluded. `BETWEEN a AND b` with a > b prunes everything, as in SQL.
* **Bloom keys are canonical by type**: integer literal `5.0` equals stored `5`, `5.5` can never
  equal an int, and `-0.0` hashes as `0.0`. A filter never gives a false negative. The tests check 5,000 inserted keys,
  plus scans for 40 present `sku` values. The filter is consulted only after the zone maps pass, so
  it is read only when it can help.
* **The footer is JSON**: readable and easy to debug. Its size is measured in every benchmark row:
  about 24 KB at 20 row groups, and it dominates the bytes read for fully pruned queries.
* **Sorting is the writer's job.** The `country` rows above show that zone maps help only on
  clustered columns, and that clustering on one column takes locality away from another.
  colzone makes this choice explicit with `--sort-by` instead of hiding it.
* **Correctness is checked against an independent engine.** SQLite gets the same typed rows (dates
  as ISO text, whose order matches day order), and results are compared as multisets.

## Limitations

* Pure Python: decoding is slow. The project shows the I/O behaviour of a columnar format, not
  its CPU speed.
* `WHERE` supports conjunctions only: no `OR`, expressions, `LIKE` or column-to-column comparisons.
  Rows are returned without ordering, aggregation or joins (`count` is the only aggregate).
* Writing with `--sort-by` holds the whole input in memory. Without it, the writer streams one row
  group at a time but still keeps the whole footer in memory.
* String min/max are stored untruncated, so long strings make the footer larger. Parquet truncates them.
* No nested types, no schema evolution, no page-level indexes inside a chunk, and no
  dictionary shared across row groups.
* Bloom filters are sized per chunk for a 1% false-positive rate and cost about 1.2 bytes per
  distinct value. They pay off only when a value appears in few row groups (the `sku` query above).
* The benchmark uses synthetic data with one arrival pattern. Real skew and clustering will change
  the numbers.
