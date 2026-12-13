# perunit: which pack is actually cheaper?

Sunday project (data + software + ML), 2026-12-13 · Python, scikit-learn, SQLite, FastAPI

## Problem

Price-comparison features, grocery dashboards and "price per unit" labels all need one number from each
listing: how much product is in it. Retail titles state that number in many inconsistent ways:

| title | what is in it | what a typical regex reads |
|---|---|---|
| `Cola Zero 12 Pack 12 fl oz Cans` | 144 fl oz | ✓ |
| `Orange Juice 52 oz` | 52 **fluid** ounces (1.54 L) | 52 oz by weight (1.47 kg) |
| `Vitamin C 500mg, 100 Tablets` | 100 items | 0.5 g |
| `Kitchen Trash Bags 13 Gallon, 120 Count` | 120 items | 49 litres |
| `Shampoo 2-in-1 400ml + 25% Free` | 500 ml | 400 ml |
| `Energy Drink 4 x 250ml (Pack of 6)` | 6 L | 1 L |

A wrong quantity doesn't fail loudly. It produces a believable unit price that is off by 2× to 1000×, and the
comparison then ranks products wrongly. perunit reads each number in a title, decides what role it plays,
computes the quantity and unit price, and sends listings it is unsure about to a review queue instead of
ranking them.

## What it does

```
CSV feeds ──► ingest (validate, reject, idempotent upsert) ──► SQLite listings
                                                         │
                         title ──► candidates ──► role model ──► constrained decoding ──► assemble
                                  (every number   (logistic       (roles a unit          (pack × size × bonus,
                                   + its unit)     regression)     can legally take)      confidence, conflicts)
                                                         │
                       parsed (dim, total, unit price, confidence, model fingerprint)
                                                         │
               compare/<group>: rank latest observations by unit price; exclude
               "needs review" and listings sold by a different dimension
```

* **Candidate extraction** (`candidates.py`): every number, plus the unit attached to it. Handles `330ml`, `1,5 L`
  (European decimal), `1,000 sheets`, `500gx4`, `fl. oz.`, `12 Mega Rolls`, `12-12 oz` and unknown units (`9 inch`).
* **Role model** (`model.py`): multinomial logistic regression over each candidate's unit, its neighbouring
  tokens, its position, the other candidates and the title's words. The six roles are `PACK`, `SIZE`,
  `SIZE_FLOZ` (a bare "oz" that means fluid ounces), `COUNT`, `BONUS` and `IGNORE`.
* **Constrained decoding**: a role is only possible if the unit allows it. A `mg`/`IU` number can only be
  `IGNORE`, a `%` only `BONUS`/`IGNORE`, and `SIZE_FLOZ` only applies to `oz`. Probabilities are renormalised
  over the allowed roles.
* **Assembly** (`assemble.py`): total = size × all packs × (1 + bonus %). If there is no size, total = count × packs.
  A pack size mentioned twice counts once. When a size is restated in another system (`500 ml (16.9 fl oz)`),
  the first one is used, and if the two disagree by more than 3% the confidence is capped at 0.5.
* **Confidence and review**: confidence is the lowest per-candidate role probability. A listing is sent to review if
  its confidence is below a threshold, or if no quantity could be formed.
* **Pipeline** (`store.py`): validated CSV ingest with a rejects table (file, line, reason), an idempotent upsert keyed on
  `(store, sku, observed_at)`, and re-parsing when a listing changes or the model fingerprint changes. Comparison is
  done in SQL with window functions.
* **API** (`api.py`): `POST /parse`, `POST /listings`, `GET /compare/{group}`, `GET /review`, `GET /health`.

## Data

There is no public, labelled dataset of retail titles with per-number roles, so `synth.py` generates one.
It uses 24 categories, 18 invented brands and 4 invented stores. Each store writes titles in its own house style:
`freshmart` uses US comma style, `eurogrocer` compact metric (`2x340g`, `1,5L`), `valuebox` puts the brand after
the product (`… by Brand - 6pk - …`), and `megamart` writes ALL CAPS with `NPK`. The generator records the role of
every number it writes, so the ground truth is exact. A test checks that the recorded roles reproduce the true
quantity on 3,000 listings.

Synthetic data mostly measures whether the model learned the generator's grammar. The two **hand-written
challenge sets** in `samples/` therefore matter more. They contain titles I wrote in real-world styles, and the
generator does not produce them:

* `challenge_dev.csv` (56 titles) was written first. After the first evaluation I looked at its failures and
  changed the system (see *How the evaluation was run*), so it is a **development set**. Its numbers are optimistic.
* `challenge_test.csv` (45 titles) was written **before** those changes and scored once, at the end. The
  design was not changed after that run.

## Evaluation

The run is reproducible with `python -m perunit evaluate` (seed 7, 8,000 listings). It writes `results/metrics.json`,
and a test checks that a fresh run reproduces that file exactly.

* **Split**: grouped by product family (category | brand | product), 70/15/15 train/validation/test. No product
  appears on both sides.
* **Metric**: a listing counts as correct when the dimension matches and the total is within 0.5% of the truth,
  which makes the unit price correct too. The **silent error rate** is the share of *all* listings that are wrong and
  were not sent to review. These are the errors a user would see.
* **Baseline**: the rules a typical scraper uses (`baseline.py`). It reads `N x S unit` / `S unit x N`, otherwise takes the
  first size times any `N-pack`, otherwise a count, and treats `oz` as weight. It accepts everything it can parse.
* **Ablation**: the same model with only the unit features (`model_unit_only`).
* **Review threshold**: the lowest threshold whose accepted accuracy reaches 99%. For the full model it is chosen on
  validation listings parsed by models that never saw that listing's store. In-distribution validation was 100%
  correct, so it could not calibrate anything. The unit-only ablation uses plain validation data.

### Results (measured, `results/metrics.json`)

**Hand-written test set (45 titles, scored once):**

| method | accuracy | sent to review | accuracy of accepted | silent errors |
|---|---|---|---|---|
| baseline rules | 86.7% (39/45) | 0% | 86.7% | **13.3%** (6) |
| model, unit features only | 86.7% | 48.9% | 95.7% | 2.2% (1) |
| **model, full** | **93.3%** (42/45) | 37.8% | 100% | **0.0%** |

All 3 model errors went to review: `Hand Sanitizer 8 oz` (read as weight), `Chickpeas 15.5 oz Can, Pack of 8`
(read as fluid ounces) and `Cleaning Spray 32 fl oz, 2 Count` (read as 2 items, confidence 0.52). The cost is
14 correct listings that were also sent to review. `results/metrics.json` has the full coverage/accuracy curve. At
a 0.8 threshold the same model accepts 77.8% of the set with no accepted errors, but that threshold was picked by
looking at the test set, so it is not a fair number.

**Hand-written dev set (56 titles, used during development, optimistic):** baseline 87.5%, model 96.4%. At
threshold 0.99: 69.6% accepted, 0 silent errors.

**Synthetic, unseen products (1,192 listings):** baseline 80.0% (19.97% silent errors, 81 wrong dimensions), unit-only
model 77.5%, full model **99.8%**. At threshold 0.99: 80.0% accepted, 100% accepted accuracy.

**Synthetic, unseen store** (trained on the other three stores' house styles):

| held-out store | n | baseline acc. / silent err. | model acc. | threshold | accepted | silent err. |
|---|---|---|---|---|---|---|
| freshmart | 297 | 74.4% / 25.6% | 88.6% | 0.99 | 48.5% | 0.0% |
| eurogrocer | 281 | 85.1% / 15.0% | 91.1% | 0.90 | 98.9% | **8.5%** |
| valuebox | 288 | 75.0% / 25.0% | 88.5% | 0.99 | 44.4% | 0.0% |
| megamart | 326 | 85.3% / 14.7% | 100% | 0.99 | 76.4% | 0.0% |

The eurogrocer row is the important failure. Its compact `2x340g` style is unlike the other three stores, the
calibration data showed no problem, and the model was confidently wrong on 8.5% of listings. The review gate is
only as good as the shift its threshold was calibrated on.

### How the evaluation was run (and what changed)

1. First run (v1): on the dev set, model 87.5% vs baseline 85.7%. The failures were unitless numbers before unknown
   nouns (`50 washes`, `30 Servings`), `oz` in foods sold by weight, adjectives between a count and its unit
   (`12 Mega Rolls`), and container nouns (`18 oz Box, 2 Pack`). The review threshold was calibrated on
   in-distribution validation data and came out at 0.5, which reviewed nothing.
2. I wrote `challenge_test.csv` before changing anything.
3. Changes: a modifier word is allowed between a count and its unit; the generator gained generic "number + unknown
   noun" noise, container nouns, two `S, N Pack` styles and three categories (spreads/sauces and breakfast foods
   sold by weight in oz, and cleaners in fl oz); the threshold is now chosen under store shift, with a 99% target.
4. One final run on the test set produced the numbers above. A few generator oddities noticed after that run
   (such as `500mL Boxx6`) were deliberately left in place so the test set stays clean.

## Setup

```bash
cd projects/2026-12-13-perunit
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m perunit evaluate          # about 10 s: trains, evaluates, writes results/metrics.json and models/role_model.pkl
python -m pytest                    # 43 tests, about 15 s
```

## Usage

```bash
# parse titles (one per argument, or stdin)
python -m perunit parse "Orange Juice 52 oz" --price 4.29
python -m perunit parse < samples/titles.txt

# pipeline: ingest feeds (re-running is a no-op), compare a group, see the review queue
python -m perunit ingest samples/listings.csv --db perunit.db
python -m perunit compare coffee --db perunit.db
python -m perunit review --db perunit.db

# synthetic feed for experiments
python -m perunit generate feed.csv -n 500 --seed 3 --truth

# API
PERUNIT_MODEL=models/role_model.pkl PERUNIT_DB=perunit.db uvicorn --factory perunit.api:app_from_env --port 8000
curl -s -X POST localhost:8000/parse -H 'content-type: application/json' \
     -d '{"title":"Kitchen Trash Bags 13 Gallon, 120 Count","price":17.49}'
curl -s localhost:8000/compare/coffee
```

`/parse` response, abridged and measured on the live server:

```json
{"candidates":[{"text":"13 Gallon","unit":"gal","role":"IGNORE","p":0.9955},
               {"text":"120 Count","unit":"ct","role":"COUNT","p":0.9994}],
 "dimension":"count","total":120.0,"confidence":0.9955,
 "unit_price":0.1457,"unit_price_basis":"per item","needs_review":false}
```

### Sample inputs and expected outputs

| input | expected output |
|---|---|
| `samples/titles.txt` | `samples/expected/parse_titles.jsonl` |
| `samples/listings.csv` (40 valid rows, 3 invalid) | `samples/expected/ingest_report.jsonl` (40 inserted, 3 rejected), `ingest_report_rerun.jsonl` (40 unchanged) |
| same database | `samples/expected/compare_coffee.json`: coffee pods (count) and cold brew (volume) are excluded as "not comparable", and 2 listings are excluded as "needs review" |
| same database | `samples/expected/compare_soda.json`, `samples/expected/review_queue.jsonl` |

`tests/test_reported_results.py` regenerates all of these and compares them with the files.

## Design decisions

* **Classify the role of each number, not the whole title.** The label space stays tiny (six roles), assembly stays
  deterministic and inspectable, and the API can show *why* it arrived at a total.
* **Constrained decoding instead of hoping the model learns unit physics.** A potency can never be a package size.
  Hard-coding that removes a whole class of errors that cost nothing to prevent.
* **Logistic regression.** About 2 s to train, deterministic, small, and its probabilities are reasonable enough to gate
  on. The errors that matter come from distribution shift, and a larger model trained on the same generator would
  not fix that.
* **Optimise silent errors, not accuracy.** A wrong unit price ranked first does more harm than a listing sent to review,
  so the comparison only ranks trusted listings of the group's main dimension and says why each other listing was
  excluded.
* **Pipeline correctness.** One transaction per ingest, primary-key idempotency, a rejects table with line numbers,
  and every parse stamped with a model fingerprint, so deploying a new model re-parses exactly the stale rows.

## Limitations

* **The training data is synthetic.** The real-world evidence is 45 + 56 hand-written titles, which is small: one title is
  2.2 percentage points on the test set. Real feeds will contain phrasings that neither covers.
* **`oz` stays genuinely ambiguous** for unseen products (`Hand Sanitizer 8 oz`, `Chickpeas 15.5 oz Can`). The model
  guesses from category words and usually has low confidence. The fix is a product-category signal from the feed.
* **The review gate fails under unfamiliar formats** (8.5% silent errors on the held-out eurogrocer style), and at the
  chosen threshold it reviews 38% of the hand-written test titles, including 14 correct ones.
* Not handled: fractions (`1/2 gal`), ranges, `= 48 regular rolls` equivalences, "buy 2 get 1" offers,
  `Bin Bags 50L x 20` (capacity × count), currencies, and non-English titles.
* The comparison picks the group's majority dimension. It does not convert between mass and volume (no density data).
* Model files are pickles. Load only files you trained yourself.
