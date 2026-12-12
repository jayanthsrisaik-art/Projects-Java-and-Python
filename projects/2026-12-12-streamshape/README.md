# streamshape: validate streamed tool-call JSON while it is still streaming

When an LLM calls a tool, its arguments arrive as a stream of JSON fragments
(`input_json_delta.partial_json` on the Claude API). With
`eager_input_streaming: true` the fragments arrive as soon as they are generated,
and **the API no longer validates them**, so checking them is up to the client.
The usual client-side options are:

* **wait for the end, then `json.loads` + `jsonschema`.** This is correct, but a model that
  starts with ```` ```json ```` or with `"reasoning": "…"` against a strict schema keeps
  generating (and billing) for hundreds of tokens before anyone looks at it;
* **"close and parse" on every chunk** (close open strings and brackets, then `json.loads`).
  This is what most streaming UIs do. It shows partial values, but a consumer cannot tell
  `"total": 12` (still streaming) from the final `"total": 1250`. On a `max_tokens` cut it
  hands over an object that looks complete.

streamshape is a push parser plus a streaming JSON Schema validator. It reads the
stream one character at a time and reports:

* **a violation at the earliest character after which no continuation could be valid.**
  For example, `"priority": "urg` fails at the `u` when the enum is `low/normal/high`;
  `{"rea` fails at the `a` when `additionalProperties` is false and no property starts with `rea`;
  `"qty": "3"` fails at the opening quote. It then **stops the stream** and retries with a
  precise correction;
* **fields only once they are final.** A number is delivered when its delimiter arrives,
  never before. String text can be streamed separately for display;
* **truncation as truncation.** You get the fields that were fully received, the paths that were
  still open, and the required keys that never arrived.

Everything runs offline. A scripted mock model drives the demo and the tests. The
optional live backend streams a real Claude tool call.

## Results (measured: `python -m eval.bench`, 3 seeds × 150 documents per mode)

The corpus has 6,300 synthetic tool-call outputs for three schemas
(`create_ticket`, `book_meeting`, `record_invoice`). Each is valid, or corrupted
in one of 12 ways LLMs commonly fail, or cut off as if by `max_tokens`. Every document
is streamed in random 1–8 character fragments. Each document's label comes from
the oracle (`json.loads` + `jsonschema` Draft 2020-12), never from streamshape.
Full table: [reports/results.md](reports/results.md).

| failure mode | verdict agrees with oracle | median share of stream read when detected | p90 |
|---|---|---|---|
| valid (450 docs, 0 false alarms) | 100% | – | – |
| markdown fence / prose before the JSON | 100% | 0% | 0% |
| extra key (often `reasoning` first) | 100% | 2% | 86% |
| pattern mismatch (`customer_id`, dates) | 100% | 13% | 30% |
| unescaped quote inside a string | 100% | 20% | 88% |
| enum synonym (`urgent`, `usd`, …) | 100% | 24% | 41% |
| string over `maxLength` | 100% | 31% | 96% |
| stringified number / wrong type | 100% | 51% | 98% |
| out of range | 100% | 52% | 100% |
| Python literal (`True`, `None`) | 100% | 59% | 99% |
| missing required key / trailing comma | 100% | 100% | 100% |

* Across all 5,400 rejected documents, the median detection point is **31% of the
  stream** (mean 45%). **56% of their characters arrived after the failure was already
  certain.** Validate-at-end needs 100% by construction. `required` and trailing commas
  can only fail at the closing brace, so they gain nothing.
* **Premature values** (valid documents, snapshot after every chunk): streamshape
  delivered 7,482 field events and **0** differed from the final value. Close-and-parse
  showed 945 non-string values (out of 2,475) that later changed, such as a price cut to its
  first digits. That happened in 225 of 450 documents. It also showed 3,158 strings that
  were not final and could not be told apart from final ones.
* **Truncation** (450 cut documents): streamshape flagged all 450 as truncated. It kept
  2,905 fully received fields, **0** of them wrong (on average 51% of a document's fields).
  Close-and-parse returned an object for all 450. **46 of those passed the schema**, so a
  tool would have run on cut-off input. 211 of its fields were wrong, including 7 numbers.
* **Agreement beyond the corpus:** the differential tests compare 10,000 random
  (and mutated) JSON texts with `json.loads` and 4,000 random schema/instance
  pairs with `jsonschema`, with 0 disagreements. A soundness test checks that no prefix of a
  valid document is ever reported as a violation.
* **Cost** (CPython 3.13, this machine): 0.77 µs per character incrementally,
  vs 4.54 µs/char for close-and-parse on every chunk and 0.26 µs/char for a
  single `json.loads` + `jsonschema` at the end. A pure-Python char loop costs
  about 3× a single C-accelerated parse. That is negligible next to model token latency,
  but it is real.

## Architecture

```
model stream ──► StreamGuard.feed(chunk) ──► IncrementalParser (char state machine)
                     │                         │ events: on_start / on_key_delta / on_key /
                     │                         │         on_string_delta / on_value (+ offset)
                     │                         ├──► StreamValidator  ── Violation(path, rule, offset)
                     │                         └──► FieldWatcher     ── on_field(FieldEvent) / on_text
                     ▼
        should_abort? ──yes──► close stream ──► GuardResult.feedback() ──► retry (run_tool_call)
                     │
                     └─ finish() ─► GuardResult: valid | invalid | syntax_error | truncated(+repair)
```

| file | role |
|---|---|
| `streamshape/parser.py` | push parser. It accepts exactly the `json.loads` language (minus NaN/Infinity). Chunk-independent offsets, surrogate pairs and escapes split across chunks, UTF-8 bytes split across chunks, `snapshot()`, `repair()` |
| `streamshape/schema.py` | compiles a schema subset and validates from parser events with earliest-certain rules. Unknown keywords raise `UnsupportedSchema` |
| `streamshape/guard.py` | `StreamGuard`, `check_text`, `run_tool_call` (abort + retry with feedback) |
| `streamshape/baseline.py` | close-and-parse and validate-at-end baselines |
| `streamshape/mock.py` | token-sized chunker, Anthropic-shaped event lists, `ScriptedModel` |
| `streamshape/anthropic_adapter.py` | optional live backend (`eager_input_streaming: true`, raw `partial_json`) |
| `eval/corpus.py`, `eval/bench.py` | failure-mode corpus and benchmark |

### When each rule can fail

| keyword | fails at |
|---|---|
| `type` | the first character of the value (`"` `{` `[` digit `t` `f` `n`); `integer` vs `2.5` at the number's end |
| `enum` / `const` | the first character that no allowed value has at that position; non-strings at completion |
| `additionalProperties: false` | the first character of a key that no declared property starts with |
| `maxLength` / `maxItems` | the first character or item past the limit |
| `minLength`, `pattern`, `minimum`/`maximum`/exclusive | when the value is complete |
| `required`, `minItems` | at the closing `}` / `]` |
| `properties`, `items`, local `$ref` (recursion ok), boolean schemas | structural |

## Setup

```bash
cd projects/2026-12-12-streamshape
python -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'          # library is stdlib-only; tests need pytest + jsonschema
python -m pytest                  # 99 tests
python -m eval.bench              # writes reports/results.{json,md}, ~4 s
```

## Usage

```bash
# replay a recorded output as a token stream
streamshape check samples/schemas/book_meeting.json samples/outputs/book_meeting_wrong_type.json
#  -> "status": "invalid", "detected_at_char": 83 of 163, $.duration_minutes type: got string, expected integer

# print fields the moment they are final
streamshape watch samples/schemas/record_invoice.json samples/outputs/record_invoice_valid.json

# offline retry loop: the scripted model starts with "reasoning", gets cut off after 7 of
# 372 chars, receives feedback, and succeeds on attempt 2
streamshape demo

# live (optional): pip install anthropic; ant auth login  # or set ANTHROPIC_API_KEY
streamshape live samples/schemas/create_ticket.json --prompt "Customer C104233 was charged twice..."
```

Library:

```python
from streamshape import StreamGuard

guard = StreamGuard(schema, on_field=lambda ev: ui.set(ev.path, ev.value))
for fragment in stream:              # e.g. input_json_delta.partial_json
    if not guard.feed(fragment):     # False as soon as the output cannot be valid
        stream.close()               # stop generating
        break
result = guard.finish()              # .status, .violations, .feedback(), .repair
```

`samples/outputs/` has nine recorded outputs covering all four statuses. The
matching `samples/expected/*.json` files are the exact `check` output, and the tests
compare against them.

## Design decisions

* **The oracle sets the bar.** Validation results are cross-checked against `jsonschema` and
  parsing against `json.loads`, on the corpus and on random fuzz. The corpus labels come
  from the oracle too, and that caught a bug in this project's own sample schema (the email
  pattern rejected subdomains).
* **Fail closed on unsupported schema keywords.** Ignoring `anyOf` or `patternProperties`
  would accept invalid arguments. Raising `UnsupportedSchema` makes the gap visible.
* **Detection offsets are character positions, not chunk positions.** The same document gives
  the same detection point however it is fragmented (tested with 1-char, random and
  whole-document chunking).
* **Duplicate keys are rejected** by default. `json.loads` silently keeps the last one, and a
  model that writes a key twice has given an ambiguous answer. Pass
  `reject_duplicate_keys=False` to match `json.loads`.
* **A truncated stream is never "valid".** `finish()` returns `truncated` with a repair that
  contains only fully received values. No partial number or literal is included, and partial
  strings only on request. The retry feedback asks for a shorter answer.
* **Abort means close.** `run_tool_call` closes the generator, and with the SDK that leaves
  the `messages.stream` context, so generation stops instead of draining in the background.
* **Live backend uses `tool_choice: auto`.** Current Claude models reject forced tool choice,
  so the prompt names the tool, and a response without a tool call becomes an empty document
  with "you did not call the tool" feedback.

## Limitations

* The schema subset has no `anyOf`/`oneOf`/`allOf`, `patternProperties`, `propertyNames`,
  `uniqueItems`, `multipleOf`, `dependentRequired`, remote `$ref` or `format` assertion
  (`format` is treated as an annotation, as `jsonschema` does by default). `pattern` uses
  Python `re`, not ECMA-262 regex, and is checked only on complete strings, not by prefix.
* Early detection depends on key order. A forbidden key emitted last is caught last, and
  `required` can never fail early.
* The corpus is synthetic. Its failure modes are modelled on common LLM mistakes, but their
  mix and their positions within documents are this project's choices, so the
  detection-point percentages describe this corpus, not any particular model. Real outputs
  were not measured.
* The "chars not needed" figure counts characters, not tokens or money. How much a real
  cancel saves depends on how quickly the provider stops generating after the connection
  closes.
* The live Anthropic backend was exercised only with fake SDK objects in tests. No live API
  call was made in this run (no credentials). When constrained decoding (`strict: true`
  tools) is available and the schema fits its supported subset, schema violations should be
  rare. streamshape is still useful for truncation, final-only field delivery, and eager
  streaming.
* Throughput is Python-speed (~0.8 µs/char). That is fine for tool arguments, but not meant
  for multi-megabyte documents.
