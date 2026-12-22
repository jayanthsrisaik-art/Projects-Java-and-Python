# critpath benchmark

Synthetic checkout traces, seeds [1, 2, 3, 4, 5], 400 traces per seed (regenerate with `python -m critpath bench`).

## Critical-path attribution vs ground truth

Operation error = share of latency credited to the wrong operation (total-variation distance between true and extracted critical time per operation; 0 is perfect). Span error is the same per individual span, which also counts swaps between identical parallel calls.

Topology `full`: every RPC has a client span. `partial`: calls to inventory, recs and tax have no client span (uninstrumented HTTP client), so sibling spans from different hosts are compared directly.

| topology | clock skew | correction | operation error (mean) | operation error (p95) | span error (mean) | top operation correct | offset MAE (ms) |
|---|---:|---|---:|---:|---:|---:|---:|
| full | ±0 ms | batch | 0.00% | 0.00% | 0.00% | 100.0% | 0.001 |
| full | ±0 ms | trace | 0.00% | 0.00% | 0.00% | 100.0% | 0.405 |
| full | ±0 ms | jaeger | 0.00% | 0.00% | 0.00% | 100.0% | – |
| full | ±0 ms | none | 0.00% | 0.00% | 0.00% | 100.0% | – |
| full | ±2 ms | batch | 0.00% | 0.00% | 0.00% | 100.0% | 0.001 |
| full | ±2 ms | trace | 0.00% | 0.00% | 0.00% | 100.0% | 0.405 |
| full | ±2 ms | jaeger | 0.00% | 0.00% | 0.00% | 100.0% | – |
| full | ±2 ms | none | 2.55% | 7.76% | 2.55% | 100.0% | – |
| full | ±10 ms | batch | 0.00% | 0.00% | 0.00% | 100.0% | 0.001 |
| full | ±10 ms | trace | 0.00% | 0.00% | 0.00% | 100.0% | 0.405 |
| full | ±10 ms | jaeger | 0.00% | 0.00% | 0.00% | 100.0% | – |
| full | ±10 ms | none | 19.01% | 46.07% | 19.01% | 80.2% | – |
| full | ±25 ms | batch | 0.00% | 0.00% | 0.00% | 100.0% | 0.001 |
| full | ±25 ms | trace | 0.00% | 0.00% | 0.00% | 100.0% | 0.405 |
| full | ±25 ms | jaeger | 0.00% | 0.00% | 0.00% | 100.0% | – |
| full | ±25 ms | none | 39.09% | 65.91% | 39.09% | 41.4% | – |
| partial | ±0 ms | batch | 6.23% | 48.28% | 8.47% | 94.7% | 0.265 |
| partial | ±0 ms | trace | 6.73% | 52.59% | 8.92% | 92.6% | 2.270 |
| partial | ±0 ms | jaeger | 5.06% | 47.20% | 7.03% | 94.5% | – |
| partial | ±0 ms | none | 5.06% | 47.20% | 7.03% | 94.5% | – |
| partial | ±2 ms | batch | 6.23% | 48.28% | 8.47% | 94.7% | 0.265 |
| partial | ±2 ms | trace | 6.73% | 52.59% | 8.92% | 92.6% | 2.270 |
| partial | ±2 ms | jaeger | 9.34% | 52.91% | 11.94% | 90.3% | – |
| partial | ±2 ms | none | 10.22% | 54.07% | 12.82% | 90.3% | – |
| partial | ±10 ms | batch | 6.23% | 48.28% | 8.47% | 94.7% | 0.265 |
| partial | ±10 ms | trace | 6.73% | 52.59% | 8.92% | 92.6% | 2.270 |
| partial | ±10 ms | jaeger | 22.85% | 57.31% | 27.50% | 68.2% | – |
| partial | ±10 ms | none | 32.91% | 64.04% | 35.94% | 61.7% | – |
| partial | ±25 ms | batch | 6.23% | 48.28% | 8.47% | 94.7% | 0.265 |
| partial | ±25 ms | trace | 6.73% | 52.59% | 8.92% | 92.6% | 2.270 |
| partial | ±25 ms | jaeger | 18.89% | 61.35% | 24.30% | 73.9% | – |
| partial | ±25 ms | none | 47.97% | 70.29% | 50.46% | 38.9% | – |

### Ablation: offset point estimate (partial topology, batch, mean operation error)

| clock skew | midpoint of feasible interval | smallest shift that fits |
|---:|---:|---:|
| ±0 ms | 6.23% | 5.06% |
| ±2 ms | 6.23% | 9.34% |
| ±10 ms | 6.23% | 19.85% |
| ±25 ms | 6.23% | 20.61% |

## Which operation to speed up? (own work × 0.5, partial topology, ±10 ms skew)

True gain = mean latency drop when the same requests are replayed with that operation's own work scaled. Critical columns use batch correction unless marked.

| operation | true gain ms | critical ms/trace | critical × (1−factor) | critical, no correction | inclusive ms/trace | self ms/trace |
|---|---:|---:|---:|---:|---:|---:|
| tax:calc | 7.66 | 15.49 | 7.75 | 14.14 | 21.61 | 21.61 |
| gateway:render | 3.49 | 6.98 | 3.49 | 6.14 | 6.98 | 6.98 |
| auth:verify | 1.99 | 3.99 | 1.99 | 1.75 | 3.99 | 3.99 |
| recs:suggest | 1.58 | 9.09 | 4.55 | 5.87 | 20.03 | 20.03 |
| gateway:GET /checkout | 1.51 | 3.34 | 1.67 | 3.77 | 49.65 | 3.34 |
| inventory:check | 0.75 | 5.79 | 2.89 | 7.78 | 90.00 | 90.00 |
| pricing:quote | 0.42 | 1.79 | 0.89 | 1.09 | 26.43 | 4.81 |
| cartdb:query | 0.00 | 0.01 | 0.00 | 0.03 | 6.51 | 6.51 |
| cart:get | 0.00 | 0.00 | 0.00 | 0.01 | 9.99 | 1.55 |
| email:send | 0.00 | 0.00 | 0.00 | 0.00 | 99.97 | 99.97 |

Best target (measured): **tax:calc**

| ranking | picks | true gain ms | regret ms | rank given to best |
|---|---|---:|---:|---:|
| inclusive | email:send | 0.00 | 7.66 | 5 |
| self | email:send | 0.00 | 7.66 | 3 |
| critical_none | tax:calc | 7.66 | 0.00 | 1 |
| critical_jaeger | tax:calc | 7.66 | 0.00 | 1 |
| critical_batch | tax:calc | 7.66 | 0.00 | 1 |
