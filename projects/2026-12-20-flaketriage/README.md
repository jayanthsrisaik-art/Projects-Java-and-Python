# flaketriage: is this CI failure a flake or a regression?

Sunday project (data + software + ML), 2026-12-20 · Python, SQLite, scikit-learn, FastAPI

A red CI run forces a choice for every failing test: **rerun it** (it's probably flaky) or
**investigate it** (the commit probably broke something). Most teams automate this as "rerun
once; if it fails again, it's real". That rule costs a rerun per failure. It waves through
intermittent regressions (a race introduced by the commit passes the rerun). It also escalates
flaky tests that fail twice in a row.

flaketriage makes the call when the failure arrives, from the CI history already in hand:

1. **Data**: ingest JUnit XML reports (the format every test runner emits) into SQLite, idempotently.
2. **Features**: replay each repo's history in commit order and compute 22 point-in-time
   features for every first-attempt failure. They cover test history, past retry outcomes,
   whether the diff touched the test's module, other failures in the same run, runner health,
   duration and error text. Nothing from the future is used, including the current failure's
   own retry.
3. **ML**: a logistic regression (default) or gradient-boosted model estimates
   `p_regression`. The threshold is chosen on held-out repos to target 95% regression recall.
4. **Software**: a CLI and a FastAPI service. Upload a report and get `investigate` or
   `rerun` per failure, with plain-language reasons.

## Results (measured)

`python -m flaketriage benchmark --seeds 1 2 3` simulates three worlds of 10 repos × 300
commits (about 5,400 JUnit reports each). It ingests every report through the real
parser and store, builds features, trains on 6 repos, sets the threshold on 2 and reports on
the other 2. Each test set holds about 1,100 failures, roughly 220 of them regressions. Full
table: [`reports/benchmark.md`](reports/benchmark.md). Means over 3 seeds, with [min, max]:

| method | avg precision | regression recall | missed regressions | flakes escalated | reruns per failure |
|---|---|---|---|---|---|
| rerun once (industry default) | 0.585 | 0.938 [0.928, 0.955] | 13.3 | 131.7 | 1.00 |
| known-flaky list | 0.635 | 0.824 | 37.3 | 67.0 | 0 |
| blame the diff (`touches_module`) | 0.280 | 0.459 | 119.7 | 167.3 | 0 |
| past failure rate (threshold tuned) | 0.517 | 0.906 | 20.3 | 569.7 | 0 |
| **logistic regression** | **0.983** | 0.907 [0.876, 0.927] | 20.7 | **4.3** | 0 |
| gradient boosting | 0.983 | 0.923 [0.917, 0.927] | 16.7 | 7.0 | 0 |
| GBM trained on retry outcomes only, threshold from labelled val | 0.956 | 0.907 | 21.0 | 18.3 | 0 |
| GBM trained on retry outcomes only, threshold from retry outcomes | 0.956 | 0.990 | 2.3 | 684.0 | 0 |
| **GBM, then rerun what it calls a flake** | 0.601 | **0.982** [0.966, 0.996] | **4.0** | 138.7 | 0.81 |

What the numbers say:

* **Ranking is far better than any rule.** Average precision is 0.983 against 0.585–0.635
  for the rerun and known-flaky rules. At the validation-chosen threshold the models escalate
  4–7 flakes per test set where rerun-once escalates 132.
* **The 95% recall target did not transfer across repos.** Thresholds tuned on validation
  repos reached 0.907 (logistic) and 0.923 (GBM) recall on test repos. A deployment should
  re-check the threshold per repo, or set it with a margin.
* **The model and the rerun complement each other.** If a "rerun" verdict really triggers a
  rerun and a second failure escalates, missed regressions drop from 13.3 (rerun-only) to 4.0,
  with about the same flake escalations (139 vs 132) and 19% fewer reruns.
* **Retry outcomes are usable training labels but not usable thresholds.** About 11.8% of
  retry-derived labels are wrong (intermittent regressions that pass the rerun, flakes that
  fail twice). A model trained on them still ranks well (AP 0.956). But a threshold set on
  those labels escalates 684 flakes per test set. A small hand-labelled validation set fixes
  that (18 escalations).
* **On new failures (the test passed on the previous run) the task is harder.** Logistic
  AP is 0.967, with recall 0.849 at the shared threshold. See the second table in
  `reports/benchmark.md`.
* **Cold start is weak.** For failures of tests with fewer than 10 prior runs, logistic recall
  was 0.55 / 0.71 / 0.81 on the three seeds (7–21 regressions each). The sample history
  showed the same thing during development: with only 3 prior runs, an obvious regression
  scored p=0.32 and was sent to rerun.
* **Ablation** (logistic, AP on all / new failures): removing error text costs the most (0.983
  → 0.957 / 0.876), then retry history (0.954 / 0.917) and test history (0.958 / 0.927).
  Removing the diff signal changes almost nothing (0.984 / 0.964): in this simulator the other
  signals already carry it.

All of this is on **synthetic data** (see Limitations). The simulator's signals are cleaner
than real CI, so treat absolute numbers as optimistic and the comparisons as the point.

## Architecture

```
JUnit XML ──► junit.parse_junit ──► store.ingest (SQLite: runs, results; idempotent by content hash)
                                          │
                     store.load_repo (ordered by seq, attempt)
                                          ▼
                features.FeatureBuilder ── replays history; emits a FailureRow per attempt-1
                                          │  failure BEFORE applying that run's retry results
                                          ▼
         model.fit / predict_proba / threshold_for_recall ──► TrainedModel (joblib)
                                          │
              service.triage_run ◄────────┴────► cli.py  (simulate, ingest, train, triage,
                     ▲                                    features, flaky, benchmark, serve)
                api.py (FastAPI)
```

| file | role |
|---|---|
| `flaketriage/junit.py` | JUnit parser (`testsuites`/`testsuite` roots, pytest `classname` or `file` attrs, failure/error/skipped), run properties, module mapping |
| `flaketriage/store.py` | SQLite schema, idempotent ingest with conflict detection, ordered loads, flaky-test SQL report |
| `flaketriage/features.py` | point-in-time feature builder, message classifier, error signatures |
| `flaketriage/simulate.py` | synthetic CI worlds with ground-truth causes |
| `flaketriage/model.py` | models, baselines, threshold selection, metrics, persistence, reasons |
| `flaketriage/benchmark.py` | end-to-end experiment with a grouped repo split |
| `flaketriage/service.py`, `api.py`, `cli.py` | triage for one run; HTTP and command-line front ends |

### Input contract

Run metadata rides on the report as `<properties>` (pytest: `record_testsuite_property`, or a
small CI step):

| property | required | meaning |
|---|---|---|
| `run_id`, `repo`, `commit`, `runner` | yes | identity of the CI run |
| `seq` | yes | the commit's position on the branch (integer); defines history order |
| `attempt` | no (1) | 1 = the normal run; 2 = the retry of the failed tests |
| `changed_paths` | no | comma-separated paths changed by the commit |

A test's module comes from its file name (`tests/test_billing.py` → `billing`). A changed
path's module comes from its first directory under `src/`, `lib/`, `app/` or `pkg/`
(`src/billing/core.py` → `billing`).

## Setup

```bash
cd projects/2026-12-20-flaketriage
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m pytest            # 35 tests, ~7 s
```

## Usage

```bash
# 1. a synthetic CI history (10 repos × 300 commits) plus truth.csv
python -m flaketriage simulate --out work/ci --seed 1
python -m flaketriage ingest --db work/ci.db work/ci
# 2. train on all repos but the last 2; threshold picked on those 2 for 95% recall
python -m flaketriage train --db work/ci.db --truth work/ci/truth.csv --model work/model.joblib
#    (no --truth: trains on retry outcomes instead, see Results for what that costs)
# 3. triage the hand-made sample history
python -m flaketriage ingest --db work/shop.db samples/junit
python -m flaketriage triage --db work/shop.db --model work/model.joblib --run-id shop-run-0024
python -m flaketriage features --db work/shop.db --run-id shop-run-0024
python -m flaketriage flaky --db work/shop.db --repo shop
# 4. the benchmark (about 40 s for 3 seeds) and the API
python -m flaketriage benchmark --seeds 1 2 3 --out reports
python -m flaketriage serve --db work/live.db --model work/model.joblib --port 8000
curl -X POST --data-binary @samples/junit/0001-1.xml localhost:8000/runs
```

API: `POST /runs` (body: one JUnit XML report; attempt-1 reports come back triaged; a re-upload
returns `created: false`; the same `run_id`/`attempt` with different content returns 409),
`GET /runs/{run_id}/triage`, `GET /repos/{repo}/flaky-tests?limit=`, `GET /health`.

### Sample input and expected output

`samples/junit/` (regenerate with `python samples/make_samples.py`) holds 24 commits of a
5-test repo. `test_query_live_index` times out at commits 6, 12 and 18 and passes on retry
each time. Commit 24 changes `src/billing/models.py`. In that run `test_refund` fails with
`AssertionError: expected status 200, got 500` and the search test times out again.
[`samples/expected/triage_shop-run-0024.json`](samples/expected/triage_shop-run-0024.json)
comes from the model trained in step 2 above:

| test | p_regression | verdict | reasons |
|---|---|---|---|
| `test_refund` | 0.9429 | investigate | this commit changed module 'billing'; passed all 23 earlier runs |
| `test_query_live_index` | 0.0002 | rerun | passed on retry after 3 earlier failures; same error seen 3x before, 3x passed on retry; timeout |

`features_shop-run-0024.json` (exact feature values) and `flaky_shop.json` (the SQL flaky
report) are checked exactly by the tests. The triage test checks verdicts and reasons. It does
not check probabilities, because those depend on the training data.

## Design decisions

* **Point-in-time by construction.** One `FeatureBuilder` serves training, the CLI and the
  API. It emits a failure's features before applying that run's retry results. Tests check
  both halves: features are identical whether the retry passed or failed, and truncating
  history at commit k leaves every earlier feature row unchanged.
* **Grouped split by repo.** Train, validation and test repos are disjoint, so the model
  cannot memorise test names. The threshold is chosen on validation repos only.
* **The positive class is "caused by the code", not "failed the retry".** The simulator
  records the cause. That is how the benchmark can show where the rerun rule is wrong, and
  how much retry-derived labels cost.
* **Recall-targeted threshold.** A missed regression costs more than an extra rerun, so the
  threshold targets regression recall rather than accuracy. The binary rules are scored at
  their own cutoffs.
* **Facts, not attributions, as reasons.** Reasons are observable statements ("passed on
  retry after 3 earlier failures"), not feature weights. They stay readable whichever model
  is deployed.
* **Logistic regression as default.** It matches the GBM's ranking here (AP 0.983 both), is
  easy to inspect, and extrapolates more gently.
* **Replay on request.** The API recomputes a run's features by replaying the repo's history
  up to that commit. That costs O(history) per request, but serving cannot drift from training.

## Limitations

* **Synthetic data only.** The failure causes, message templates and rates come from the
  simulator. Real error text is messier, flaky tests drift over time, and real regressions
  break many tests at once. Expect lower numbers on real CI. The same code can be pointed at
  real JUnit history, but labels would have to come from retries plus some hand-labelling.
* **Thresholds do not transfer exactly.** Recall on test repos came in 2–4 points under the
  95% target.
* **Cold start.** Tests with fewer than about 10 runs get unreliable scores (see Results).
* **Module mapping is a name heuristic.** A test that exercises another module (30% of
  simulated tests) is invisible to the diff features. Coverage data would fix this.
* **One retry is assumed.** Attempt numbers above 2 are stored, but only the first retry feeds
  the retry-history features.
* **Single process.** The API shares one SQLite connection behind a lock, and each triage
  replays history. That is fine for one team's CI, not for a large monorepo.
