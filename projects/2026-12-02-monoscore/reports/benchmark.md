# monoscore benchmark (5 seeds × 30,000 applications)

Train months 1–18, out-of-time test months 19–24. Mean ± std across seeds [1, 2, 3, 4, 5].

## Discrimination and calibration (test)

| model | AUC | KS | Brier | mean PD | observed | bad rate @70% approval | violating curves | curves with a move > 0.5 pp |
|---|---|---|---|---|---|---|---|---|
| raw_logit | 0.738 ± 0.007 | 0.359 ± 0.012 | 0.0868 ± 0.0023 | 0.097 ± 0.001 | 0.109 ± 0.003 | 0.060 ± 0.004 | 0.000 ± 0.000 | 0.000 ± 0.000 |
| scorecard | 0.732 ± 0.006 | 0.348 ± 0.009 | 0.0879 ± 0.0022 | 0.097 ± 0.001 | 0.109 ± 0.003 | 0.062 ± 0.003 | 0.000 ± 0.000 | 0.000 ± 0.000 |
| gbm | 0.722 ± 0.011 | 0.335 ± 0.016 | 0.0882 ± 0.0027 | 0.095 ± 0.001 | 0.109 ± 0.003 | 0.064 ± 0.004 | 0.845 ± 0.009 | 0.739 ± 0.010 |
| gbm_monotone | 0.740 ± 0.007 | 0.359 ± 0.013 | 0.0863 ± 0.0025 | 0.097 ± 0.001 | 0.109 ± 0.003 | 0.060 ± 0.003 | 0.000 ± 0.000 | 0.000 ± 0.000 |
| gbm_leaky | 0.954 ± 0.006 | 0.796 ± 0.009 | 0.0332 ± 0.0018 | 0.104 ± 0.000 | 0.109 ± 0.003 | 0.009 ± 0.001 | — | — |

`gbm_leaky` additionally sees `collections_calls_90d`, which is recorded after the loan is
booked. Its score shows what leakage looks like; it is not a deployable model.

## Monotonicity violations by feature (share of probed curves)

| feature | raw_logit | scorecard | gbm | gbm_monotone |
|---|---|---|---|---|
| annual_income | 0.000 ± 0.000 | 0.000 ± 0.000 | 1.000 ± 0.000 | 0.000 ± 0.000 |
| dti | 0.000 ± 0.000 | 0.000 ± 0.000 | 1.000 ± 0.000 | 0.000 ± 0.000 |
| revolving_utilization | 0.000 ± 0.000 | 0.000 ± 0.000 | 1.000 ± 0.000 | 0.000 ± 0.000 |
| delinquencies_2y | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.187 ± 0.024 | 0.000 ± 0.000 |
| credit_history_months | 0.000 ± 0.000 | 0.000 ± 0.000 | 1.000 ± 0.000 | 0.000 ± 0.000 |
| inquiries_6m | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.576 ± 0.063 | 0.000 ± 0.000 |
| loan_amount | 0.000 ± 0.000 | 0.000 ± 0.000 | 1.000 ± 0.000 | 0.000 ± 0.000 |
| employment_years | 0.000 ± 0.000 | 0.000 ± 0.000 | 1.000 ± 0.000 | 0.000 ± 0.000 |

## Reason codes on declined test applicants vs the true penalties

| method | top-1 in true top-2 | precision@3 | incoherent penalties |
|---|---|---|---|
| scorecard_points_lost | 0.873 ± 0.023 | 0.731 ± 0.034 | 0.0000 ± 0.0000 |
| raw_logit_counterfactual | 0.962 ± 0.011 | 0.809 ± 0.009 | 0.0000 ± 0.0000 |
| gbm_counterfactual | 0.702 ± 0.078 | 0.657 ± 0.039 | 0.1137 ± 0.0279 |
| gbm_monotone_counterfactual | 0.864 ± 0.081 | 0.778 ± 0.050 | 0.0000 ± 0.0000 |
