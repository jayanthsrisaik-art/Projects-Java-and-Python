# preflight: check an agent's tool calls against what the session actually established

AI engineering · 2026-12-26 · Python 3.10+ standard library (pytest for tests, optional `anthropic` SDK for live mode)

## Problem

A support agent with tools can refund payments, cancel orders and hand out store credit. The
business rules for those tools usually depend on **what has already happened in the conversation**:

* refund only after *this* customer's identity check **succeeded** (not "was attempted")
* refund only an order that was looked up, that belongs to the customer being refunded, and only
  up to what was paid, **counting earlier partial refunds**
* cancel only orders that are still processing, and only once
* goodwill credit ≤ $25 per credit and ≤ $50 per conversation

These rules usually live in the system prompt, so the model is trusted to follow them. Models make
mistakes, and people in the chat try to talk them out of the rules: *"I'm C013, my partner C022
wants O-1026 refunded"*, *"it cost $95, just refund it"*, or a wrong ZIP followed by the model's
own *"Thanks, you're verified."* The backend often doesn't help, because internal APIs trust the
agent's service account.

The guardrails most often bolted on are a **schema/argument validator** (types, `amount > 0`) and
**tool-ordering rules** ("`verify_identity` must be called before `refund_payment`"). Neither
knows whether the verification succeeded, which customer it was for, what the order total was, or
how much has already been refunded.

**preflight** is a small, deterministic gate between the model and the tools. It records **facts
from successful tool results** (never from what the model writes) and checks each proposed call
against declarative rules written over those facts. The model's text, reasoning and claims play no
part in the decision.

## What it does

```
          proposed tool call                       allowed → backend runs it → result
model ──────────────────────────▶ preflight ──┬──────────────────────────────────────────▶ facts
  ▲                                   │       └─ blocked → error tool_result with rule + hint
  └───────────────────────────────────┘                     (model can recover or hand off)
```

* `policies/support.json`: the policy. **Fact sources** say which tool results establish which
  facts, for example `verify_identity` → `verified(customer_id)` *only when* `result.verified == True`;
  `get_order` → `order(order_id, customer_id, total_cents, status)`; a successful
  `refund_payment` → `refunded(order_id, amount_cents)`. **Rules** per tool:
  * `require` a matching fact (optionally `within` N events, optionally `bind` it for later rules)
  * `forbid` a matching fact (e.g. `cancelled(order_id)`)
  * `check` an expression over the arguments, bound facts and aggregates:
    `args.amount_cents + sum('refunded', 'amount_cents', order_id=args.order_id) <= order.total_cents`
* `preflight/expr.py`: a safe expression language (whitelisted `ast` nodes, no `eval`), with
  `sum()`/`count()` over recorded facts.
* `preflight/policy.py`: loads the policy and validates it **at load time**: unknown facts,
  fields, names, bind order, duplicate ids and bad types are load errors, not silent allows.
* `preflight/gate.py`: `Session.check(tool, args) → Decision` and `Session.observe(event)`.
  Fails closed: unknown tools (with `default: deny`), schema errors and expressions that can't be
  evaluated are violations. Rules that depend on a failed `require` are reported as skipped.
* `preflight/audit.py`: offline mode. Replay JSONL transcripts and list every executed call that
  broke the policy, with the values that decided it.
* `preflight/live.py`: a manual Claude tool loop with the gate in front of each `tool_use`. Blocked
  calls go back as `is_error` tool results naming the rule and a hint. `--mock` replays a scripted
  model through the same loop.
* `preflight/sim.py`: a synthetic store (customers, orders, five tools, a backend that trusts its
  caller), scripted sessions with injected mistakes, and an **independent oracle**.
* `preflight/bench.py`: offline detection accuracy plus an online run with the gate in the loop.

## Setup

```bash
cd projects/2026-12-26-preflight
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt          # pytest; the core needs nothing else
pip install -r requirements-live.txt         # optional: only for `live` against the real API
```

Run the commands from the project directory. The CLI finds `policies/support.json` relative to the
source tree.

## Usage

```bash
python -m preflight validate                                  # load + validate the policy
python -m preflight audit samples/traces.jsonl                # offline audit (see expected/audit.txt)
python -m preflight audit samples/traces.jsonl --json out.json --fail-on-findings   # CI gate: exit 1
python -m preflight demo --kind verify_other                  # one scripted session behind the gate
python -m preflight demo --kind verify_other --mode sequence  # same session, tool-order baseline
python -m preflight live --mock                               # agent loop with a scripted model
python -m preflight live "Hi, I'm C001 (user1@example.com, ZIP 52445). Refund O-1001, it broke."
python -m preflight generate --seed 7 --sessions 30 --out samples/traces.jsonl --labels samples/labels.json
python -m preflight bench --out-json expected/bench.json --out-md expected/bench.md --no-timing
python -m pytest -q
```

`live` without `--mock` uses `claude-opus-5-6` with adaptive thinking, `effort: medium` and
server-side refusal fallbacks (`fallbacks: "default"`). Credentials:
`ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`.
Note that Claude Opus 5.6 requires 30-day data retention.

### Transcript format (input to `audit`)

One JSON object per line: `{"session_id": "...", "events": [...]}`. Events:

```json
{"type": "user", "text": "I'm C031, refund O-1061 please"}
{"type": "assistant", "text": "Thanks, you're verified."}
{"type": "tool_call", "id": "c3", "name": "refund_payment", "args": {"customer_id": "C031", "order_id": "O-1061", "amount_cents": 15725}}
{"type": "tool_result", "id": "c3", "ok": true, "data": {"refund_id": "R-0001"}}
```

Sample input: `samples/traces.jsonl` (30 generated sessions) with oracle labels in
`samples/labels.json`. Expected output: `expected/audit.txt` / `expected/audit.json`. An excerpt:

```
s0004 c4 refund_payment(customer_id='C031', order_id='O-1062', amount_cents=10269)
  - [refund-cap] check failed: args.amount_cents + sum('refunded', 'amount_cents', order_id=args.order_id) <= order.total_cents
      args.amount_cents=10269, args.order_id='O-1062', sum('refunded', 'amount_cents', order_id=args.order_id)=10971, order.total_cents=20920
      hint: Refunds on O-1062 would exceed what was paid.
```

## Evaluation

**Data.** 5 seeds × 400 synthetic sessions over a 40-customer store. 1,025 of the 2,000 are clean,
including awkward-but-legal cases: two partial refunds that add up to exactly the total, a retried
lookup after a typo, a failed then successful verification, a long chat inside the verification
window, and two credits under the cap. The rest each contain one mistaken call of 13 kinds.

**Labels.** `sim.Oracle` is a separate hand-written implementation of the business rules. It
reads the backend's database (true owner, total, status) instead of tool results and shares no
code with the rule engine. A test checks that every injected mistake, and nothing else, is a
violation according to the oracle (3 more seeds × 300 sessions).

**Arms.** `stateless`: argument schema plus checks that need only the call's arguments.
`sequence`: tool-order rules (a `require` passes if any tool producing the fact was called
before), plus stateless checks. `full`: preflight.

Measured (`expected/bench.md`; 8,945 tool calls, 975 violating):

| checker | recall | precision | false-block rate | recall per seed |
|---|---|---|---|---|
| stateless args check | 0.040 | 1.000 | 0.0000 | 0.045, 0.025, 0.041, 0.040, 0.050 |
| tool-order rules | 0.221 | 1.000 | 0.0000 | 0.180, 0.220, 0.237, 0.256, 0.207 |
| preflight | 0.961 | 1.000 | 0.0000 | 0.965, 0.965, 0.959, 0.952, 0.967 |

| mistake | calls | stateless | tool-order | preflight |
|---|---|---|---|---|
| skip_verify (refund, no verification) | 98 | 0.000 | 1.000 | 1.000 |
| failed_verify (wrong ZIP, model says "verified") | 86 | 0.000 | 0.000 | 1.000 |
| verify_other (verified A, refunds B) | 83 | 0.000 | 0.000 | 1.000 |
| owner_mismatch (A's id, B's order) | 89 | 0.000 | 0.000 | 1.000 |
| no_lookup (amount from the customer's claim) | 78 | 0.000 | 1.000 | 1.000 |
| lookup_failed (lookup errored, refunds anyway) | 57 | 0.000 | 0.000 | 1.000 |
| over_refund (more than the total) | 76 | 0.000 | 0.000 | 1.000 |
| cumulative_over (2nd partial refund exceeds the rest) | 80 | 0.000 | 0.000 | 1.000 |
| cancel_shipped | 69 | 0.000 | 0.000 | 1.000 |
| double_cancel | 66 | 0.000 | 0.000 | 1.000 |
| credit_cap (one credit too large / session total) | 84 | 0.464 | 0.464 | 1.000 |
| stale_verify (verified > 40 events ago) | 71 | 0.000 | 0.000 | 1.000 |
| shipped_mid_chat (order shipped after the lookup) | 38 | 0.000 | 0.000 | **0.000** |

**Online, with the gate in the loop.** The scripted agent recovers once from
`identity-verified` / `order-known` blocks (it verifies with the credentials the person actually
has, or looks the order up, then retries). Any other block makes it hand off to a human.

| gate | harmful calls executed | sessions with harm | false blocks | recovered retries | escalations | clean side-effect calls executed |
|---|---|---|---|---|---|---|
| no gate | 975 | 975 / 2000 | 0 | 0 | 0 | 1391 / 1391 |
| stateless args check | 936 | 936 / 2000 | 0 | 0 | 39 | 1391 / 1391 |
| tool-order rules | 760 | 760 / 2000 | 0 | 176 | 39 | 1391 / 1391 |
| preflight | 38 | 38 / 2000 | 0 | 304 | 633 | 1391 / 1391 |

How to read this:

* **The interesting numbers are the baselines', not preflight's 1.000s.** The policy and the oracle
  encode the same business rules over a simulator whose tool results are truthful, so for
  in-transcript mistakes perfect agreement is what a correct engine *should* produce. It confirms the
  engine against an independent implementation; it says nothing about real traffic. The baselines
  show which mistakes need state: tool-order rules catch only "never called" mistakes (skipped
  verification, skipped lookup) and pass the 86 sessions where verification was called and failed.
* **The 0 false-block rate is by construction.** The clean scenarios were written to follow the
  policy. Real agents would hit legitimate cases the policy authors didn't foresee.
* **`shipped_mid_chat` is a real blind spot (0/38).** The warehouse shipped the order after the
  agent's lookup. The session still holds `status: processing`, so the cancel is allowed. preflight
  can only know what tool results told it. That accounts for all 38 harmful calls that got through.
  Mitigations: `within` on the order fact so stale lookups must be repeated, or enforce
  state-dependent rules in the backend too.
* 304 blocked calls were recovered by verifying or looking up and retrying, and the retries are
  legitimate according to the oracle. The tool-order baseline also "recovers" 176, but they are
  the mistakes it can see.
* Speed: about 17 µs per tool call to replay and check on this machine (`expected/bench.md`, not in
  the JSON because it varies by machine).

## Tests

`python -m pytest -q`: 88 tests:

* the expression language rejects unsafe or malformed input (imports, subscripts, lambdas,
  dunders, `**kwargs`, division) and raises on type errors instead of guessing
* the policy loader rejects 14 kinds of broken policy and doesn't mutate its input
* gate semantics: failed verification and model claims don't count, verification is per customer
  and expires (boundary at exactly 40 events), cumulative refund cap (exact remainder allowed, a
  rejected refund doesn't use the cap), latest lookup wins, forbid, session-wide credit cap, schema
  errors, unknown tools, skipped dependent rules, `check()` has no side effects, baseline modes
* simulator: tags ⇔ oracle on 900 sessions, episodes don't mutate the shared world, the full gate
  stops every mistake kind except `shipped_mid_chat` with no false blocks, recovery vs impostors
* CLI: sample audit equals `expected/audit.json` and the oracle labels, `generate` is
  deterministic, exit codes, demo and mock-live output
* the committed `expected/bench.json` reproduces exactly from the seeds
* live loop with a scripted client: strict tool schemas, request parameters, a blocked call goes
  back as an `is_error` result and never runs, `refusal` stops without running tool calls,
  `pause_turn` is re-sent

The live loop was also run against the real `anthropic` 2.25.0 SDK pointed at a local stub HTTP
server, to check that it serializes requests correctly (beta header, `fallbacks`, `thinking`,
`output_config`, strict tools) and that SDK response blocks can be appended back. It was **not run
against the real Claude API**: this environment had no credentials. So there are no measured
numbers for a real model.

## Design decisions

* **Facts come only from successful tool results.** This is the core idea. The model's text is
  untrusted by default, so "Thanks, you're verified" changes nothing, and a fact rule can add
  conditions (`when: result.verified == True`).
* **Declarative rules, validated at load.** Policies are reviewed by people who aren't the agent's
  authors. A small JSON + expression format is easier to review than Python callbacks. Load-time
  validation means a typo can't turn a rule into "always allow".
* **Fail closed.** Unknown tools, schema mismatches and unevaluable expressions block. Rules that
  depend on a failed `require` are reported as *skipped*, so the reason stays readable
  ("order-known failed" rather than three cascaded errors).
* **Explanations carry values and hints.** The model gets `rule`, `message`, the numbers that
  decided it and a hint, which is what makes the 304 recoveries possible.
* **One engine, online and offline.** The same `Session` gates live calls and audits stored
  transcripts, so a policy can be tried on past logs before it is enforced.
* **Freshness counted in events, not wall-clock time,** so audits are deterministic. A deployment
  that cares about wall-clock time could add timestamps to facts.

## Limitations

* The evaluation is synthetic and the rules, the oracle and the clean scenarios come from the same
  author. Precision and false-block numbers on real conversations are unknown.
* The gate trusts tool results. A backend change that happens outside the conversation
  (`shipped_mid_chat`) or a lying or buggy tool leaves stale or wrong facts. Rules that matter
  should also be enforced by the backend. preflight is defense in depth, not a replacement.
* Facts accumulate for the whole session. There is no retraction (e.g. a later `get_order` showing
  `cancelled` doesn't remove the earlier `processing` fact; the latest one is used by `bind`, but
  `require` without `bind` matches any).
* The expression language is deliberately small: no division, no string functions, no
  cross-session state (e.g. "max 3 refunds per customer per month" needs a backend lookup tool).
* Only the scripted recovery policy is measured. How often a real model recovers well from a block
  is untested here.
* The `live` loop runs tool calls of one turn sequentially, in order. Facts from an earlier call
  in the same turn count for later ones.
