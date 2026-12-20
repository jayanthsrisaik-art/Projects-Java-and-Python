# flaketriage benchmark

Seeds: [1, 2, 3] | target regression recall on validation repos: 0.95 | config: {"n_repos": 10, "n_commits": 300, "n_modules": 10, "tests_per_module": 12, "flaky_frac": 0.12, "regression_rate": 0.07, "intermittent_regression_frac": 0.2, "fix_prob": 0.35, "n_runners": 6, "outages_per_repo": 3, "outage_fail_prob": 0.04, "timeout_s": 30.0}

Test-repo results, mean over seeds with [min, max]. Positive class = regression.

| method | avg precision | ROC AUC | regression recall | missed regressions | flakes sent to rerun | flakes escalated | investigate precision |
|---|---|---|---|---|---|---|---|
| rerun_once | 0.585 [0.560, 0.629] | 0.895 [0.893, 0.898] | 0.938 [0.928, 0.955] | 13.3 [11.0, 16.0] | 0.853 [0.832, 0.864] | 131.7 [113.0, 165.0] | 0.611 [0.584, 0.659] |
| known_flaky_list | 0.635 [0.544, 0.715] | 0.874 [0.837, 0.906] | 0.824 [0.757, 0.868] | 37.3 [32.0, 44.0] | 0.923 [0.908, 0.944] | 67.0 [55.0, 76.0] | 0.726 [0.662, 0.793] |
| fail_rate | 0.517 [0.466, 0.574] | 0.819 [0.806, 0.835] | 0.906 [0.895, 0.914] | 20.3 [19.0, 22.0] | 0.356 [0.188, 0.506] | 569.7 [419.0, 675.0] | 0.261 [0.241, 0.279] |
| touches_module | 0.280 [0.263, 0.298] | 0.635 [0.615, 0.665] | 0.459 [0.424, 0.508] | 119.7 [89.0, 140.0] | 0.812 [0.806, 0.821] | 167.3 [152.0, 191.0] | 0.374 [0.350, 0.395] |
| logreg_truth_labels | 0.983 [0.964, 0.992] | 0.995 [0.990, 0.998] | 0.907 [0.876, 0.927] | 20.7 [15.0, 30.0] | 0.995 [0.989, 0.998] | 4.3 [2.0, 9.0] | 0.977 [0.949, 0.991] |
| hgb_truth_labels | 0.983 [0.962, 0.993] | 0.994 [0.986, 0.998] | 0.923 [0.917, 0.927] | 16.7 [15.0, 18.0] | 0.992 [0.986, 0.996] | 7.0 [3.0, 12.0] | 0.964 [0.933, 0.986] |
| hgb_retry_labels | 0.956 [0.941, 0.965] | 0.972 [0.969, 0.980] | 0.907 [0.856, 0.936] | 21.0 [13.0, 35.0] | 0.978 [0.961, 0.998] | 18.3 [2.0, 33.0] | 0.914 [0.836, 0.991] |
| hgb_retry_labels_retry_threshold | 0.956 [0.941, 0.965] | 0.972 [0.969, 0.980] | 0.990 [0.974, 1.000] | 2.3 [0.0, 6.0] | 0.233 [0.144, 0.369] | 684.0 [524.0, 801.0] | 0.245 [0.199, 0.303] |
| hgb_then_rerun | 0.601 [0.573, 0.646] | 0.913 [0.911, 0.916] | 0.982 [0.966, 0.996] | 4.0 [1.0, 8.0] | 0.845 [0.826, 0.860] | 138.7 [116.0, 171.0] | 0.609 [0.580, 0.661] |

New failures only (the test passed on the previous commit's run): the case where triage matters most. Same thresholds as above.

| method | avg precision | regression recall | missed regressions | flakes sent to rerun | flakes escalated |
|---|---|---|---|---|---|
| rerun_once | 0.398 [0.374, 0.427] | 0.907 [0.897, 0.915] | 8.3 [7.0, 9.0] | 0.857 [0.838, 0.875] | 110.0 [90.0, 136.0] |
| known_flaky_list | 0.452 [0.409, 0.525] | 0.821 [0.805, 0.840] | 16.0 [15.0, 17.0] | 0.912 [0.896, 0.934] | 66.3 [55.0, 75.0] |
| fail_rate | 0.502 [0.460, 0.573] | 0.981 [0.976, 0.989] | 1.7 [1.0, 2.0] | 0.335 [0.179, 0.479] | 507.3 [381.0, 592.0] |
| touches_module | 0.265 [0.222, 0.288] | 0.738 [0.640, 0.793] | 24.0 [17.0, 36.0] | 0.816 [0.811, 0.825] | 141.0 [128.0, 159.0] |
| logreg_truth_labels | 0.967 [0.957, 0.975] | 0.849 [0.760, 0.902] | 14.0 [8.0, 24.0] | 0.995 [0.990, 0.998] | 3.7 [2.0, 7.0] |
| hgb_truth_labels | 0.964 [0.949, 0.971] | 0.865 [0.830, 0.890] | 12.3 [9.0, 17.0] | 0.992 [0.986, 0.997] | 6.0 [2.0, 10.0] |
| hgb_retry_labels | 0.899 [0.873, 0.924] | 0.842 [0.690, 0.939] | 15.0 [5.0, 31.0] | 0.979 [0.960, 0.998] | 15.3 [2.0, 29.0] |
| hgb_retry_labels_retry_threshold | 0.899 [0.873, 0.924] | 0.989 [0.966, 1.000] | 1.0 [0.0, 3.0] | 0.244 [0.155, 0.388] | 580.3 [441.0, 682.0] |
| hgb_then_rerun | 0.428 [0.405, 0.472] | 0.981 [0.976, 0.990] | 1.7 [1.0, 2.0] | 0.849 [0.831, 0.872] | 116.0 [92.0, 142.0] |

Ablation (logistic regression retrained without one signal group; test average precision, mean over seeds):

| removed group | all failures | new failures |
|---|---|---|
| none | 0.983 | 0.967 |
| test_history | 0.958 | 0.927 |
| retry_history | 0.954 | 0.917 |
| diff | 0.984 | 0.964 |
| run_context | 0.982 | 0.965 |
| failure_text | 0.957 | 0.876 |

Per seed:

- seed 1: 5342 reports, failures {'train': 2720, 'val': 934, 'test': 1226}, causes {'flake': 3625, 'infra': 146, 'regression': 1109}, test regression share 0.1982, retry-label error rate (train) 0.1099, new failures in test 940 (regression share 0.1064), reruns per failure {'rerun_once': 1.0, 'hgb_then_rerun': 0.8116}, cold start (<10 prior runs, logreg) {'failures': 58, 'regressions': 20, 'threshold': 0.896026, 'regression_recall': 0.55, 'investigate_precision': 1.0, 'missed_regressions': 9, 'flakes_sent_to_rerun': 1.0, 'flakes_escalated': 0, 'investigations': 11}, 13.01 s
- seed 2: 5400 reports, failures {'train': 3221, 'val': 1017, 'test': 1030}, causes {'flake': 4184, 'infra': 156, 'regression': 928}, test regression share 0.1757, retry-label error rate (train) 0.1226, new failures in test 813 (regression share 0.1009), reruns per failure {'rerun_once': 1.0, 'hgb_then_rerun': 0.8272}, cold start (<10 prior runs, logreg) {'failures': 43, 'regressions': 7, 'threshold': 0.59614, 'regression_recall': 0.7143, 'investigate_precision': 1.0, 'missed_regressions': 2, 'flakes_sent_to_rerun': 1.0, 'flakes_escalated': 0, 'investigations': 5}, 12.44 s
- seed 3: 5355 reports, failures {'train': 3338, 'val': 729, 'test': 1065}, causes {'flake': 3842, 'infra': 211, 'regression': 1079}, test regression share 0.2197, retry-label error rate (train) 0.1207, new failures in test 808 (regression share 0.1077), reruns per failure {'rerun_once': 1.0, 'hgb_then_rerun': 0.7934}, cold start (<10 prior runs, logreg) {'failures': 56, 'regressions': 21, 'threshold': 0.72097, 'regression_recall': 0.8095, 'investigate_precision': 1.0, 'missed_regressions': 4, 'flakes_sent_to_rerun': 1.0, 'flakes_escalated': 0, 'investigations': 17}, 11.42 s
