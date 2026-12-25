# chorewheel: fair household chores, with a minutes ledger

**Full stack (FastAPI, SQLite, TypeScript), 2026-12-25.**

## Problem

Shared homes usually split chores with a paper wheel or "take turns". Both break down the same ways:

* **Chores are not equal.** A 60-minute grocery run and a 5-minute plant watering count as one "turn" each.
* **Time away.** When someone is away for a week, either the others cover with no payback, or the person comes back to a pile of debt.
* **Constraints.** A teenager may not cook. A part-time housemate should do about half as much.
* **Swaps.** "Can you take my dishes on Saturday?" is easy to agree and hard to pay back, so the next swap gets awkward.

chorewheel keeps a **ledger in minutes**. It makes a 14-day plan that pays existing debt back first, and it re-plans whenever something changes.

## Fairness model (the ledger)

Each completed chore of `w` minutes:

* **creates an obligation of `w`**, split among the people who could have done it *that day*: members who had joined and not yet left, were not away and are not excluded from that chore. The split follows each person's `share` (1 = full, 0.5 = half).
* **credits `w`** to whoever actually did it.

`balance = credit − obligation`. Balances always sum to zero. Positive means "has done more than their share". Days away, chores someone is excluded from, days before someone joined and days after they left never create debt. Skipped chores have no effect.

## How plans are made

The balanced planner walks the next 14 days of occurrences in date order, longest chore first within each day. It gives each one to the eligible person whose **projected balance after taking it** would be lowest, then updates the projection.

* **Pinned** assignments (accepted swaps) are respected and simply enter the projection. A swap is therefore **paid back automatically** by later plans, with no bookkeeping.
* **Stickiness** (default 15 min): the previously planned person keeps a chore unless someone else is more than 15 minutes fairer. Without it, every small change reshuffles the week.
* Pins that become impossible (the person adds a trip) are dropped, with a note.

On 300 random households (2–6 members, mixed shares, trips, random exclusions, 90 days), every balance stayed within one largest-chore length of zero at all times. This is an **empirical** property, checked in the tests on 150 fixed random houses with and without exclusions. It is not a proof.

## Architecture

```
chorewheel/core.py   pure logic: ledger, eligibility, balanced planner, round-robin and wheel baselines
chorewheel/store.py  SQLite schema; every write runs in one BEGIN IMMEDIATE transaction
chorewheel/api.py    FastAPI: /api/state plus members, chores, trips, done/skip/undo and swaps; serves the UI
chorewheel/bench.py  day-by-day household simulation comparing planners
chorewheel/cli.py    plan | seed | bench | serve
web/src/logic.ts     pure view logic (balances, grouping, labels, swap candidates), unit-tested
web/src/api.ts       typed fetch client (injectable fetch, error mapping), unit-tested
web/src/app.ts       DOM rendering; all text via textContent, never innerHTML
web/e2e/flow.cjs     Playwright run against the real server with a pinned clock
```

Tables: `members` (share, joined, left_on), `chores`, `chore_exclusions`, `aways`, `records` (settled occurrences: done/skipped), `pins`, `swaps`, `plan_cache`. Only settled history and pins are facts. The plan is derived; `plan_cache` holds the last published plan so stickiness and "changed" badges work, and so a past day's planned assignee is known when it gets settled.

## Setup

```bash
cd projects/2026-12-25-chorewheel
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cd web && npm install && npm run build && cd ..
```

## Usage

```bash
# plan from a JSON house file (members, chores, trips, history, pins)
python -m chorewheel plan samples/house.json --today 2026-12-25 --days 7
python -m chorewheel plan samples/house.json --today 2026-12-25 --planner round_robin

# web app
python -m chorewheel seed samples/house.json --db house.db
python -m chorewheel serve --db house.db --today 2026-12-25   # omit --today to use the real date
# open http://127.0.0.1:8000

# benchmark
python -m chorewheel bench --seeds 1-5 --weeks 26 --out samples/bench_report.md
```

In the UI you can mark today's chores done (or done by someone else, or skipped) and undo them. You can settle the last 7 days, hand an upcoming chore to someone (they accept, which pins it), add trips, people and chores, and mark people inactive.

### Sample input and expected output

`samples/house.json` describes four people (Eli has share 0.5 and is excluded from cooking and groceries), six chores, one week of lopsided history (Ana cooked every night), two trips and one pinned swap. The expected plans are in `samples/plan_2026-12-25.expected.txt` (balanced) and `samples/plan_2026-12-25_round_robin.expected.txt`. Balances before → after the 7-day plan:

| member | now | balanced plan | round robin |
|---|---:|---:|---:|
| Ana | +166.4 | −2.3 | +237.7 |
| Ben | −97.1 | −5.8 | −120.8 |
| Chi | −118.6 | +4.2 | −160.8 |
| Eli | +49.4 | +3.9 | +43.9 |

## Measured results

`samples/bench_report.md` (5 seeds, 26 weeks, 5 members including one half-share teenager excluded from two chores, 9 chores, 2 trips per person announced 0–10 days ahead, 10% daily chance of a swap, 5% chance a chore is covered by someone else):

| planner | final max abs balance (min) | worst seed | mean max abs balance over time | load spread | churn |
|---|---:|---:|---:|---:|---:|
| paper wheel | 1110.5 | 1208.2 | 540.6 | 1.594 | 0.7% |
| round robin | 808.4 | 941.8 | 394.8 | 1.100 | 3.1% |
| balanced | 12.0 | 21.7 | 19.5 | 1.035 | 9.6% |
| balanced + 15 min stickiness (app default) | 14.6 | 20.2 | 21.6 | 1.037 | 3.6% |
| balanced + 30 min stickiness | 23.2 | 38.2 | 24.9 | 1.037 | 2.1% |

* The balance columns use the ledger, which is what the balanced planner optimizes, so they favour it by construction. **Load spread** is an independent check that does not use the ledger: max/min of minutes done per day at home, among the 4 unrestricted full-share members. Balanced gives 1.035 vs 1.100 for round robin and 1.594 for the wheel.
* Round robin looks even per chore but ignores chore length, shares and who covered whom. After 26 weeks someone is 13–16 hours off.
* Stickiness trades fairness for stability. At 15 min, churn (share of next-week assignments that changed overnight) drops from 9.6% to 3.6%, while the worst balance stays within a chore length.

## Tests

```bash
python -m pytest                       # 37 tests: ledger, planner, baselines, API flows, samples, benchmark
cd web && npm test                     # 12 tests: view logic and API client
npm run build && npm run e2e           # Playwright: seeded server, done/undo, swap, trip, validation, XSS
```

## Design decisions

* **Minutes, not turns.** That is the only way a 5-minute and a 60-minute chore can be compared. Durations are household estimates; precision is not the point, consistency is.
* **Obligation only for people who could do the chore that day.** This makes trips, exclusions and joining or leaving fair without special cases. The cost: with heavy exclusions, the people who can do the excluded chores carry more total minutes. Those minutes are owed among themselves, and the UI shows the shares.
* **Plan derived, history stored.** Re-planning is cheap (a greedy pass), so it re-plans on every read. Swaps become pins instead of IOUs.
* **Leaving keeps history.** Marking someone inactive sets `left_on = today`: what they owed before stays on the books, and nothing accrues afterwards. A new member's `joined` date stops them inheriting debt from before they arrived (a bug found in the first e2e screenshot, now covered by tests).
* **Atomic writes.** Settling, swapping and accepting re-check eligibility and the planned assignee inside `BEGIN IMMEDIATE`. Accepting a swap whose chore was reassigned meanwhile returns 409.

## Limitations

* One household per database. There are no accounts or authentication: anyone with the URL can act as anyone. This is meant for a trusted home network.
* `GET /api/state` writes the plan cache (it publishes the plan it shows). That is fine for one household, but not a pure GET.
* Greedy planning is not optimal: it never looks ahead to see that someone will be away next week. The within-one-chore bound above is empirical.
* Chores have a fixed day period only. There are no "any day this week" chores, time-of-day slots or skill levels.
* Retroactively adding a trip changes past obligations (history is evaluated with today's knowledge). That is intended, but it can surprise people.
* The benchmark household and its behaviour are synthetic; real households lie about minutes.
