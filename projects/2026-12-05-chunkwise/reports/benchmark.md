# chunkwise benchmark

Corpus: 12 synthetic operations guides per split; dev seed 1 (360 questions), test seed 2 (360 questions) with different product names. Retrieval: BM25 over chunk text. Chunk size picked per strategy on dev from [32, 64, 128, 256] words by offline-reader accuracy at a 400-word budget; everything below the tuning table is the test split.

## Test split, equal context budget

`hit@B`: the packed context (ranked chunks, greedy, at most B words) contains the full evidence span. `ctx@B`: ... and that chunk's text also names the product and component. `reader@B`: the offline extractive reader picks a line that overlaps the evidence span and contains the gold answer.

| strategy | size | chunks | mean words | hit@200 | hit@400 | hit@800 | ctx@200 | ctx@400 | ctx@800 | reader@200 | reader@400 | reader@800 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fixed | 128 | 169 | 124.9 | 0.114 | 0.175 | 0.267 | 0.061 | 0.075 | 0.122 | 0.125 | 0.114 | 0.122 |
| fixed+overlap | 256 (ov 64) | 110 | 248.9 | 0.053 | 0.158 | 0.275 | 0.053 | 0.158 | 0.272 | 0.050 | 0.144 | 0.161 |
| recursive | 256 | 104 | 202.9 | 0.033 | 0.172 | 0.308 | 0.033 | 0.147 | 0.208 | 0.031 | 0.150 | 0.164 |
| fixed+crumbs | 32 | 666 | 39.0 | 0.575 | 0.697 | 0.706 | 0.575 | 0.697 | 0.706 | 0.550 | 0.669 | 0.594 |
| recursive+crumbs | 32 | 770 | 34.7 | 0.811 | 0.986 | 1.000 | 0.811 | 0.986 | 1.000 | 0.594 | 0.769 | 0.753 |
| structure | 32 | 996 | 24.2 | 0.397 | 0.458 | 0.478 | 0.200 | 0.203 | 0.203 | 0.075 | 0.097 | 0.094 |
| structure+crumbs | 256 | 300 | 77.7 | 0.769 | 0.986 | 0.994 | 0.769 | 0.986 | 0.994 | 0.756 | 0.925 | 0.878 |

## Test split, fixed number of chunks (not budget-normalised)

| strategy | size | recall@1 | recall@3 | recall@5 | MRR@10 |
|---|---|---|---|---|---|
| fixed | 128 | 0.097 | 0.175 | 0.242 | 0.169 |
| fixed+overlap | 256 | 0.142 | 0.275 | 0.394 | 0.254 |
| recursive | 256 | 0.139 | 0.275 | 0.361 | 0.248 |
| fixed+crumbs | 32 | 0.275 | 0.472 | 0.575 | 0.402 |
| recursive+crumbs | 32 | 0.436 | 0.689 | 0.800 | 0.588 |
| structure | 32 | 0.083 | 0.197 | 0.308 | 0.174 |
| structure+crumbs | 256 | 0.600 | 0.969 | 0.992 | 0.738 |

## Test split by question type (hit@400 / reader@400)

| strategy | grace (n=72) | port (n=72) | step (n=72) | table (n=144) |
|---|---|---|---|---|
| fixed | 0.000 / 0.000 | 0.472 / 0.278 | 0.000 / 0.000 | 0.201 / 0.146 |
| fixed+overlap | 0.042 / 0.028 | 0.222 / 0.222 | 0.097 / 0.042 | 0.215 / 0.215 |
| recursive | 0.028 / 0.028 | 0.347 / 0.250 | 0.028 / 0.014 | 0.229 / 0.229 |
| fixed+crumbs | 0.819 / 0.861 | 0.611 / 0.819 | 0.653 / 0.653 | 0.701 / 0.507 |
| recursive+crumbs | 1.000 / 0.931 | 1.000 / 1.000 | 0.931 / 0.778 | 1.000 / 0.569 |
| structure | 1.000 / 0.139 | 1.000 / 0.139 | 0.125 / 0.056 | 0.083 / 0.076 |
| structure+crumbs | 1.000 / 1.000 | 1.000 / 1.000 | 0.958 / 0.764 | 0.986 / 0.931 |

## Dev tuning (reader@400 / hit@400 per size)

| strategy | 32 | 64 | 128 | 256 |
|---|---|---|---|---|
| fixed | 0.086 / 0.233 | 0.108 / 0.225 | 0.136 / 0.206 | 0.131 / 0.133 |
| fixed+overlap | 0.081 / 0.331 | 0.083 / 0.236 | 0.128 / 0.222 | 0.136 / 0.147 |
| recursive | 0.083 / 0.411 | 0.072 / 0.236 | 0.097 / 0.189 | 0.144 / 0.167 |
| fixed+crumbs | 0.722 / 0.694 | 0.600 / 0.606 | 0.642 / 0.647 | 0.475 / 0.478 |
| recursive+crumbs | 0.792 / 0.978 | 0.672 / 0.750 | 0.789 / 0.844 | 0.697 / 0.750 |
| structure | 0.103 / 0.467 | 0.078 / 0.400 | 0.058 / 0.333 | 0.067 / 0.358 |
| structure+crumbs | 0.817 / 1.000 | 0.872 / 0.983 | 0.908 / 0.989 | 0.911 / 0.981 |
