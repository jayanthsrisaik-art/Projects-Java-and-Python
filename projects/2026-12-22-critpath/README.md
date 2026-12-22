# critpath: which span actually made this request slow?

Software engineering · 2026-12-22 · Python 3.11+ standard library (pytest for tests)

## Problem

A trace viewer shows a waterfall of 20–200 spans. When someone asks "what should we optimise to make checkout faster?", the usual answers are misleading:

* **Biggest total span time** ("inclusive") rewards work that runs in parallel. Six parallel inventory lookups add up to 90 ms per request, but the request only ever waits for the slowest one.
* **Biggest self time** rewards work the request never waits for. An async email consumer that runs for 100 ms *after* the response was sent comes out on top.
* **The critical path** asks the right question: which chain of work set the end-to-end latency? But it is computed from timestamps written by **different hosts with different clocks**. A server span that appears to start after its client span ended gets dropped, and parallel calls to different hosts are compared in the wrong order.

critpath reads spans (JSONL), corrects clock skew from the causal constraints that the trace itself implies, extracts the critical path of every trace, and aggregates it by operation. A simulator with exact ground truth measures how much each step matters.

## What it does

```
spans.jsonl ─► parse + validate ─► build traces ─► skew model ─► critical path ─► report
               (bad lines,          (one root,       (batch /       (per trace,     (per operation,
                bad kinds)          orphans out)     trace /        detached        slow traces,
                                                     jaeger /       async work)     waterfall)
                                                     none)
```

* `critpath/model.py`: span schema and validation, trace assembly. Duplicate span ids and traces with 0 or 2+ roots are rejected. Spans whose parent is missing, or that sit in a parent cycle, are reported and excluded with their subtree.
* `critpath/skew.py`: clock-offset estimation.
  * RPC edge (client → server): the server span must lie inside the client span in true time. With `d = offset(child host) − offset(parent host)` that gives `child.end − parent.end ≤ d ≤ child.start − parent.start`.
  * The same holds for an *uninstrumented* call, where a server span's parent is the caller's server span. The interval is just wider.
  * Messaging edge (producer → consumer): only `d ≤ consumer.start − producer.start`.
  * **batch** intersects these intervals over every pair in the file. Clock offsets drift slowly, so many traces narrow the interval a lot. It takes the midpoint, then anchors every host to the root service along a spanning tree that uses the narrowest intervals first. If the intervals are inconsistent (clock jumped mid-file), it falls back to the median of per-pair midpoints and flags the edge. Messaging-only hosts use the upper bound.
  * **trace** does the same with one trace's pairs only.
  * **jaeger** is the baseline: the per-span heuristic common in trace viewers. Only a child that leaks outside its parent gets shifted, to the centre of the parent.
  * **none** uses raw timestamps.
* `critpath/path.py`: critical-path extraction. Walk backwards from a span's end and pick the child that finished last before the cursor. The gap between that child's end and the cursor is the span's own work. Then jump the cursor to the child's start and recurse into the child. These children are *detached* and stay off the path: consumer spans, children of producer spans, and children that start after their parent ended (fire-and-forget work). Remaining children are clamped into their parent, so residual skew can never make the path longer than the latency.
* `critpath/report.py`: per-operation critical ms/trace, share of latency, share within slow traces (≥ p90 by default), inclusive and self time, how long async work runs past the response, and an ASCII waterfall.
* `critpath/synth.py`: a checkout request graph simulated in integer microseconds. It records the true critical time per span independently of `path.py`, then writes each host's timestamps with its own clock offset. Random draws happen in a fixed order, so "same requests, but tax:calc twice as fast" can be replayed exactly.
* `critpath/bench.py`: the ground-truth benchmark below.

## Setup

```bash
cd projects/2026-12-22-critpath
python -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'        # or: pip install -r requirements.txt  (only pytest)
```

No third-party runtime dependencies. You can also run everything as `python -m critpath ...` from this folder without installing.

## Usage

Span format (one JSON object per line, times in integer microseconds, each in the recording host's clock):

```json
{"trace_id":"t1","span_id":"a1","parent_span_id":null,"service":"gateway","name":"GET /checkout","kind":"server","start_us":1766400000000000,"end_us":1766400000041000}
```

`kind` is one of `server`, `client`, `internal`, `producer`, `consumer`. These map one-to-one from OpenTelemetry span kinds.

```bash
critpath analyze samples/checkout_spans.jsonl                 # aggregate report (batch skew correction)
critpath analyze samples/checkout_spans.jsonl --skew none     # what you get without correction
critpath analyze samples/checkout_spans.jsonl --json          # machine-readable
critpath analyze samples/broken_spans.jsonl --strict          # exit 1 if anything was rejected
critpath skew    samples/checkout_spans.jsonl                 # estimated clock offsets + bounds per host pair
critpath trace   samples/checkout_spans.jsonl t007-00003      # waterfall with the critical path marked
critpath synth   out.jsonl --traces 200 --skew-ms 25 --partial --truth truth.json
critpath bench   --out-md reports/bench.md --out-json reports/bench.json   # about 30 s
```

### Sample inputs and expected outputs

* `samples/checkout_spans.jsonl`: 40 synthetic checkout traces (800 spans). Every host has a clock offset of up to ±10 ms, and calls to inventory, recs and tax have no client span. `samples/checkout_truth.json` has the true offsets and the true critical time per span.
* `samples/broken_spans.jsonl`: a bad timestamp, an unknown kind, a non-JSON line, a duplicate span id, two roots, an orphan span, and a server span 41 ms "after" its client span.
* `samples/expected/`: exact CLI output for each command above. `tests/test_cli.py` checks them byte for byte, and also checks that `synth` regenerates the committed sample.

Excerpt (`samples/expected/analyze_batch.txt` vs `analyze_none.txt`). With batch correction, `tax:calc` owns 28.6% of all latency and 71.5% within the slowest 10% of traces. Without correction, the top item is the gateway's client span for pricing (23.0%). That is network time the skew invented: the pricing server span "starts" after its client span ended, so it is treated as detached and its time goes to the client span.

## Results (measured: `reports/bench.md`, 5 seeds × 400 traces)

**Attribution error vs ground truth.** Operation error is the share of latency credited to the wrong operation.

| topology | clock skew | none | jaeger | trace | **batch** |
|---|---:|---:|---:|---:|---:|
| full (every RPC has a client span) | ±2 ms | 2.55% | 0.00% | 0.00% | 0.00% |
| full | ±25 ms | 39.09% | 0.00% | 0.00% | 0.00% |
| partial (3 callers uninstrumented) | ±0 ms | 5.06% | 5.06% | 6.73% | 6.23% |
| partial | ±2 ms | 10.22% | 9.34% | 6.73% | 6.23% |
| partial | ±10 ms | 32.91% | 22.85% | 6.73% | 6.23% |
| partial | ±25 ms | 47.97% | 18.89% | 6.73% | 6.23% |

The top operation per trace is right in 38.9% of traces with no correction at ±25 ms on the partial topology, 73.9% with jaeger and 94.7% with batch.

What the numbers say:

1. **When every RPC has a client span, containment is all that matters.** Siblings are then all on the caller's clock, so jaeger's "shift only if it leaks" is already exact. Uncorrected timestamps still mis-credit 39% of latency at ±25 ms.
2. **Uninstrumented callers are where skew correction earns its keep.** Parallel server spans from different hosts are compared directly. The per-span heuristic leaves them in the wrong order because each one still fits inside its parent. Batch intervals estimate offsets to 0.27 ms MAE, and the result is identical at every skew level: the estimate shifts exactly with the clocks, which a test checks.
3. **The ≈5% floor at zero skew is not a clock problem.** Two parallel calls can finish within network noise of each other, and the network leg back to the caller isn't recorded. Timestamps alone can't say which one the caller waited for. Batch correction costs about 1.2 percentage points here because of its 0.27 ms offset error. The ablation shows that "trust the clocks unless proven wrong" (smallest shift) wins only at exactly 0 skew: 5.06% vs 6.23%. At ±2/10/25 ms it scores 9.34/19.85/20.61% vs 6.23%, so midpoint is the default.

**Which operation to speed up?** Each operation's own work was halved, the same requests were replayed, and the true latency gain measured (partial topology, ±10 ms skew):

| ranking | picks | true gain | regret |
|---|---|---:|---:|
| inclusive time | email:send | 0.00 ms | 7.66 ms |
| self time | email:send | 0.00 ms | 7.66 ms |
| critical path (none / jaeger / batch) | tax:calc | 7.66 ms | 0.00 ms |

"Critical time × (1 − factor)" predicts the true gain almost exactly for sequential work: render 3.49 vs 3.49 ms, auth 1.99 vs 1.99 ms. It **overestimates** work that has a near-critical parallel sibling: recs predicted 4.55, measured 1.58 ms; inventory predicted 2.89, measured 0.75 ms. Once recs gets faster, inventory becomes the bottleneck. Treat critical-path time as an upper bound on the payoff, not a forecast. On this workload all three critical-path variants pick the same top target. Skew changes the *shares* a lot (tax 14.1 vs 15.5 ms/trace; inventory 7.8 vs 5.8 ms/trace uncorrected vs batch), so the ranking below the top is less stable without correction.

## Design decisions

* **Integer microseconds everywhere.** The simulator's truth and the extractor agree exactly (a test checks 300 traces span by span), so any error the benchmark reports comes from skew or ambiguity, not rounding.
* **Truth is computed by the simulator, not by re-running the algorithm on unskewed data.** That is why the partial-topology floor shows up at all. Using the algorithm as its own oracle would hide it.
* **Operation-level error is the headline, span-level is reported too.** Swapping two identical parallel `inventory:check` calls changes nothing anyone would act on.
* **Clamp, don't trust.** After correction, children are clamped into their parents, so a path can never be longer than the measured latency (property-tested).
* **Detached work is reported, not hidden.** The report shows how many async spans there were and how long they ran past the response.
* **Batch is the default.** It needs many traces from the same period. For a single trace, use `--skew trace` (2.3 ms offset MAE here) or `jaeger`.

## Limitations

* The clock model is one constant offset per host (actually per `service` name) over the file. Drift within a file shows up as inconsistent intervals (flagged, median fallback), not as a drift estimate. Multiple instances of one service with different clocks need distinct service names, e.g. `cart@pod-3`.
* Messaging-only hosts get a one-sided bound. Their offset is overestimated by the minimum queue delay (about 2 ms here). That does not affect the request's critical path because consumers are detached, but their waterfall position is approximate.
* "Waited for the child that finished last" is a heuristic. Uninstrumented network legs and near-ties cause about 5% mis-attribution even with perfect clocks. Locks, queues inside a process and CPU contention are invisible to any timestamp-only method.
* Spans with a missing parent are excluded, which pushes their time into their ancestor's self time.
* Everything is measured on one synthetic topology. Real traces have retries, deeper fan-out and span-link semantics (`follows_from`) that this format only approximates via the producer/consumer kinds.
* JSONL in, text/JSON out. There is no OTLP protobuf ingest and no UI.

## Tests

```bash
python -m pytest        # 42 tests, about 1 s
```

They cover validation and trace assembly, hand-built critical-path cases (sequential, parallel, overlapping, nested, detached, clamped, zero-length), exact agreement with the simulator's truth, offset recovery, invariance to the true offsets, the jaeger baseline, inconsistent and unanchored edges, simulator determinism and replay, byte-exact CLI golden files, and a small benchmark run.
