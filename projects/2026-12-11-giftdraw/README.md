# giftdraw — gift-exchange draws that are fair, private and repairable

A small full-stack app for running a gift exchange (Secret Santa, Wichteln, Kris Kringle):
a **FastAPI + SQLite** backend with the draw logic, and a **TypeScript** browser UI with no framework.

## Problem

Drawing names for a gift exchange looks trivial until real constraints show up:

1. **Rules.** Couples and housemates should not draw each other; "Kenji gave to Priya last year";
   sometimes the group wants **one loop** (A→B→C→…→A) so gifts can be opened in a chain.
2. **Impossible setups.** With a household of 3 in a group of 5, no valid draw exists. Names in a hat
   just keep failing, and a typical app says "try again" without saying *why*.
3. **Fairness.** Drawing from a hat and restarting on a dead end is *not* uniform: some pairings become
   several times more likely than others (measured below).
4. **Privacy.** The organizer usually plays too, so they must not be able to see the pairs.
5. **Changes after the draw.** Someone drops out or a new colleague joins a week later. A full redraw
   reshuffles everyone, including people who have already bought gifts.

giftdraw handles each of these:

| Concern | What giftdraw does |
|---|---|
| Rules | households (both ways, case-insensitive) + one-way or two-way exclusion rules; `any` or `cycle` (one loop) mode |
| Impossible setups | bipartite matching decides feasibility exactly; when it fails, **Hall's theorem** gives a certificate naming the people involved: *"Ana, Ben and Cai (3 people) may only give to Dev and Eli (2 people)"*. In cycle mode a Held-Karp style DP proves "no single loop" for ≤ 12 people |
| Fairness | **uniform over all valid draws**: rejection sampling (exactly uniform), falling back to an **exact counting sampler** (bitmask DP, ≤ 16 people any mode / ≤ 12 cycle mode). Only large *and* very tight instances fall back to an `approximate` method, and the method is always shown |
| Privacy | everyone joins with their own link; tokens are random secrets stored only as SHA-256 hashes and kept in the URL **fragment** (never sent to the server in requests or logs); no organizer endpoint returns who gives to whom |
| Withdrawal after the draw | **minimum-change repair**: in `any` mode a min-cost assignment (SciPy `linear_sum_assignment`) where keeping a pair costs 0 and changing it costs 1, so the number of changed givers is provably minimal; in `cycle` mode a 1-change splice, else a 3-change segment move (2 changes never suffice; see `_repair_loop`) |
| Late joiner | spliced into one existing pair `a→b` as `a→new→b`: exactly one existing giver changes |

## Architecture

```
web/ (TypeScript, compiled with tsc, served by FastAPI)
  src/logic.ts   hash routing, token vault (localStorage, fail-safe), human-readable summaries
  src/api.ts     typed fetch client, ApiError
  src/app.ts     DOM rendering (textContent only, no innerHTML): create / organizer / join / my page
        │  JSON over HTTP, X-Organizer-Token / X-Participant-Token headers
        ▼
giftdraw/api.py   FastAPI routes, StoreError → JSON {error, message, detail}
giftdraw/store.py SQLite: exchanges, participants, exclusions, assignments, events
                  every write in BEGIN IMMEDIATE; tokens hashed; organizer never sees pairs
giftdraw/core.py  pure algorithms: Problem, check() + Hall certificate, exact counting,
                  samplers, hat-draw baseline, withdrawal repair, late-join splice
giftdraw/cli.py   offline check / seeded draw on a JSON file
giftdraw/bench.py measured comparison (writes the tables below)
```

### API

| Method & path | Who | Purpose |
|---|---|---|
| `POST /api/exchanges` | anyone | create; returns `exchange_id`, `join_code`, `organizer_token` (shown once) |
| `GET /api/exchanges/{id}/admin` | organizer | people, households, rules, live feasibility, event log, who has looked (never pairs) |
| `PUT /api/exchanges/{id}/mode` | organizer | `any` / `cycle` (before the draw) |
| `PUT /api/exchanges/{id}/participants/{pid}/household` | organizer | fix a household (before the draw) |
| `POST /api/exchanges/{id}/exclusions` · `DELETE …/exclusions/{g}/{r}` | organizer | rules (`both_ways` optional) |
| `POST /api/exchanges/{id}/draw` | organizer | draw once (`409` after); `422` with the Hall certificate if impossible |
| `POST /api/exchanges/{id}/participants/{pid}/withdraw` | organizer | remove; after the draw, minimum-change repair; reports how many givers changed (not who) |
| `GET /api/join/{code}` · `POST /api/join/{code}` | anyone with the link | join (also after the draw → late-join splice) |
| `GET /api/me` · `PUT /api/me/wishlist` · `DELETE /api/me` | participant | my recipient + their wishlist; my wishlist; leave (before the draw) |

## Setup

Python 3.11+ and Node 18+.

```bash
cd projects/2026-12-11-giftdraw
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
(cd web && npm install && npm run build)
python -m uvicorn giftdraw.api:create_app --factory --port 8000   # http://127.0.0.1:8000
```

The database path defaults to `giftdraw.db` in the working directory (`GIFTDRAW_DB` overrides it).

## Usage

1. Open the site, create an exchange, and keep the **organizer link** private.
2. Share the **join link**. Each person (you too) joins in their own browser and gets a personal link
   they can open on another device. Households are entered when joining.
3. On the organizer page add rules. The draw panel says live whether a draw exists and how many there are
   (or exactly who is stuck).
4. Draw. Each person reloads their page and sees only their recipient and that person's wishlist.
   The organizer sees who has looked, not the pairs.

Offline CLI on a JSON file (`samples/family.json`):

```bash
python -m giftdraw check samples/family.json            # feasibility + number of valid draws
python -m giftdraw check samples/impossible.json        # exit code 1 + Hall explanation
python -m giftdraw check samples/impossible.json --json # same report as JSON (for scripts/CI)
python -m giftdraw draw samples/family.json --seed 7    # prints every pair (local use only)
python -m giftdraw.bench                                # regenerates samples/bench_report.md (~40 s)
```

Sample inputs and expected outputs: `samples/*.json` and `samples/*.expected.txt` (checked by
`tests/test_samples.py`). For example `check_impossible.expected.txt`:

```
participants: 6  mode: any
feasible: no (hall)
Ana, Ben and Cai (3 people) may only give to Dev and Eli (2 people), so someone is left without a recipient.
```

## Tests

```bash
python -m pytest -q                  # 33 tests: algorithms, API, CLI samples, bench smoke
(cd web && npm test)                 # 12 tests: routing, token vault, summaries, API client
(cd web && node e2e/flow.cjs)        # real browser + live uvicorn (needs Playwright + Chromium)
scripts/check_all.sh                 # all of the above + a live HTTP smoke test, in one command
```

What the tests check:

* exact counts and feasibility equal **brute-force enumeration** on 500 random instances (both modes);
  every Hall certificate is a real violation (|N(S)| < |S|, N(S) exact);
* households-only groups follow the known rule (a draw and a loop exist iff no household holds more than half the people);
* rejection and exact samplers pass a **χ² goodness-of-fit test** against uniform (both modes);
  the hat-draw baseline fails it;
* withdrawal repairs change the **brute-force minimum** number of givers (any mode: always; cycle mode:
  whenever it reports `min_change`, and a redraw only happens when no 1- or 3-change repair exists);
* API: pairs never appear in the organizer response; tokens are checked (403/401); double draw → 409;
  impossible draw → 422 naming the people; 8 concurrent draws → exactly one 200; withdrawal and late join after the draw;
* e2e: 5 people in separate browser contexts join, write wishlists, the organizer draws in cycle mode; every
  page shows a valid recipient, households are respected, the result is one loop, and the organizer page contains
  no pairs or wishlists.

## Measured results

From `python -m giftdraw.bench` (seed 2026), full output in [`samples/bench_report.md`](samples/bench_report.md).

**Uniformity** (40,000 draws per method; TV = total-variation distance to the uniform distribution over all valid draws;
the reference row is a perfect uniform sampler, i.e. the noise floor at this sample size):

| instance | valid draws | method | TV | most / least frequent draw |
|---|---:|---|---:|---:|
| 4 people, no rules | 9 | reference (uniform from enumerated list) | 0.005 | 1.04 |
| | | names in a hat, restart on dead end | **0.115** | **2.89** |
| | | giftdraw rejection / exact | 0.006 / 0.007 | 1.05 / 1.05 |
| 6 people, 2 couples | 116 | reference | 0.021 | 1.37 |
| | | names in a hat | **0.160** | **7.07** |
| | | giftdraw rejection / exact | 0.021 / 0.025 | 1.40 / 1.31 |
| 7 people, household of 3 + 1 rule | 396 | reference | 0.040 | 1.68 |
| | | names in a hat | **0.134** | **3.42** |
| | | giftdraw rejection / exact | 0.038 / 0.041 | 1.81 / 1.81 |

The giftdraw samplers sit at the noise floor; the hat makes one pairing 2.9–7.1× more likely than another.

**Hat baseline on tight rules** (300 feasible 10-person instances, 60% of pairs forbidden): with a budget of 10 / 100 / 1000
restarts the hat gives up on 44.3% / 8.3% / 0.7% of instances that do have a valid draw; giftdraw failed on 0.

**Changes after the draw** (200 random groups per row; households of 1–4 plus n/4 rules; "changed" counts existing givers whose recipient changed):

| mode | group size | event | giftdraw mean / max | full redraw mean |
|---|---|---|---:|---:|
| any | 8–15 | withdrawal | 1.34 / 2 | 9.37 |
| any | 30–60 | withdrawal | 1.11 / 2 | 43.15 |
| cycle | 8–15 | withdrawal | 1.48 / 3 | 9.69 |
| cycle | 30–60 | withdrawal | 1.04 / 3 | 42.34 |
| any / cycle | 8–60 | late join | 1.00 / 1 | 9.4–43.3 |

All 1,600 repairs in these rows were `min_change` or `splice`; none needed a redraw. (In an earlier version that
redrew whenever the 1-change splice was forbidden, 49 of 200 small cycle-mode withdrawals needed a full redraw; the
3-change segment move removed those.)

**Draw time** (median of 25, this container): 200 people, either mode, 23–32 ms. 16 people in `any` mode take
~45 ms (16 in `cycle` mode: 0.2 ms) because the feasibility check also counts all valid draws exactly (the number shown on the organizer page).

## Design decisions

* **Feasibility is decided, not guessed.** Matching gives a yes/no answer, and the Hall certificate turns a failure
  into a sentence the organizer can act on ("move Cai out of flat 3"). The UI disables the draw button and shows it live.
* **Uniform sampling by rejection first.** For typical groups a random permutation is valid often enough that
  rejection is fast and *exactly* uniform. The exact DP only runs when rejection keeps failing, which is when it is needed.
* **Big-integer weighted choice** in the exact samplers (`randrange` over exact counts, no floats), so very large counts carry no rounding bias.
* **Minimum-change repair instead of redraw.** People may already have bought gifts. Integer costs (0 keep / 1 change)
  plus random tie-break noise whose total is < 1 keep the optimum minimal while choosing randomly among minimal repairs.
* **Organizers cannot see pairs, but see progress.** The admin view shows who has opened their page and an event log
  with counts ("1 person's recipient changed") but never names.
* **Self-join instead of organizer-issued links.** If the organizer generated everyone's links they could open them.
* **Secrets in the URL fragment.** `#/me/<id>/<token>` is never sent to the server in requests or `Referer` (plus `referrer: no-referrer`).
* **Single SQLite connection + `BEGIN IMMEDIATE`.** Draw, join and withdraw are read-modify-write; serialising them makes
  double draws impossible (tested with 8 concurrent requests).

## Limitations

* The server operator can read the pairs in the database; this is privacy from the organizer and other participants,
  not end-to-end encryption.
* Anyone with the join link can join, under any name. There are no accounts, email invites or rate limits.
* Repairs and late-join splices are minimal-change but **not uniform**: the repaired draw is not a fresh uniform sample.
  A redraw is the only way to get that back, at the cost of changing almost everyone.
* In `cycle` mode the repair is minimal only when it reports `min_change` (1 or 3 changes). If neither exists it redraws the
  whole loop; a 4+-change repair might exist but is not searched for.
* For > 16 people (any) or > 12 (cycle), if 20,000 rejection tries fail the draw is `approximate` (randomised matching /
  randomised DFS), and for > 12 people cycle-mode infeasibility is "not found within budget", not proved.
* Participants are capped at 200 per exchange. The UI is English only and has no notifications (people reload their page).
