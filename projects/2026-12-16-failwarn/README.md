# failwarn: 7-day failure warnings a maintenance crew can act on

A fleet operator wants to know, each morning, **which machines are likely to fail in the next 7
days**, so a crew can inspect them first. The crew has a fixed capacity, a warning only helps
if it comes before the failure, and one warning per developing fault is enough.

Predictive-maintenance demos often skip the parts that decide whether such a model works in
production:

* **Leakage through features.** Rolling windows that are centred, or that mix readings from
  before and after a repair, use information the model won't have when it runs.
* **Leakage through the split.** A random row split puts day *d* of a machine in training and
  day *d+1* in test. Neighbouring days are nearly identical, so the score goes up without the
  model being any better.
* **The end of the data.** A machine with no failure in its last 7 observed days isn't known to
  be healthy. Its next failure just hasn't been observed yet.
* **Row metrics instead of workload.** A good ROC-AUC says little about how many failures a crew
  catches at the number of inspections it can actually do.

failwarn handles each of these explicitly and measures the result against two rules a
maintenance team would actually use.

## Results (measured: `python -m failwarn benchmark`)

5 seeds × 400 synthetic machines × 730 days (≈290k machine-days, ≈540 failures per seed).
Evaluation uses **120 held-out machines** that were never seen in training, **after the cutoff**
(day 474), with horizon H = 7 days. The crew budget is set to 2× the training failure rate
(≈2.8 alerts per 1,000 machine-days). Each scorer's threshold is the lowest one that stays
within that budget on a validation window, and is then frozen for the test period.
Mean ± std across seeds. Full tables: [`reports/benchmark.md`](reports/benchmark.md).

| scorer | PR-AUC | ROC-AUC | event recall | median lead (days) | alert precision | alerts / 1,000 machine-days |
|---|---|---|---|---|---|---|
| calendar rule (days since service) | 0.044 | 0.766 | 5.5% ± 3.0 | 4.2 | 4.8% | 2.85 |
| vibration threshold (7-day mean) | 0.050 | 0.698 | 11.0% ± 3.1 | 4.0 | 8.7% | 3.50 |
| logistic regression | **0.396** | 0.911 | **34.9% ± 5.8** | 3.3 | 38.1% | 2.09 |
| gradient boosting | 0.319 | 0.913 | **34.8% ± 8.2** | 3.6 | **40.4%** | 1.88 |
| *oracle: true hidden wear (not deployable)* | 0.440 | 0.915 | 45.8% ± 7.8 | 3.8 | 39.7% | 2.54 |

Leakage demonstrations, gradient boosting:

| setup | PR-AUC | event recall |
|---|---|---|
| proper (held-out machines, future period, past-only features) | 0.319 ± 0.013 | 34.8% |
| random 70/30 row split | 0.559 ± 0.010 | – |
| centred rolling windows (each feature sees ~3 future days), proper split | 0.410 ± 0.016 | 46.1% |

Without the purge gap, each seed's training set would gain ~1,940 rows whose label windows
reach into the validation period, 37 of them positive. Those rows are labelled with failures
that happen after the training cut.

Reading the numbers:

* **The learned models catch about 3× more failures than the better rule at a lower
  workload.** At ~2 alerts per 1,000 machine-days, about 4 in 10 alerts come before a real
  failure, against fewer than 1 in 10 for either rule. The absolute vibration threshold does
  badly because machines have different baseline vibration levels (log-normal offsets), so
  smooth-running units with a high baseline use up the budget. The learned models use the ratio
  to each machine's own healthy baseline instead.
* **Gradient boosting does not beat logistic regression here.** Event recall is the same
  within noise, and logistic regression has the higher PR-AUC (0.396 vs 0.319). The simulator's
  signal is close to monotone in a few features, which suits a linear model. I did not tune
  either model against the test set, so this is reported as measured.
* **The oracle shows the ceiling.** A scorer that sees the true hidden wear catches only 45.8%
  of failures at this budget. About 20% of failures are "sudden" (wear-independent), and
  nothing catches them: recall on those is 0–2% for every scorer. Wear failures also stay
  random even when wear is high.
* **Lead times are short, 3–4 days median**, because the hazard rises steeply only in the last
  part of the wear curve. A longer horizon would give earlier warnings at lower precision.
* **The leaky setups look better and would ship a worse model.** The random split almost
  doubles PR-AUC. Centred windows add ~11 points of event recall that would disappear in
  production, because the 3 future days don't exist yet when the model runs.

## Architecture

```
telemetry.csv ─┐                         ┌─ labels.py   y = failure in (d, d+H]; NaN when the
failures.csv  ─┼─ data.py (load+validate)┤               window runs past the data
maintenance.csv┤                         └─ features.py point-in-time features per (machine, day)
machines.csv  ─┘                                │
                                         split.py  held-out machines × future period, purged
                                                │
                       models.py  calendar rule │ vibration rule │ logistic │ gradient boosting
                                                │
                       alerts.py  cooldown policy → threshold for a crew budget (validation)
                                  → event recall, lead time, alert precision, alert rate (test)
                                                │
                       evaluate.py  multi-seed benchmark + leakage demos → reports/
                       cli.py       simulate | train | score | benchmark
```

* `simulate.py`: synthetic fleet. A hidden wear level grows with daily load, and the failure
  hazard rises steeply above wear 0.75. A small wear-independent hazard adds sudden failures.
  Sensors respond to wear with noise, per-machine vibration offsets, model-specific temperature
  offsets, seasonality, transient vibration spikes and 2% dropouts. A failure takes the machine
  offline for 3 days (no telemetry), and the repair resets wear. Preventive maintenance every
  150–210 days halves wear. Wear and failure cause are never written to the CSVs.
* `features.py`: 18 features. Days since repair or service, failures in the last 365 days,
  7- and 30-day means, 3-day vibration max, 14-day least-squares slopes, and the ratio or
  difference to the segment's healthy reference (mean of the first 30 days after install or
  repair, available after 7 readings). All rolling windows are computed **within a repair
  segment**.
* `alerts.py`: greedy cooldown policy, a binary-search threshold for a budget, and event-level
  evaluation.

## Setup

```bash
cd projects/2026-12-16-failwarn
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q          # 20 tests, ~10 s
```

Tested with Python 3.13, NumPy 2.5, pandas 3.0, scikit-learn 1.10.

## Usage

```bash
# 1. generate a fleet (or bring your own CSVs with the same columns)
python -m failwarn simulate --machines 400 --days 730 --seed 0 --out data/fleet

# 2. train: fits on all history except the last 90 labelled days, which pick the threshold
python -m failwarn train --data data/fleet --model data/model.pkl            # budget = 2x failure rate
python -m failwarn train --data data/fleet --model data/model.pkl --budget 3 # 3 alerts / 1,000 machine-days

# 3. score: latest risk per machine, plus the full alert history under the cooldown policy
python -m failwarn score --data data/fleet --model data/model.pkl --out risk.csv --alerts-out alerts.csv
python -m failwarn score --data data/fleet --model data/model.pkl --out risk.csv --as-of 2026-06-30

# 4. reproduce the benchmark (~50 s)
python -m failwarn benchmark --seeds 0 1 2 3 4 --out reports
```

### Input format

| file | columns |
|---|---|
| `machines.csv` | `machine_id, model, install_date` |
| `telemetry.csv` | `machine_id, date, temperature, vibration, pressure, load` (one row per machine-day; gaps allowed; NaN allowed) |
| `failures.csv` | `machine_id, date`: the first offline day. Telemetry on that day is rejected. |
| `maintenance.csv` | `machine_id, date, kind` |

Dates are `YYYY-MM-DD`. The loader rejects duplicate machine-days, unknown machine ids and
telemetry on a failure day.

### Sample input and expected output

* `samples/fleet/`: 25 machines × 365 days (`simulate --machines 25 --days 365 --seed 7`).
* `samples/expected_risk.csv`: `train` then `score` on that fleet. Latest-day risk per
  machine, sorted by risk, with `above_threshold`, `alert_today`, `last_alert_date` and the
  baseline-relative vibration and temperature columns a technician would look at first.
* `samples/expected_alerts.csv`: the alert history under the cooldown policy. Most of it falls
  inside the training period, so it is a demonstration, not an evaluation.

`tests/test_cli.py` retrains on the sample and checks that both files are reproduced (risk
within 1e-6).

## Design decisions

* **Unknown labels are dropped, not set to 0.** Rows whose 7-day window runs past the data get
  `y = NaN`, unless a failure is already observed inside the window.
* **Windows reset at repairs.** A repaired machine is a fresh machine. A 30-day mean that still
  contains pre-failure readings would raise a false alarm right after the repair.
* **Per-machine baselines.** Healthy machines commonly differ by 2× or more in baseline vibration,
  so the useful signal is relative to each machine's own healthy level. The reference is the
  mean of the first 30 days of the segment, which uses past readings only.
* **No-lookahead is tested, not just claimed.** `test_features_never_look_ahead` recomputes
  every feature on history truncated at day T and requires identical values for all rows up to
  T. The same check fails for centred windows, which shows that the test would catch that leak.
* **Split = new machines and future time, with purge gaps.** Training rows must have label
  windows that end before validation starts, and validation rows before the test cutoff.
* **Thresholds come from a workload budget on validation.** This makes rules and models
  comparable at equal crew effort. The test alert rate is reported, so drift from the budget is
  visible. On test, the rules exceeded the budget slightly (2.85 and 3.50 vs 2.81) and the
  models stayed under it.
* **Event-level metrics.** A failure counts as caught if any alert falls in [f−7, f−1].
  Failures whose warning window isn't fully inside the test period aren't counted. Alerts whose
  outcome window runs past the data are excluded from precision.
* **Cooldown = horizon.** One alert per developing fault. The cooldown resets after a repair.
  The alert count is monotone in the threshold, because the greedy policy picks a maximum set
  of spaced candidates, so a binary search finds the exact lowest threshold within budget.

## Limitations

* **Synthetic data.** The wear process, sensor model and the share of sudden failures are my
  assumptions. Real fleets have sensor drift, replaced sensors, mixed failure modes and
  maintenance that happens because someone noticed something, which creates its own leakage.
  The absolute numbers say nothing about any real fleet. The relative comparisons (rules vs
  models, leaky vs proper evaluation) are the point.
* **Small test sets.** There are about 65 test failures per seed, so event recall moves by
  ±6–8 points across seeds. Differences smaller than that, such as GBM vs logistic, are not
  meaningful.
* **No hyperparameter search.** Both models use fixed, reasonable settings. A validation-based
  search could change the GBM/logistic ordering.
* **Daily granularity, a single horizon (7 days), a single budget rule (2× failure rate).**
* **No probability calibration.** Scores are used only for ranking against a threshold.
  `risk` is the classifier's raw probability under the training base rate.
* **Model files are pickles.** Load only files you created yourself.
* **Retraining and drift monitoring are out of scope.** `train` produces one model. Nothing
  checks whether the alert rate drifts from the budget over time.
