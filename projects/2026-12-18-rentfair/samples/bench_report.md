# rentfair benchmark (seed 0)

Envy is measured in whole cents with the maximin rule's welfare-maximising assignment for every rule. 'Min utility' is the worst-off housemate's surplus (value of their room minus its price).

## 3 housemates (2000 households)

| rule | households with envy > 1¢ | mean max envy | worst envy | mean min utility | households with a negative price |
|---|---:|---:|---:|---:|---:|
| equal | 69.6% | $494.76 | $3001.81 | $-126.79 | 0 |
| mean-bid | 47.2% | $70.92 | $961.63 | $146.10 | 0 |
| ef-favour-first | 0.0% | $0.00 | $0.01 | $110.55 | 57 |
| maximin-allow-negative | 0.0% | $0.00 | $0.01 | $321.58 | 27 |
| maximin | 0.0% | $0.00 | $0.01 | $319.69 | 0 |

maximin: exactly envy-free after rounding to cents in 99.6% of households.

## 4 housemates (2000 households)

| rule | households with envy > 1¢ | mean max envy | worst envy | mean min utility | households with a negative price |
|---|---:|---:|---:|---:|---:|
| equal | 84.2% | $694.03 | $4175.15 | $-140.74 | 0 |
| mean-bid | 74.2% | $163.76 | $1678.37 | $139.88 | 0 |
| ef-favour-first | 0.0% | $0.00 | $0.01 | $195.92 | 123 |
| maximin-allow-negative | 0.0% | $0.00 | $0.01 | $411.74 | 85 |
| maximin | 0.0% | $0.00 | $0.01 | $404.10 | 0 |

maximin: exactly envy-free after rounding to cents in 99.0% of households.

## 5 housemates (2000 households)

| rule | households with envy > 1¢ | mean max envy | worst envy | mean min utility | households with a negative price |
|---|---:|---:|---:|---:|---:|
| equal | 91.0% | $862.76 | $4411.23 | $-144.62 | 0 |
| mean-bid | 88.7% | $272.35 | $2496.50 | $144.06 | 0 |
| ef-favour-first | 0.0% | $0.00 | $0.01 | $271.70 | 166 |
| maximin-allow-negative | 0.0% | $0.00 | $0.01 | $497.51 | 141 |
| maximin | 0.0% | $0.00 | $0.01 | $481.37 | 2 |

maximin: exactly envy-free after rounding to cents in 99.2% of households.

## 6 housemates (2000 households)

| rule | households with envy > 1¢ | mean max envy | worst envy | mean min utility | households with a negative price |
|---|---:|---:|---:|---:|---:|
| equal | 95.5% | $1047.15 | $6096.66 | $-148.78 | 0 |
| mean-bid | 95.3% | $379.89 | $2640.23 | $136.48 | 0 |
| ef-favour-first | 0.0% | $0.00 | $0.01 | $331.95 | 219 |
| maximin-allow-negative | 0.0% | $0.00 | $0.01 | $550.71 | 217 |
| maximin | 0.0% | $0.00 | $0.01 | $525.23 | 1 |

maximin: exactly envy-free after rounding to cents in 99.0% of households.

Solve time per household: median 0.12 ms, p99 0.38 ms (pure Python, includes rounding search).
