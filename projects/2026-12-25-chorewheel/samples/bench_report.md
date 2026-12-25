# chorewheel benchmark (5 seeds: 1..5, 26 weeks, 5 members, 9 chores)

Means over seeds. Balance = minutes done minus fair share of chores the member could do.
Load spread = max/min of minutes done per day at home among the 4 unrestricted full-share members (1.00 = even);
it does not use the ledger, so it is an independent check.
Churn = share of next-7-day assignments that changed since the previous day's plan.

| planner | final max abs balance (min) | worst seed | mean max abs balance over time | load spread | churn | unassigned |
|---|---:|---:|---:|---:|---:|---:|
| wheel | 1110.5 | 1208.2 | 540.6 | 1.594 | 0.7% | 0.0 |
| round_robin | 808.4 | 941.8 | 394.8 | 1.100 | 3.1% | 0.0 |
| balanced | 12.0 | 21.7 | 19.5 | 1.035 | 9.6% | 0.0 |
| balanced+sticky15 | 14.6 | 20.2 | 21.6 | 1.037 | 3.6% | 0.0 |
| balanced+sticky30 | 23.2 | 38.2 | 24.9 | 1.037 | 2.1% | 0.0 |
