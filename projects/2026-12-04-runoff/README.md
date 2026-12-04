# runoff: ranked-choice voting with a count you can check

A small full-stack app for ranked-choice (instant-runoff) votes: a team picking an offsite city, a club
electing a chair, a committee choosing between proposals. It has a **FastAPI + SQLite** backend, a
**TypeScript** UI, and a **CLI** that counts paper cast-vote records (CVRs).

## The problem

A ranked-choice form is easy to build. Most of the work is in the parts that make people trust the result:

* **The count has many edge cases.** These include ties for last place, ballots that run out of choices,
  "more than half" of *which* ballots, skipped rankings, the same candidate ranked twice, and two candidates
  marked at the same rank. Each one needs a written rule, and the code must follow it every time.
* **One voter, one ballot, even with retries.** A phone on a train sends the ballot, loses the response and
  sends it again. Someone double-clicks. A plain "has this token voted? then insert" handler accepts all of
  those requests.
* **Secret, but checkable.** The ballot must not be traceable to the voter. The voter should still be able
  to confirm that their ballot was counted as cast.
* **Explainable.** "Alder had the most first choices, why did Birch win?" The answer should be on the
  results page, round by round.

## What it does

| Part | Behaviour |
|---|---|
| Tabulator (`runoff/tabulate.py`) | IRV with a published rule set: majority of *continuing* ballots, overvote exhausts, configurable skipped-rank limit, duplicate rankings ignored. Ties for last are broken by the most recent previous round in which the tied candidates differed, then by a seeded lot (SHA-256 of seed, round and name) that anyone can recompute. Every round records tallies, the threshold, exhausted ballots by reason, the elimination, the tie-break evidence and where the eliminated candidate's ballots went. Also reports the first-choice plurality leader, the full head-to-head matrix and the Condorcet winner, if there is one. |
| Oracle (`runoff/oracle.py`) | An independent second implementation, used only for verification. It reduces each ballot once and recounts every round from scratch. |
| Store (`runoff/store.py`) | Single-use voter tokens stored only as hashes. Casting happens in one `BEGIN IMMEDIATE` transaction. An identical retry returns the original receipt (`200`); a different ballot with a used token gets `409`. Results and ballots stay hidden until the admin closes voting. |
| API (`runoff/api.py`) | `POST /api/elections`, `GET /api/elections/{id}`, `POST …/ballots` (Bearer token), `POST …/close` (`X-Admin-Key`), `GET …/results`, `GET …/ballots`. Store errors map to 401/403/404/409/422. |
| UI (`web/src`) | Create election → one-time voting links + admin key. Ballot editor with tap-to-rank and ↑/↓/✕ buttons, so it works with a keyboard or on a phone and needs no drag-and-drop. Network failures are retried with the identical body; when the server has answered, the UI does not retry. Results page shows the headline, notes (plurality leader lost, Condorcet winner eliminated, exhausted ballots), round-by-round bars with transfer text, the head-to-head table and a receipt lookup. |
| CLI (`runoff/cli.py`) | `python -m runoff tabulate cvr.csv` counts paper CVRs containing blanks and overvotes. It prints a round table or JSON. |

### Architecture

```
browser (TypeScript, no framework)
   │  ranking.ts  pure ballot editing      results.ts  pure results → view model
   │  api.ts      fetch + safe retry       app.ts      DOM + hash router
   ▼
FastAPI (api.py) ── StoreError → HTTP status
   ▼
Store (store.py) ── SQLite (WAL)
   elections(id, title, candidates, seed, admin_hash, status, …)
   tokens(election_id, token_hash, ballot_check)      WITHOUT ROWID
   ballots(election_id, receipt, ranking)             WITHOUT ROWID
   ▼  on close
tabulate.py  ◄── cross-checked against ──►  oracle.py
   ▲
cvr.py + cli.py  (paper ballots: blanks, overvotes)
```

### Secrecy and verifiability

* `tokens.token_hash = sha256(election_id | token)`. The plaintext token exists only in the voting link.
* `receipt = HMAC(token, "receipt|" + election_id)`. The ballot row holds **only** the receipt and the
  ranking. Someone who reads the database cannot connect a token row to a ballot row: that needs the
  plaintext token. A test checks this.
* `tokens.ballot_check = HMAC(token, "ballot|" + ranking)`. This lets the server recognise an identical
  retry, and return the same receipt, without storing which ballot the token cast.
* Both tables are `WITHOUT ROWID` and keyed by random-looking values, so row order does not record the
  order in which ballots were cast.
* After close, `GET …/ballots` publishes every `(receipt, ranking)`. A voter finds their receipt, and anyone
  can recount the published ballots with the same seed.

## Setup

```bash
cd projects/2026-12-04-runoff
python -m venv .venv && . .venv/bin/activate      # optional
pip install -r requirements.txt                   # fastapi, uvicorn, httpx, pytest
cd web && npm install && npm run build && cd ..   # TypeScript → web/dist
```

Versions used for the recorded run: Python 3.13, FastAPI 0.165, Starlette 1.7, httpx 0.29, pytest 9.1,
Node 22, TypeScript 5.9.

## Usage

```bash
python -m runoff serve --db runoff.db --port 8000   # then open http://127.0.0.1:8000/
```

Create an election, open the voting links (each works once), close voting from the admin page with the
admin key, and read the results. With curl:

```bash
curl -s -X POST localhost:8000/api/elections -H 'content-type: application/json' \
  -d '{"title":"Chair","candidates":["Ana","Bo","Cy"],"voters":3}'
curl -s -X POST localhost:8000/api/elections/$ID/ballots -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -d '{"ranking":["Bo","Ana"]}'          # 201 {receipt}
curl -s -X POST localhost:8000/api/elections/$ID/close -H "x-admin-key: $KEY"
curl -s localhost:8000/api/elections/$ID/results
```

Counting paper ballots:

```bash
python -m runoff tabulate samples/council_cvr.csv --seed council-2026          # table
python -m runoff tabulate samples/council_cvr.csv --seed council-2026 --json   # JSON
python -m runoff tabulate samples/council_cvr.csv --max-skips none             # change the skip rule
```

CVR format: `ballot_id,rank1,rank2,…`. An empty cell is a skipped rank; `A|B` is an overvote.

### Sample input → expected output

`samples/council_cvr.csv` contains 49 ballots. Among them are one blank ballot, two overvotes, a single
skip, a double skip and a duplicate ranking. Expected output: `samples/council_expected.txt` /
`council_expected.json`.

```
                                 R1     R2     R3
Alder                            14     14     20
Birch                            12     22     25
Cedar                            10      -      -
Dogwood                          11     11      -
exhausted:overvote                1      1      2
exhausted:skipped                 0      0      1
exhausted:no_more_rankings        0      0      0
continuing                       47     47     45
to win (>50%)                    24     24     23

round 1: eliminate Cedar -> Birch +10
round 2: eliminate Dogwood -> Alder +6, Birch +3, overvote +1, skipped +1
WINNER: Birch with 25 of 45 continuing ballots in round 3
first-choice plurality leader: Alder
Condorcet winner: none (cycle or tie)
```

Alder leads on first choices but loses after transfers. The head-to-head results form a real cycle:
Alder beats Dogwood 29–11, Dogwood beats Birch 25–22, and Birch beats Alder 25–20. Two more samples cover
the tie rules. In `backward_tie_cvr.csv` two ties are decided by earlier rounds. In `lot_tie_cvr.csv` a
four-way first-round tie goes to the seeded lot. Each has an `_expected.txt` file.

## Tests

```bash
python -m pytest                 # 48 tests
cd web && npm test               # 14 tests (tsc + node:test)
python -m runoff.bench           # measurements below (~6 s)
```

* `test_tabulate.py`: hand-worked counts (transfers changing the winner, exactly 50% is not a majority,
  exhausted ballots leaving the denominator, centre squeeze where the Condorcet winner is eliminated),
  each ballot rule, the tie-break paths, invariants on 200 random messy elections (ballots conserved each
  round, a continuing pile never shrinks, transfers equal the eliminated pile), and 1,000 random elections
  compared with the oracle **round by round**.
* `test_store.py`: secrets are not in the database files, replay vs conflict, a rejected ballot does not
  use up its token, tokens are scoped to their election, the close/results gating, published receipts,
  ballot rows that do not reference tokens, 12 threads with one token → 1 ballot, and the race against the
  naive baseline.
* `test_api.py`: the full HTTP flow and every status code. `test_cvr_cli.py`: CVR parsing errors and
  sample outputs byte-for-byte. `test_bench.py`: a quick benchmark run.
* Web: ballot editing, ordinals, results view model built from the real CLI JSON, route parsing, retry on
  network errors only, error messages.
* Mutation check (run once by hand): changing the skip rule from `> max_skips` to `>= max_skips + 2` makes
  all 4 oracle-comparison tests fail.
* End-to-end (run once by hand, script not committed): headless Chromium at phone width against
  `runoff serve`. It created an election, cast 5 ballots through the UI and reused a link with a different
  ballot (the 409 message appeared). It then closed voting with the admin key, and the results page showed
  "Kraków wins in round 2 with 3 of 5 continuing ballots (60%)". The only console error was the expected 409.

## Measured results

From `python -m runoff.bench` (output in `samples/bench_expected.txt`):

| Measurement | Result |
|---|---|
| Production count vs oracle, 5,000 random messy elections (1–7 candidates, 0–40 ballots, blanks/overvotes/duplicates, skip limit 0/1/2/none) | **0 mismatches** over 15,434 rounds. 1,207 ties were decided by previous rounds and 3,501 by lot. |
| 240 concurrent requests for 60 tokens (4 different ballots per token at once) | `Store.cast`: 60 accepted, 60 stored, **0 extra** |
| Same, check-then-insert baseline (5 ms gap between check and insert) | 240 accepted, 240 stored, **180 extra ballots** |
| 1,000 synthetic 2-D spatial electorates, 5 candidates, 301 voters, full rankings | IRV ≠ plurality in 278. A Condorcet winner exists in 997; IRV misses it in 137 and plurality in 341. |
| Same, voters rank only their top 2 | IRV ≠ plurality in 208. A Condorcet winner exists in 957 (computed from the truncated ballots); IRV misses it in 73 and plurality in 223. Mean share of ballots exhausted by the final round: 10.7%. |

The baseline's race result depends on thread timing; the 5 ms gap makes the window wide on purpose. The
store's 0 does not depend on timing, because the check and the insert run in one write transaction. The
spatial numbers describe this synthetic model only. They are not a claim about real elections.

## Design decisions

* **Majority of continuing ballots.** Exhausted ballots leave the denominator, so the count always ends
  with a majority of the ballots still in play. This is the common rule for single-winner RCV. The
  alternative, a majority of all ballots, often produces no winner.
* **Ties: previous rounds, then a seeded lot.** Many RCV statutes break ties this way. A random number
  generated at count time cannot be audited. A hash of a seed that was published in advance can.
* **One elimination per round.** There is no batch elimination. Batch elimination can be added without
  changing the winner, but single elimination keeps every round easy to explain.
* **Web ballots are strict and paper ballots are cleaned.** The API rejects duplicates and unknown names
  (422), so a web ballot never needs cleaning rules. The overvote, skip and duplicate rules apply to CVR
  files, where the voter's marks cannot be sent back for correction.
* **Results only after close.** The API exposes no running tallies, so early results cannot influence
  late voters.
* **Two implementations of the count.** The oracle uses a different structure: it precomputes reduced
  ballots and recounts each round from scratch instead of moving ballots incrementally. A shared
  misreading of the rules would pass both, so the hand-worked tests cover the rules themselves.
* **No frontend framework.** About 200 lines of DOM code. The logic worth testing (ballot editing, results
  view model, retry policy) is in pure modules with node tests.

## Limitations

* **This is not a public-election system.** The creator receives every voting link. Anyone who keeps the
  links can compute the receipts and so link ballots to voters. There is no voter authentication beyond
  possession of a link, no coercion resistance, and no end-to-end cryptographic verifiability.
* The receipt check shows that a ballot was *published* as cast. It does not show that the server did not
  add ballots for unused tokens. The ballot count and the voter count are both published, which limits
  how many could be added, but cannot rule it out.
* Single-winner IRV only. There is no multi-winner STV, no write-ins, and no batch elimination.
* Overvotes always exhaust the ballot. Some jurisdictions instead skip the overvote when only one of the
  overvoted candidates is still continuing.
* SQLite allows one writer at a time. That is fine for thousands of voters. A large election would need
  a server database, where the same single-transaction design applies.
* The admin key and voting links are shown once and cannot be recovered.
* The full end-to-end browser check was run manually and is not part of the automated suite.
