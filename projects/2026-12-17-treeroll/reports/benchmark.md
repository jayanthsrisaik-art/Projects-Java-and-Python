# treeroll benchmark

Seeds [0, 1, 2]; each: a 1,500-node cost-centre tree over 1,096 days (2024-01-01 to 2026-12-31), reorganised on random days and every 1 January. Values: mean (per seed). Times are medians of 3 runs on one machine.

| measure | value |
|---|---|
| hierarchy events | 1872 (1871, 1867, 1878) |
| change days | 213 (221, 200, 219) |
| facts | 137,225 (137,770, 136,743, 137,162) |
| closure interval rows | 12,755 (11,430, 12,286, 14,548) |
| equivalent daily-snapshot bridge rows | 10,663,163 (9,707,349, 10,371,120, 11,911,021) |
| ancestor chains recomputed: incremental | 2,593 (2,473, 2,711, 2,596) |
| ancestor chains recomputed: full rebuild per change day | 323,062 (334,146, 301,613, 333,428) |
| build time incremental (s) | 0.050 (0.040, 0.043, 0.068) |
| build time full rebuild (s) | 0.882 (0.986, 0.869, 0.791) |
| as-was monthly rollup, all nodes (s) | 0.771 (0.761, 0.731, 0.821) |
| as-is monthly rollup, all nodes (s) | 0.704 (0.662, 0.699, 0.751) |

## Correctness checks (0 = pass)

| check | per seed |
|---|---|
| closure_vs_replay_mismatched_pairs | 0, 0, 0 |
| closure_vs_recursive_cte_mismatched_pairs | 0, 0, 0 |
| was_rollup_vs_brute_force_mismatched_cells | 0, 0, 0 |
| months_where_root_total_differs_from_facts | 0, 0, 0 |
| dates_checked | 422, 374, 411 |

## What the common mistakes cost

| measure | value |
|---|---|
| naive join (closure on node only, validity ignored): root total / true total | 1.000 (1.000, 1.000, 1.000) |
| naive join: sum of all node totals / true sum | 1.301 (1.275, 1.291, 1.337) |
| naive join: worst single node, naive / true total | 5.8x (7.9x, 4.0x, 5.5x) |
| naive join: share of nodes whose all-time total is wrong | 27.2% (26.2%, 26.8%, 28.7%) |
| division-month cells where as-was ≠ as-is (as of 2026-12-31) | 86.4% (96.4%, 94.4%, 68.3%) |
| spend attributed to a different division as-is vs as-was | 7.8% (5.4%, 9.2%, 8.8%) |
| spend on nodes retired by 2026-12-31 (UNMAPPED as-is) | 1.72% (1.83%, 1.82%, 1.52%) |
