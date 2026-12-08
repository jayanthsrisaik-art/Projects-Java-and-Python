# retrystorm: retries that don't turn a 2-second brownout into an outage

## Problem

Almost every client library retries failed calls. Under a short overload that
helps nobody. Each timed-out attempt is retried, but the server never learns
that the client gave up, so it still works through the abandoned attempt
sitting in its queue. Load grows to 3–4× the real demand, queues fill with
work nobody is waiting for, and the service stays down **after the trigger is
gone**. This is a *metastable failure*. The usual advice is "add exponential
backoff with jitter". This project measures whether that advice is enough
(here it isn't) and what does fix it.

`retrystorm` has two parts:

1. **A small retry library** (stdlib only) with exponential backoff and four
   jitter modes, a token **retry budget**, a **circuit breaker** with
   generation-stamped permits, an overall **deadline** passed to every
   attempt, and `Retry-After` support. `retry_call()` runs a function under a
   policy.
2. **A deterministic discrete-event simulator**. Open-loop clients run *the same
   policy code* against a capacity-limited service with a FIFO queue,
   timeouts, abandoned-but-still-served work and optional server-side deadline
   drop. It reports success, amplification, wasted work, latency, success
   during and after an incident, and how long recovery takes.

## Results (measured; `results/report.md`, `results/sweep.md`)

The service has capacity 200 req/s and is offered 150 calls/s (75% load). The
client allows 1 s per attempt, a 4 s deadline per call, and at most 4
attempts. Each figure is a mean over seeds 1–5. "Recovered" means the success
share of calls stays ≥ 90% in every 1 s bucket from that point until the end
of the measured window.

**Brownout:** every request is 5× slower for 10 s (capacity drops to 40 req/s).

| policy | success | amplification | wasted work | success after incident | recovered | recovery (median) |
|---|---:|---:|---:|---:|---:|---:|
| no-retry | 76.2% | 1.00 | 29.3% | 75.3% | 5/5 | 19 s |
| no-retry + server deadline drop | 92.2% | 1.00 | 10.5% | 100.0% | 5/5 | 0 s |
| naive (immediate retries) | 25.2% | 3.24 | 81.1% | 0.0% | **0/5** | never |
| exponential backoff | 25.2% | 3.24 | 81.1% | 0.0% | **0/5** | never |
| backoff + full jitter | 25.2% | 3.24 | 81.1% | 0.0% | **0/5** | never |
| jitter + 10% retry budget | 66.1% | 1.04 | 40.8% | 59.2% | 5/5 | 32 s |
| jitter + circuit breaker | 91.3% | 0.94 | 8.9% | 98.8% | 5/5 | 1 s |
| naive + server deadline drop | 28.0% | 3.21 | 79.2% | 2.9% | **0/5** | never |
| jitter + budget + deadline drop | 92.2% | 1.01 | 10.8% | 99.9% | 5/5 | 0 s |

**How long a brownout has to last to cause a storm** (`retrystorm sweep`,
brownout scenario, re-stabilised runs out of 5):

| policy | 0.5 s | 1 s | 1.5 s | 2 s | 3 s | 5 s | 10 s |
|---|---:|---:|---:|---:|---:|---:|---:|
| naive / backoff / backoff+jitter | 5/5 | 5/5 | **0/5** | 0/5 | 0/5 | 0/5 | 0/5 |
| naive + deadline drop | 5/5 | 5/5 | 1/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| jitter + budget (median recovery) | 5/5 (0 s) | 5/5 (0 s) | 5/5 (2.5 s) | 5/5 (5 s) | 5/5 (7 s) | 5/5 (14 s) | 5/5 (32 s) |
| jitter + budget + deadline drop | 5/5 (0 s) | 5/5 (0 s) | 5/5 (0 s) | 5/5 (0 s) | 5/5 (0 s) | 5/5 (0 s) | 5/5 (0 s) |

**Hard down:** every request fails fast for 20 s, which costs full service
time. Naive, backoff and backoff+jitter never recover (amplification 3.00,
0/5 runs). A budget alone recovers immediately (amplification 1.02); the
breaker recovers in 1 s.

**Flaky:** 50% load and 10% independent errors. Here retries do their job.
Success is 90.0% without retries and 100% with naive retries. The 10% budget
reaches 99.5%: with a 10% error rate, about 11% of requests want a retry,
which slightly exceeds the budget.

What the numbers say, for this model and these parameters:

* **Backoff and jitter are not overload protection.** With a cap of 4
  attempts, each failing call still makes 4 attempts; backoff only moves them
  in time. Jitter spreads synchronised waves, but here waves were not the
  problem. Total work was. All three policies had identical success and
  amplification in the overload scenarios.
* **Only something that bounds total retry work prevents the storm.** A
  retry budget (≤ ~10% extra) or a circuit breaker (stops sending) does this.
* **A budget alone recovers slowly:** 32 s vs 19 s for *no retries* after
  the 10 s brownout. The extra 10% of load slows the drain of a queue that is
  already full of stale work. Dropping expired work on the server
  (deadline propagation) removes that tail; budget + deadline drop recovered
  in 0 s in every run.
* **Deadline drop alone does not save naive retries.** Offered load is still
  3.2× capacity.
* The breaker gives the best success *during* a brownout. The price is
  failing calls fast (`breaker_open`), and in `hard_down` its success after
  the incident is 98.5%, not 100%, because the half-open probes it needs to
  close again cost a little traffic.

## Architecture

```
retrystorm/
  backoff.py   Backoff: exponential, cap, jitter none|full|equal|decorrelated, seeded RNG
  budget.py    RetryBudget: +ratio per original request, -1 per retry, time floor, cap
  breaker.py   CircuitBreaker: count window, CLOSED/OPEN/HALF_OPEN, probe quota, stale-permit guard
  policy.py    RetryPolicy + CallState (clock-free decision core) + retry_call (sync runner)
  sim.py       discrete-event simulator; every client decision goes through CallState
  report.py    multi-seed comparison, incident-length sweep, markdown/JSON reports
  cli.py       `python -m retrystorm run | compare | sweep`
```

`CallState` never sleeps and never reads a clock. It answers two questions:
`begin_attempt(now)` (does the breaker allow sending?) and
`finish_attempt(outcome, now, retry_after)` (retry? after how long? if not,
why?). The decision order is: success/fatal → attempt cap → delay =
max(backoff, Retry-After) → would it pass the deadline? → budget token.
The budget is checked last, so a retry that would be abandoned anyway never
spends a token. `retry_call` drives `CallState` with `time.monotonic` and
`time.sleep`; the simulator drives it with simulated time.

**Simulator model.** Poisson arrivals at a fixed rate (open loop: users do
not slow down when the service is sick). `workers` servers with exponential
service times and a FIFO queue of at most `queue_limit` items; a full queue
answers 503 at once (optionally with `Retry-After`). Incidents multiply
service time and/or add an error probability for `[start, end)`. Each
attempt's timeout is `min(attempt_timeout, deadline remaining)`. When it
fires, the client moves on, but the queued attempt is **still served** unless
`propagate_deadline` is set. With it set, the server discards attempts whose
deadline has passed when they reach the front of the queue. Random streams
(arrivals, service, errors, jitter) are separate and seeded, so for a given
seed every policy sees exactly the same arrivals.

## Setup

Python 3.10+ (tested on 3.13). No runtime dependencies.

```bash
cd projects/2026-12-08-retrystorm
python -m pip install -r requirements.txt   # pytest only
python -m pytest -q                         # 76 tests, ~5 s
# optional: pip install .   -> provides the `retrystorm` command
```

## Usage

```bash
# one policy, one scenario, one seed (JSON summary + 5-second timeline)
python -m retrystorm run --scenario samples/scenarios/brownout.json --policy naive --seed 1

# every policy x every scenario x seeds 1-5 -> results/report.{json,md}  (~25 s)
python -m retrystorm compare --scenarios samples/scenarios/*.json --out results

# vary the incident length: where does each policy tip over?  (~70 s)
python -m retrystorm sweep --scenario samples/scenarios/brownout.json --out results
python -m retrystorm sweep --scenario samples/scenarios/brownout.json --only naive jitter+budget --lengths 1 2 4

# the library on a real (fake) dependency
python examples/flaky_dependency.py
```

Library use:

```python
from retrystorm import Backoff, CircuitBreaker, RetryBudget, RetryPolicy, Retryable, retry_call

policy = RetryPolicy(                      # share ONE policy object per downstream service
    max_attempts=4,
    backoff=Backoff(base=0.1, cap=2.0, jitter="full"),
    budget=RetryBudget(ratio=0.1, min_per_sec=1.0, cap=10.0),
    breaker=CircuitBreaker(failure_threshold=0.5, window=50, min_calls=20, open_seconds=2.0),
    deadline=4.0,
)

def call(ctx):                              # ctx.number, ctx.remaining()
    resp = http_get(url, timeout=min(1.0, ctx.remaining()),
                    headers={"X-Request-Deadline": str(ctx.remaining())})
    if resp.status in (429, 503):
        raise Retryable(resp.status, retry_after=parse_retry_after(resp))
    resp.raise_for_status()                 # other errors: FATAL, re-raised, not retried
    return resp.json()

data = retry_call(call, policy)             # RetryError(reason=max_attempts|deadline|budget|breaker_open)
```

### Sample inputs and expected outputs

* `samples/scenarios/{brownout,hard_down,flaky}.json`: the three scenarios
  behind the results above.
* `samples/policies.json`: the 9 policies compared.
* `samples/smoke/brownout_small.json`: a 40 s brownout used by the tests.
* `samples/expected/brownout_small__{no-retry,naive,jitter+budget+deadline}__seed1.json`:
  the exact `run` output for seed 1. `tests/test_sim.py` checks that the
  output matches byte for byte (the simulator is deterministic).
* `results/report.{md,json}` and `results/sweep.{md,json}`: the measured
  reports quoted in this README, regenerated by the commands above.

## Tests

76 tests (`python -m pytest -q`), covering:

* backoff bounds for each jitter mode, determinism, overflow guard
* budget: exact 10% bound (this caught a float bug: ten deposits of 0.1 sum to
  0.999…, so retries were 99 per 1000 instead of 100), cap and time floor
* breaker: min-calls gate, probe quota, reopen on probe failure, stale results
  ignored, history cleared on close
* `retry_call`: Retry-After (honoured, clamped, ignored), FATAL not retried,
  deadline stop and propagated remaining time, no budget token spent when
  giving up anyway, breaker fail-fast
* simulator invariants for every policy: every call resolves once, server
  attempts equal client attempts, the attempt cap holds, no success after the
  deadline, the queue fully drains
* the budget's amplification bound, deadline drop reducing wasted work, the
  storm-versus-recovery behaviour on 3 seeds, the golden outputs, the
  recovery-time rules, CLI errors, compare and sweep

## Design decisions

* **One decision core, two drivers.** The simulator calls the same
  `CallState` as `retry_call`, so the measurements describe this library,
  not a model of it.
* **Generation-stamped breaker permits.** A slow call admitted while the
  breaker was CLOSED must not close or reopen it later. Every state change
  bumps a generation, and results with an older generation are ignored.
* **FATAL counts as healthy** for the breaker: a 400 response means the
  server is up.
* **Recovery is measured by arrival time** and must hold to the end of the
  window. The last `call_deadline` seconds are excluded, because after
  arrivals stop the drain would make any policy look like it recovered.
* **Common random numbers.** Separate seeded RNG streams make policy
  differences come from the policy, not from different arrival luck.

## Limitations

* It is a model. Exponential service times, a single FIFO server pool, Poisson
  arrivals and fixed parameters (capacity 200/s, 75% load, 1 s attempt
  timeout, 4 attempts). The tipping point (1.5 s here) depends on all of
  these; treat the sweep as a method, not a constant.
* There is only one client population sharing one budget and one breaker.
  Real fleets have many independent clients, each with a small budget, so the
  aggregate behaviour differs, especially for breakers.
* Failed attempts cost full service time. Errors that fail cheaply (before
  doing work) would favour retries more.
* The server has no admission control or LIFO/adaptive queueing (CoDel etc.).
  Those are server-side fixes this project does not model.
* `retry_call` is synchronous and cannot enforce a per-attempt timeout itself.
  Pass `ctx.remaining()` to your I/O call. There is no asyncio wrapper.
* Results are from 5 seeds per cell; the ranges are in `results/report.json`.
