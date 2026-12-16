# failwarn benchmark

Seeds: [0, 1, 2, 3, 4]. Each seed: 400 machines x 730 days, 120 held-out machines evaluated after the cutoff (day 474). Horizon H = 7 days, cooldown 7 days.
Alert budget per seed = 2 x the training failure rate (mean 2.81 alerts per 1,000 machine-days); each scorer's threshold is the lowest one that stays within the budget on the validation window (training machines, last 120 days before the cutoff).
Mean ± std across seeds.

## Data per seed

| seed | rows | failures | fit rows | fit positive rate | val rows | test rows (labelled) | test events |
|---|---|---|---|---|---|---|---|
| 0 | 290,352 | 551 | 97,018 | 1.03% | 31,406 | 30,423 (29,598) | 58 |
| 1 | 290,469 | 511 | 97,111 | 0.81% | 31,394 | 30,390 (29,557) | 70 |
| 2 | 290,425 | 526 | 97,029 | 0.99% | 31,440 | 30,385 (29,552) | 68 |
| 3 | 290,339 | 554 | 97,027 | 1.02% | 31,388 | 30,377 (29,553) | 72 |
| 4 | 290,360 | 547 | 97,027 | 1.02% | 31,432 | 30,429 (29,604) | 57 |

## Held-out machines, after the cutoff

| scorer | PR-AUC | ROC-AUC | event recall | recall (wear) | recall (sudden) | median lead (days) | alert precision | alerts / 1,000 machine-days |
|---|---|---|---|---|---|---|---|---|
| calendar rule (days since service) | 0.044 ± 0.013 | 0.766 ± 0.035 | 5.5% ± 3.0 | 6.1% ± 3.3 | 2.2% ± 4.4 | 4.2 ± 1.2 | 4.8% ± 3.7 | 2.85 ± 0.52 |
| vibration threshold (7d mean) | 0.050 ± 0.006 | 0.698 ± 0.023 | 11.0% ± 3.1 | 12.7% ± 3.3 | 1.7% ± 3.3 | 4.0 ± 0.7 | 8.7% ± 4.0 | 3.50 ± 1.95 |
| logistic regression | 0.396 ± 0.023 | 0.911 ± 0.032 | 34.9% ± 5.8 | 41.5% ± 9.1 | 0.0% ± 0.0 | 3.3 ± 0.7 | 38.1% ± 6.7 | 2.09 ± 0.43 |
| gradient boosting | 0.319 ± 0.013 | 0.913 ± 0.036 | 34.8% ± 8.2 | 40.6% ± 9.1 | 2.2% ± 4.4 | 3.6 ± 0.6 | 40.4% ± 4.2 | 1.88 ± 0.32 |
| oracle: true hidden wear (not deployable) | 0.440 ± 0.011 | 0.915 ± 0.035 | 45.8% ± 7.8 | 54.1% ± 11.4 | 2.2% ± 4.4 | 3.8 ± 0.4 | 39.7% ± 4.4 | 2.54 ± 0.51 |

## Leakage demonstrations (gradient boosting)

| setup | PR-AUC | event recall | alert precision |
|---|---|---|---|
| proper: held-out machines, future period, past-only features | 0.319 ± 0.013 | 34.8% ± 8.2 | 40.4% ± 4.2 |
| random 70/30 row split (same machines and days on both sides) | 0.559 ± 0.010 | – | – |
| centred rolling windows, proper split | 0.410 ± 0.016 | 46.1% ± 7.1 | 50.7% ± 6.2 |

Purge gap: without it, the training set would gain 1943 rows per seed whose label windows reach into the validation period, 37.0 of them positive (labelled with failures that happen after the training cut).
