# reorderly benchmark (measured)

Seeds: 0, 1, 2; 2000 synthetic users per seed; test = final order of 600 held-out users per seed.

## Basket F1 on test orders (mean over orders, then mean ± sd over seeds)

| method | F1 | precision | recall | items predicted |
|---|---|---|---|---|
| last_basket | 0.3661 ± 0.0586 | 0.3984 | 0.3986 | 4.37 |
| frequent_top_k | 0.5266 ± 0.0448 | 0.5420 | 0.5626 | 4.36 |
| oracle_repeat_items | 0.9057 ± 0.0229 | 0.9833 | 0.8574 | 3.73 |
| logreg+threshold | 0.5514 ± 0.0471 | 0.5495 | 0.6216 | 4.94 |
| logreg+expected_f1 | 0.5530 ± 0.0440 | 0.5217 | 0.6572 | 5.44 |
| gbm_no_cycle+threshold | 0.5806 ± 0.0458 | 0.5741 | 0.6580 | 4.99 |
| gbm_no_cycle+expected_f1 | 0.5848 ± 0.0427 | 0.5634 | 0.6747 | 5.19 |
| gbm+threshold | 0.5999 ± 0.0412 | 0.6140 | 0.6496 | 4.58 |
| gbm+expected_f1 | 0.5986 ± 0.0428 | 0.5888 | 0.6714 | 4.92 |

## Candidate classifier (test rows)

| model | ROC AUC | average precision | log loss | tuned threshold |
|---|---|---|---|---|
| logreg | 0.8981 | 0.6476 | 0.2588 | 0.35, 0.27, 0.25 |
| gbm_no_cycle | 0.9135 | 0.6686 | 0.2438 | 0.29, 0.28, 0.29 |
| gbm | 0.9205 | 0.6936 | 0.2333 | 0.32, 0.29, 0.30 |

## Per seed: gbm+expected_f1 minus frequent_top_k (paired bootstrap, 2000 resamples)

- seed 0: +0.0710 F1 (95% CI +0.0566 to +0.0855); test positive rate 0.191, mean true basket 4.18, 10.7 s
- seed 1: +0.0788 F1 (95% CI +0.0636 to +0.0938); test positive rate 0.131, mean true basket 4.24, 10.5 s
- seed 2: +0.0661 F1 (95% CI +0.0528 to +0.0793); test positive rate 0.134, mean true basket 4.65, 10.8 s
