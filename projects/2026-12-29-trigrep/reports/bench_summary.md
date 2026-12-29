# trigrep benchmark (3 seeds x 3000 synthetic files, median of 3 runs)

| seed | docs | corpus KiB | index KiB | trigrams | build ms |
|---|---|---|---|---|---|
| 1 | 3000 | 2382 | 1145 | 7930 | 476 |
| 2 | 3000 | 2356 | 1147 | 7956 | 494 |
| 3 | 3000 | 2391 | 1153 | 7979 | 464 |

Per query, averaged over seeds. All methods answer "which files match?" (`re.search` per verified file); candidates are % of indexed files; times in ms:

| pattern | plan | matched files | planner cand % | literal cand % | full scan ms | planner ms | planner+stat walk ms | literal ms | correct |
|---|---|---|---|---|---|---|---|---|---|
| `deadline exceeded` | planned | 401.3 | 13.38 | 13.38 | 44.5 | 6.04 | 17.5 | 5.78 | True |
| `def \w+_refund\(` | planned | 87.0 | 7.27 | 7.27 | 46.5 | 4.37 | 17.3 | 4.12 | True |
| `TODO\|FIXME` | planned | 1210.0 | 40.33 | 100.00 | 57.3 | 21.25 | 30.8 | 45.90 | True |
| `(?i)todo\(sam\)` | planned | 306.0 | 10.20 | 10.20 | 58.8 | 5.49 | 17.4 | 5.47 | True |
| `retry_count=[3-5]\)` | planned | 1146.0 | 38.20 | 39.69 | 45.1 | 17.98 | 30.1 | 17.39 | True |
| `raise ValueError\(\"(not found\|permission denied)\"\)` | planned | 352.7 | 11.76 | 33.87 | 46.0 | 8.46 | 20.9 | 16.62 | True |
| `/api/v2/(order\|invoice)s/` | planned | 236.3 | 8.20 | 21.77 | 44.1 | 4.62 | 17.5 | 9.78 | True |
| `func (Sync\|Reconcile)\w*\(` | planned | 76.0 | 2.53 | 40.61 | 44.4 | 2.14 | 14.7 | 17.94 | True |
| `timeout_ms=(250\|3000)\b` | planned | 1094.3 | 36.48 | 42.56 | 45.1 | 17.18 | 28.9 | 18.90 | True |
| `errors\.New\(\"rate limited\"\)` | planned | 80.0 | 2.67 | 2.67 | 46.3 | 2.20 | 14.5 | 2.09 | True |
| `UPDATE (ledger\|audit) SET` | planned | 26.3 | 1.06 | 27.29 | 43.4 | 1.69 | 14.2 | 12.39 | True |
| `\bWEBHOOK_TIMEOUT_MS=\d+` | planned | 0.0 | 0.00 | 0.00 | 67.5 | 0.34 | 12.9 | 0.32 | True |
| `interval '\d+ days'` | planned | 304.3 | 10.14 | 10.14 | 45.1 | 5.05 | 17.7 | 4.88 | True |
| `(?i)deprecated: use v2` | planned | 412.3 | 13.74 | 13.74 | 58.6 | 7.90 | 20.3 | 8.01 | True |
| `import_job_id` | planned | 42.0 | 1.40 | 1.40 | 44.6 | 1.04 | 13.6 | 1.02 | True |
| `ca(che\|rt)_id` | planned | 341.3 | 14.69 | 49.83 | 44.5 | 6.96 | 19.4 | 21.42 | True |
| `apply_(coupon\|discount)\(` | planned | 8.0 | 1.97 | 11.98 | 44.9 | 1.83 | 14.6 | 5.60 | True |
| `Ελληνικά` | planned | 66.0 | 2.20 | 2.20 | 42.4 | 0.96 | 13.7 | 0.88 | True |
| `(?i)straße` | planned | 66.0 | 15.46 | 15.46 | 71.0 | 11.39 | 24.2 | 11.53 | True |
| `fooBarNotThere` | planned | 0.0 | 0.00 | 0.00 | 44.8 | 0.15 | 12.8 | 0.14 | True |
| `[0-9a-f]{8}-[0-9a-f]{4}-` | planned | 545.7 | 100.00 | 100.00 | 82.3 | 78.50 | 88.7 | 79.75 | True |
| `x?y*` | matches empty string | 3000.0 | 100.00 | 100.00 | 44.7 | 42.18 | 52.2 | 41.82 | True |
| `(?x) deadline \s exceeded` | unsupported: verbose (?x) patterns are not analysed | 401.3 | 100.00 | 100.00 | 45.7 | 43.97 | 54.7 | 44.23 | True |

Totals over all 69 (seed, query) runs: full scan 3472 ms, planner 875 ms, planner with stat walk 1706 ms, literal baseline 1128 ms; candidates verified: planner 47850, literal 66964, full scan 207000; result mismatches vs full scan: 0.
