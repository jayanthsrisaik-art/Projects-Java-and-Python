## Uniformity (any mode)
40000 draws per method; TV = total-variation distance between the observed frequencies and the uniform distribution over all valid draws. The reference row shows the noise floor of a perfectly uniform sampler at this sample size.

| instance | valid draws | method | TV distance to uniform | most / least frequent draw |
|---|---:|---|---:|---:|
| 4 people, no rules | 9 | reference: uniform pick from enumerated list | 0.005 | 1.04 |
| 4 people, no rules | 9 | names in a hat, restart on dead end (baseline) | 0.115 | 2.89 |
| 4 people, no rules | 9 | giftdraw rejection sampler | 0.006 | 1.05 |
| 4 people, no rules | 9 | giftdraw exact sampler | 0.007 | 1.05 |
| 6 people, 2 couples | 116 | reference: uniform pick from enumerated list | 0.021 | 1.37 |
| 6 people, 2 couples | 116 | names in a hat, restart on dead end (baseline) | 0.160 | 7.07 |
| 6 people, 2 couples | 116 | giftdraw rejection sampler | 0.021 | 1.40 |
| 6 people, 2 couples | 116 | giftdraw exact sampler | 0.025 | 1.31 |
| 7 people, household of 3 + 1 rule | 396 | reference: uniform pick from enumerated list | 0.040 | 1.68 |
| 7 people, household of 3 + 1 rule | 396 | names in a hat, restart on dead end (baseline) | 0.134 | 3.42 |
| 7 people, household of 3 + 1 rule | 396 | giftdraw rejection sampler | 0.038 | 1.81 |
| 7 people, household of 3 + 1 rule | 396 | giftdraw exact sampler | 0.041 | 1.81 |

## Names-in-a-hat baseline on tight rules
10 people, each pair forbidden with probability 0.6, only feasible instances kept.

| restart budget | instances (all feasible) | hat draw gave up | mean hat attempts when it succeeded | giftdraw failures |
|---:|---:|---:|---:|---:|
| 10 | 300 | 133 (44.3%) | 4.2 | 0 |
| 100 | 300 | 25 (8.3%) | 15.9 | 0 |
| 1000 | 300 | 2 (0.7%) | 28.9 | 0 |

## Changes after the draw
Mean number of *existing* givers whose recipient changes. Random groups with households of 1-4 and n/4 extra rules.

| mode | group size | event | giftdraw: givers whose recipient changed (mean / max) | full redraw (mean) | giftdraw method |
|---|---|---|---:|---:|---|
| any | 8-15 | someone withdraws | 1.34 / 2 | 9.37 | min_change 200 |
| any | 8-15 | someone joins late | 1.00 / 1 | 9.38 | splice 200 |
| any | 30-60 | someone withdraws | 1.11 / 2 | 43.15 | min_change 200 |
| any | 30-60 | someone joins late | 1.00 / 1 | 43.02 | splice 200 |
| cycle | 8-15 | someone withdraws | 1.48 / 3 | 9.69 | min_change 200 |
| cycle | 8-15 | someone joins late | 1.00 / 1 | 9.68 | splice 200 |
| cycle | 30-60 | someone withdraws | 1.04 / 3 | 42.34 | min_change 200 |
| cycle | 30-60 | someone joins late | 1.00 / 1 | 42.32 | splice 200 |

## Draw time

| participants | mode | method | median draw time (ms) |
|---:|---|---|---:|
| 16 | any | rejection | 45.0 |
| 16 | cycle | rejection | 0.2 |
| 200 | any | rejection | 23.0 |
| 200 | cycle | rejection | 31.8 |
