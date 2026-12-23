# deferroute evaluation report

Synthetic data: 8505 tickets in 5000 threads; train 5046, calibration 1735, test 1724 (chronological by thread opening time). The model trains on all training tickets; calibration and test use thread openers only (1000 and 1000), because routing happens once per thread.
Recorded-label noise rate (vs generator truth): 0.032. Target: misroute rate <= 0.05 among auto-routed tickets, with confidence 90%.

## Full coverage (route every ticket), test openers

| method | accuracy | macro-F1 |
|---|---|---|
| majority class (billing) | 0.252 | 0.081 |
| TF-IDF + logistic regression | 0.879 | 0.874 |

Model AURC (area under risk-coverage curve, lower is better): 0.0416. Accuracy against generator truth instead of recorded labels: 0.908.

## Selective routing, test openers

| method | tau | cal coverage | cal risk | test coverage | test misroute rate | fresh-sample coverage | fresh-sample misroute rate |
|---|---|---|---|---|---|---|---|
| keyword_rules | - | - | - | 0.685 | 0.0905 | 0.705 | 0.0766 |
| model+naive_threshold | 0.595 | 0.916 | 0.0491 | 0.909 | 0.0792 | 0.923 | 0.0623 |
| model+ltt_threshold | 0.730 | 0.870 | 0.0391 | 0.863 | 0.0626 | 0.868 | 0.0474 |

Fresh sample: 4153 independently generated openers from the test period, a close stand-in for each threshold's true coverage and risk. The test set has only 1000 openers, so its misroute rate has a standard error of roughly 0.007 near 5%.

Hindsight reference (test labels known): max coverage at risk <= 0.05 is 0.821.

## Does the guarantee hold? (re-split held-out pool, truth from a fresh sample)

200 random 50/50 re-splits of calibration+test openers; each chosen threshold is scored on 8254 fresh tickets from the same period. A violation is true risk > 0.05; the method promises a violation rate <= 0.1.

| method | violation rate | mean coverage | mean true risk | max true risk | no threshold |
|---|---|---|---|---|---|
| naive | 0.355 | 0.865 | 0.0496 | 0.0665 | 0 |
| ltt | 0.000 | 0.694 | 0.0408 | 0.0482 | 18 |

## Leakage ablation (80/20, same model)

- random ticket split accuracy: 0.927 (57.7% of test tickets have their thread in train, 12.6% have identical text in train)
- chronological thread split accuracy: 0.865
