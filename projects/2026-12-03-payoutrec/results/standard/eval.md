Profile: standard, seeds: [101, 102, 103, 104, 105, 106, 107, 108, 109, 110]

| metric | payoutrec P | payoutrec R | baseline P | baseline R | payoutrec tp/fp/fn | baseline tp/fp/fn |
|---|---|---|---|---|---|---|
| order_links | 1.000 | 1.000 | 1.000 | 0.596 | 13494/0/0 | 8037/1/5457 |
| deposit_links | 1.000 | 1.000 | 1.000 | 0.704 | 270/0/0 | 190/0/80 |
| exceptions | 1.000 | 1.000 | 0.022 | 0.752 | 339/0/0 | 255/11066/84 |
| exc:amount_mismatch | 1.000 | 1.000 | 1.000 | 0.693 | 75/0/0 | 52/0/23 |
| exc:charge_without_order | 1.000 | 1.000 | 0.004 | 1.000 | 20/0/0 | 20/5472/0 |
| exc:deposit_amount_mismatch | 1.000 | 1.000 | 1.000 | 0.000 | 11/0/0 | 0/0/11 |
| exc:duplicate_charge | 1.000 | 1.000 | 1.000 | 0.000 | 50/0/0 | 0/0/50 |
| exc:order_without_charge | 1.000 | 1.000 | 0.026 | 1.000 | 148/0/0 | 148/5456/0 |
| exc:payout_not_deposited | 1.000 | 1.000 | 0.123 | 1.000 | 10/0/0 | 10/71/0 |
| exc:payout_total_mismatch | 1.000 | 1.000 | 1.000 | 1.000 | 15/0/0 | 15/0/0 |
| exc:unexplained_deposit | 1.000 | 1.000 | 0.130 | 1.000 | 10/0/0 | 10/67/0 |
