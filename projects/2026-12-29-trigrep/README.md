# trigrep: trigram-indexed regex search that can't drop a match

`grep -r` reads every file for every query. Code-search engines avoid that with
a **trigram index**: they turn the regex into a boolean query over 3-character
substrings, use posting lists to find the few files that could match, and run
the real regex only on those. The hard part is the translation. If the trigram
query is even slightly too strict, the search silently drops real matches. Case
folding, alternation, optional pieces and repetition all make that easy to get
wrong.

trigrep is a small, dependency-free implementation of this idea for Python's
`re` syntax. It is built around one guarantee: **the index only narrows the
search; it never changes the result**.

* The regex → trigram planner is *sound*. Every document the regex matches
  satisfies the query. A differential fuzzer checked this on 12.4 million
  (pattern, document) pairs and found 0 violations.
* Every candidate is verified with `re` against the file's current contents.
* A stale index costs time, not correctness. A stat walk (size + mtime) finds
  new, changed and deleted files since indexing. Changed and new files are
  scanned directly and deleted files are skipped. Only `--trust-index` turns
  that walk off.
* Patterns the planner does not understand, and patterns that can match the
  empty string, fall back to scanning every file. That is slow but correct.

## Results (measured)

Run with `python -m trigrep bench` (3 seeds × 3,000 generated source files,
about 2.3 MiB per corpus, median of 3 runs, in this project's cloud container). Full
table: [`reports/bench_summary.md`](reports/bench_summary.md). Raw rows:
[`reports/bench_runs.csv`](reports/bench_runs.csv).

Every method answers "which files match?" and returned exactly the files a
full `re` scan returned in **69/69** (seed, query) runs.

| query (selection) | files matched | planner verifies | longest-literal baseline verifies | full scan ms | planner ms | baseline ms |
|---|---|---|---|---|---|---|
| `UPDATE (ledger\|audit) SET` | 26.3 | 1.06% | 27.29% | 43.4 | 1.7 | 12.4 |
| `func (Sync\|Reconcile)\w*\(` | 76.0 | 2.53% | 40.61% | 44.4 | 2.1 | 17.9 |
| `TODO\|FIXME` | 1210.0 | 40.33% | 100% | 57.3 | 21.3 | 45.9 |
| `ca(che\|rt)_id` | 341.3 | 14.69% | 49.83% | 44.5 | 7.0 | 21.4 |
| `deadline exceeded` | 401.3 | 13.38% | 13.38% | 44.5 | 6.0 | 5.8 |
| `(?i)straße` | 66.0 | 15.46% | 15.46% | 71.0 | 11.4 | 11.5 |
| `[0-9a-f]{8}-[0-9a-f]{4}-` | 545.7 | 100% | 100% | 82.3 | 78.5 | 79.8 |
| `x?y*` (matches empty) | 3000 | 100% | 100% | 44.7 | 42.2 | 41.8 |

Totals over the 23 benchmark queries × 3 seeds:

* full scan 3,472 ms; planner 875 ms (4.0× faster); planner with the
  staleness stat walk 1,706 ms; longest-literal baseline 1,128 ms;
* files verified: planner 47,850; baseline 66,964; full scan 207,000.

What the numbers show:

* On plain literals the planner and the baseline match. The planner pays off
  on **alternations and small character classes**, where the baseline can't
  pick a literal. It verifies 1.1% instead of 27% of files for
  `UPDATE (ledger|audit) SET`.
* The staleness walk costs about 12–13 ms per query at 3,000 files. For
  selective queries that is more than the search itself. `--trust-index`
  removes it once you know the tree hasn't changed since the last `update`.
* Classes of more than 10 characters (`[0-9a-f]`) give the planner nothing, so
  the UUID query verifies every file. Index-free is the honest answer there.
* Building the index takes about 0.5 s for 3,000 files. The binary index is
  about 48% of the corpus size: 1.1 MiB for 2.3 MiB of source.

Soundness fuzz ([`reports/stress_fuzz.txt`](reports/stress_fuzz.txt),
`python scripts/stress_fuzz.py --seconds 90 --seed 7`):
124,101 random patterns × 100 documents = 12,399,300 pairs. `re` matched
5,264,976 of them, the plan correctly filtered out 3,255,075 non-matches, and
**0 matches were wrongly filtered**. 108 patterns were skipped because `re`
itself took more than 0.2 s on them (catastrophic backtracking).

## Architecture

```
pattern ──► parse.py ──► AST (language ⊇ regex language, characters folded)
                │ Unsupported → scan everything
                ▼
            plan.py  (emptyable / exact / prefix / suffix / match per node)
                ▼
            query.py  Boolean trigram query  (ALL | NONE | 'abc' | AND | OR)
                ▼
 index.py ──► posting lists ──► candidate docs ──► search.py: stat walk + `re` verify ──► hits
   ▲
 build / incremental update / binary .tgi file (varint deltas, CRC-32, atomic replace)
```

| module | role |
|---|---|
| `trigrep/fold.py` | Per-character case folding shared by the indexer and the planner. Includes the three non-ASCII characters Python's `IGNORECASE` equates with ASCII letters (`İ`, `ı` ~ `i`; `ſ` ~ `s`). |
| `trigrep/parse.py` | Parser for Python `re` syntax: literals, escapes (`\x`, `\u`, `\N{}`, octal), classes, groups (capturing, named, non-capturing, atomic, scoped flags), alternation, `* + ? {m,n}` plus their lazy and possessive forms, anchors, lookarounds, backreferences. |
| `trigrep/plan.py` | Regex → trigram query, following Russ Cox's *Regular Expression Matching with a Trigram Index* (2012), with capped sets. |
| `trigrep/query.py` | Query algebra with simplification (absorption, flattening, subsumption) and evaluation. |
| `trigrep/index.py` | Directory walk (no symlinks, ignored dirs), text detection, build, incremental `update`, binary save/load. |
| `trigrep/search.py` | Candidate selection (most selective AND first), stale detection, verification, grep-style line hits. |
| `trigrep/baseline.py` | Longest-required-literal prefilter, used for comparison. |
| `trigrep/corpus.py`, `bench.py` | Deterministic synthetic polyglot repo and the benchmark. |

### How the planner stays sound

For each sub-expression the planner keeps five facts. *emptyable* says it can
match `""`. *exact* is the full set of strings it matches, when that set is
small. *prefix* and *suffix* are sets that every non-empty match starts or ends
with. *match* is a trigram query that every document containing a match
satisfies. The rules for concatenation, alternation and repetition only ever
weaken these facts. A few details matter:

* Trigrams that cross a concatenation boundary are added only when **neither**
  side can be empty. `ab?c` must not require `abc`.
* When a set grows past 24 strings, its trigrams are moved into *match*
  **before** the strings are shortened. That step is skipped for emptyable
  nodes, because their *match* must stay `ALL`.
* `x{m,n}` becomes `x^(j-1) x+` with `j = min(m, 3)`, which covers every
  count ≥ m. `x{0,n}` becomes `x*`.
* Zero-width assertions become `""` and backreferences become "anything". A
  lookaround is an extra constraint, so ignoring it is safe.
* `(?i)` with a non-ASCII literal (`(?i)straße`) treats that character as "any
  character". Python's Unicode case equivalences beyond ASCII are not modelled.
  For ASCII, `tests/test_fold.py` checks all 1.1M code points and confirms that
  every character `re` equates with an ASCII character folds to the same key.

### Index file format (`.tgi`)

`TGI1` magic, a length-prefixed JSON header (root, documents with size and
mtime, skipped files), a sorted trigram dictionary, posting lists as varint
deltas, then a CRC-32 over everything. The file is written to `*.tmp` and
`os.replace`d into place, so readers never see a partial index. Corrupt or
truncated files raise `CorruptIndex`.

## Setup

Python 3.11+. The library uses only the standard library. pytest is needed
only for the tests.

```bash
cd projects/2026-12-29-trigrep
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt      # pytest
pip install -e .                      # optional: installs the `trigrep` command
```

## Usage

```bash
python -m trigrep index samples/repo -o samples.tgi        # build
python -m trigrep search samples.tgi 'UPDATE (ledger|audit) SET'
python -m trigrep search samples.tgi -i 'deadline exceeded'
python -m trigrep search samples.tgi -l -i 'STRASSE|order_id' # file names only
python -m trigrep search samples.tgi 'retry' --stats          # plan + timings on stderr
python -m trigrep explain 'func (Sync|Reconcile)\w*\('        # show the trigram query
python -m trigrep update samples.tgi                          # re-read only changed files
python -m trigrep gen-corpus /tmp/repo --files 3000 --seed 1  # synthetic repo
python -m trigrep bench --seeds 1 2 3 --files 3000            # writes reports/
```

Exit codes: `0` found matches, `1` no match, `2` invalid regex (as with grep).

```
$ python -m trigrep explain 'func (Sync|Reconcile)\w*\('
plan:    planned
query:   ((' re' & 'c r' & 'cil' & 'con' & 'eco' & 'fun' & 'ile' & 'nc ' & 'nci' & 'onc' & 'rec' & 'unc') | (' sy' & 'c s' & 'fun' & 'nc ' & 'syn' & 'unc' & 'ync'))
literal: ('fun' & 'nc ' & 'unc')
```

### Sample input and expected output

`samples/repo/` is a tiny polyglot tree that includes a binary PNG that
contains the text "deadline exceeded" and must not match.
`samples/queries.txt` lists the queries. `samples/expected_output.txt` is the
exact CLI output, checked by `tests/test_cli.py`. Note how
`-i STRASSE` matches `ſtrasse` (long s), which is the fold table at work.

## Tests

```bash
python -m pytest -q          # 67 tests, ~2 s
python scripts/stress_fuzz.py --seconds 60   # longer soundness fuzz (POSIX)
```

The tests cover:

* fold-table completeness over every code point;
* planner output and soundness on tricky cases (`ab?c`, `a(b|)c`, `ıſ` under
  `(?i)`, Kelvin sign, lookbehind, backreferences, literal `{`);
* a 90,000-pair differential fuzz;
* index skip rules, round-trip with doc ids above 2^14, corruption detection
  and unsorted-posting refusal;
* incremental update equals a fresh build (modify, delete, add, file turned
  binary) and only changed files are read;
* stale-index correctness, and known binary files not re-read;
* planner, baseline and full scan agreeing on every benchmark query;
* CLI flows and exit codes.

## Design decisions

* **Soundness over pruning.** Every uncertain case widens the query (towards
  `ALL`). A search that is a little slower is acceptable. A search that is
  wrong is not.
* **Verify with the real engine.** The planner over-approximates. `re` decides.
  The index never has to model regex semantics exactly.
* **One folded index for both case modes.** Folding is a per-character
  homomorphism, so a case-sensitive literal's folded trigrams are still
  necessary. One index serves `-i` and case-sensitive searches.
* **Stat-based staleness instead of file watchers.** It is portable and
  stateless, and costs about 4 µs per file.
* **Incremental update by remapping ids.** Unchanged documents keep their
  relative order, so posting lists stay sorted without re-reading those files.
  Changed and new files are appended.
* **Stdlib only.** The format, varints and CRC are simple enough to inspect
  with a hex editor.

## Limitations

* Python only, in memory: the whole index is loaded per query. That is fine for
  thousands of files, not for a monorepo of millions. A production version
  would mmap the dictionary and decode posting lists lazily.
* Large character classes (more than 10 characters), `\w+`-only patterns, `.`
  and Unicode case-insensitive literals give no pruning. `(?x)` verbose
  patterns and conditional groups are not analysed and fall back to a full
  scan.
* Only UTF-8 text files up to 1 MiB (configurable) are indexed and searched.
  Binary, non-UTF-8 and oversize files are skipped, by `search` as well.
* Staleness detection relies on size + mtime. A same-size rewrite within the
  filesystem's timestamp granularity would go unnoticed, as with `make` or
  `rsync`'s quick check.
* The benchmark corpus is synthetic, and timings come from a single machine
  with a warm OS cache. Relative candidate fractions are more portable than the
  milliseconds.
