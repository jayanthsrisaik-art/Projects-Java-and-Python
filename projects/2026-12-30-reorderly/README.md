# reorderly: which of my usual items will I buy this time?

Machine learning · 2026-12-30 · Python, NumPy, pandas, scikit-learn (synthetic data)

## Problem

A grocery app opens a new basket pre-filled with "your usual items". If it adds too few, the customer
searches for each missing item. If it adds too many, they delete them. Two heuristics are common:

* **repeat the last order**, which misses milk bought every week if it skipped one order and re-adds
  last month's detergent;
* **your k most-bought items**, which ignores *when* you last bought each one. A 35-day item bought
  four days ago will not be needed yet.

reorderly predicts the set of previously bought items in a customer's **next** order. It scores each
candidate item with a classifier built on repurchase-cycle features ("days since last purchase ÷ your
usual interval for this item"). It then picks a basket size for each order by maximising expected F1,
so there is no global cut-off to tune.

## What was measured

From `python -m reorderly evaluate --seeds 0 1 2 --users 2000` (full output: [`reports/results.md`](reports/results.md),
raw numbers in `reports/results.json`). The test set is the final order of 600 held-out users per seed. F1 is computed
per order against the **full** true basket, including items the user had never bought, and then averaged.

| method | F1 (mean ± sd over 3 seeds) | precision | recall | items predicted |
|---|---|---|---|---|
| last_basket (baseline) | 0.3661 ± 0.0586 | 0.3984 | 0.3986 | 4.37 |
| frequent_top_k (baseline) | 0.5266 ± 0.0448 | 0.5420 | 0.5626 | 4.36 |
| logreg + tuned threshold | 0.5514 ± 0.0471 | 0.5495 | 0.6216 | 4.94 |
| logreg + expected F1 | 0.5530 ± 0.0440 | 0.5217 | 0.6572 | 5.44 |
| GBM without date features + threshold | 0.5806 ± 0.0458 | 0.5741 | 0.6580 | 4.99 |
| GBM without date features + expected F1 | 0.5848 ± 0.0427 | 0.5634 | 0.6747 | 5.19 |
| **GBM + tuned threshold** | **0.5999 ± 0.0412** | 0.6140 | 0.6496 | 4.58 |
| **GBM + expected F1** | **0.5986 ± 0.0428** | 0.5888 | 0.6714 | 4.92 |
| ceiling: perfect choice among previously bought items | 0.9057 ± 0.0229 | 0.9833 | 0.8574 | 3.73 |

Candidate classifier on test rows (mean over seeds): ROC AUC 0.8981 (logreg), 0.9135 (GBM without date
features), 0.9205 (GBM); log loss 0.2588 / 0.2438 / 0.2333.

What the numbers say:

* The GBM with expected-F1 selection beats the better baseline (`frequent_top_k`) by +0.071, +0.079
  and +0.066 F1 on the three seeds. The paired-bootstrap 95% intervals are +0.057 to +0.086,
  +0.064 to +0.094 and +0.053 to +0.079, so none crosses zero.
* Date-based cycle features add about +0.014 to +0.019 F1 over the same GBM without them, and
  raise AUC from 0.9135 to 0.9205. The gain is smaller than I expected. Order-count recency
  (`orders since last purchase`) already carries much of the timing signal when a user's
  cadence is regular.
* Expected-F1 selection and a threshold tuned on validation users finish level (0.5986 vs
  0.5999). The advantage of expected F1 is that it needs no tuning set: it uses calibrated
  probabilities and each user's rate of never-bought items. With the less well-ranked models
  it was slightly ahead (+0.002 to +0.004).
* Even perfect selection among past items reaches only 0.906 F1, because about 14% of what
  people buy is new to them.

## Architecture

```
simulate.py   synthetic catalogue, users, staples with personal cycles, impulse buys
     │        → items.csv, orders.csv (order_id, user_id, order_number, day), order_items.csv
features.py   load_histories → per-user ordered baskets
              item_stats(histories)               item reorder prob / median interval / buyers
              candidate_features(history, day)    one row per previously bought item, history-only
              build_examples(users, n_targets)    labelled rows + full true baskets
model.py      f1, expected_f1_curve, select_expected_f1, select_threshold
              last_basket, frequent_top_k         baselines
              fit_model (HistGradientBoosting / logistic regression), tune_threshold
evaluate.py   user split, all methods, classifier metrics, paired bootstrap → reports/
cli.py        simulate | evaluate | train | predict
```

### Features (per user × upcoming order × candidate item)

* user: number of orders, mean basket size, mean never-bought items per order, mean gap between
  orders, days since previous order, that gap ÷ mean gap
* user-item: purchase count and rate, orders since last purchase, share of last 5 orders, age of
  first purchase, rate since first purchase, **days since last purchase, median personal
  repurchase interval, their ratio (the cycle ratio), interval coefficient of variation**
* item (from other users): smoothed reorder probability, log number of buyers, median repurchase
  interval, days since last purchase ÷ that interval

The bold features plus the gap features are `CYCLE_FEATURES`. The ablation model drops them.

### Expected-F1 basket size

Sort the candidates by probability. Under independent Bernoulli labels,
`E[F1(top k)] ≈ 2·S_k / (k + S_n + N_new)`. Here `S_k` is the sum of the top-k probabilities,
`S_n` is the sum over all candidates, and `N_new` is the user's historical average number of
never-bought items per order. reorderly picks the k that maximises this and always predicts at
least one item. An item with probability p is worth adding when `p > S_k / (k + S_n + N_new)`, so a
user who often buys new things gets a slightly larger basket. That is correct: F1 is dragged down by
items no model can predict, so recall on the predictable items is worth more. A unit test checks
this. Another test checks that, on truly independent labels, the rule beats a fixed top-3.

## Evaluation protocol and leakage controls

* **Split by user** (seeded): 30% test, 14% validation (only for tuning the threshold), 56% fit.
  No test user's orders reach training in any form.
* **Training targets**: each fit user's last 3 orders, each predicted from the orders before it.
  Validation and test users contribute only their final order.
* **History-only features**: `candidate_features` takes the prior orders and the day of the upcoming
  order, nothing else. A test cuts every user's history at the target order and checks that no feature
  value changes. The upcoming order's date counts as known, because the basket is filled when the
  customer starts an order.
* **Item statistics** come from fit and validation users with their last 3 orders removed. No target
  order of any split feeds them, and test users are excluded entirely.
* **Measured, not tuned on test**: the threshold is tuned on validation users. Expected-F1 selection has
  no tuned parameter. The model hyperparameters were fixed before the 3-seed run and were not searched.
* Results are reported per seed with paired bootstrap intervals. Only measured numbers are in this README.

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Tested with Python 3.13, NumPy 2.6, pandas 3.1, scikit-learn 1.10.

## Usage

```bash
# full benchmark (≈35 s on 4 cores) → reports/results.md, reports/results.json
python -m reorderly evaluate --seeds 0 1 2 --users 2000 --out reports

# synthetic data you can inspect
python -m reorderly simulate --users 500 --seed 1 --out data/

# train on an orders folder, then fill next baskets
python -m reorderly train --data samples/history --out model.pkl
python -m reorderly predict --model model.pkl --data samples/history \
    --next samples/next_orders.csv --out predictions.csv
```

Input format: `orders.csv` (`order_id,user_id,order_number,day`) and `order_items.csv` (`order_id,item_id`).
`day` is any integer day count, non-decreasing per user. `next_orders.csv` lists `user_id,day` for the
upcoming orders.

### Sample input and expected output

`samples/history/` holds 120 synthetic users (seed 7). `samples/next_orders.csv` asks for 5 of them.
`samples/expected_predictions.csv` is the output of the two commands above:

```
 user_id  day      method         predicted_items  n_items          frequent_top_k
       0  175 expected_f1                  67 127        2  67 104 127 148 153 195
       1  405 expected_f1            61 67 84 148        4     58 61 67 84 148 191
       2  226 expected_f1          67 105 118 167        4          67 105 118 167
       3  130 expected_f1               27 67 114        3 13 47 67 78 114 142 159
       4   91 expected_f1 47 53 67 68 159 164 185        7           53 67 159 164
```

The `frequent_top_k` column is deterministic. The model column can change slightly with the
scikit-learn version, so the test requires a mean Jaccard of at least 0.6 against this file rather than
an exact match.

## Tests

```bash
python -m pytest -q
```

16 tests cover:
* hand-computed feature values and item statistics;
* the no-future-orders invariant;
* labels against true baskets;
* the expected-F1 formula and its selection behaviour, including a simulation where it beats fixed top-3;
* threshold fallback and the baselines;
* a deterministic simulator and a disjoint, reproducible split;
* an end-to-end run where the GBM beats both baselines with a bootstrap interval above zero and no method passes the ceiling;
* CLI train/predict on the samples.

## Design decisions

* **Candidates = previously bought items only.** This matches the product (a "buy again" list) and
  keeps the candidate set small. The cost is visible in the ceiling row: new items are out of reach.
* **F1 against the full basket**, not just the repeat items, so the reported numbers are honest about that
  ceiling.
* **HistGradientBoosting** because it handles the missing values that are natural here (no interval
  until an item has been bought twice) without imputation, and it is fast. Logistic regression with
  median imputation and missing-value indicators is the linear reference.
* **Synthetic data with a known mechanism** (personal cycles, adoption, permanent drops, impulse buys,
  irregular cadence). It is public, small and reproducible, and the README can say exactly what the model
  can and cannot learn.
* **Pickle for the model file**: simple, but only load model files you produced yourself.

## Limitations

* The data is synthetic. Real baskets have promotions, stock-outs, substitutes (a different milk brand),
  seasonality and household changes, none of which are simulated. The ranking of methods is the
  transferable result, not the absolute F1.
* The split is by user, not by calendar time. The simulator has no global time trend, so this is sound
  here. On real data, use a time cut as well, so item statistics cannot see the future of the
  catalogue.
* Expected F1 treats labels as independent. Real items are correlated (pasta and sauce), which this
  approximation ignores.
* There is one global model with no per-user tuning. The threshold and hyperparameters are not searched.
* Item ids are opaque. There is no cold-start handling for items no training user has bought: their
  item-level features are missing, and the GBM handles that as missing.
