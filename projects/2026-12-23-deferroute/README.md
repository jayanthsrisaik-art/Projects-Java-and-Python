# deferroute: ticket routing that knows when to hand off to a person

A support-ticket router that sends a ticket to a queue (billing, technical,
account, shipping, returns) **only when it can back a stated misroute rate**,
and sends everything else to a person. The operator picks the target, e.g.
"at most 5% of auto-routed tickets end up in the wrong queue, with 90%
confidence". The router then chooses its confidence threshold from held-out
calibration data with a finite-sample statistical test, not by eyeballing a curve.

The project is about the decision, not the classifier. A TF-IDF + logistic
regression model is already decent (0.879 accuracy). The hard question is
*which* tickets to trust it with. The obvious fix, "pick the threshold where
calibration error is 5%", overshoots the target in 35.5% of repeated trials
(measured below).

## Problem

- Misroutes are expensive: a billing dispute sitting in the technical queue
  waits for hours, and then gets handed off again.
- Manual triage is also expensive, so "route nothing" isn't the answer either.
- Teams usually start with keyword rules. These defer when they are unsure, but
  their coverage and error rate are whatever the keyword list happens to give.
- A naive threshold tuned on a calibration set fits that set's noise. With
  ~1,000 calibration tickets and a 5% target, that noise is about the same
  size as the target.

## Architecture

```
synthetic generator ──► tickets (threads: opener + follow-ups, 3% noisy labels)
        │
        ▼ chronological split by thread opening time (whole threads move together)
  train (60%) ──────────► TF-IDF word 1-2 + char 3-5 grams ─► logistic regression
  calibration (20%) ────► openers only ─► confidence = max class probability
        │                                   │
        │                ┌──────────────────┴─────────────────────┐
        │                ▼                                        ▼
        │   naive: lowest tau with cal risk <= alpha   LTT: fixed-sequence binomial tests
        │                                              over label-free quantile thresholds
        ▼
  test (20%) openers ─► accuracy, macro-F1, AURC, coverage, misroute rate
  fresh sample ───────► "true" risk of each chosen threshold; guarantee check over 200 re-splits
```

| module | role |
|---|---|
| `deferroute/data.py` | deterministic ticket generator (templates, slots, typos, vague tickets, second intents, follow-ups, label noise, vocabulary that changes over time), JSONL I/O, chronological thread split, leaky random split for the ablation |
| `deferroute/rules.py` | keyword-rule baseline (routes only when exactly one queue's keywords match) |
| `deferroute/model.py` | sklearn pipeline and `Router` (threshold + route/save/load) |
| `deferroute/selective.py` | risk-coverage curve, AURC, Clopper-Pearson bound, exact binomial p-value, LTT and naive threshold selection |
| `deferroute/experiment.py` | full evaluation: baselines, fresh-sample truth, guarantee check, leakage ablation, markdown report |
| `deferroute/cli.py` | `generate`, `train`, `evaluate`, `route` |

### How the threshold is chosen (Learn-then-Test)

For a threshold `tau`, the *selective risk* `R(tau)` is the misroute rate among
tickets with confidence ≥ `tau`. Candidate thresholds are the calibration-score
quantiles that admit 30%, 31%, …, 100% coverage. These depend only on scores,
never labels. Starting from the most conservative candidate, each one is tested
with an exact binomial test of `H0: R(tau) ≥ alpha`. The scan stops at the first
candidate it cannot reject and keeps the last one that passed. This
*fixed-sequence* procedure keeps the probability that any accepted threshold has
true risk above `alpha` at or below `delta`, with no Bonferroni penalty. If even
30% coverage can't be certified, the router auto-routes nothing.

## Setup

```bash
cd projects/2026-12-23-deferroute
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Tested with Python 3.13, numpy 2.2.6, scipy 1.15.3 and scikit-learn 1.6.1. No
network access or paid services are needed, and all data is synthetic.

## Usage

```bash
# Full measured evaluation (about 20 s): writes the report shown below
python -m deferroute evaluate --md reports/report.md --json reports/report.json

# Train on synthetic data (or --data your.jsonl with text,label,thread_id,created_at,id)
python -m deferroute train --model artifacts/router.pkl --alpha 0.05 --delta 0.1

# Route new tickets
python -m deferroute route --model artifacts/router.pkl --input samples/tickets.jsonl

# Write the synthetic dataset to a file
python -m deferroute generate --out artifacts/tickets.jsonl

# Tests (about 15 s)
python -m pytest -q
```

Training ids must end in `-0` for a thread's opening ticket (the generator's
convention). Only openers are used for calibration.

### Sample input and expected output

`samples/tickets.jsonl` has 10 hand-written tickets.
`samples/expected_routes.jsonl` is the output of the default model
(`train` with no arguments, tau = 0.730). `tests/test_end_to_end.py` retrains
and checks that the output still matches. Excerpt:

| id | text | decision | queue | confidence |
|---|---|---|---|---|
| S1 | charged twice … please refund the duplicate | auto | billing | 0.998 |
| S2 | the v4 app crashes on my android phone | auto | technical | 0.986 |
| S6 | something is wrong, nothing works as expected | human_review | – | 0.379 |
| S7 | my package never arrived. also my card was billed $80.00 | human_review | – | 0.587 |
| S10 | please call me back about my issue | human_review | – | 0.290 |

## Measured results

From `reports/report.md` (default config: 5,000 threads / 8,505 tickets, seed 7,
alpha = 0.05, delta = 0.1). Test and calibration figures are on thread
openers (1,000 each).

**Full coverage (route everything), test:**

| method | accuracy | macro-F1 |
|---|---|---|
| majority class | 0.252 | 0.081 |
| TF-IDF + logistic regression | 0.879 | 0.874 |

Model AURC: 0.0416. Accuracy against the generator's true labels: 0.908 (the
recorded labels contain 3.2% noise).

**Selective routing:**

| method | tau | cal coverage / risk | test coverage / misroute rate | fresh-sample coverage / misroute rate |
|---|---|---|---|---|
| keyword rules | – | – | 0.685 / 0.0905 | 0.705 / 0.0766 |
| model + naive threshold | 0.595 | 0.916 / 0.0491 | 0.909 / 0.0792 | 0.923 / 0.0623 |
| model + LTT threshold | 0.730 | 0.870 / 0.0391 | 0.863 / 0.0626 | 0.868 / **0.0474** |

The "fresh sample" is 4,153 independently generated openers from the test
period, a close stand-in for each threshold's true risk. On it, the LTT threshold
meets the 5% target and the naive threshold does not (6.2%). On the 1,000-ticket
test set the LTT threshold measured 6.3%. That is within sampling noise for
n ≈ 863 routed tickets (standard error ≈ 0.007). I checked the generator for
drift between the calibration and test periods: the true risk at tau = 0.730 is
4.9% vs 4.7% on 8k fresh openers per period. A single test set of this size
can't confirm a 5% guarantee in either direction, which is why the next check
exists.

**Does the guarantee hold?** Over 200 random re-splits of the 2,000 held-out
openers into calibration and test halves, each chosen threshold was scored on
8,254 fresh openers:

| method | violation rate (true risk > 5%) | mean coverage | mean / max true risk | no threshold found |
|---|---|---|---|---|
| naive | **0.355** | 0.865 | 0.0496 / 0.0665 | 0 |
| LTT | **0.000** (promise: ≤ 0.10) | 0.694 | 0.0408 / 0.0482 | 18 / 200 |

The guarantee costs coverage: about 87% with 1,000 calibration openers, and
69% on average with only 500.

**Leakage ablation:** with the same model on the same 80/20 sizes, a random
per-ticket split reports 0.927 accuracy and the chronological thread split
reports 0.865 (both on all tickets, follow-ups included). Under the random split,
57.7% of test tickets have their thread in training and 12.6% have identical
text there.

## Design decisions

- **Calibrate and evaluate on thread openers only.** Follow-ups repeat the
  opener's text and inherit its label, so their errors are correlated. An
  early version calibrated on all tickets and missed its target on test,
  because the binomial test assumes independent tickets. In practice routing
  happens once per thread anyway, since follow-ups go to the queue that already
  has the thread.
- **Label-free candidate grid starting at 30% coverage.** An earlier version
  scanned confidence values 0.999, 0.998, … downward. Its first testable point
  covered about 45 tickets, and with ~3% of labels wrong even a perfect model
  fails that test, which ends a fixed-sequence scan immediately. In that version
  LTT found no threshold in 177 of 200 re-splits. Quantile candidates give the
  first test enough tickets. Skipping points that select fewer than
  `ceil(log δ / log(1-α))` items, and placing candidates, both use scores only,
  so validity is preserved.
- **Exact binomial test** rather than Hoeffding: exact for a count of
  independent errors, and less conservative at n ≈ 1,000.
- **Max class probability** as the confidence score: simple and
  well-understood. The procedure is valid for any score; a better-ranking score
  only buys coverage.
- **Chronological split by thread opening time**, with whole threads kept
  together. The leakage ablation shows how much a random split inflates the
  numbers.
- **The fresh-sample check uses the generator.** You can't do this with real
  data, but it is the only way here to measure *true* risk rather than one more
  noisy estimate.

## Limitations

- The data is synthetic and template-generated, so real tickets will be messier
  and more varied. The absolute numbers say little about any real help desk.
  The comparisons (naive vs LTT, random vs thread split) are what carry over.
- The guarantee assumes calibration and future tickets are exchangeable. Real
  drift (new products, outages, seasonality) breaks it. Recalibrate on recent
  tickets and monitor the misroute rate of auto-routed tickets.
- The guarantee is against *recorded* labels, noise included. With about 3%
  label noise, very low targets (say 2%) are unreachable and the router will
  correctly route nothing.
- It controls the overall misroute rate, not the rate per queue. A small queue
  can have a higher error rate within the budget.
- Models are saved with pickle. Load only files you trained yourself.
- `evaluate` works only with the synthetic generator, because it needs true
  labels and fresh samples. For your own data, use `train` (which reports the
  calibration bound) and `route`.
