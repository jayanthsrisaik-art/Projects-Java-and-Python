# cartsync benchmark

4 phones, 20 simulated minutes, an action every ~20 s per phone, offline windows (mean 90 s off / 120 s on), 10% of sync responses lost, 20 seeds per scenario. Same schedule for every strategy. Cells: mean [min–max] per run.

Overwritten = fields that ended on an edit someone had already seen and replaced (or whose edits vanished). Qty error = sum over visible items of |shown − intended| where intended is the sum of every tap. Stale wins = concurrent edits where the one made >5 s later in real time lost.

## synced clocks

| strategy | writes | fields with ≥2 edits | overwritten | qty error | items with wrong qty | stale wins / concurrent | converged |
|---|---|---|---|---|---|---|---|
| cartsync | 266 | 35.5 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| hlc_nocorr | 266 | 35.5 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| wallclock | 267 | 35.1 | 0.0 [0–0] | 5.7 [0–14] | 4.0 [0–10] | 0 / 157 | 20/20 |
| whole_item | 267 | 35.5 | 13.5 [5–24] | 11.2 [4–21] | 6.8 [3–12] | 40 / 118 | 20/20 |

## typical skew (sd 15 s)

| strategy | writes | fields with ≥2 edits | overwritten | qty error | items with wrong qty | stale wins / concurrent | converged |
|---|---|---|---|---|---|---|---|
| cartsync | 266 | 35.5 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| hlc_nocorr | 267 | 33.5 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 9 / 107 | 20/20 |
| wallclock | 267 | 35.4 | 0.6 [0–2] | 6.2 [1–14] | 4.5 [1–10] | 4 / 155 | 20/20 |
| whole_item | 267 | 35.5 | 13.5 [5–24] | 11.2 [4–21] | 6.8 [3–12] | 40 / 118 | 20/20 |

## one phone 3 min behind

| strategy | writes | fields with ≥2 edits | overwritten | qty error | items with wrong qty | stale wins / concurrent | converged |
|---|---|---|---|---|---|---|---|
| cartsync | 266 | 35.5 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 0 / 111 | 20/20 |
| hlc_nocorr | 267 | 35.2 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 12 / 101 | 20/20 |
| wallclock | 267 | 35.5 | 2.9 [0–6] | 8.4 [2–17] | 5.6 [2–11] | 22 / 147 | 20/20 |
| whole_item | 267 | 35.5 | 13.5 [5–24] | 11.2 [4–21] | 6.8 [3–12] | 40 / 118 | 20/20 |

## one phone 3 min ahead

| strategy | writes | fields with ≥2 edits | overwritten | qty error | items with wrong qty | stale wins / concurrent | converged |
|---|---|---|---|---|---|---|---|
| cartsync | 266 | 35.8 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 0 / 109 | 20/20 |
| hlc_nocorr | 267 | 34.5 | 0.0 [0–0] | 0.0 [0–0] | 0.0 [0–0] | 31 / 103 | 20/20 |
| wallclock | 267 | 34.9 | 2.6 [0–6] | 8.8 [3–16] | 5.3 [2–12] | 30 / 136 | 20/20 |
| whole_item | 267 | 35.5 | 13.5 [5–24] | 11.2 [4–21] | 6.8 [3–12] | 40 / 118 | 20/20 |
