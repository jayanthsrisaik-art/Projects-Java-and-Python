# colzone benchmark

Synthetic clickstream: 200,000 rows, seed 7, row group size 10,000, 20 row groups, median of 3 runs. Python 3.13.18.

## File size

| layout | bytes | vs CSV | write s |
|---|---:|---:|---:|
| CSV | 10,467,012 | 1.000 | – |
| CSV + gzip -6 | 2,584,669 | 0.247 | – |
| plain (no encodings/zlib, no stats) | 10,165,228 | 0.971 | 0.24 |
| encoded, no stats | 1,444,063 | 0.138 | 1.04 |
| encoded + zone maps | 1,444,818 | 0.138 | 1.04 |
| encoded + zone maps + bloom | 1,705,383 | 0.163 | 1.42 |
| sorted by country,ts + zone maps + bloom | 2,027,833 | 0.194 | 1.76 |

Encodings chosen per column (encoded + zone maps + bloom):

| column | encodings (row groups) | data bytes | bloom bytes |
|---|---|---:|---:|
| event_id | DELTA×20 | 118 | 0 |
| ts | DELTA×20 | 300,160 | 0 |
| event_date | RLE+zlib×20 | 1,515 | 0 |
| user_id | FOR+zlib×20 | 351,993 | 157,555 |
| country | DICT+zlib×20 | 84,915 | 0 |
| event_type | DICT+zlib×20 | 36,011 | 0 |
| sku | DICT+zlib×20 | 562,088 | 101,143 |
| amount | PLAIN+zlib×20 | 83,863 | 0 |

## Queries

Bytes read include the footer. `groups` = row groups whose column chunks were read. Every result was compared with SQLite (`ok`).

### one day, 3 cols: `ts BETWEEN 1794960000 AND 1795046399` → `event_id,user_id,amount`

6,665 matching rows.

| layout | bytes read | % of file | % of CSV | groups | ms | ok |
|---|---:|---:|---:|---:|---:|:-:|
| CSV full parse (1 run) | 10,467,012 | 100.0 | 100.0 | – | 334 | ✓ |
| plain (no encodings/zlib, no stats) | 1,962,718 | 19.3 | 18.75 | 20/20 | 23 | ✓ |
| encoded, no stats | 367,143 | 25.4 | 3.51 | 20/20 | 61 | ✓ |
| encoded + zone maps | 97,754 | 6.8 | 0.93 | 2/20 | 15 | ✓ |
| encoded + zone maps + bloom | 99,621 | 5.8 | 0.95 | 2/20 | 15 | ✓ |
| sorted by country,ts + zone maps + bloom | 811,355 | 40.0 | 7.75 | 13/20 | 99 | ✓ |

### rare country: `country = 'IS'` → all columns

103 matching rows.

| layout | bytes read | % of file | % of CSV | groups | ms | ok |
|---|---:|---:|---:|---:|---:|:-:|
| CSV full parse (1 run) | 10,467,012 | 100.0 | 100.0 | – | 360 | ✓ |
| plain (no encodings/zlib, no stats) | 10,165,228 | 100.0 | 97.12 | 20/20 | 211 | ✓ |
| encoded, no stats | 1,444,063 | 100.0 | 13.80 | 20/20 | 221 | ✓ |
| encoded + zone maps | 1,444,818 | 100.0 | 13.80 | 20/20 | 221 | ✓ |
| encoded + zone maps + bloom | 1,446,685 | 84.8 | 13.82 | 20/20 | 222 | ✓ |
| sorted by country,ts + zone maps + bloom | 127,965 | 6.3 | 1.22 | 1/20 | 13 | ✓ |

### point lookup user: `user_id = 16352` → all columns

2 matching rows.

| layout | bytes read | % of file | % of CSV | groups | ms | ok |
|---|---:|---:|---:|---:|---:|:-:|
| CSV full parse (1 run) | 10,467,012 | 100.0 | 100.0 | – | 342 | ✓ |
| plain (no encodings/zlib, no stats) | 2,478,052 | 24.4 | 23.67 | 20/20 | 37 | ✓ |
| encoded, no stats | 482,165 | 33.4 | 4.61 | 20/20 | 69 | ✓ |
| encoded + zone maps | 482,920 | 33.4 | 4.61 | 20/20 | 69 | ✓ |
| encoded + zone maps + bloom | 325,498 | 19.1 | 3.11 | 2/20 | 22 | ✓ |
| sorted by country,ts + zone maps + bloom | 361,413 | 17.8 | 3.45 | 2/20 | 24 | ✓ |

### sku purchases: `sku = 'SKU-01234' AND event_type = 'purchase'` → `ts,user_id,amount`

7 matching rows.

| layout | bytes read | % of file | % of CSV | groups | ms | ok |
|---|---:|---:|---:|---:|---:|:-:|
| CSV full parse (1 run) | 10,467,012 | 100.0 | 100.0 | – | 333 | ✓ |
| plain (no encodings/zlib, no stats) | 3,886,906 | 38.2 | 37.13 | 20/20 | 125 | ✓ |
| encoded, no stats | 838,686 | 58.1 | 8.01 | 20/20 | 125 | ✓ |
| encoded + zone maps | 839,441 | 58.1 | 8.02 | 20/20 | 126 | ✓ |
| encoded + zone maps + bloom | 886,330 | 52.0 | 8.47 | 18/20 | 117 | ✓ |
| sorted by country,ts + zone maps + bloom | 899,169 | 44.3 | 8.59 | 18/20 | 117 | ✓ |

### large amounts: `amount > 1000` → `event_id,amount`

0 matching rows.

| layout | bytes read | % of file | % of CSV | groups | ms | ok |
|---|---:|---:|---:|---:|---:|:-:|
| CSV full parse (1 run) | 10,467,012 | 100.0 | 100.0 | – | 321 | ✓ |
| plain (no encodings/zlib, no stats) | 210,420 | 2.1 | 2.01 | 20/20 | 25 | ✓ |
| encoded, no stats | 107,263 | 7.4 | 1.02 | 20/20 | 25 | ✓ |
| encoded + zone maps | 24,155 | 1.7 | 0.23 | 0/20 | 0 | ✓ |
| encoded + zone maps + bloom | 26,022 | 1.5 | 0.25 | 0/20 | 0 | ✓ |
| sorted by country,ts + zone maps + bloom | 26,051 | 1.3 | 0.25 | 0/20 | 0 | ✓ |

### revenue column only: `event_type = 'purchase'` → `amount`

16,104 matching rows.

| layout | bytes read | % of file | % of CSV | groups | ms | ok |
|---|---:|---:|---:|---:|---:|:-:|
| CSV full parse (1 run) | 10,467,012 | 100.0 | 100.0 | – | 345 | ✓ |
| plain (no encodings/zlib, no stats) | 1,282,998 | 12.6 | 12.26 | 20/20 | 84 | ✓ |
| encoded, no stats | 143,274 | 9.9 | 1.37 | 20/20 | 48 | ✓ |
| encoded + zone maps | 144,029 | 10.0 | 1.38 | 20/20 | 48 | ✓ |
| encoded + zone maps + bloom | 145,896 | 8.6 | 1.39 | 20/20 | 48 | ✓ |
| sorted by country,ts + zone maps + bloom | 145,840 | 7.2 | 1.39 | 20/20 | 48 | ✓ |

## Differential check

300 random conjunctive WHERE clauses × 5 layouts = 1500 scans compared with SQLite: 0 mismatches.

