# rentfair: envy-free rent splitting for shared homes

Housemates moving into a place with unequal rooms usually split the rent evenly, or haggle, or price rooms by
square metre. Someone ends up feeling they overpay. rentfair is a small full-stack app for this problem. Each
housemate privately says what every room is worth to them, with their numbers adding up to the rent. The app then
assigns rooms and sets prices so that **nobody would rather have someone else's room at its price** (envy-free).
Among all envy-free splits, it picks the one that makes **the worst-off housemate as well off as possible**
(maximin). By default **no room gets a negative price**.

- **Backend:** FastAPI + SQLite. The solver uses exact `Fraction` arithmetic and is pure Python.
- **Frontend:** TypeScript (no framework) served by the backend: create a household, share one link per
  housemate, bid privately, compute, and get a per-person "why you shouldn't want to swap" table.
- **CLI + benchmark:** solve a JSON household, or compare against equal split, mean-bid pricing and an arbitrary
  envy-free solution on synthetic households.

## How it works

```
 browser (TS)                         FastAPI                         SQLite
 ┌──────────────┐  POST /api/households ┌───────────┐  hashed tokens ┌────────────┐
 │ create form  │──────────────────────▶│           │───────────────▶│ households │
 │ member page  │  PUT  …/bids (Bearer) │  store.py │ BEGIN IMMEDIATE│ rooms      │
 │ organizer    │  POST …/solve         │           │◀──────────────▶│ members    │
 └──────────────┘  GET  …  (role view)  └─────┬─────┘                │ (bids json)│
                                              │ core.solve           └────────────┘
                                              ▼
           1 Hungarian: welfare-max assignment   2 envy constraints as a difference graph
           3 longest paths L → maximin t*        4 non-negative prices: lattice clip [t+L, U]
           5 exact prices → whole cents (floor/ceil search that keeps the total and minimises envy)
```

**Model.** Utilities are quasi-linear: housemate *i* values room *j* at `V[i][j]` cents, and each row sums to the
rent *R*. Getting room *j* at price *p_j* gives utility `V[i][j] − p_j`.

**Algorithm** (`rentfair/core.py`):
1. **Assignment.** Maximise total stated value with the Hungarian algorithm (O(n³)). Every envy-free
   allocation uses a welfare-maximising assignment. All such assignments support the same envy-free prices, and
   each person's maximin utility is the same whichever optimal assignment is chosen (tested over 100+ tie cases).
2. **Constraints.** "*i* does not envy *k*" is the difference constraint `u_i ≥ u_k + (V[i][room_k] − V[k][room_k])`.
   Because the assignment maximises welfare, this graph has no positive cycle.
3. **Maximin.** Let *L* be the longest-path distances from a virtual source. The smallest envy-free vector with
   `min u ≥ t` is `t + L`. Utilities must sum to `welfare − R`, so `t* = (welfare − R − ΣL)/n`, and the maximin
   vector `t* + L` is unique.
4. **Non-negative prices.** `p ≥ 0` means `u_i ≤ V[i][room_i]`. The envy-free set is a lattice (closed under
   componentwise min and max), so all feasible vectors lie between `t + L` and *U*. *U* is the largest envy-free
   vector under the caps, computed with all-pairs longest paths. The best *t* is
   `min(t*, minᵢ(Uᵢ − Lᵢ))`. The returned vector is `min(U, λ + L)`, with λ solved exactly on the piecewise-linear
   sum. If `ΣU < welfare − R`, no envy-free split with non-negative prices exists. The app then allows negative
   prices and says so.
5. **Rounding.** Exact prices are rounded to cents by trying the floor/ceiling combinations that keep the total.
   It picks the combination with the lowest maximum envy, then the fewest envious pairs, then the highest minimum
   utility. Rounding moves each price by less than 1¢, so envy after rounding is at most 1¢.

**Privacy.** Bids are visible only to the housemate who wrote them, plus the solver. The organizer and the other
housemates see who has submitted, the assignment and the prices. Utilities are not shown in the shared result
because they would reveal a housemate's bid for their own room. Each housemate's explanation table contains only
their own values. Tokens are random and stored as SHA-256 hashes. Links carry the token in the URL fragment, which
is never sent in a request line, and the page sets `Referrer-Policy: no-referrer`.

**Concurrency.** Bid submission, solving and reopening each run inside one `BEGIN IMMEDIATE` transaction, so a bid
can never land after the household is locked. A thread-race test checks that every accepted bid is the one the
stored split was computed from.

## Setup

```bash
cd projects/2026-12-18-rentfair
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # optional: pip install scipy (enables the LP cross-check test)
cd web && npm install && npm run build && cd ..
```

## Usage

```bash
python -m rentfair serve --port 8000              # open http://127.0.0.1:8000
python -m rentfair solve samples/flat3.json       # CLI on a JSON household
python -m rentfair bench --households 2000 --seed 0
```

Example (`samples/flat3.json` → `samples/flat3.expected.txt`):

```
housemate    room              price     surplus
Ana          Big room       1,300.00      200.00
Bo           Middle room      900.00      200.00
Cy           Small room       800.00      200.00

total 3,000.00; max envy 0 cent(s)
equal split would leave max envy 100.00
```

API (all household routes take `Authorization: Bearer <token>`):

| method | path | who | notes |
|---|---|---|---|
| POST | `/api/households` | anyone | `{name, rent_cents, currency, rooms[], members[]}` → id, organizer token, one token per housemate (shown once) |
| GET | `/api/households/{id}` | organizer / housemate | role-specific view; unknown id and bad token both return 404 |
| PUT | `/api/households/{id}/bids` | housemate | `{bids_cents: [...]}`, whole cents, ≥ 0, sum = rent; 409 once solved |
| POST | `/api/households/{id}/solve` | organizer | 409 listing who hasn't bid yet; locks bids |
| POST | `/api/households/{id}/reopen` | organizer | clears the result, unlocks bids |

### Samples

| file | what it shows |
|---|---|
| `samples/flat3.json` | 3 rooms; equal split leaves $100 of envy |
| `samples/house4.json` | 4 rooms; equal split leaves $675 of envy, mean-bid pricing $6.25 |
| `samples/lopsided5.json` | a household found by the benchmark where **no** envy-free split with non-negative prices exists (confirmed by an LP); falls back with a warning |
| `samples/bad_sum.json` | invalid bids → exit code 2 with a clear message |
| `samples/*.expected.txt` | exact CLI output, checked by `tests/test_samples.py` |
| `samples/bench_report.md` | full benchmark output (seed 0) |

## Tests

```bash
python -m pytest                                 # 39 tests
cd web && npm test                               # 7 TypeScript unit tests (node --test)
# end-to-end (Playwright, 4 browser contexts): start a server on :8765, then
node web/e2e/flow.cjs http://127.0.0.1:8765
```

What the tests check:
- **Hungarian algorithm** matches brute-force permutations on 400 random instances.
- **Maximin optimum**, in both modes, equals an exhaustive integer search over all envy-free price vectors.
  Instances are scaled by *n* so the optimum is integral (more than 100 instances per mode).
- **LP cross-check:** the optimum matches scipy/HiGHS `linprog` on 300 benchmark households in each mode, including which ones
  are infeasible under non-negative prices. Skipped if scipy is not installed.
- **Exact solutions** are envy-free and sum to the rent. Rounded prices sum to the rent with at most 1¢ of envy
  (1,500 random households).
- **Non-negative mode** never lowers the minimum utility unless that is needed.
- **Maximin beats every favoured vertex**, i.e. an envy-free solution that maximises one person's utility.
- **Ties:** with tied welfare, each person's utility does not depend on which optimal assignment is used.
- **Two-person closed form:** the contested room costs the average of the two bids.
- **Validation** of bid shape, sign and sum.
- **API:** the full flow, role checks, privacy (the organizer never sees bids; the result has no utilities),
  tokens stored only as hashes, 409/422 paths, and a bid-vs-solve thread race.
- **CLI output** matches the expected sample files.
- **Benchmark** invariants and determinism.

## Measured results

`python -m rentfair bench --households 2000 --seed 0`: synthetic households where rooms share a common quality,
each person adds individual taste, and 15% of people bid an equal split. All rules use the same
welfare-maximising assignment, so only the prices differ. "Min utility" is the worst-off person's surplus.

| n | rule | households with envy > 1¢ | mean max envy | mean min utility | households with a negative price |
|---|---|---:|---:|---:|---:|
| 3 | equal split | 69.6% | $494.76 | −$126.79 | 0 |
| 3 | mean-bid pricing | 47.2% | $70.92 | $146.10 | 0 |
| 3 | EF, favours first person | 0.0% | $0.00 | $110.55 | 57 |
| 3 | maximin, negatives allowed | 0.0% | $0.00 | $321.58 | 27 |
| 3 | **maximin (rentfair)** | 0.0% | $0.00 | $319.69 | 0 |
| 6 | equal split | 95.5% | $1,047.15 | −$148.78 | 0 |
| 6 | mean-bid pricing | 95.3% | $379.89 | $136.48 | 0 |
| 6 | EF, favours first person | 0.0% | $0.00 | $331.95 | 219 |
| 6 | maximin, negatives allowed | 0.0% | $0.00 | $550.71 | 217 |
| 6 | **maximin (rentfair)** | 0.0% | $0.00 | $525.23 | 1 |

- Rounding to cents left zero envy in 99.0–99.6% of households. In the rest, envy was exactly 1¢.
- Without the non-negative constraint, 1.4% (n=3) to 10.9% (n=6) of households would get a room with a negative
  price. Removing them costs the worst-off person $1.89 to $25.48 on average.
- In 3 of the 8,000 households (1 at n=6, 2 at n=5), no non-negative envy-free split existed. The LP confirmed all
  three.
- Solve time is 0.12 ms median and 0.38 ms p99 per household in pure Python.
- The Playwright e2e run created a household in the UI, bid from 3 separate browser contexts (one using "Scale to
  rent"), solved as organizer, and checked the prices and Bo's explanation table.

These numbers depend on the synthetic bid model; they show the size of the effect, not a field study.

## Design decisions

- **Exact rationals, then cents.** Envy-freeness is a set of tight inequalities, and floating-point LP output can
  break them by a fraction of a cent. Solving exactly and then searching floor/ceiling roundings gives a provable
  ≤1¢ bound and 0¢ in about 99% of cases.
- **A combinatorial solver instead of an LP library.** The difference-constraint structure gives a closed form for
  maximin, so the app needs no scipy. The LP is used only as an independent check in tests.
- **Non-negative prices by default.** Paying someone to live in the box room is legal but rarely what housemates
  expect. When it is unavoidable, the app says so instead of failing.
- **Sealed bids and a minimal shared result.** Bids would let people game each other, and utilities leak bids, so
  only the assignment and prices are shared.
- **Organizer and housemate tokens are separate.** The organizer can lock and reopen but cannot read bids. If the
  organizer is also a housemate, they use both links.

## Limitations

- **Strategy-proofness.** Like every envy-free rule, maximin is not strategy-proof. A housemate who can predict
  the others' bids can sometimes gain by misreporting. Sealed bids reduce this but do not remove it.
- **Model.** The quasi-linear model assumes money and room preferences trade off linearly. It ignores budgets
  ("I can't pay more than $900"), couples sharing a room, and rooms with different numbers of occupants.
- **Size.** At most 10 rooms, because the rounding search is combinatorial in the number of fractional prices.
  Households are small, so this is not a practical limit.
- **No accounts or email.** Links are bearer tokens and are shown once; losing the organizer link means
  recreating the household. There is no rate limiting.
- **Synthetic benchmark.** The benchmark uses a synthetic bid model; real bid distributions may differ.
