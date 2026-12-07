# skewjoin benchmark (16 partitions, seeds [0, 1, 2])

Means over seeds. `imbalance` = slowest partition work / mean partition work (1.00 is perfect). Work = input rows + output rows per partition. Seconds are measured per partition on one process (straggler proxy).

## factdim (LEFT join, 200,000 x 40,000 rows)

| strategy | correct | imbalance | max partition work | shuffled rows | max partition s | total join s | plan s | hot keys | est. max error |
|---|---|---|---|---|---|---|---|---|---|
| hash | yes | 3.27 | 89,809 | 240,000 | 0.0272 | 0.155 | 0.000 | 0.0 | – |
| blanket-salt x8 | yes | 1.11 | 49,968 | 520,000 | 0.0496 | 0.290 | 0.000 | 0.0 | – |
| broadcast right | yes | 1.00 | 65,002 | 840,000 | 0.0704 | 0.493 | 0.000 | 0.0 | – |
| skewjoin 10% sample, no exact pass | yes | 1.40 | 38,626 | 240,024 | 0.0273 | 0.176 | 0.081 | 6.0 | 29.8% |
| skewjoin 1% sample | yes | 1.08 | 29,566 | 240,022 | 0.0251 | 0.192 | 0.076 | 7.3 | 10.6% |
| skewjoin 10% sample | yes | 1.06 | 29,084 | 240,021 | 0.0223 | 0.171 | 0.142 | 7.3 | 2.9% |
| skewjoin exact counts | yes | 1.04 | 28,563 | 240,027 | 0.0254 | 0.181 | 0.512 | 9.0 | 0.1% |

## factfact (INNER join, 40,000 x 4,000 rows)

| strategy | correct | imbalance | max partition work | shuffled rows | max partition s | total join s | plan s | hot keys | est. max error |
|---|---|---|---|---|---|---|---|---|---|
| hash | yes | 10.96 | 2,477,625 | 44,000 | 0.4319 | 0.678 | 0.000 | 0.0 | – |
| blanket-salt x8 | yes | 1.77 | 403,227 | 72,000 | 0.0726 | 0.615 | 0.000 | 0.0 | – |
| broadcast right | yes | 1.06 | 242,852 | 104,000 | 0.0510 | 0.621 | 0.000 | 0.0 | – |
| skewjoin 10% sample, no exact pass | yes | 1.12 | 253,980 | 55,174 | 0.0406 | 0.518 | 0.011 | 7.3 | 1.8% |
| skewjoin 1% sample | yes | 1.17 | 265,284 | 53,382 | 0.0494 | 0.642 | 0.010 | 5.3 | 7.6% |
| skewjoin 10% sample | yes | 1.07 | 241,883 | 55,251 | 0.0518 | 0.658 | 0.019 | 7.7 | 0.2% |
| skewjoin exact counts | yes | 1.07 | 241,883 | 55,251 | 0.0507 | 0.668 | 0.037 | 7.7 | 0.1% |

## uniform (INNER join, 40,000 x 4,000 rows)

| strategy | correct | imbalance | max partition work | shuffled rows | max partition s | total join s | plan s | hot keys | est. max error |
|---|---|---|---|---|---|---|---|---|---|
| hash | yes | 1.07 | 6,478 | 44,000 | 0.0022 | 0.033 | 0.000 | 0.0 | – |
| blanket-salt x8 | yes | 1.02 | 7,968 | 72,000 | 0.0033 | 0.041 | 0.000 | 0.0 | – |
| broadcast right | yes | 1.01 | 9,951 | 104,000 | 0.0072 | 0.049 | 0.000 | 0.0 | – |
| skewjoin 10% sample, no exact pass | yes | 1.07 | 6,478 | 44,000 | 0.0025 | 0.032 | 0.027 | 0.0 | 11.8% |
| skewjoin 1% sample | yes | 1.07 | 6,478 | 44,000 | 0.0020 | 0.030 | 0.014 | 0.0 | 18.6% |
| skewjoin 10% sample | yes | 1.07 | 6,478 | 44,000 | 0.0022 | 0.031 | 0.032 | 0.0 | 19.9% |
| skewjoin exact counts | yes | 1.07 | 6,478 | 44,000 | 0.0025 | 0.032 | 0.046 | 0.0 | 0.0% |
