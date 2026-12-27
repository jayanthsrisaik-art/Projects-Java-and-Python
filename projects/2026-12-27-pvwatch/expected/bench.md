# pvwatch benchmark (measured)

Validation fleet seed 101 (thresholds tuned there), held-out test fleets [202, 303, 404], 40 sites x 365 days each, first 120 days fault-free commissioning.

## Held-out test fleets (pooled)

| method | params | events | recall | median delay (d) | false alert days /100 healthy | false episodes | per healthy site-year | cause acc. |
|---|---|---|---|---|---|---|---|---|
| zero_only | score<0.2 | 107 | 33 (30.8%) | 0 | 0.0 | 0 | 0.0 | - |
| prior | thr=0.89, k=2 | 107 | 100 (93.5%) | 1.0 | 0.402 | 25 | 0.386 | - |
| peer | thr=0.88, k=3 | 107 | 86 (80.4%) | 2.0 | 0.394 | 13 | 0.201 | - |
| ml | thr=0.92, k=3 | 107 | 96 (89.7%) | 2.0 | 0.11 | 8 | 0.124 | 0.885 |

## Recall by cause (pooled)

| method | outage | string_failure | soiling | shading | derate |
|---|---|---|---|---|---|
| zero_only | 33/33 | 0/26 | 0/24 | 0/13 | 0/11 |
| prior | 33/33 | 26/26 | 24/24 | 11/13 | 6/11 |
| peer | 33/33 | 23/26 | 23/24 | 6/13 | 1/11 |
| ml | 33/33 | 26/26 | 24/24 | 9/13 | 4/11 |

## Per test fleet

| method | seed | recall | false alert days /100 | false episodes |
|---|---|---|---|---|
| zero_only | 202 | 35.1% | 0.0 | 0 |
| zero_only | 303 | 18.2% | 0.0 | 0 |
| zero_only | 404 | 37.8% | 0.0 | 0 |
| prior | 202 | 91.9% | 0.502 | 10 |
| prior | 303 | 87.9% | 0.315 | 7 |
| prior | 404 | 100.0% | 0.393 | 8 |
| peer | 202 | 78.4% | 0.077 | 2 |
| peer | 303 | 75.8% | 0.881 | 7 |
| peer | 404 | 86.5% | 0.215 | 4 |
| ml | 202 | 89.2% | 0.064 | 2 |
| ml | 303 | 81.8% | 0.063 | 2 |
| ml | 404 | 97.3% | 0.203 | 4 |

## Diagnostic: best test recall at a matched false-episode budget

Not used for any choice above; shows each expected-energy model's quality independent of where its validation-tuned threshold happened to land.

| false episodes per healthy site-year <= | prior | peer | ml |
|---|---|---|---|
| 0.05 | 83.2% (thr=0.85, k=2) | 75.7% (thr=0.83, k=2) | 89.7% (thr=0.91, k=3) |
| 0.1 | 86.9% (thr=0.91, k=4) | 75.7% (thr=0.83, k=2) | 89.7% (thr=0.91, k=3) |
| 0.2 | 88.8% (thr=0.9, k=3) | 81.3% (thr=0.9, k=4) | 92.5% (thr=0.89, k=2) |
| 0.4 | 93.5% (thr=0.89, k=2) | 86.0% (thr=0.89, k=3) | 95.3% (thr=0.95, k=4) |

## ml cause diagnosis (true -> predicted, detected events)

- derate->derate: 4
- outage->outage: 33
- shading->shading: 9
- soiling->shading: 3
- soiling->soiling: 14
- soiling->string_failure: 7
- string_failure->soiling: 1
- string_failure->string_failure: 25

Runtime: 68.9 s
