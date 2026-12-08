# retrystorm comparison

Seeds: 1, 2, 3, 4, 5. Values are means over seeds; timeline = success share of calls by arrival time, one character per 5 s.

## brownout

Service at 75% load; for 10 s every request becomes 5x slower (capacity 200 -> 40 req/s), then it is healthy again.

Capacity 200 req/s, offered 150 calls/s.

| policy | success | amplification | wasted work | p99 ms | during | after | recovered | recovery s (median) | timeline |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| no-retry | 76.2% | 1 | 29.3% | 716.04 | 3.3% | 75.3% | 5/5 | 19 | `██████▁    ▂████████████` |
| no-retry+deadline | 92.2% | 1 | 10.5% | 760.3 | 7.9% | 100.0% | 5/5 | 0 | `██████▁▁████████████████` |
| naive | 25.2% | 3.2436 | 81.1% | 318.34 | 3.3% | 0.0% | 0/5 | – | `██████▁                 ` |
| backoff | 25.2% | 3.2436 | 81.1% | 318.34 | 3.3% | 0.0% | 0/5 | – | `██████▁                 ` |
| backoff+jitter | 25.2% | 3.2436 | 81.1% | 318.34 | 3.3% | 0.0% | 0/5 | – | `██████▁                 ` |
| jitter+budget | 66.1% | 1.0374 | 40.8% | 847.98 | 3.3% | 59.2% | 5/5 | 32 | `██████▁      ▁▅█████████` |
| jitter+breaker | 91.3% | 0.935 | 8.9% | 273.06 | 6.5% | 98.8% | 5/5 | 1 | `██████▁▁▇███████████████` |
| naive+deadline | 28.0% | 3.212 | 79.2% | 3998.28 | 4.2% | 2.9% | 0/5 | – | `██████▁                 ` |
| jitter+budget+deadline | 92.2% | 1.0098 | 10.8% | 835.32 | 8.4% | 99.9% | 5/5 | 0 | `██████▁▁████████████████` |

## flaky

Plenty of headroom (50% load), but 10% of attempts fail independently with a fast retryable error the whole time.

Capacity 200 req/s, offered 100 calls/s.

| policy | success | amplification | wasted work | p99 ms | timeline |
|---|---:|---:|---:|---:|---|
| no-retry | 90.0% | 1 | 0.0% | 235.84 | `▇▇▇▇▇▇▇▇▇▇▇▇` |
| no-retry+deadline | 90.0% | 1 | 0.0% | 235.84 | `▇▇▇▇▇▇▇▇▇▇▇▇` |
| naive | 100.0% | 1.1102 | 0.0% | 265.86 | `████████████` |
| backoff | 100.0% | 1.1102 | 0.0% | 399.7 | `████████████` |
| backoff+jitter | 100.0% | 1.1102 | 0.0% | 317.24 | `████████████` |
| jitter+budget | 99.5% | 1.1052 | 0.0% | 312.14 | `████████████` |
| jitter+breaker | 100.0% | 1.1102 | 0.0% | 317.24 | `████████████` |
| naive+deadline | 100.0% | 1.1102 | 0.0% | 265.86 | `████████████` |
| jitter+budget+deadline | 99.5% | 1.1052 | 0.0% | 312.14 | `████████████` |

## hard_down

At 75% load, the service fails every request fast for 20 s (a bad deploy / dependency down), then recovers.

Capacity 200 req/s, offered 150 calls/s.

| policy | success | amplification | wasted work | p99 ms | during | after | recovered | recovery s (median) | timeline |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| no-retry | 77.5% | 1 | 0.0% | 245.8 | 0.0% | 100.0% | 5/5 | 0 | `██████    ████████` |
| no-retry+deadline | 77.5% | 1 | 0.0% | 245.8 | 0.0% | 100.0% | 5/5 | 0 | `██████    ████████` |
| naive | 33.2% | 3.0042 | 73.7% | 245.08 | 0.0% | 0.0% | 0/5 | – | `██████            ` |
| backoff | 33.2% | 3.0042 | 73.7% | 245.08 | 0.0% | 0.0% | 0/5 | – | `██████            ` |
| backoff+jitter | 33.2% | 3.0042 | 73.7% | 245.08 | 0.0% | 0.0% | 0/5 | – | `██████            ` |
| jitter+budget | 77.5% | 1.0248 | 0.0% | 247.14 | 0.1% | 100.0% | 5/5 | 0 | `██████    ████████` |
| jitter+breaker | 76.8% | 0.774 | 0.0% | 245.32 | 0.0% | 98.3% | 5/5 | 1 | `██████    ▇███████` |
| naive+deadline | 35.8% | 2.979 | 70.4% | 3994.58 | 0.3% | 3.2% | 0/5 | – | `██████            ` |
| jitter+budget+deadline | 77.5% | 1.0248 | 0.0% | 247.14 | 0.1% | 100.0% | 5/5 | 0 | `██████    ████████` |

## Policies

- **no-retry** – Single attempt; the baseline.
- **no-retry+deadline** – Single attempt; the server drops attempts whose deadline has passed.
- **naive** – Up to 4 attempts, retried immediately.
- **backoff** – Exponential backoff 0.1/0.2/0.4 s, no jitter.
- **backoff+jitter** – Exponential backoff with full jitter.
- **jitter+budget** – Full jitter plus a 10% retry budget.
- **jitter+breaker** – Full jitter plus a circuit breaker (no budget).
- **naive+deadline** – Immediate retries, but the server drops attempts whose deadline has passed.
- **jitter+budget+deadline** – Full jitter, 10% budget and server-side deadline drop.
