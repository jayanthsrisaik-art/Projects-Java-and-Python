# payband benchmark

Held-out synthetic seeds [11, 12, 13, 14, 15] (2,000 jobs each); numbers are means over seeds. Dev seeds 1-3 were used to tune the parser and dedupe threshold and are not included. Runtime 43s.

## 1. Salary parsing

| parser | exact fields | annual mid within 1% | annual mid off by >=2x | abstains on undisclosed |
|---|---|---|---|---|
| payband | 1.000 | 1.000 | 0.000 | 1.000 |
| naive | 0.352 | 0.429 | 0.344 | 1.000 |

## 2. Repost clustering (pairwise)

| method | precision | recall | F1 | clusters (true) |
|---|---|---|---|---|
| containment_0.8_best_match (payband) | 0.972 | 0.999 | 0.986 | 1978 (2000) |
| containment_0.8_single_linkage | 0.938 | 1.000 | 0.968 | 1965 (2000) |
| jaccard_0.4_single_linkage | 0.881 | 1.000 | 0.937 | 1924 (2000) |
| exact_company_title_location | 0.662 | 0.299 | 0.412 | 2912 (2000) |

## 3. Estimation: disclosed jobs, job-level split

Test jobs whose true job is also in train (dedupe misses): 0.0 of 210 on average.

| model | n | MdAPE | mean abs log err | within 10% | median bias | 80% interval coverage | width hi/lo |
|---|---|---|---|---|---|---|---|
| global_median | 210 | 0.414 | 0.537 | 0.104 | +0.025 | nan | nan |
| backoff_median | 210 | 0.140 | 0.204 | 0.381 | +0.029 | nan | nan |
| ridge_no_company | 210 | 0.097 | 0.112 | 0.524 | -0.006 | 0.820 | 1.47 |
| ridge | 210 | 0.083 | 0.101 | 0.595 | -0.008 | 0.867 | 1.48 |
| ridge_job_calibrated | 210 | 0.079 | 0.097 | 0.597 | -0.008 | 0.807 | 1.38 |

## 4. Estimation: companies never seen in training

| model | n | MdAPE | mean abs log err | within 10% | median bias | 80% interval coverage | width hi/lo |
|---|---|---|---|---|---|---|---|
| global_median | 206 | 0.418 | 0.523 | 0.119 | +0.029 | nan | nan |
| backoff_median | 206 | 0.153 | 0.212 | 0.357 | +0.053 | nan | nan |
| ridge_no_company | 206 | 0.107 | 0.122 | 0.476 | +0.019 | 0.816 | 1.49 |
| ridge | 206 | 0.101 | 0.120 | 0.486 | +0.022 | 0.824 | 1.49 |
| ridge_job_calibrated | 206 | 0.102 | 0.119 | 0.492 | +0.017 | 0.700 | 1.36 |

## 5. Estimation: jobs that never disclosed pay (synthetic truth)

Disclosure is missing-not-at-random in the generator (better-paid and non-US jobs disclose less).

| model | n | MdAPE | mean abs log err | within 10% | median bias | 80% interval coverage | width hi/lo |
|---|---|---|---|---|---|---|---|
| ridge | 955 | 0.082 | 0.103 | 0.588 | -0.017 | 0.842 | 1.45 |
| backoff_median | 955 | 0.148 | 0.221 | 0.354 | +0.022 | nan | nan |

## 6. Leaky posting-level split

59.1% of test postings have a repost of the same job in train.

| model | n | MdAPE | mean abs log err | within 10% | median bias | 80% interval coverage | width hi/lo |
|---|---|---|---|---|---|---|---|
| all test postings | 354 | 0.060 | 0.080 | 0.718 | -0.005 | 0.930 | 1.51 |
| postings whose job twin is in train | 209 | 0.051 | 0.069 | 0.791 | -0.001 | nan | nan |
| postings with no twin in train | 145 | 0.077 | 0.095 | 0.611 | -0.011 | nan | nan |
