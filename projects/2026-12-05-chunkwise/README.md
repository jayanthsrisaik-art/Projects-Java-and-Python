# chunkwise: score RAG chunkers by whether the evidence actually comes back

Most RAG pipelines pick a chunker by habit ("512 tokens, 10% overlap") and check it by reading a
few answers. chunkwise measures a chunker directly. Each question in the benchmark comes with the
exact **character span** of its evidence in the source document. Every chunk keeps the source spans
it covers. A retrieval counts as a hit only when a packed chunk fully contains that span.
Strategies are compared **at the same context budget** (words handed to the reader), because larger
chunks win recall@k trivially while costing more context.

The project targets one failure mode that real documentation hits all the time: **shared
vocabulary**. Twelve product guides all have a `timeout_ms` row in a "Configuration" table under
an "HTTP gateway" section. The words that tell those rows apart (the product and component
names) sit in headings far from the row. A chunk that holds only the row is retrievable, but it
can't be identified.

## Results (measured, `python -m chunkwise benchmark`)

There are 12 synthetic guides per split, with 360 questions each. The dev split (seed 1) and the
test split (seed 2) use disjoint product names. Each strategy's chunk size is picked on dev from
{32, 64, 128, 256} words. The numbers below are on test. Retrieval is BM25 over the chunk text, and
chunks are packed greedily in rank order up to the budget. Full tables, including per-question-type
results and the dev tuning grid, are in [`reports/benchmark.md`](reports/benchmark.md).

| strategy | size | hit@200 | hit@400 | hit@800 | reader@400 | recall@5 (unbudgeted) |
|---|---|---|---|---|---|---|
| fixed window (baseline) | 128 | 0.114 | 0.175 | 0.267 | 0.114 | 0.242 |
| fixed + 25% overlap | 256 | 0.053 | 0.158 | 0.275 | 0.144 | 0.394 |
| recursive (¶ → line → sentence → word) | 256 | 0.033 | 0.172 | 0.308 | 0.150 | 0.361 |
| structure-aware, no breadcrumbs | 32 | 0.397 | 0.458 | 0.478 | 0.097 | 0.308 |
| fixed + heading breadcrumbs | 32 | 0.575 | 0.697 | 0.706 | 0.669 | 0.575 |
| recursive + heading breadcrumbs | 32 | **0.811** | **0.986** | **1.000** | 0.769 | 0.800 |
| **structure-aware + breadcrumbs** | 256 | 0.769 | **0.986** | 0.994 | **0.925** | **0.992** |

`reader@400` means the offline extractive reader (below) picked a line that overlaps the evidence
and contains the gold answer.

What the numbers say, on this corpus:

* **Breadcrumbs matter most.** Adding the heading path ("Kestrel Operations Guide > HTTP gateway
  > Configuration") to each chunk raises hit@400 from 0.175 to 0.697 for fixed windows and from
  0.172 to 0.986 for the recursive splitter.
* **Boundaries alone don't help the reader.** Structure-aware chunks without breadcrumbs reach
  the evidence more often than fixed windows (0.458 vs 0.175). But only 0.203 of those chunks name
  the product and component, so the reader can't tell identical rows apart (0.097).
* **Boundaries and breadcrumbs together** score best end to end. Recursive+crumbs matches
  structure+crumbs on hit@400 (0.986). Its reader accuracy on table questions is 0.569 vs 0.931,
  though, because it can cut a table off from its header and mix sections inside one chunk
  (`reports/benchmark.md`, by-type table).
* **Overlap doesn't fix context loss.** At an equal budget, 25% overlap spends words on
  duplicated text and scores about the same as no overlap.
* **More context can hurt.** For several strategies reader@800 is below reader@400, because the
  extra chunks add near-identical distractors.

**Control: one document, no cross-product ambiguity** (`eval --split test --docs 1`, 30 questions).
The gap shrinks: fixed/128 reaches hit@400 0.700 and reader@400 0.600, against 1.000 / 0.967 for
structure+crumbs. Most of the headline gap comes from the many-documents setting.

## How it works

```
 Markdown docs ──► mdparse (units with exact offsets + heading path)
                      │
                      ▼
               chunkers: fixed │ fixed+overlap │ recursive │ structure   (+ optional breadcrumbs)
                      │            every Chunk keeps spans [(start, end), ...]
                      ▼
               BM25 index over chunk text ──► rank ──► greedy pack to B words
                      │                                       │
                      ▼                                       ▼
        hit@B: some packed chunk contains          reader: extractive (offline) or Claude
        the question's evidence span               → reader@B / answer accuracy
```

* `chunkwise/mdparse.py` parses ATX headings, fenced code, pipe tables (header and rows as
  separate units), list items with continuation lines, and paragraphs. Every unit records
  `[start, end)` offsets and its heading path.
* `chunkwise/chunkers.py` has three methods:
  * `fixed`: a sliding window of N words, with optional overlap.
  * `recursive`: a LangChain-style splitter that splits on paragraphs, then lines, then
    sentences, then words, and greedily merges neighbouring pieces up to N words.
  * `structure`: packs whole units without crossing a heading. It never splits a table row or
    list item. When a table continues into a new chunk, it repeats the table header (so the
    chunk has two spans).

  `--crumbs` adds the heading path in force at the chunk's start to the chunk text. That text is
  indexed and shown to the reader, but it isn't part of the chunk's source spans.
* `chunkwise/bm25.py` is Okapi BM25 with a tiny suffix stemmer. Identifiers such as
  `idle_timeout_s` and `30s` are left alone. Ties break by chunk order, so runs are deterministic.
* `chunkwise/evaluate.py` computes recall@k, MRR@10, and hit / contextual-hit / reader accuracy at
  budgets of 200, 400 and 800 words. `benchmark()` tunes the size on dev and reports on test.
* `chunkwise/reader.py` is the offline extractive reader. It scores each table row, list item,
  code line and sentence in the packed context by:
  * the in-context IDF of the question terms the line contains;
  * plus the number of question terms anywhere in that line's chunk (this is where breadcrumbs
    help);
  * with a preference for lines containing the question's `snake_case` identifiers;
  * and an ordinal rule: "first" matches item `1.`.
* `chunkwise/llm.py` answers with the mock reader, or with Claude (`claude-opus-5-5`, low effort,
  server-side refusal fallback) when `--llm claude` is given.
* `chunkwise/corpus.py` is the seeded generator. Each guide has an intro and 6 component
  sections. Each section has prose, a port fact, a parameter table, numbered troubleshooting
  steps and a restart command. That gives 30 questions per document of four types: port, table
  (two per section), first step, and restart grace period.

## Setup

Python 3.10+ is needed. The core package uses only the standard library.

```bash
cd projects/2026-12-05-chunkwise
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt            # pytest
pip install -r requirements-llm.txt        # optional, only for --llm claude
```

## Usage

```bash
# full benchmark (about 45 s): tunes on dev, writes reports/benchmark.md + .json
python -m chunkwise benchmark --out reports/benchmark.md

# write a corpus to disk (Markdown files + questions.jsonl)
python -m chunkwise generate --split test --docs 3 --out out/corpus

# evaluate one configuration on a corpus directory (or a generated split)
python -m chunkwise eval --corpus samples/corpus --method structure --size 128 --crumbs
python -m chunkwise eval --split test --docs 1 --method fixed --size 128

# inspect how any Markdown file gets chunked
python -m chunkwise chunk samples/corpus/kestrel.md --method structure --size 128 --crumbs

# retrieve, pack and answer (offline reader by default)
python -m chunkwise ask "In Osprey, what does \`timeout_ms\` default to for the message broker?" \
    --corpus samples/corpus --crumbs --show-context

# end-to-end answer accuracy: mock reader, or Claude if credentials are configured
python -m chunkwise answer-eval --corpus samples/corpus --crumbs --limit 20
python -m chunkwise answer-eval --corpus samples/corpus --crumbs --limit 20 --llm claude
# Claude mode needs credentials: ant auth login   # or set ANTHROPIC_API_KEY
```

Your own documents work too. Put `*.md` files in a directory and add a `questions.jsonl` whose
rows have `qid, doc_id, kind, question, answer, evidence_start, evidence_end, must_mention`.
`doc_id` is the file stem, and the offsets are character offsets into that file.

### Samples

* `samples/corpus/` is a 3-document test-split corpus with 90 questions.
* `samples/expected_eval_structure_crumbs.json` and `samples/expected_eval_fixed.json` are the
  `eval` outputs for those two configurations (reader@400: 0.956 vs 0.400).
* `samples/expected_chunks_kestrel.json` is the structure+crumbs chunking of one guide.

The tests check that the CLI reproduces these files exactly.

## Tests

```bash
python -m pytest -q      # 34 tests, ~2 s
```

What the tests cover:

* Parser offsets and heading paths, including `#` inside code fences.
* Every word of a document is covered by some chunk, for every method.
* Chunk bodies are exactly their source spans, and size limits hold.
* Structure-aware chunks never split rows and stay inside one section. Continued tables repeat
  their header.
* BM25 ranking and tokenisation.
* Corpus determinism, evidence spans containing the answers, and disjoint dev/test products.
* Budget packing invariants.
* A hand-built two-product case where only breadcrumbs can disambiguate identical rows.
* The benchmark reports, on test, the size chosen on dev.
* CLI outputs match the samples.

## Design decisions

* **Spans, not string matching.** Matching an answer string such as `30s` would accept the right
  value from the wrong product. Requiring the chunk to contain the evidence offsets rules that out.
* **Equal budgets.** Budgets are counted in words of chunk text, breadcrumbs included, so the
  context a strategy adds is charged to it.
* **Dev/test split by document and product name.** Chunk sizes are chosen on dev. The reader's
  weights and rules were also tuned while looking at dev runs. Test numbers were produced once
  those choices were fixed.
* **An offline reader instead of an LLM judge.** It makes the downstream metric reproducible and
  free. It is a proxy: it is much weaker than an LLM at paraphrase and better at nothing.
* **Words as tokens.** The unit is approximate but identical across strategies. Absolute budgets
  will differ from model-token budgets.

## Limitations

* **The corpus is synthetic and built to expose one failure mode.** The results quantify that
  failure mode. They don't show that structure-aware chunking wins in general. On a single
  document the gap is much smaller (see the control above). Documents with weak heading structure
  get little from either feature.
* **Questions are templated and lexical.** Most share words with the evidence or its headings, so
  BM25 does well. Paraphrased questions, or a dense or hybrid retriever, could change the ranking.
* **The extractive reader has hand-written rules** (identifier preference and the "first" ordinal)
  that suit this corpus's question types.
* **No abstention.** Asking about a component a product doesn't have still returns the closest
  row.
* **Claude mode is implemented but was not run here** (no credentials in this environment).
  `answer-eval --llm claude` counts an answer correct when it contains the gold string.
* **The parser covers only the Markdown needed here.** It doesn't handle setext headings, nested
  lists, HTML blocks or tables without a separator row.
