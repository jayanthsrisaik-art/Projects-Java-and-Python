# sumcast: store, region and company sales forecasts that add up

A retailer forecasts daily sales for every store (for staffing and replenishment), every region
(for distribution centres) and the whole company (for finance). If each series gets its own model,
the numbers do not agree: the regional planner's forecast is not the sum of the store forecasts,
and the company total is a third number. On this project's synthetic data the per-series ridge
models disagree with their own children by up to **62%** of a parent's level.

The usual fixes are either **bottom-up** (forecast stores, add them up), which throws away the
cleaner signal at the aggregate level, or **top-down** (forecast the total, split it by historical
shares), which ignores how stores differ. sumcast builds base forecasts for every node and then
**reconciles** them with MinT (minimum trace, Wickramasuriya, Athanasopoulos & Hyndman 2019),
which weights each series by how reliable its base forecasts have been, so that the totals add up.
The benchmark checks whether MinT is actually more accurate than these baselines on held-out days.

## Results (measured, 10 synthetic seeds)

`python -m sumcast benchmark` writes [reports/benchmark.md](reports/benchmark.md). Each seed has
20 stores in 4 regions over 1,096 days (25 series). The last 112 days are the test period: 15
weekly forecast origins with a 14-day horizon each. The metric is RMSSE per series (lower is
better), averaged within each level.

| base model + reconciliation | total | region | store | all 25 series | beats unreconciled base | beats bottom-up |
|---|---|---|---|---|---|---|
| seasonal naive (baseline) | 1.154 | 1.123 | 1.020 | 1.042 | – | – |
| ridge, unreconciled | 0.924 | 0.896 | 0.811 | 0.829 | – | 9/10 |
| ridge + bottom-up | 0.933 | 0.944 | 0.811 | 0.837 | 1/10 | – |
| ridge + top-down (avg. historical shares) | 0.924 | 1.371 | 1.103 | 1.139 | 0/10 | 0/10 |
| ridge + OLS | 0.918 | 0.896 | 0.824 | 0.839 | 2/10 | 4/10 |
| ridge + WLS (structural) | 0.915 | 0.904 | 0.813 | 0.832 | 5/10 | 8/10 |
| ridge + WLS (variance) | 0.915 | 0.900 | 0.799 | 0.819 | 10/10 | 10/10 |
| **ridge + MinT (shrinkage)** | 0.916 | **0.894** | 0.782 | **0.805** | **10/10** | **10/10** |
| ridge + MinT (sample covariance) | 0.927 | 0.896 | **0.779** | 0.803 | 10/10 | 10/10 |

What the numbers say:

* **The reconciled forecasts add up exactly** (max parent-vs-children gap 0.0 for every
  reconciliation method). Unreconciled ridge forecasts had gaps of up to 62%.
* **MinT (shrinkage) is coherent and also more accurate.** All-series RMSSE falls from 0.829 to
  0.805 (−2.9%), and from 0.837 for bottom-up (−3.8%). It beats both on all 10 seeds. Most of
  the gain is at store level (0.811 → 0.782), because store forecasts borrow strength from the
  less noisy region and total forecasts. The gains are modest, which is typical for
  reconciliation: its main job is coherence, and it does not cost accuracy.
* **Top-down is the worst method at region and store level** (1.139 overall, worse than the
  seasonal naive). It keeps the total forecast but splits it with fixed historical shares, which
  misses each store's own weekly pattern and its trend. The stores it hurts most are exactly the
  ones the generator made unusual: on seeds 0–2 the three worst top-down stores include the
  store that opened at day 700 and the fast-growing (+45%/yr) store (RMSSE 1.7–2.9 vs 1.0–1.4
  under MinT). It also does worse on the median store (0.90–0.98 vs 0.69–0.85).
* **OLS and structural WLS barely help** because they ignore that region and total base forecasts
  are much more reliable than store ones. The two variance-based weightings do help.
* **MinT with the raw sample covariance** scored about the same as the shrinkage version here,
  because it had ~580 residual days for 25 series. It cannot be computed at all when the base
  forecasts are already coherent (see below), and it becomes unstable with short histories or
  many series. That is why shrinkage is the default.
* **Seasonal-naive forecasts are already coherent** (last week's total is the sum of last
  week's store sales), so every projection method returns them unchanged. The benchmark shows
  identical numbers for those rows, and the sample covariance is singular, so `mint_sample` is
  reported as skipped. Reconciliation only matters when the base models are fitted per series.

The small committed sample (6 stores, 2 years, one seed, `samples/expected_backtest.txt`) is a
counter-example worth keeping in mind. On it MinT is coherent but *not* more accurate than the
unreconciled ridge forecasts (all-series 0.866 vs 0.861), and only WLS-variance ties the base. One
backtest on a small hierarchy is not enough to choose a method, which is why the benchmark uses 10 seeds.

## Architecture

```
sales.csv (date, region, store, sales)
        │  hierarchy.py: validate, build store→region→total, summing matrix S
        ▼
all 1 + R + B series ── base.py: one model per series (RidgeDirect or SeasonalNaive)
        │                 fit on training days only; also yields 1-step in-sample residuals
        ▼
base forecasts ŷ (incoherent) ── reconcile.py: ỹ = S·G·ŷ
        │                          G from bottom_up / top_down / OLS / WLS / MinT(shrink|sample)
        ▼                          W estimated from training residuals only
coherent forecasts ỹ ── optional non-negativity: clip store forecasts at 0, re-aggregate
        │
        ├── cli.py forecast   → CSV for every node and day
        └── backtest.py       → rolling-origin RMSSE per level, multi-seed benchmark
```

* `sumcast/hierarchy.py`: input validation (duplicate rows, negative sales, a store listed in
  two regions, name clashes) and the summing matrix S. Missing (store, day) rows count as zero
  sales, for example before a store opens, and the number filled is reported.
* `sumcast/data.py`: synthetic generator with stores of different sizes, regional weekly
  profiles, annual seasonality, diverging trends, a mid-history store opening, AR(1) shocks
  shared within a region (correlated errors) and over-dispersed count noise.
* `sumcast/base.py`: `RidgeDirect` uses scale-free features available at the origin (recent
  means, same-weekday lags, a last-year seasonal ratio, weekday, horizon). It is one model per
  series covering all horizons. `SeasonalNaive` is the baseline.
* `sumcast/reconcile.py`: all reconciliation methods, the Schäfer–Strimmer shrinkage estimator
  (the same formula used by the hts/fable MinT implementations), and a coherence-gap check.
* `sumcast/metrics.py`: RMSSE scaled by the training-period seasonal-naive error (skipping a
  store's pre-opening zeros), and WAPE.
* `sumcast/backtest.py`: the rolling-origin evaluation, the benchmark and its report.

## Setup

```bash
cd projects/2026-12-09-sumcast
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # numpy, pandas, scikit-learn, pytest
python -m pytest -q                    # 41 tests, ~2 s
```

Tested with Python 3.13, numpy 2.5, pandas 3.0, scikit-learn 1.9.

## Usage

```bash
# synthetic data (or bring your own CSV with columns date,region,store,sales)
python -m sumcast generate --seed 7 --days 730 --stores 3,3 --out samples/sales.csv

# coherent 14-day forecasts for the total, every region and every store
python -m sumcast forecast --input samples/sales.csv --out forecast.csv
#   options: --method {base,bottom_up,top_down,ols,wls_struct,wls_var,mint_shrink,mint_sample}
#            --base {ridge,snaive} --horizon 14 --origin 2024-10-01 --allow-negative

# rolling-origin evaluation of every method on your data
python -m sumcast backtest --input samples/sales.csv --test-days 112 --json backtest.json

# the 10-seed benchmark above (~11 s)
python -m sumcast benchmark
```

The `forecast` output has one row per node and day: `date, level, node, parent, base_forecast,
forecast`. `base_forecast` is the unreconciled model output, kept so you can see how much
reconciliation moved each number. The command prints the MinT shrinkage λ and the coherence gap
before and after reconciliation.

### Sample inputs and expected outputs

| file | what |
|---|---|
| `samples/sales.csv` | 2 regions × 3 stores × 730 days (generator seed 7) |
| `samples/expected_forecast.csv` | `forecast` output (ridge + MinT shrink, 14 days from 2024-12-31) |
| `samples/expected_backtest.txt` | `backtest` output on the sample |

The tests regenerate both outputs and compare them with these files.

## Design decisions

* **Leakage control.** The split is chronological. Base models, residual covariances, top-down
  shares and RMSSE scales are estimated from training days only. The forecaster API takes the
  history array `y[:origin]` itself, so it cannot read later data. A test multiplies every value
  from the origin onward by 5 and checks that every forecast is unchanged.
* **One-step in-sample residuals for W.** This is the standard MinT choice. The covariance of
  14-step-ahead errors would need many more residuals per series. The forecasts are evaluated
  at all 14 horizons anyway.
* **Shrinkage by default.** The sample covariance is singular whenever the base forecasts are
  coherent, and it is noisy when there are few days per series. The shrinkage λ is estimated
  from the data (0.03–0.06 here). `mint_sample` is kept for comparison and refuses to run on a
  singular covariance instead of returning a misleading result.
* **Non-negativity by clipping.** Store-level reconciled forecasts below zero are set to zero
  and the hierarchy is re-aggregated. This keeps coherence but is not the constrained optimum
  (that would need a quadratic program). `--allow-negative` turns clipping off.
* **No refitting between origins in the backtest.** All 15 origins use the model fitted at
  the start of the test period. This is cheaper and makes the reported numbers slightly
  pessimistic.
* **RMSSE, averaged per level.** It is scale-free, so a small store counts as much as the total,
  and it is defined for stores with zero-sales days, unlike MAPE. The total's WAPE is also
  reported in the benchmark JSON.

## Limitations

* All results are on synthetic data from one generator. The generator was designed to have
  the features that make reconciliation matter (correlated regional shocks, diverging trends, a
  store opening), so real gains may be smaller or larger. The real M5 dataset is the natural next
  test; it is not bundled because of its size and licence.
* There is only one hierarchy shape: total → region → store. Grouped or crossed hierarchies
  (store × product category) need a different S; the reconciliation code would work unchanged,
  but the loader and the CSV format would not.
* Forecasts are point forecasts only. There are no prediction intervals or probabilistic
  reconciliation.
* There are no holiday or promotion features. The weekday is taken as position mod 7 from the
  first date in the panel, which is consistent because fitting and prediction always use
  the same panel.
* Stores that close, or that change region, are not modelled. A store present in the data is
  assumed to exist for the whole forecast horizon.
