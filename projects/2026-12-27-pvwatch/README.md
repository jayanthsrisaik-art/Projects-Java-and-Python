# pvwatch — find (and explain) underperforming rooftop solar

A fleet operator with hundreds of small rooftop PV systems sees hourly inverter
energy and little else. "Is it producing at all?" catches dead inverters, but the
expensive problems are quieter: a lost string (−12…33 %), soiling that builds up for
weeks, a new obstruction that shades the array on winter afternoons, an inverter
stuck in a power-limit mode. They hide inside normal weather noise.

**pvwatch** is a small, runnable monitoring pipeline that brings together:

* **Data engineering**: validating, idempotent, order-independent CSV ingestion into
  SQLite. It quarantines bad timestamps, unknown sites, impossible values and
  conflicting re-sends, clamps night tare, and treats comms gaps as *unknown*
  rather than as zero. Daily aggregation and coverage are computed in SQL.
* **ML**: a per-site expected-energy model. A physics prior (PVWatts-style, driven by
  regional irradiance and the operator's metadata) is multiplied by a gradient-boosted
  correction that is learned only from the commissioning window. It is compared with a
  physics-only baseline and a weather-free peer-median baseline.
* **Software**: an alert state machine, a rule-based cause diagnosis with stored
  evidence, a CLI and a FastAPI service.

A simulator generates fleets with known faults and messy telemetry. Detection
thresholds are tuned on one fleet and the results are reported on three held-out
fleets.

## Results (measured, `expected/bench.md`)

Thresholds and `k` were tuned on validation fleet seed 101. The rule was the highest
event recall with at most 0.25 false episodes per healthy site-year, with ties broken
by fewer false episodes. Results come from held-out fleets 202, 303 and 404:
40 sites × 365 days each, with faults only after a 120-day commissioning window.
An event counts once its true daily loss reaches 8 %.

| method | params | recall (107 events) | median delay | false episodes / healthy site-year | false alert days / 100 healthy days | cause accuracy |
|---|---|---|---|---|---|---|
| zero_only ("is it producing?") | score < 0.2 | 30.8 % | 0 d | 0.000 | 0.000 | – |
| prior (physics + metadata) | thr 0.89, k 2 | **93.5 %** | 1 d | 0.386 | 0.402 | – |
| peer (regional median) | thr 0.88, k 3 | 80.4 % | 2 d | 0.201 | 0.394 | – |
| **ml (physics × learned correction)** | thr 0.92, k 3 | 89.7 % | 2 d | **0.124** | **0.110** | 0.885 |

Recall by cause (pooled):

| method | outage | string failure | soiling | shading | derate |
|---|---|---|---|---|---|
| zero_only | 33/33 | 0/26 | 0/24 | 0/13 | 0/11 |
| prior | 33/33 | 26/26 | 24/24 | 11/13 | 6/11 |
| peer | 33/33 | 23/26 | 23/24 | 6/13 | 1/11 |
| ml | 33/33 | 26/26 | 24/24 | 9/13 | 4/11 |

Thresholds tuned on validation landed at different operating points: the prior
method is louder (3× the false episodes of ml) and catches more. To compare the models
themselves, the benchmark also reports a **diagnostic** that is not used for any choice:
the best recall each method reaches *on the test fleets* at a matched false-episode
budget.

| false episodes / healthy site-year ≤ | prior | peer | ml |
|---|---|---|---|
| 0.05 | 83.2 % | 75.7 % | **89.7 %** |
| 0.10 | 86.9 % | 75.7 % | **89.7 %** |
| 0.20 | 88.8 % | 81.3 % | **92.5 %** |
| 0.40 | 93.5 % | 86.0 % | **95.3 %** |

Cause diagnosis (ml, 96 detected events): outages 33/33, string failures 25/26,
shading 9/9, derates 4/4 and soiling 14/24. The 10 soiling misses: 7 called a string
failure, 3 called shading. Accuracy without outages is 52/63 = 82.5 %. The full table,
the per-fleet breakdown and the validation metrics are in `expected/bench.md` and
`expected/bench.json`. Runtime is about 70 s on a laptop-class container.

What the numbers say:
* "Is it producing?" monitoring misses about 70 % of material faults.
* The learned correction mostly buys **fewer false alarms**. Regional irradiance error
  dominates the remaining noise, so the gain in recall is modest: a few points at equal
  false-alarm budgets.
* Peer comparison needs no weather data, but orientation differences between sites
  shift with the season, and it misses derates almost entirely.
* Derates and low-sun shading are the hardest faults. A derate only costs energy on
  sunny middays, so many derate events never produce a run of low *daily* scores.

## Architecture

```
sites.csv  weather.csv  telemetry.csv          (simulate, or your own exports)
      │          │            │
      ▼          ▼            ▼
 store.py: validate → dedupe/conflict check → quarantine(reason) → SQLite
      │
      ▼
 model.py: per site-hour expectations ──────────────── table `expected`
   prior = PVWatts-like(GHI, temp, metadata tilt/azimuth, default losses)
   peer  = leave-one-out regional median kWh/kWdc × DC size
   ml    = prior × HistGradientBoosting(sun elev/az, clearness, temp, prior/AC)
           fitted on commissioning days only, absolute-error loss,
           outage-like hours excluded
      │
      ▼  SQL: daily Σactual / Σexpected over observed daylight hours, coverage
 daily score = ratio / site's median ratio on valid commissioning days ── `daily`
      │
      ▼
 detect.py: k consecutive valid days < thr → episode (score < 0.2 → at once)
            closes after 2 valid days ≥ thr + 0.03; invalid days change nothing
            diagnose(): outage │ derate (flat ceiling) │ shading (loss in ≤3 hours)
                        │ soiling (ramp beats step) │ string_failure (step)
      │                                                          ── `alerts`
      ▼
 cli.py / api.py (FastAPI)            evaluate.py: event-level benchmark
```

## Setup

```bash
cd projects/2026-12-27-pvwatch
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
```

## Usage

```bash
# 1. The committed sample: 6 sites, 180 days, one region, messy telemetry
python -m pvwatch ingest --db pv.db --sites samples/sites.csv \
    --weather samples/weather.csv --telemetry samples/telemetry.csv
python -m pvwatch score  --db pv.db --train-end 2025-05-01
python -m pvwatch alerts --db pv.db            # ml alerts (also --method prior|peer, --format json)
python -m pvwatch sites  --db pv.db            # per-site health summary
```

Expected output, from `expected/sample_alerts.txt`:

```
S002  2025-06-14 -> open        soiling         min_score=0.777  lost~105.5 kWh  ratio=0.883
S003  2025-05-31 -> 2025-06-14  string_failure  min_score=0.858  lost~44.3 kWh  ratio=0.889
S005  2025-05-18 -> 2025-05-22  outage          min_score=0.000  lost~186.4 kWh  ratio=0.0
S005  2025-06-04 -> 2025-06-20  string_failure  min_score=0.853  lost~59.2 kWh  ratio=0.872
```

`samples/truth.csv` holds the injected faults. S002 has soiling, S003 a lost string
(1 of 8) and S005 an outage followed by a lost string. S004 and S006 got a shading
obstruction that costs nothing in May–June, because the summer sun is above it, so no
alert is correct. The ingest report is `expected/sample_ingest.json`: 18 rows
quarantined, 55 duplicates collapsed and 912 night readings clamped.

```bash
# 2. HTTP API
python -m pvwatch serve --db pv.db --port 8000
curl localhost:8000/alerts?status=open
curl "localhost:8000/sites/S005/daily?start=2025-05-15&end=2025-05-25"
curl -X POST localhost:8000/telemetry -H 'content-type: text/csv' --data-binary @new_readings.csv
curl -X POST localhost:8000/rescore           # reuses the stored train_end

# 3. Your own synthetic fleet, and the benchmark
python -m pvwatch simulate --out work/fleet --seed 7 --sites 40
python -m pvwatch bench --work work/bench --out expected   # rewrites expected/bench.*

# 4. Tests (45 tests, about 25 s)
python -m pytest
```

## Design decisions

* **Leakage control.** The correction model and each site's normalisation use only
  days before `train_end`. A test corrupts a site's later telemetry and checks that its
  expectations are byte-identical. Peer expectations exclude the site itself. Detection
  thresholds come from a separate validation fleet. The test fleets are only scored,
  except for the clearly labelled matched-budget diagnostic.
* **Score relative to the site itself.** Each method's daily ratio is divided by the
  site's commissioning median. Unknown per-site losses (wiring, mismatch, the default-loss
  guess) then cancel out, and a threshold means the same thing on every site.
* **Physics prior × learned correction rather than pure ML.** A tree model trained on
  January–April alone cannot extrapolate to summer sun. A ratio correction on top of a
  physics model can: it degrades towards "trust the physics", not towards nonsense.
* **Silence is unknown.** Missing hours drop out of both actual and expected. A day is
  scored only if at least 60 % of its expected energy was observed, and only if it was
  not very dark. Invalid days neither raise nor clear an alert, so a 4-day comms gap
  is not reported as an outage.
* **Fail-closed ingestion.** Conflicting values for the same site-hour in one batch
  are all quarantined, so the result does not depend on row order. Across batches, the
  first committed value wins and later disagreements are quarantined.
* **Explainable diagnosis.** Each alert stores its evidence: the ratio, ceiling vs AC
  rating, flatness, worst hours, the step vs ramp fit and any near-zero days. An
  operator can see *why* it says "soiling" before sending someone with a hose.

## Limitations

* All data is synthetic. The irradiance error model (3 % daily bias plus 8 % hourly
  scatter, independent per site), the fault sizes and the fault mix are assumptions. Real
  satellite-irradiance errors are spatially correlated, which would help the peer method.
* Shading faults are generated as afternoon obstructions in a fixed azimuth window, and
  the sample year is short. Faults that matter only in seasons absent from the
  commissioning window are hard for any method.
* Diagnosis looks at up to the first 7 valid days of an episode, so the cause can
  change as an episode develops. Soiling found early looks like a step, which accounts
  for most of its mislabels. Diagnosis rules were set by inspecting the validation
  fleet only. Derates are recognised well but often never detected.
* The benchmark covers 107 test events, so per-cause rows of 11–13 events are noisy.
  The validation fleet had only 3 derate events.
* No snow, degradation-rate estimation, sub-hourly data or timezones: timestamps are
  local solar time. SQLite and in-process retraining suit thousands of sites, not
  millions.
