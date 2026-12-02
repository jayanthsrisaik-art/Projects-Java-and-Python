# monoscore: credit scorecards that can't go the wrong way, with reasons you can send

A lender has to do two things with a default model that a Kaggle leaderboard ignores:

1. **Behave sensibly.** If an applicant's income goes up and nothing else changes, their
   predicted default risk must not go up. Regulators, model-risk reviewers and the applicant
   all expect this, and a model that breaks it can't be defended.
2. **Explain declines.** A declined applicant gets an adverse-action notice listing the main
   reasons ("debt-to-income ratio too high", …). Those reasons have to come from the model and
   point the right way.

monoscore builds a classic points-based **scorecard** whose monotonicity is guaranteed by
construction (monotone weight-of-evidence bins plus a sign-checked logistic fit), turns it into
reason codes, and measures it out of time against a raw logistic baseline and
gradient boosting with and without monotonic constraints. Because the data are synthetic with
a known true risk function, the benchmark can also check whether each model's reasons name the
features that really cost the applicant.

## Results (measured, `python -m monoscore benchmark`)

5 seeds × 30,000 synthetic applications; train on months 1–18, test on months 19–24 (the test
window has income/utilisation drift and a higher default rate). Mean ± std across seeds.
Full tables: [`reports/benchmark.md`](reports/benchmark.md).

| model | AUC | KS | Brier | bad rate @70% approval | probe curves going the wrong way (any / > 0.5 pp) |
|---|---|---|---|---|---|
| raw logistic (baseline) | 0.738 ± 0.007 | 0.359 | 0.0868 | 6.0% | 0% / 0% |
| **scorecard** | 0.732 ± 0.006 | 0.348 | 0.0879 | 6.2% | **0% / 0%** |
| GBM, unconstrained | 0.722 ± 0.011 | 0.335 | 0.0882 | 6.4% | **84.5% / 73.9%** |
| GBM, monotone constraints | **0.740 ± 0.007** | 0.359 | 0.0863 | 6.0% | 0% / 0% |
| GBM + leaked post-origination column | 0.954 ± 0.006 | 0.796 | 0.0332 | 0.9% | — (not deployable) |

Reason codes on 1,000 declined test applicants per seed, compared with the true per-feature
penalties from the data-generating process:

| reason method | top reason is in the true top 2 | precision@3 | incoherent penalties* |
|---|---|---|---|
| scorecard points lost | 0.873 ± 0.023 | 0.731 ± 0.034 | 0.0% |
| raw logistic, counterfactual | 0.962 ± 0.011 | 0.809 ± 0.009 | 0.0% |
| GBM unconstrained, counterfactual | 0.702 ± 0.078 | 0.657 ± 0.039 | 11.4% |
| GBM monotone, counterfactual | 0.864 ± 0.081 | 0.778 ± 0.050 | 0.0% |

\* share of (applicant, feature) pairs where moving the feature to its best value would
*raise* the predicted PD.

What this says, without spin:

* **Unconstrained boosting is the model you can't ship here.** On ~74% of probe curves its
  PD moves the wrong way by more than half a percentage point somewhere (average worst wrong
  move 2.7 pp), it scores lowest out of time, and 11% of its per-feature counterfactual penalties point the
  wrong way.
* **Monotone constraints cost nothing here.** The constrained GBM has the best AUC and Brier.
  That's partly the setup: the true risk function is monotone, so the constraint is a correct
  prior. On real data with a mis-specified direction, the constraint would cost accuracy.
* **The scorecard does not win on accuracy or reason quality.** It trails the raw logistic
  baseline slightly (AUC −0.006, reason top-1 0.873 vs 0.962). The true logit is close to linear
  in these features, which suits the raw logit, while binning throws information away (e.g. all
  incomes above ~110k share one bin). What the scorecard gives in exchange is a fully
  inspectable points table, deterministic missing-value handling (thin-file applicants get
  their own bin) and reasons that come straight from that table rather than from a per-request
  perturbation.
* **The leakage demo looks too good to be true, because it is.** Adding
  `collections_calls_90d`, which is only recorded after the loan is live, takes AUC from 0.74
  to 0.95. The feature contract refuses this column for every real model, and a test checks
  that scrambling it leaves every model's predictions unchanged.
* **Drift shows up in calibration.** Every honest model under-predicts in the test window
  (mean PD ≈ 0.097 vs observed 0.109), and the training cutoff approves 68–70% instead of 70%.
  A recalibration step would be the next thing to add.

## How it works

```
 raw applications CSV
        │
        ▼
 contract.py ── allowed features, risk direction, reason wording;
        │       forbidden columns (post-origination, target, id, month) rejected;
        │       non-numeric / negative / infinite values rejected with row + column
        ▼
 binning.py  ── per feature, on training rows only:
        │       quantile bins → merge adjacent bins whose bad odds go against the declared
        │       direction → merge bins below 5% of rows → WoE with +0.5 smoothing.
        │       Missing: own bin if ≥5% of rows, else the riskiest bin's WoE.
        ▼
 scorecard.py ─ drop features with IV < 0.02 → logistic regression on WoE → drop any feature
        │       whose coefficient isn't negative and refit → points = offset/n − factor·β·WoE
        │       (600 points at 50:1 good:bad, 20 points to double the odds) → cutoff at the
        │       training score that approves 70%.
        ▼
 score: PD, score, approve/decline, top-4 reason codes = features with most points lost
        versus that feature's best bin (declines only).
```

Why this is monotone by construction: each feature's points are a step function of its bin;
the bins' WoE is strictly monotone in the declared direction, and every kept coefficient is
negative, so points move in one direction only. The tests check this on dense sweeps rather
than trusting the argument.

| module | contents |
|---|---|
| `monoscore/contract.py` | feature contract (directions, reason codes R01–R08), forbidden columns, input validation |
| `monoscore/binning.py` | `MonotoneBinner`: monotone merging, minimum bin size, missing policy, IV, JSON round-trip |
| `monoscore/scorecard.py` | `Scorecard`: feature selection, sign-checked fit, points scaling, reason codes, points table, JSON save/load |
| `monoscore/models.py` | raw logit, (monotone) HistGradientBoosting, leaky GBM; counterfactual reason penalties |
| `monoscore/data.py` | synthetic applications with a known monotone risk function, drift in the test window, out-of-time split |
| `monoscore/evaluate.py` | AUC/KS/Brier/log loss, bad rate at fixed approval, monotonicity probes, reason-code accuracy, Markdown report |
| `monoscore/cli.py` | `generate`, `train`, `score`, `table`, `benchmark` |

## Setup

Python 3.11+ (tested on 3.11.18 with numpy 2.4.6, pandas 3.1.2, scikit-learn 1.9.1, pytest 9.2.0).

```bash
cd projects/2026-12-02-monoscore
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q          # 43 tests, ~7 s
```

No downloads and no paid services; all data is generated locally.

## Usage

```bash
# synthetic applications (24 monthly vintages, ~10% defaults)
python -m monoscore generate --rows 30000 --seed 7 --out data.csv

# train on months 1-18, report AUC on months 19-24, save the scorecard as JSON
python -m monoscore train --data data.csv --out scorecard.json
#   --train-months 0 trains on every row; --approval-rate sets the cutoff

# the points table
python -m monoscore table --model scorecard.json

# score new applications (any extra columns are ignored; blanks are missing values)
python -m monoscore score --model scorecard.json --input samples/applicants.csv --out scored.csv

# out-of-time comparison against the baselines (about 30 s)
python -m monoscore benchmark --seeds 1 2 3 4 5 --out-dir reports
```

### Sample input and expected output

`samples/scorecard.json` is exactly what `generate --seed 7` + `train` produces (a test
re-creates it). Scoring `samples/applicants.csv` with it gives `samples/expected_scored.csv`:

```
application_id,score,pd,decision,reason_codes,reasons
S01,632.7,0.0064,approve,,
S03,453.8,0.7603,decline,R02;R03;R04;R05,Debt-to-income ratio too high | Proportion of revolving balances to limits too high | Delinquent past or present credit obligations | Length of credit history insufficient
S04,532.3,0.1728,decline,R05;R08;R01;R02,Length of credit history insufficient | Length of employment insufficient | Income insufficient for amount of credit requested | Debt-to-income ratio too high
S10,552.7,0.0933,approve,,
...
```

S04 has no credit history at all (thin file), which is its top reason; S10 left DTI blank and
is scored with the riskiest DTI bin, but still clears the cutoff.

## Leakage controls

* Out-of-time split by application month; the benchmark asserts train months < test months.
* Bins, WoE, feature selection, coefficients and the cutoff are fitted on training rows only.
  Probe grids and the "best value" used for counterfactual reasons come from training
  quantiles too.
* `collections_calls_90d` (post-origination), the target, the ID and the month are listed as
  forbidden in the contract; requesting them as features raises `ContractError`.
* Test `test_models_ignore_post_origination_and_target_columns` scrambles those columns in
  the training frame and checks every deployable model's predictions are unchanged.

## Design decisions

* **WoE scorecard as the deployable model**, GBMs as challengers. A points table is something
  credit-risk and compliance reviewers can read line by line; the benchmark shows what that
  costs in accuracy (here: a little against the linear baseline and the monotone GBM).
* **Ties count as violations when merging bins.** Two adjacent bins with equal odds are
  merged, so WoE is *strictly* monotone and every bin boundary changes the score.
* **Drop rather than clamp wrong-sign coefficients.** Clamping to zero hides the collinearity
  that caused it; dropping records the reason in the model file (`dropped`).
* **Missing ≠ zero.** A frequent missing value (thin files) gets its own bin and its own
  points; a rare one gets the riskiest bin so leaving a field blank can never help.
* **Reasons only for declines**, ranked by points lost versus the feature's best bin, with ties
  broken in contract order so output is deterministic.
* **Synthetic data with known truth** is the only way to grade reason codes objectively; it is
  also the main limitation (below).

## Limitations

* **Synthetic data.** The true risk function is additive, monotone and close to linear in
  log-income and the other features, which favours the linear models and the monotone
  constraint. Real bureau data have interactions, reject-inference problems (we only observe
  outcomes for approved loans) and messier missingness; none of that is modelled.
* **No reject inference and no recalibration.** Every model under-predicts PD in the drifted
  test window; a production pipeline would recalibrate on recent vintages and monitor PSI.
* **Reason-code truth is one definition.** "Penalty versus the best value on the support" is a
  reasonable but not unique attribution; the interaction term is split 50/50 between DTI and
  utilisation.
* **`loan_amount` is dropped by the IV filter on every seed** (its true effect is small);
  `inquiries_6m` was dropped on one seed of five. A dropped feature can't produce a reason.
* **Probes hold other features fixed.** Monotonicity is checked one feature at a time on 300
  test applicants per seed over 25 training-quantile grid points, not proven for the GBMs.
* **Not legal advice.** The reason wording mimics common adverse-action phrasing; real notices
  must follow the lender's regulator and counsel.
