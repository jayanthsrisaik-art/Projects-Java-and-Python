# payoutrec: reconcile orders, processor payouts and bank deposits

## Problem

An online shop takes card payments through a processor (Stripe-like). Money moves in three
hops, and each hop has its own system and its own IDs:

```
shop orders ──(charge reference)──▶ processor charges/refunds/disputes ──(payout_id)──▶ daily payouts ──(bank description?)──▶ bank credits
```

At month end, finance has to show that every order was charged once and for the right amount,
that every payout matches the activity the processor exported, and that every payout reached the
bank. It also has to explain the gap between "gross sales" and "cash in the bank".

A spreadsheet reconciliation (VLOOKUP on IDs, then same-day same-amount matching) breaks on
ordinary data:

- charge references come in different formats (`ORD-000123`, `ord000123`, `000123`, `#123`) or are missing;
- a customer is charged twice, or the capture is partial;
- the bank posts a payout 0–3 business days late (weekends, bank holidays), with the payout ID
  present, truncated by the bank (`STRIPE TRNSFR po_AbCdE`), or missing;
- the bank combines two payouts into one credit;
- the bank credit is short by a receiving fee;
- other payers send credits of exactly the same amount (`ACH CREDIT INSURANCE CLAIM`);
- a payout's amount includes an adjustment that is missing from the transaction export;
- a payout never arrives, and a processor credit arrives that matches no payout.

`payoutrec` loads the four exports into SQLite and links them with a fixed set of rules. When a
rule can't settle a case, it raises an **exception with a reason** and leaves the case
unmatched. It also builds a **cash waterfall** whose identity checks must hold to the cent.

## Architecture

```
CSV exports ──▶ load.py ──▶ SQLite staging (orders, txns, payouts, bank, rejects)
                               │
                               ▼
                      match.py  reconcile()
   ┌──────────────────────────┼─────────────────────────────┐
   │ A. orders ↔ charges       │ B. payout integrity          │ C. payouts ↔ bank credits
   │  1 normalised reference   │  payout.amount vs            │  1 full payout id in description
   │  2 customer + ≤15 min     │  Σ net of exported txns      │    (authoritative; amount checked)
   │    (unlinked orders first,│                              │  2 exact amount in a 0..3 business-
   │     then same-amount =    │                              │    day window, truncated-id hints,
   │     repeat charge)        │                              │    solved as min-cost assignment
   │  earliest charge = primary│                              │    per component; ties → exception
   │                           │                              │  3 one credit = 2..3 payouts
   │                           │                              │    (unique exact subset sum)
   │                           │                              │  4 leftovers → missing / in transit
   │                           │                              │    / unexplained credit
   └──────────────────────────┴─────────────────────────────┘
                               │
                               ▼
        report.py: order_links, deposit_links, exceptions, payout_status tables,
                   summary.json (incl. waterfall + identity checks), exceptions.csv
```

| module | role |
|---|---|
| `bizdays.py` | business-day add/diff with weekends and bank holidays |
| `load.py` | validated CSV → SQLite. A malformed row goes to `rejects` with its file and line number, and every load is a full rebuild |
| `match.py` | the reconciliation rules above |
| `report.py` | persists results, waterfall SQL and identity checks |
| `baseline.py` | spreadsheet-style baseline (exact lookups, same-day exact-amount) |
| `generate.py` | synthetic data with ground truth (`truth.json`) and two profiles |
| `evaluate.py` | scores matcher and baseline against the ground truth |

Exception types: `order_without_charge`, `charge_without_order`, `duplicate_charge`,
`amount_mismatch`, `ambiguous_charge`, `payout_total_mismatch`, `deposit_amount_mismatch`,
`duplicate_deposit`, `ambiguous_match`, `ambiguous_batch`, `payout_not_deposited`,
`unexplained_deposit`.

## Setup

Python 3.10+; the runtime uses only the standard library. Tests need pytest.

```bash
cd projects/2026-12-03-payoutrec
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

## Usage

```bash
# reconcile the committed sample (stress profile, seed 5)
python -m payoutrec run --data samples/input --out out/ --db out/rec.db
#   orders linked: 145  payouts: {'deposited': 27, 'in_transit': 1, 'missing': 1}
#   exceptions: {'amount_mismatch': 1, 'charge_without_order': 2, 'deposit_amount_mismatch': 2, ...}
#   waterfall checks: {'activity_components': True, 'activity_split': True, ...}

# CI gate: exit 2 if any exception, 3 if a waterfall identity fails
python -m payoutrec run --data samples/input --out out/ --fail-on-exceptions

# make new data (profiles: standard, stress)
python -m payoutrec generate --profile standard --seed 42 --out data/

# score matcher vs baseline on 10 seeds per profile, writes results/<profile>/eval.{json,md}
python -m payoutrec evaluate

python -m pytest -q tests
```

Input files (all amounts are integer cents):

| file | columns |
|---|---|
| `orders.csv` | order_id, customer_email, amount_cents, created_at |
| `processor_txns.csv` | txn_id, type (charge/refund/dispute/adjustment), reference, customer_email, amount_cents, fee_cents, net_cents, created_at, available_on, payout_id |
| `payouts.csv` | payout_id, amount_cents, created_on, arrival_date |
| `bank_statement.csv` | line_id, posted_on, amount_cents, description |
| `config.json` | as_of, processor_pattern (regex for processor credits), max_posting_lag_bdays, fallback_window_minutes |

`samples/expected/` holds the outputs for `samples/input/`: `summary.json`, `exceptions.csv` and
`deposit_links.csv`. A test checks that a fresh run reproduces them byte for byte, and that the
exceptions equal the generator's `truth.json`.

## Results (measured)

`python -m payoutrec evaluate`, seeds 101–110 per profile; full tables are in `results/`.
Scoring compares (type, key) exception pairs and (payout, bank line) / (order, charge) links
against the generator's ground truth.

**standard** profile: 45 days, ~30 orders/day, 250 customers, mostly distinct amounts.

| metric | payoutrec P / R | baseline P / R |
|---|---|---|
| order ↔ charge links | 1.000 / 1.000 (13,494) | 1.000 / 0.596 |
| payout ↔ bank links | 1.000 / 1.000 (270) | 1.000 / 0.704 |
| exceptions | 1.000 / 1.000 (339) | 0.022 / 0.752 (11,066 false) |

**stress** profile: a tiny shop, 4 fixed prices, 12 repeat customers, 30% of charge references
missing, 80% of bank credits without a full payout ID, 15% batching, 30% of credits one
business day late and 5% four business days late (outside the 3-day window).

| metric | payoutrec P / R | baseline P / R |
|---|---|---|
| order ↔ charge links | 1.000 / 1.000 (1,555) | 0.996 / 0.426 |
| payout ↔ bank links | 1.000 / 0.977 (256 of 262) | 1.000 / 0.454 |
| exceptions | 0.881 / 1.000 (12 false) | 0.037 / 0.865 |

Per-type results for the baseline: it finds 0 of 50 duplicate charges and 0 of 11 short
deposits (standard profile). Because it doesn't normalise references, it raises 5,456 false
`order_without_charge` and 5,472 false `charge_without_order` exceptions.

All 12 false exceptions under stress come from one cause. The stress profile contains 10 credits
posted 4 business days late. 4 of them carried the full payout ID and were matched by reference.
The other 6 fell outside the window, so each one became a `payout_not_deposited` plus an
`unexplained_deposit` (6 × 2 = 12 false exceptions, 6 missed links). The matcher made
**0 wrong links** in either profile.

**Caveat on these numbers.** I wrote the generator and the matcher together, so a perfect score
on the standard profile shows that the rules cover the problems I injected. It does not show
accuracy on real bank data. The stress profile exists to show at least one real failure mode;
see Limitations.

## Design decisions

- **Exceptions over guesses.** If two equally good assignments exist, both payouts become
  `ambiguous_match` and both credits stay unused. Being wrong costs more than an open item: a
  wrong link hides a missing payout until the next audit.
- **The reference is authoritative, the amount is checked after.** A full payout ID in the
  description links the credit even outside the date window. If the amounts differ, the link is
  kept and a `deposit_amount_mismatch` exception is raised (typically a bank fee). Matching
  on amount first would miss every short credit.
- **Assignment, not first-come.** Same-amount candidates form small components (payouts linked
  by shared candidate credits). The matcher enumerates every maximum-cardinality, minimum-cost
  matching in each component and accepts only the links that appear in all of them. Cost is
  business-day lag, plus a penalty when there is no partial-ID hint. A truncated ID that
  contradicts a payout removes that edge.
- **Batching is a unique exact subset sum** of 2–3 unmatched payouts whose window contains the
  credit's posting date. It runs only after single matches, so a single payout is always preferred.
- **Missing vs in transit depends on `as_of`.** A payout counts as missing only once
  `arrival + max lag` business days have passed.
- **Integer cents everywhere.** The waterfall checks are exact equalities:
  `gross + refunds + disputes + fees = net activity`,
  `net in payouts + unpaid balance = net activity`,
  `net in payouts + unexplained adjustments = paid out`, and
  `deposited + in transit + missing/ambiguous = paid out`.
  A CLI exit code reports a failed identity.
- **Stdlib + SQLite.** The data is a few thousand rows a month. Results are stored as tables so
  that other SQL tools can join to them.

## Limitations

- One currency, one processor account, one bank account. There are no FX payouts, no
  multi-account routing and no payout reversals or failed payouts.
- The posting window is a fixed setting (3 business days). A credit posted later and without
  its payout ID produces two exceptions instead of a link (measured above). A second pass with
  a wider window that only links unique candidates would fix it but isn't implemented.
- The holiday calendar is a hard-coded US 2026 list.
- Fallback order matching uses customer email + a 15-minute window. Guest checkouts with
  different emails at the processor would land in `charge_without_order`.
- The component search is exhaustive. Components larger than 12 payouts are reported as
  ambiguous instead of being solved. This never triggered in the synthetic runs, but a business
  with many identical payout amounts would hit it.
- Refund and dispute references to charges are loaded but not cross-checked against the order
  side, for example to catch a refund larger than its charge.
- The data is synthetic; the numbers above measure only the generator's problem mix.
