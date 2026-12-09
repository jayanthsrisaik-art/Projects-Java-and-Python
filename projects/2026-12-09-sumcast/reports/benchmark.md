# sumcast benchmark

Synthetic seeds: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]. 20 stores in 4 regions, 1,096 days; last 112 days are the
test period, 15 weekly origins x 14-day horizon. RMSSE is averaged over the series of each level
(lower is better; 1.0 = as bad as the in-sample one-step seasonal naive). Mean ± std over seeds.
`wins vs base` / `wins vs BU` = seeds where the method's all-series RMSSE is lower than the same
base model's unreconciled / bottom-up forecasts.
`gap` = largest relative parent-vs-sum-of-children mismatch seen in any forecast.

## base model: snaive

| method | total | region | store | all series | total WAPE | wins vs base | wins vs BU | gap |
|---|---|---|---|---|---|---|---|---|
| base | 1.154 ± 0.167 | 1.123 ± 0.142 | 1.020 ± 0.084 | 1.042 ± 0.093 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| bottom_up | 1.154 ± 0.167 | 1.123 ± 0.142 | 1.020 ± 0.084 | 1.042 ± 0.093 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| top_down | 1.154 ± 0.167 | 1.433 ± 0.202 | 1.131 ± 0.111 | 1.181 ± 0.123 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| ols | 1.154 ± 0.167 | 1.123 ± 0.142 | 1.020 ± 0.084 | 1.042 ± 0.093 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| wls_struct | 1.154 ± 0.167 | 1.123 ± 0.142 | 1.020 ± 0.084 | 1.042 ± 0.093 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| wls_var | 1.154 ± 0.167 | 1.123 ± 0.142 | 1.020 ± 0.084 | 1.042 ± 0.093 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| mint_shrink | 1.154 ± 0.167 | 1.123 ± 0.142 | 1.020 ± 0.084 | 1.042 ± 0.093 | 0.118 | 0/10 | 0/10 | 0.0e+00 |
| mint_sample | skipped: LinAlgError: sample covariance is singular (rank 20 < 25) | | | | | | | |

## base model: ridge

| method | total | region | store | all series | total WAPE | wins vs base | wins vs BU | gap |
|---|---|---|---|---|---|---|---|---|
| base | 0.924 ± 0.168 | 0.896 ± 0.115 | 0.811 ± 0.075 | 0.829 ± 0.083 | 0.095 | 0/10 | 9/10 | 6.2e-01 |
| bottom_up | 0.933 ± 0.153 | 0.944 ± 0.152 | 0.811 ± 0.075 | 0.837 ± 0.086 | 0.096 | 1/10 | 0/10 | 0.0e+00 |
| top_down | 0.924 ± 0.168 | 1.371 ± 0.199 | 1.103 ± 0.102 | 1.139 ± 0.116 | 0.095 | 0/10 | 0/10 | 0.0e+00 |
| ols | 0.918 ± 0.162 | 0.896 ± 0.121 | 0.824 ± 0.082 | 0.839 ± 0.090 | 0.094 | 2/10 | 4/10 | 0.0e+00 |
| wls_struct | 0.915 ± 0.154 | 0.904 ± 0.126 | 0.813 ± 0.076 | 0.832 ± 0.085 | 0.094 | 5/10 | 8/10 | 0.0e+00 |
| wls_var | 0.915 ± 0.152 | 0.900 ± 0.121 | 0.799 ± 0.073 | 0.819 ± 0.080 | 0.094 | 10/10 | 10/10 | 0.0e+00 |
| mint_shrink | 0.916 ± 0.152 | 0.894 ± 0.116 | 0.782 ± 0.069 | 0.805 ± 0.077 | 0.094 | 10/10 | 10/10 | 0.0e+00 |
| mint_sample | 0.927 ± 0.153 | 0.896 ± 0.112 | 0.779 ± 0.067 | 0.803 ± 0.074 | 0.095 | 10/10 | 10/10 | 0.0e+00 |

MinT shrinkage intensity λ ranged 0.031–0.061.
