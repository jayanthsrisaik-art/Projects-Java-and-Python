Profile: stress, seeds: [101, 102, 103, 104, 105, 106, 107, 108, 109, 110]

| metric | payoutrec P | payoutrec R | baseline P | baseline R | payoutrec tp/fp/fn | baseline tp/fp/fn |
|---|---|---|---|---|---|---|
| order_links | 1.000 | 1.000 | 0.996 | 0.426 | 1555/0/0 | 662/3/893 |
| deposit_links | 1.000 | 0.977 | 1.000 | 0.454 | 256/0/6 | 119/0/143 |
| exceptions | 0.881 | 1.000 | 0.037 | 0.865 | 89/12/0 | 77/2020/12 |
| exc:amount_mismatch | 1.000 | 1.000 | 1.000 | 0.143 | 7/0/0 | 1/0/6 |
| exc:charge_without_order | 1.000 | 1.000 | 0.022 | 1.000 | 20/0/0 | 20/893/0 |
| exc:deposit_amount_mismatch | 1.000 | 1.000 | 1.000 | 0.000 | 3/0/0 | 0/0/3 |
| exc:duplicate_charge | 1.000 | 1.000 | 1.000 | 0.000 | 3/0/0 | 0/0/3 |
| exc:order_without_charge | 1.000 | 1.000 | 0.023 | 1.000 | 21/0/0 | 21/890/0 |
| exc:payout_not_deposited | 0.625 | 1.000 | 0.069 | 1.000 | 10/6/0 | 10/134/0 |
| exc:payout_total_mismatch | 1.000 | 1.000 | 1.000 | 1.000 | 15/0/0 | 15/0/0 |
| exc:unexplained_deposit | 0.625 | 1.000 | 0.088 | 1.000 | 10/6/0 | 10/103/0 |
