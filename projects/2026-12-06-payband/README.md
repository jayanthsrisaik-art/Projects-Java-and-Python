# payband: job-posting pay, parsed, deduplicated and estimated

A small data + ML + API project for one concrete question: **what does this job pay, in annual
USD?** Job feeds make that hard in three ways:

1. **Salary text is a mess.** `"18-22 LPA"`, `"55.000-65.000 € brutto/Jahr"`, `"£450 - £550 per day
   outside IR35"`, `"$80,000 - $95,000 + 401(k) match"`, `"$28-34"`. The usual scraper approach
   (take the first two numbers, assume annual USD) gets the annual figure right for 43% of the
   synthetic postings in the benchmark below. The other 57% are not just slightly off: 34% of all
   postings come out off by 2x or more.
2. **The same job is posted several times.** The careers page, two aggregators (one truncates the
   description) and a "Sr." vs "Senior" title. If you count postings, you count some jobs three
   times. If you train on postings, the reposts leak between train and test.
3. **Most postings do not say.** In the synthetic feed about half of the jobs disclose pay, and
   the ones that do are not a random sample.

payband is a pipeline that ingests postings into SQLite, parses every salary string into
`(kind, min, max, currency, period)` plus annual USD, groups reposts into jobs, resolves one
salary per job, trains an estimator with a calibrated 80% interval on the jobs that disclose, and
serves all of it over FastAPI.

Everything runs locally on synthetic data with known ground truth. No API keys or paid services.

## Architecture

```
postings.jsonl ──► ingest (validate, content hash, idempotent upsert) ──► postings
                                                                            │
                         build (one transaction, fully recomputed)          ▼
      ┌──────────────── salary_parse: text → kind/min/max/currency/period → salary_parsed
      │                 dedupe: block on (company, location) → same normalised title
      │                         → shingle containment ≥ 0.8, best-match linking → job_postings
      └──────────────── resolve: one salary per job (careers page first, conflict flag) → jobs
                                                                            │
   train: jobs with a disclosed range/single → Ridge (title, description,   ▼
          location, size, company) + split-conformal 80% interval ─────► models/payband.pkl
                                                                            │
   FastAPI: POST /parse · POST /estimate · GET /jobs · GET /jobs/{id} ◄─────┘
```

| module | what it does |
|---|---|
| `payband/salary_parse.py` | rule-based salary parser (locale-aware numbers, shared `k`/lakh suffixes, periods in EN/DE/FR, bounds, trap removal, period inference, plausibility check, confidence + notes) |
| `payband/baseline_parse.py` | the naive "first two numbers, annual USD" parser, used as a baseline |
| `payband/dedupe.py` | title/company normalisation, boilerplate stripping, shingle containment, best-match union-find clustering, pairwise scoring |
| `payband/store.py` | SQLite schema, idempotent ingest, `build`, per-job salary resolution |
| `payband/model.py` | job frame, `SalaryModel` (Ridge + conformal interval), `BackoffMedian` baseline, metrics |
| `payband/generate.py` | synthetic feed: 12 job families, 13 cities in 8 countries, 6 currencies, reposts, title variants, truncation, traps, MNAR disclosure, separate truth file |
| `payband/evaluate.py` | the benchmark (`reports/benchmark.md`) |
| `payband/api.py` | FastAPI app |

## Setup

Python 3.11+ (tested on 3.13).

```bash
cd projects/2026-12-06-payband
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Tested with numpy 2.5.5, pandas 3.1.2, scikit-learn 1.9.1, fastapi 0.165.2, pydantic 2.14.4, httpx 0.29.0.

## Usage

```bash
python -m payband generate --out data --jobs 2000 --seed 7   # data/postings.jsonl + data/truth.json
python -m payband ingest data/postings.jsonl                 # {"inserted": 3748}; re-run → {"unchanged": 3748}
python -m payband build                                       # parse, cluster, resolve
python -m payband train                                       # models/payband.pkl
python -m payband parse "₹12,00,000 - ₹18,00,000 a year" --country IN
python -m payband serve --port 8000                           # http://127.0.0.1:8000/docs
python -m payband evaluate                                    # writes reports/benchmark.{md,json}, about 45 s
python -m pytest -q
```

Output of `build` on the seed-7 feed:
`{"postings": 3748, "jobs": 1976, "salary_parsed": 1713, "salary_undisclosed": 2035, "jobs_with_salary": 1010, "salary_conflicts": 1}`
(the true number of jobs is 2000; the one conflict is a false merge that the conflict flag surfaces).

### API

```bash
curl -s localhost:8000/estimate -H 'content-type: application/json' -d '{
  "company": "Northwind Labs", "title": "Sr. Data Engineer", "location": "Austin, TX", "country": "US",
  "company_size": "mid", "salary_text": "Competitive",
  "description": "... build batch and streaming pipelines ... spark, airflow, kafka, sql."}'
# {"source": "estimated", "annual_usd": {"low": 141956.92, "mid": 175763.32, "high": 204117.33}, "interval_coverage_target": 0.8, ...}
```

* `source: "disclosed"`: the posting has a usable range or single figure, which is returned as is.
* `source: "estimated"`: model estimate with the 80% interval.
* `source: "estimated_with_bound"`: the posting said "Up to X" or "From X". If the interval
  crosses that bound, the whole interval is shifted (keeping its width) so it sits on the bound.
  It is not collapsed to a single point.

`GET /jobs?disclosed=false&company=...` lists jobs. `GET /jobs/{job_id}` shows every posting of a
job with its parsed salary. `POST /parse` exposes the parser.

## Samples

| file | contents |
|---|---|
| `samples/salary_strings_labeled.jsonl` | 40 hand-labeled salary strings in formats the generator does **not** produce (`pro Jahr`, `p/d`, `Rs.`, `Cr`, `/ Monat`, `37.5 hours per week`, ...) |
| `samples/postings_sample.jsonl` + `truth_sample.json` | 21 postings of 12 jobs (US, GB, NL) |
| `samples/expected_build.json` | `build` stats, the 12 resolved jobs and dedupe score for the sample (checked by `tests/test_store.py`) |
| `samples/expected_parsed_sample.json` | parser output for each sample posting |
| `samples/estimate_requests.json` → `estimate_responses.json` | three `/estimate` calls (undisclosed, disclosed, `bis zu` bound) captured from a live `uvicorn` run |

## Results (measured)

`python -m payband evaluate`: mean of 5 held-out synthetic seeds (11-15), 2,000 jobs and about
3,700 postings each. I tuned the parser, the dedupe threshold and the linking margin on seeds 1-3,
which are not part of the evaluation. Full tables, including per-seed values, are in `reports/`.

**Parsing**

| parser | exact fields | annual mid within 1% | off by ≥ 2x | abstains on undisclosed |
|---|---|---|---|---|
| payband | 1.000 | 1.000 | 0.000 | 1.000 |
| naive first-two-numbers | 0.352 | 0.429 | 0.344 | 1.000 |

The perfect generator score is partly circular, because I wrote both the generator and the parser.
The hand-labeled file is a fairer check. I wrote those 40 strings before running the parser on
them, and they deliberately use formats the generator never emits. Result: **40/40 on the first
run**, against 10/40 for the naive parser. The parser has still never seen a real job feed. See
the limitations.

**Repost clustering** (pairwise over postings)

| method | precision | recall | F1 |
|---|---|---|---|
| containment ≥ 0.8, best-match linking (payband) | 0.972 | 0.999 | 0.986 |
| containment ≥ 0.8, single linkage | 0.938 | 1.000 | 0.968 |
| Jaccard ≥ 0.4, single linkage | 0.881 | 1.000 | 0.937 |
| exact (company, title, location) | 0.662 | 0.299 | 0.412 |

**Estimation** (MdAPE = median absolute % error of the annual midpoint; coverage of the 80% interval)

| evaluation set | global median | (title, country) backoff median | Ridge, no company | **Ridge (payband)** | coverage | interval hi/lo |
|---|---|---|---|---|---|---|
| disclosed jobs, job-level split (n≈210/seed) | 0.414 | 0.140 | 0.097 | **0.083** | 0.867 | 1.48 |
| companies never seen in training (n≈206) | 0.418 | 0.153 | 0.107 | **0.101** | 0.824 | 1.49 |
| jobs that never disclosed pay (n≈955) | – | 0.148 | – | **0.082** | 0.842 | 1.45 |

* **Leakage check.** In the job-level split, 0.0 test jobs on average have their true job in the
  training set. The posting-level split shows why splitting by job matters. When reposts are split
  at random, 59% of test postings have a twin in train, and the reported MdAPE drops to 0.060. On
  test postings with a twin in train it is 0.051. On those without one it is 0.077, close to the
  honest job-level figure. The leaky split also reports 93% interval coverage for a nominal 80%.
* **Calibration choice.** Conformal calibration on held-out *companies* (the default) gives 0.824
  coverage on new companies. Calibrating on random jobs gives a narrower interval (1.38 vs 1.48)
  but only 0.700 coverage on new companies. On jobs at known companies the default over-covers
  (0.867).
* **Missing-not-at-random disclosure.** In the generator, better-paid and non-US jobs disclose
  less often. On jobs that never disclosed, the model's median bias is -1.7% (backoff: +2.2%). The
  bias is small here because the features explain most of what drives disclosure in this
  generator. Real data can be worse, and the bias cannot be measured on real data, because the
  truth is never observed.

## Design decisions

* **Rules for parsing, ML for estimating.** Salary strings are a small grammar with sharp
  edges, such as `55.000` vs `55,5` or `401(k)`. Rules are exact, explainable (`notes`) and testable
  string by string. A learned parser would need labeled data that does not exist here. Learning is
  used where it pays off: predicting an amount nobody wrote down.
* **Ordered period inference by currency.** A bare amount is annual if it is a plausible annual
  salary *in that currency's market* (the INR floor is lower, so `₹5L` is $6k a year, not a
  month). Otherwise it is monthly (≥ $700), daily (≥ $120) or hourly. An inferred non-annual
  period lowers confidence. Amounts outside the plausible band are flagged and capped at
  confidence 0.3, which keeps them out of training targets (`MIN_CONFIDENCE = 0.6`).
* **Trap removal before number extraction.** `401(k)`, percentages, `IR35`, and quantities such as
  `40 hrs/week` or `3+ years` are removed first. Otherwise `40 hrs/week` would contribute both a
  number and a "week" period.
* **Containment, not Jaccard, plus best-match linking.** Aggregators truncate descriptions, and
  Jaccard punishes a truncated copy for being short. Containment measures the share of the smaller
  copy found in the larger one, so it does not. But a short truncated copy can also clear the
  threshold against a sibling job (same company, title and opening sentence, different team). With
  single linkage it would chain the two jobs together. Linking each posting only to candidates
  within 0.1 of its best match raised precision from 0.938 to 0.972 at 0.999 recall.
* **The job is the unit.** Targets, features and the train/test split are all per deduplicated
  job. The representative posting is the careers-page copy, or else the longest description.
* **"Up to" and "From" are bounds, not targets.** Treating "up to $140k" as a $140k midpoint
  biases the target. These postings constrain the API answer instead.
* **Log target, Ridge, sparse text features.** Pay is roughly multiplicative (seniority x location
  x employer), so a linear model in log space fits it with very little data (roughly 500 fitted jobs
  per seed in the benchmark, 654 in the seed-7 `train` run). Alpha is chosen by company-grouped CV inside the training set.
* **Fixed FX snapshot** (`payband/fx.py`) so results are reproducible. 2080 hours, 260 days, 52 weeks
  and 12 months per year.
* **Idempotent ingest, full rebuild.** Ingest keys on `posting_id` with a content hash, so re-runs
  insert nothing and edited postings are updated. `build` recomputes the derived tables in one
  transaction from `postings`. That is simple and correct at this scale (3,748 postings rebuild
  in 0.35 s), but it is not incremental.

## Limitations

* **All data is synthetic.** The generator encodes my assumptions about pay structure, posting
  formats and reposting behaviour. The estimator numbers say the method works on data shaped like
  this. They do not say what accuracy to expect on a real feed. The generator's multiplicative pay
  model suits a log-linear Ridge well.
* **Parser coverage is limited to the formats I know**: English, German and French period words;
  USD, GBP, EUR, CAD, AUD and INR. There is no Japanese, Spanish or Portuguese, no "per shift" or
  "per visit", and no equity or OTE splitting (`OTE $120k ($60k base)` returns $120k with a lowered
  confidence). Bare amounts in unusual ranges (for example a monthly INR figure with no period) can
  get the wrong period.
* **FX is a frozen snapshot.** No dated rates, and no cost-of-living or purchasing-power
  adjustment.
* **Dedupe needs the same company string (after normalisation) and the same location.** A repost
  under a recruiter's name or with a different city spelling will not merge. Titles must normalise
  to the same string, so "Data Engineer II" and "Data Engineer" stay apart, by design.
* **Conflicting salaries are flagged, not reconciled.** The generator rarely produces them, so the
  conflict rule (> 10% apart) is barely exercised.
* **The interval is marginal 80% coverage**, not per segment. It is wider than needed for known
  employers and still slightly under target for some segments.
* **No auth, rate limiting or pagination cursor on the API.** SQLite with one connection per
  request is fine for a demo, not for concurrent writers.
