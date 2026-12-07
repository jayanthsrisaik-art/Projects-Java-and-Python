# skewjoin benchmark (16 partitions, seeds [0, 1, 2])

Means over seeds. `imbalance` = slowest partition work / mean partition work (1.00 is perfect). Work = input rows + output rows per partition. Seconds are measured per partition on one process (straggler proxy).

## factdim (LEFT join, 200,000 x 40,000 rows)

| strategy | correct | imbalance | max partition work | shuffled rows | max partition s | total join s | plan s | hot keys | est. max error |
|---|---|---|---|---|---|---|---|---|---|
| hash | yes | 3.27 | 89,809 | 240,000 | 0.0299 | 0.161 | 0.000 | 0.0 | – |
| blanket-salt x8 | yes | 1.11 | 49,968 | 520,000 | 0.0455 | 0.264 | 0.000 | 0.0 | – |
| broadcast right | yes | 1.00 | 65,002 | 840,000 | 0.0782 | 0.471 | 0.000 | 0.0 | – |
| skewjoin 10% sample, no exact pass | yes | 1.40 | 38,626 | 240,024 | 0.0268 | 0.202 | 0.069 | 6.0 | 29.8% |
| skewjoin 1% sample | yes | 1.08 | 29,566 | 240,022 | 0.0224 | 0.184 | 0.061 | 7.3 | 10.6% |
| skewjoin 10% sample | yes | 1.06 | 29,084 | 240,021 | 0.0252 | 0.197 | 0.096 | 7.3 | 2.9% |
| skewjoin exact counts | yes | 1.04 | 28,563 | 240,027 | 0.0208 | 0.167 | 0.296 | 9.0 | 0.1% |

## factfact (INNER join, 40,000 x 4,000 rows)

| strategy | correct | imbalance | max partition work | shuffled rows | max partition s | total join s | plan s | hot keys | est. max error |
|---|---|---|---|---|---|---|---|---|---|
| hash | yes | 10.96 | 2,477,625 | 44,000 | 0.3951 | 0.550 | 0.000 | 0.0 | – |
| blanket-salt x8 | yes | 1.77 | 403,227 | 72,000 | 0.0716 | 0.532 | 0.000 | 0.0 | – |
| broadcast right | yes | 1.06 | 242,852 | 104,000 | 0.0374 | 0.516 | 0.000 | 0.0 | – |
| skewjoin 10% sample, no exact pass | yes | 1.12 | 253,980 | 55,174 | 0.0381 | 0.488 | 0.011 | 7.3 | 1.8% |
| skewjoin 1% sample | yes | 1.17 | 265,284 | 53,382 | 0.0446 | 0.544 | 0.008 | 5.3 | 7.6% |
| skewjoin 10% sample | yes | 1.07 | 241,883 | 55,251 | 0.0376 | 0.462 | 0.018 | 7.7 | 0.2% |
| skewjoin exact counts | yes | 1.07 | 241,883 | 55,251 | 0.0405 | 0.490 | 0.022 | 7.7 | 0.1% |

## uniform (INNER join, 40,000 x 4,000 rows)

| strategy | correct | imbalance | max partition work | shuffled rows | max partition s | total join s | plan s | hot keys | est. max error |
|---|---|---|---|---|---|---|---|---|---|
| hash | yes | 1.07 | 6,478 | 44,000 | 0.0020 | 0.026 | 0.000 | 0.0 | – |
| blanket-salt x8 | yes | 1.02 | 7,968 | 72,000 | 0.0026 | 0.033 | 0.000 | 0.0 | – |
| broadcast right | yes | 1.01 | 9,951 | 104,000 | 0.0049 | 0.032 | 0.000 | 0.0 | – |
| skewjoin 10% sample, no exact pass | yes | 1.07 | 6,478 | 44,000 | 0.0016 | 0.023 | 0.015 | 0.0 | 11.8% |
| skewjoin 1% sample | yes | 1.07 | 6,478 | 44,000 | 0.0017 | 0.023 | 0.008 | 0.0 | 18.6% |
| skewjoin 10% sample | yes | 1.07 | 6,478 | 44,000 | 0.0018 | 0.024 | 0.019 | 0.0 | 19.9% |
| skewjoin exact counts | yes | 1.07 | 6,478 | 44,000 | 0.0018 | 0.025 | 0.033 | 0.0 | 0.0% |
