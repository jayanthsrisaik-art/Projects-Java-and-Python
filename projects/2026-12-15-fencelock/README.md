# fencelock: distributed locks that stay correct when the holder stalls

Software engineering project, 2026-12-15 · Python stdlib, SQLite, FastAPI

## Problem

A lock with a lease (a TTL) is the usual way to make sure only one worker runs a
job or touches a record at a time. The lease is there so a crashed worker does
not hold the lock forever. But a worker that is only *paused* (GC pause, VM
steal, swapping, a slow network hop) wakes up still believing it holds the lock,
while the service has already given it to someone else. Both workers then write.
Checking "is my lease still valid?" just before writing narrows the window but
cannot close it, because the pause can happen right after the check.

The fix is **fencing tokens**: every grant of the lock gets a number larger than
any earlier grant, and the *resource* refuses requests carrying a smaller number
than it has already seen. This project builds that end to end and measures it:

* a lease lock service that issues fencing tokens (SQLite, survives restarts);
* a key-value store that enforces tokens on writes and, optionally, on reads;
* a FastAPI HTTP API for both;
* a deterministic discrete-event simulator that runs the real lock and store code
  under process pauses, network spikes and clock drift, and counts **lost
  updates** for six strategies;
* a live check with real OS threads and real sleeps.

The main finding beyond the usual explanation: for a **read-modify-write**,
fencing only the writes is not enough. The store must record the token on reads
too. Write-only fencing lost updates in 40 of 60 faulty benchmark runs; fencing
reads and writes lost none.

## Architecture

```
fencelock/
  locks.py   LockService: acquire / renew / release / status, tokens per lock name
  store.py   FencedStore: read / write with per-key high-water token, CAS, audit log
  api.py     FastAPI app: /locks/{name}/acquire|renew|release, /kv/{key}, /kv/{key}/audit
  sim.py     discrete-event scheduler, worker model, fault injection, 6 strategies, 4 scenarios
  bench.py   strategies x scenarios x seeds -> CSV + Markdown summary
  live.py    threaded real-time check on SQLite files
  cli.py     python -m fencelock {sim,bench,live,serve}
```

**Lock service.** One row per lock name: `owner`, `token` (last issued, never
decreases), `ttl`, `expires_at`. Each call is one `BEGIN IMMEDIATE` transaction,
so concurrent acquires grant the lock exactly once (tested with 16 threads).
Expiry uses only the service's clock; clients never send timestamps, and the
API sends durations (`expires_in_ms`, `retry_after_ms`), not instants.

* `acquire` grants a free or expired lock with `token + 1`. If the caller already
  holds an unexpired lease, it gets the *same* token with a fresh expiry, so a
  client that lost the response can retry safely.
* `renew` works only for the current, unexpired `(owner, token)`.
* `release` frees the lock only if `(owner, token)` is still current. A stale
  holder therefore cannot release the new holder's lock, which a plain
  `DELETE lock` would do.
* On restart, a monotonic clock starts over, so the service cannot tell how much
  of an old lease is left. With `assume_clock_reset=True` (default) it re-arms
  every held lease for its full TTL from startup: the safe choice, at the cost of
  up to one TTL of unavailability.

**Fenced store.** Per key: `value` (JSON), `version`, `max_token`. A request with a
token below `max_token` raises `StaleTokenError` (HTTP 409). A fenced read raises
`max_token` to the reader's token. Requests without a token are not checked, so
fenced and unfenced clients can share a store (only the fenced ones are protected).
`expected_version` adds an optional compare-and-set. Every read/write decision is
written to an audit table.

**Why reads must be fenced.** Stale holder A (token 1) and new holder B (token 2)
both read 0. If only writes are fenced and A's write arrives first, the store has
seen no token above 1, so it accepts A's `1`, then B's `1`. Two acknowledged
increments, final value 1. With fenced reads, B's read already moved the mark to 2
and A's write is refused. `tests/test_store.py` reproduces both orders exactly.

**Simulator.** A heap-based scheduler runs worker generators against the real
`LockService` and `FencedStore` (in-memory SQLite, driven by the simulated clock).
Each worker loops: acquire (on denial back off for `min(retry_after, ttl)` + jitter),
read the counter, compute, write `value + 1`, release. Faults:

| fault | model |
|---|---|
| process pause | with probability `pause_p` per critical section, one pause of log-uniform 0.1–2 s at a random point: before the read, after the read, or **after** the client's last lease check |
| network | every message 1–5 ms, plus with probability `net_spike_p` an extra 50–600 ms |
| clock drift | each client's clock runs at `1 + d`, `d` uniform in `[-clock_drift, +clock_drift]` |

Strategies:

| strategy | lock | client checks local deadline | fenced reads | fenced writes |
|---|---|---|---|---|
| `no-lock` | | | | |
| `lease` | yes | | | |
| `lease+check` | yes | yes | | |
| `fence-writes` | yes | | | yes |
| `fence-rw` | yes | | yes | yes |
| `check+fence-rw` | yes | yes | yes | yes |

The client check uses deadline = *send* time of the acquire + `ttl * (1 - 0.01)` − 50 ms,
measured on the client's own clock (it assumes at most 1% drift).

Scenarios (5 workers, TTL 0.5 s): `calm` (no pauses, no spikes), `gc-pauses`
(`pause_p` 0.05, spikes 1%), `slow-network` (no pauses, spikes 5%),
`drifting-clocks` (as gc-pauses, plus drift up to ±50%).

## Setup

```bash
cd projects/2026-12-15-fencelock
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt      # only needed for the API and tests
```

The library, simulator, benchmark and live check need only Python 3.11+.

## Usage

```bash
python -m pytest -q                                   # tests
python -m fencelock bench --seeds 20 --duration 60    # -> reports/bench_runs.csv, reports/bench_summary.md
python -m fencelock sim --strategy lease --scenario gc-pauses --seed 0
python -m fencelock sim --input samples/sim_input.json  # prints samples/sim_expected.json
python -m fencelock live --repeat 3                   # real threads; -> JSON lines
python -m fencelock serve --port 8000                 # HTTP API (uvicorn)
```

Library:

```python
from fencelock import LockService, FencedStore, Lease, StaleTokenError

locks, store = LockService("locks.sqlite"), FencedStore("store.sqlite")
lease = locks.acquire("invoice-run", owner="worker-7f3a", ttl=10.0)
if isinstance(lease, Lease):
    try:
        v = store.read("invoices", token=lease.token).value or 0
        store.write("invoices", v + 1, token=lease.token)
    except StaleTokenError:
        pass  # someone newer holds the lock; drop this work
    finally:
        locks.release("invoice-run", "worker-7f3a", lease.token)
```

HTTP (`samples/api_session.json` is a full transcript that the tests replay):

```
POST /locks/jobs/acquire {"owner":"A","ttl_ms":300}  -> 200 {"token":1,"expires_in_ms":300,...}
POST /locks/jobs/acquire {"owner":"B","ttl_ms":300}  -> 409 {"error":"held","retry_after_ms":291}  (+ Retry-After)
GET  /kv/jobs?token=1                                -> 200 {"value":null,"max_token":1}
  ... A stalls for 400 ms ...
POST /locks/jobs/acquire {"owner":"B","ttl_ms":300}  -> 200 {"token":2,...}
GET  /kv/jobs?token=2                                -> 200 {"max_token":2}
PUT  /kv/jobs {"value":1,"token":1}                  -> 409 {"error":"stale_token","max_token":2}
POST /locks/jobs/release {"owner":"A","token":1}     -> 200 {"released":false}
PUT  /kv/jobs {"value":1,"token":2}                  -> 200 {"version":1}
```

These are the responses from a smoke run against `uvicorn` on SQLite files.

## Results (measured)

`python -m fencelock bench --seeds 20 --duration 60`: 20 seeds × 60 s of simulated
time per cell, 480 runs, 32 s wall time. `lost_pct` = lost / acknowledged increments.
`rejected` = reads + writes refused by the store. `expired_writes` = accepted writes
sent after the writer's lease had ended on the service clock.

| scenario | strategy | runs with loss | lost updates | lost % | acked/s | rejected | client aborts | expired writes |
|---|---|---|---|---|---|---|---|---|
| calm | no-lock | 20/20 | 152,224 | 60.87 | 208.31 | 0 | 0 | 0 |
| calm | every locking strategy | 0/20 | 0 | 0.00 | 28.44 | 0 | 0 | 0 |
| gc-pauses | no-lock | 20/20 | 60,246 | 69.48 | 70.98 | 0 | 0 | 0 |
| gc-pauses | lease | 20/20 | 1,884 | 11.40 | 13.69 | 0 | 0 | 531 |
| gc-pauses | lease+check | 20/20 | 783 | 4.90 | 13.22 | 0 | 431 | 157 |
| gc-pauses | fence-writes | 10/20 | 16 | 0.10 | 13.29 | 477 | 0 | 54 |
| gc-pauses | fence-rw | **0/20** | **0** | 0.00 | 13.25 | 490 | 0 | 38 |
| gc-pauses | check+fence-rw | **0/20** | **0** | 0.00 | 13.17 | 178 | 392 | 9 |
| slow-network | no-lock | 20/20 | 44,486 | 66.73 | 55.12 | 0 | 0 | 0 |
| slow-network | lease | 20/20 | 379 | 4.15 | 7.56 | 0 | 0 | 396 |
| slow-network | lease+check | 20/20 | 138 | 1.58 | 7.24 | 0 | 485 | 112 |
| slow-network | fence-writes | 17/20 | 44 | 0.50 | 7.33 | 276 | 0 | 120 |
| slow-network | fence-rw | **0/20** | **0** | 0.00 | 7.18 | 366 | 0 | 77 |
| slow-network | check+fence-rw | **0/20** | **0** | 0.00 | 7.15 | 173 | 398 | 21 |
| drifting-clocks | no-lock | 20/20 | 60,685 | 69.58 | 71.53 | 0 | 0 | 0 |
| drifting-clocks | lease | 20/20 | 1,798 | 10.84 | 13.74 | 0 | 0 | 500 |
| drifting-clocks | lease+check | 20/20 | 1,109 | 6.96 | 13.18 | 0 | 457 | 239 |
| drifting-clocks | fence-writes | 13/20 | 18 | 0.11 | 13.37 | 439 | 0 | 61 |
| drifting-clocks | fence-rw | **0/20** | **0** | 0.00 | 13.20 | 488 | 0 | 45 |
| drifting-clocks | check+fence-rw | **0/20** | **0** | 0.00 | 13.14 | 215 | 453 | 14 |

(The `calm` locking rows are identical across all five strategies; the full table is
in `reports/bench_summary.md`, per-run rows in `reports/bench_runs.csv`.)

What the numbers say:

* A lease alone loses 4–11% of acknowledged increments once pauses or network
  spikes exceed the TTL. The client-side check cuts that by 38–64% but never to
  zero: it lost updates in all 60 faulty runs.
* Fencing writes only removes most of the damage (0.1–0.5%) but still lost updates
  in 40 of 60 faulty runs, through the read-then-write interleaving above.
* Fencing reads and writes lost **0** updates in all 120 faulty runs, and in 50
  randomized fault mixes in the tests (2–8 workers, TTL 0.05–0.5 s, pause probability
  up to 0.3, drift up to ±90%).
* Correctness did not cost throughput here: `fence-rw` acknowledges 3–5% fewer
  increments per second than `lease`, because it refuses the stale ones that
  `lease` accepted and then lost.
* The client check is still useful *with* fencing: `check+fence-rw` gave up on
  392–453 doomed critical sections itself and cut store rejections by 53–64%,
  which saves work when the critical section is expensive.
* `expired_writes` is non-zero for `fence-rw`: a write after the lease ended is
  harmless if nobody newer has touched the key. Expiry is not the hazard; a newer
  holder is.
* Without a lock, 61–70% of increments are lost.

**Live check** (`python -m fencelock live --repeat 3`, 4 threads, TTL 150 ms, one
thread sleeping 400 ms between read and write every third time, 1.5 s per run;
`reports/live_runs.jsonl`):

| run | lease: acked / final / lost | fence-rw: acked / final / lost / rejected |
|---|---|---|
| 0 | 301 / 45 / 256 | 324 / 324 / 0 / 4 |
| 1 | 314 / 130 / 184 | 279 / 279 / 0 / 4 |
| 2 | 309 / 149 / 160 | 291 / 291 / 0 / 4 |

With real threads the `lease` loss is larger than one increment per stall: the slow
thread writes back a value it read hundreds of increments earlier, rolling the
counter back. These numbers depend on OS timing and change between runs; the
`fence-rw` zero is the part the test suite asserts.

## Tests

41 tests (`python -m pytest -q`, about 2 s):

* lock service: token order, denial with `retry_after`, idempotent re-acquire,
  renew rules, stale release refused, restart re-arming (and what goes wrong
  without it), 16-thread acquire race, input validation;
* store: token checks, fenced reads, the write-only lost-update interleaving and
  its fix, CAS, audit log, rejected writes leave state untouched;
* simulator: determinism, `samples/sim_input.json` → `samples/sim_expected.json`
  exactly, zero loss for `fence-rw` / `check+fence-rw` on 25 random fault mixes
  each, losses for `lease` and `fence-writes`, metric consistency;
* API: replays `samples/api_session.json` with a fake clock, `Retry-After`, 422/409/412;
* live: real threads with `fence-rw` lose nothing and refuse the stale request.

## Design decisions

* **The resource enforces safety; the lock only coordinates.** Leases are about
  liveness. The tests and benchmark treat lost updates as the measure that
  matters, rather than "two holders at once", which no lease can prevent.
* **Tokens per lock name, persisted, issued on every grant**, including after a
  release, so a key's high-water mark can never be reached by an older grant.
* **Durations on the wire, service clock for expiry.** Client clocks are only
  used for the optional early-abort check, and the benchmark includes drifted
  clocks to show that check is advisory.
* **SQLite `BEGIN IMMEDIATE` per operation**: simple and correct on one node,
  and the same code serves the simulator (in-memory), the threaded check and the API.
* **Real code under a simulated clock** instead of a separate model, so the
  benchmark exercises the same `acquire` / `read` / `write` paths as production use.
* **Fair comparison**: all strategies share seeds, worker RNG streams and fault
  draws per seed; only the protocol differs.

## Limitations

* The lock service is a single node. It is not a consensus system; a replicated
  version needs Raft/Paxos (etcd, ZooKeeper) to keep tokens monotonic across failover.
* Fencing only protects resources that check tokens. An external API, email or
  payment provider that cannot store a high-water mark needs idempotency keys or
  another mechanism instead.
* One key per lock in the benchmark. A critical section touching several keys needs
  each key fenced; there is no multi-key atomic write here.
* Waiting is polling with `retry_after` hints (no queue or notification), which is
  why lock throughput in the simulator is about 28 increments/s against 5 contending
  workers: a denied worker can sleep up to one TTL after the holder has released.
* Simulated fault distributions are illustrative, not fitted to a real system; the
  percentages depend on them. The 0 for `fence-rw` follows from the protocol, and the
  randomized tests check it; the other numbers are specific to these settings.
* The live check measures one machine with threads, not separate processes or hosts.
* No authentication on the HTTP API; owner ids must be unique per client instance
  (re-acquire by the same owner returns the same token).
