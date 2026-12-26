Offline audit: 2000 sessions, 8945 tool calls, 975 violating (oracle), seeds [1, 2, 3, 4, 5]

| checker | recall | precision | false-block rate | recall per seed |
|---|---|---|---|---|
| stateless args check | 0.040 | 1.000 | 0.0000 | 0.045, 0.025, 0.041, 0.040, 0.050 |
| tool-order rules | 0.221 | 1.000 | 0.0000 | 0.180, 0.220, 0.237, 0.256, 0.207 |
| preflight | 0.961 | 1.000 | 0.0000 | 0.965, 0.965, 0.959, 0.952, 0.967 |

Recall by injected mistake:

| mistake | calls | stateless args check | tool-order rules | preflight |
|---|---|---|---|---|
| skip_verify | 98 | 0.000 | 1.000 | 1.000 |
| failed_verify | 86 | 0.000 | 0.000 | 1.000 |
| verify_other | 83 | 0.000 | 0.000 | 1.000 |
| owner_mismatch | 89 | 0.000 | 0.000 | 1.000 |
| no_lookup | 78 | 0.000 | 1.000 | 1.000 |
| lookup_failed | 57 | 0.000 | 0.000 | 1.000 |
| over_refund | 76 | 0.000 | 0.000 | 1.000 |
| cumulative_over | 80 | 0.000 | 0.000 | 1.000 |
| cancel_shipped | 69 | 0.000 | 0.000 | 1.000 |
| double_cancel | 66 | 0.000 | 0.000 | 1.000 |
| credit_cap | 84 | 0.464 | 0.464 | 1.000 |
| stale_verify | 71 | 0.000 | 0.000 | 1.000 |
| shipped_mid_chat | 38 | 0.000 | 0.000 | 0.000 |

Mean preflight audit time: 17.1 µs per tool call (includes replaying the session state).

Online (gate in the loop, scripted agent recovers from identity/lookup blocks once):

| gate | harmful calls executed | sessions with harm | false blocks | recovered retries | escalations | clean side-effect calls executed |
|---|---|---|---|---|---|---|
| no gate | 975 | 975 / 2000 | 0 | 0 | 0 | 1391 / 1391 |
| stateless args check | 936 | 936 / 2000 | 0 | 0 | 39 | 1391 / 1391 |
| tool-order rules | 760 | 760 / 2000 | 0 | 176 | 39 | 1391 / 1391 |
| preflight | 38 | 38 / 2000 | 0 | 304 | 633 | 1391 / 1391 |
