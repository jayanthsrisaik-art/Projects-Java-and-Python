# cartsync: an offline-first shared shopping list that doesn't lose edits

Full stack (software engineering) · 2027-01-01 · Python 3.11+, FastAPI, SQLite, TypeScript (no runtime JS dependencies)

## Problem

Two people share a shopping list and split up in a shop with no signal. Both tap **+1 milk**. One renames
"eggs" to "eggs (x12)" while the other adds a note to it. One phone's clock is three minutes slow. A retry
re-sends a request whose response got lost. When the phones reconnect, a typical "PUT the item" sync ends
up with milk ×2 instead of ×3. Either the rename or the note disappears, and the retried request can
overwrite edits that happened after it.

cartsync is a small but complete app (API, storage, browser client, UI) built so that:

* every phone keeps working offline; changes are queued locally and survive a page reload;
* concurrent `+1`s **add up**, and edits to different fields of one item both survive;
* an edit made *after seeing* another edit always wins over it, even with wrong phone clocks;
* retries are safe, and every phone converges to the same list.

## Architecture

```
 browser (TypeScript)                              server (FastAPI + SQLite)
 ┌────────────────────────────┐   POST /api/lists/{id}/sync    ┌───────────────────────────┐
 │ UI (app.ts)                │   {client, since, ops[]}       │ protocol.handle_sync      │
 │  └─ Replica (replica.ts)   │ ─────────────────────────────▶ │  validate, dedupe by id,  │
 │      ops + pending queue   │                                │  reject clock_ahead,      │
 │      HLC + clock offset    │ ◀───────────────────────────── │  append to op log (seq)   │
 │      localStorage          │   {server_time, cursor,        │ store.Store (SQLite)      │
 │  └─ core.ts: materialize() │    accepted, rejected, ops[]}  │ merge.materialize()       │
 └────────────────────────────┘                                └───────────────────────────┘
        same merge rules, checked against samples/vectors.json in both languages
```

**Operations, not states.** Every change is an immutable op with a client-generated id and a hybrid
logical clock (HLC) stamp:

| op | meaning | merge rule |
|---|---|---|
| `set name/note/checked/deleted` | set one field | last-writer-wins per (item, field), ordered by HLC, ties broken by node id |
| `add delta` | change quantity by ±n | sum of all deltas (a counter, so concurrent taps add up); shown clamped at 0 |

The list is `materialize(set of ops)`: a pure function of the *set*. Order and duplicates don't matter, so
any two replicas holding the same ops show the same list. Python (`cartsync/merge.py`) and TypeScript
(`web/src/core.ts`) implement it separately. Both are tested against every permutation of the shared
vectors in `samples/vectors.json`.

**Delete vs. concurrent edit.** `deleted` is an LWW register too, but a name, note or quantity edit stamped
after the delete brings the item back ("update wins"). Someone who tapped +1 on milk clearly still wants
milk. Ticking an item off does *not* revive it.

**Sync protocol** (`cartsync/protocol.py`). One request pushes pending ops and pulls everything after the
caller's cursor:

* Idempotent push: an op id already stored with the same body is accepted again, so retrying after a
  lost response is safe. The same id with a different body gets `id_conflict`.
* The server keeps an append-only log per list. Inserts happen in a `BEGIN IMMEDIATE` transaction under
  a lock, so seq numbers commit in order and a cursor-based reader can't skip an op
  (`test_concurrent_pushes_keep_cursor_gap_free`).
* **Clock handling.** Each response carries `server_time`. The client keeps an offset (measured at the
  midpoint of the round trip) and stamps new ops with server-aligned time. Ops stamped more than 60 s
  ahead of the server are rejected as `clock_ahead, retry=true`. The client then resets its HLC to the
  newest remote stamp and re-stamps its *pending* ops. This is safe because no other replica has seen
  them. Without this, one phone set ten minutes fast would win every conflict for ten minutes and drag
  every other phone's clock forward.
* Permanently invalid ops are dropped from the queue and shown to the user instead of being retried
  forever.

**Client** (`web/src/replica.ts`). All edits apply locally first. The op log, pending queue, cursor, HLC
state, op-id counter and clock offset are saved to `localStorage` after each change. So a reload, or
closing the tab while offline, loses nothing, and op ids are never reused. Two tabs in the same browser
share one client id. The replica re-reads storage before each change and after each network round trip,
so the tabs don't overwrite each other. The UI syncs after every change and every 3 s, and has a
"Work offline" switch for trying this out.

## Measured results

`python -m cartsync bench --seeds 20` (`cartsync/sim.py`, full output in `samples/bench_report.md`). Setup:
4 phones share one list for 20 simulated minutes. Each phone makes an action about every 20 s (add,
±1, rename, note, tick, delete) and goes offline at random (mean 90 s off, 120 s on). 10% of sync
responses are lost, so the client retries. Every strategy runs the *same* schedule from the same seed.
Strategies compared:

* **cartsync**: this design.
* **hlc_nocorr**: ablation; HLC but no server clock correction and no `clock_ahead` check.
* **wallclock**: per-field LWW by each phone's own clock; quantity stored as a plain number.
* **whole_item**: a typical REST client. It PUTs the whole item, the server keeps the last arrival,
  and lost responses are retried by re-sending the same PUTs.

The metrics are scored against ground truth that the simulator records for every user action: which
earlier actions that phone had already seen.

* **overwritten**: a field ended on a value that someone had already seen and then replaced, or the
  field's edits vanished entirely;
* **qty error**: Σ |shown − (sum of every tap)| over visible items;
* **stale wins**: of two concurrent edits to a field, the one made more than 5 s later in real time lost.

Mean per run [min–max over 20 seeds]; each run has about 266 actions and about 35 fields edited more than once.

| scenario | strategy | overwritten | qty error | stale wins / concurrent pairs | converged |
|---|---|---|---|---|---|
| synced clocks | cartsync | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| | wallclock | 0.0 [0–0] | 5.7 [0–14] | 0 / 157 | 20/20 |
| | whole_item | 13.5 [5–24] | 11.2 [4–21] | 40 / 118 | 20/20 |
| typical skew (sd 15 s) | cartsync | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| | hlc_nocorr | 0.0 [0–0] | 0.0 [0–0] | 9 / 107 | 20/20 |
| | wallclock | 0.6 [0–2] | 6.2 [1–14] | 4 / 155 | 20/20 |
| one phone 3 min behind | cartsync | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| | hlc_nocorr | 0.0 [0–0] | 0.0 [0–0] | 12 / 101 | 20/20 |
| | wallclock | 2.9 [0–6] | 8.4 [2–17] | 22 / 147 | 20/20 |
| one phone 3 min ahead | cartsync | 0.0 [0–0] | 0.0 [0–0] | 0 / 109 | 20/20 |
| | hlc_nocorr | 0.0 [0–0] | 0.0 [0–0] | 31 / 103 | 20/20 |
| | wallclock | 2.6 [0–6] | 8.8 [3–16] | 30 / 136 | 20/20 |

whole_item is unaffected by clock skew (13.5 overwritten, 11.2 qty error in every scenario). What the
numbers say:

* **whole_item** loses about 13.5 field edits and about 11 taps per 20-minute session. Sources: stale
  copies of other fields inside each PUT, last-arrival-wins after an offline stretch, and retried PUTs
  overwriting newer edits.
* **wallclock** never mixes up fields, but storing quantity as a number loses concurrent taps (about 6
  per session even with perfect clocks). With skewed clocks it also lets older edits beat newer ones it
  had already seen (2.6–2.9 per session with one phone 3 min off).
* **HLC alone** (hlc_nocorr) already gives 0 overwritten and 0 qty error: causality is kept. But a
  skewed phone still decides truly concurrent conflicts: 31 of 103 went to the edit made more than 5 s
  *earlier* when one phone ran 3 min fast. **Server clock correction** brings that to 0 of 109.
* All strategies converge; they just converge to different amounts of lost work.

Also verified in a real browser (`web/e2e/offline.cjs`, Playwright, two independent browser contexts
against a live uvicorn server). The test walks through the story from the top: both phones go offline,
both tap +1 milk, one renames eggs while the other adds a note, one adds coffee and reloads the page
offline (4 queued changes survive). After reconnecting, both phones and the server show milk ×3,
"eggs (x12)" with note "free range", and coffee.

## Setup

```bash
cd projects/2027-01-01-cartsync
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cd web && npm install && npm run build && cd ..
```

## Usage

```bash
python -m cartsync serve --port 8000 --db cartsync.db   # open http://127.0.0.1:8000, create a list, share the link
python -m cartsync materialize samples/two_phones_offline.json   # fold an op file into a list
python -m cartsync bench --seeds 20 --out samples/bench_report.md
```

Try it: open the list link in two browsers (or one normal and one private window). Press **Work offline**
in both, edit, then go back online.

API:

| method | path | body / result |
|---|---|---|
| `POST` | `/api/lists` | `{"title"}` → `{"id","title"}` |
| `GET` | `/api/lists/{id}` | title, materialised `items`, `cursor`, `op_count` |
| `POST` | `/api/lists/{id}/sync` | `{"client","since","ops"}` → `{"server_time","cursor","more","accepted","rejected","ops"}` |

### Sample input and expected output

`samples/two_phones_offline.json` holds the ops of the story above, with Ben's phone 2 minutes slow.
`samples/two_phones_offline.expected.json` is the expected list: milk ×4, "eggs (x12)" with note "free
range" and ticked, and coffee. Milk comes back after Ana deleted it. Ben had never seen the delete and
tapped +1 afterwards, so under "update wins" all four taps stay. Both the Python CLI test and the
TypeScript test check this file.

## Tests

```bash
python -m pytest -q                       # 53 tests: merge vectors in every order, HLC, validation,
                                          # protocol, SQLite vs memory backend, API, concurrency, simulator, CLI
cd web && npm test                        # 24 tests: same vectors in TypeScript, replica queue/reload/
                                          # lost response/clock-ahead re-stamp/two tabs
# end to end (needs Playwright + Chromium):
python -m cartsync serve --port 8765 --db /tmp/e2e.db &
cd web && BASE=http://127.0.0.1:8765 node e2e/offline.cjs   # if playwright is installed globally: NODE_PATH=$(npm root -g)
```

## Design decisions

* **Op log instead of state diffs.** A set of ops merges by set union. So retries, duplicates and
  reordering are harmless by construction, and the server never has to resolve a conflict. It stores,
  validates and relays.
* **Per-field registers plus a counter, not a general CRDT library.** A shopping list needs exactly
  four fields and a quantity. Writing the rules out keeps them readable, lets Python and TypeScript share
  test vectors, and makes the "update wins over delete" choice explicit.
* **HLC plus server offset, not wall clocks, not vector clocks.** The HLC keeps causality (anything
  stamped after seeing X sorts after X) with a fixed-size stamp. The server offset keeps concurrent
  conflicts close to real-time order. Vector clocks would detect concurrency exactly, but they grow with
  the number of devices, and the UI would then need a conflict picker.
* **Re-stamping pending ops is allowed; rewriting stored ops is not.** Only ops no one else has seen may
  change their stamp.
* **Server-side validation mirrors the client.** The merge function assumes valid ops, so a buggy or
  hostile client can't add a non-integer delta or an empty name.

## Limitations

* No accounts or auth: anyone with the list link can read and write it. A real deployment needs access
  control and per-client credentials (today a client could pick another's id prefix; the server only
  checks that the id matches the `client` field in the request).
* The op log grows forever; there is no compaction or snapshotting. Fine for a shopping list, not for
  years of history. A new phone downloads every op (paged, 1000 per request).
* Quantity is clamped at 0 only for display. Two concurrent −1s on qty 1 show 0, not a conflict.
* Item order is by creation stamp; there is no drag-to-reorder.
* Concurrent renames still pick one winner (last by HLC). The other rename is kept in the log but not
  shown to users.
* The simulator has zero network latency, so clock correction in it is perfect. Over a real network the
  offset is off by up to half the round trip, and "stale wins" would be small but not 0.
* If two ops with the same id but different bodies ever meet on one client, Python and TypeScript
  break the tie by comparing canonical JSON. Their string ordering differs for characters outside the
  Basic Multilingual Plane. The server rejects such duplicates, so this only matters for hand-made op files.
* Tested with Chromium only.
