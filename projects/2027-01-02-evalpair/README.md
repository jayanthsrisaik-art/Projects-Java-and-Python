# evalpair: is prompt B really better than prompt A?

AI engineering · 2027-01-02 · Python 3.10+ standard library (pytest for tests, optional `anthropic` SDK for live runs)

## Problem

Someone changes a system prompt, swaps in a cheaper model or adds a few-shot example, runs the
eval set, and the pass rate moves from 71.8% to 75.0%. Should this ship?

The usual answers go wrong in a few specific ways:

* **Samples get counted as cases.** Running each case k = 5 times and then testing 400 vs 400
  samples treats the 5 outcomes of one case as independent. They are not. They share the case's
  difficulty and the variant's behaviour on that case. When B helps on some inputs and hurts on
  others, this shortcut flags a "significant" change far too often (measured below: 13.9–24.5%
  of the time at a nominal 5%).
* **The pairing is thrown away.** Both variants ran on the same cases. An unpaired test ignores
  that, which makes it too cautious in the easy case and too confident in the hard case.
* **Per-tag slicing turns up findings by chance.** With five tags, one of them will look
  significant even when nothing changed there.
* **"No significant difference" gets read as "the cheap model is fine".** That is a
  non-inferiority question, and it needs a margin.
* **The case-level picture gets lost.** A +3 pp average can hide two cases that always passed
  before and now always fail.

evalpair runs variants over an eval set (with a deterministic mock model or Claude) and compares
two runs with **paired, case-clustered** statistics. The report gives a verdict, a non-inferiority
check, Holm-corrected per-tag effects, a list of regressions and fixes, flaky cases, and an
estimate of how many cases you would need to detect a given effect. A `--gate` flag turns the
report into a CI check.

## Architecture

```
samples/cases.jsonl ──┐
variant JSON (A, B) ──┼─> runner ──> backend (mock | anthropic) ──> graders ──> runs/*.jsonl
                      │                                                         (case, sample, output, passed, served_by)
                      └─> compare(A.jsonl, B.jsonl)
                              per-case pass rates (k samples -> one rate per case)
                              ├─ case bootstrap CI of mean(rate_B - rate_A)
                              ├─ paired sign-flip test (exact DP; = exact McNemar when k = 1)
                              ├─ verdict (CI and sign-flip must agree) + non-inferiority margin
                              ├─ per-tag diffs, sign-flip p, Holm adjustment
                              ├─ buckets: regression / fix / shifted / flaky
                              ├─ cases needed for a target effect (from per-case diff SD)
                              └─ naive pooled z-test (shown only for contrast)
simulate: fresh synthetic case sets per trial -> false-positive rate, power, CI coverage
```

| module | role |
|---|---|
| `evalpair/graders.py` | `exact`, `numeric` (last number, tolerances), `choice` (exactly one label, whole word), `contains_all`, `regex`, `json_fields` (fenced or bare JSON, tolerant number compare) |
| `evalpair/backends.py` | `MockBackend`: simulated model with shared per-case difficulty, variant skill per tag, variant×case interaction and formatting noise. It writes real text answers, right or wrong. `AnthropicBackend`: Claude Messages API |
| `evalpair/runner.py` | runs k samples per case and grades them. A failed call is stored as a failed sample with its error. `regrade` re-applies the graders to stored outputs |
| `evalpair/stats.py` | bootstrap CI, exact/Monte Carlo sign-flip test, naive pooled z-test, cases-needed estimate, Holm |
| `evalpair/compare.py` | builds the report, text rendering and the gate rule |
| `evalpair/simulate.py` | calibration experiment |
| `scripts/make_cases.py` | builds the 80 sample cases (seeded templates with computed answers) |
| `scripts/mock_truth.py` | prints the mock's true per-tag pass rates, to check reports against |

## Setup

```bash
cd projects/2027-01-02-evalpair
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt            # only pytest; the package is stdlib-only
# optional live mode:
pip install anthropic
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

## Usage

```bash
# 1. run each variant: 80 cases x 5 samples, offline mock model
python -m evalpair run --cases samples/cases.jsonl --variant samples/variants/prompt_a.json --samples 5 --out runs/prompt_a.jsonl
python -m evalpair run --cases samples/cases.jsonl --variant samples/variants/prompt_b.json --samples 5 --out runs/prompt_b.jsonl

# 2. compare (A = baseline, B = candidate)
python -m evalpair compare --cases samples/cases.jsonl runs/prompt_a.jsonl runs/prompt_b.jsonl --json runs/report.json

# 3. "can we switch to the cheaper model?": non-inferiority at 5 pp, as a CI gate (exit 1 on fail)
python -m evalpair run --cases samples/cases.jsonl --variant samples/variants/cheap_model.json --samples 5 --out runs/cheap_model.jsonl
python -m evalpair compare --cases samples/cases.jsonl runs/prompt_a.jsonl runs/cheap_model.jsonl --margin 0.05 --gate

# after fixing a grader, re-score stored outputs without re-calling the model
python -m evalpair regrade --cases samples/cases.jsonl runs/prompt_a.jsonl

# calibration experiment (about 1 minute for --full at 2000 trials)
python -m evalpair simulate --full --trials 2000 --out reports/calibration.md

# live: same commands with --backend anthropic (each variant file names its model and effort)
```

Case format (JSONL): `{"id", "input", "expected", "grader": {"type", ...}, "tags": [...]}`.
Variant format: `name`, `system`, `prompt_template` (with `{input}`), `model`, `effort`,
`max_tokens`, and a `mock` block for the simulator.

### Sample inputs and expected outputs

* `samples/cases.jsonl`: 80 cases, 16 each of arithmetic word problems, invoice JSON extraction,
  ticket routing, date normalisation and colour-list extraction.
* `samples/variants/*.json`: `prompt_a` (baseline), `prompt_b` (new prompt: much better at
  extraction, worse at dates), `cheap_model` (slightly weaker overall).
* `samples/runs/*.jsonl`: the mock runs produced by the commands above (5 samples per case).
* `samples/expected/prompt_b_vs_a.{txt,json}` and `cheap_vs_a_margin5.{txt,json}`: the exact
  reports. The tests regenerate the runs and reports and compare them byte for byte.

`prompt_b` vs `prompt_a` (from `samples/expected/prompt_b_vs_a.txt`):

```
pass rate (mean over cases): A 71.8%   B 75.0%
difference B-A: +3.2 pp   95% CI [-4.0 pp, +10.8 pp] (case bootstrap)
paired sign-flip p = 0.4336 (exact), discordant cases: 55
VERDICT: NO_DETECTABLE_DIFFERENCE
cases needed to detect 5 pp at 80% power: ~364
  tag                   n     A       B      diff    CI                      p      Holm
  classification       16   80.0%   73.8%    -6.2 pp  [-18.8 pp, +5.0 pp]    0.4414  0.8828
  dates                16   65.0%   43.8%   -21.2 pp  [-36.2 pp, -6.2 pp]    0.0312  0.1250
  extraction           16   67.5%   91.2%   +23.8 pp  [+10.0 pp, +38.8 pp]   0.0098  0.0488  *
  lists                16   71.2%   86.2%   +15.0 pp  [+1.2 pp, +31.2 pp]    0.0898  0.2695
  math                 16   75.0%   80.0%    +5.0 pp  [-11.2 pp, +21.2 pp]   0.6807  0.8828
regressions (A reliable pass -> B reliable fail): 2  date-00, date-09
fixes (A reliable fail -> B reliable pass): 6  extract-10, extract-13, extract-14, list-12, list-13, math-00
```

The mock is a simulation, so its true expected pass rates on these 80 cases are known
(`reports/mock_truth.md`). We can check this report against them:

| tag | true B-A | observed B-A | what the report said |
|---|---|---|---|
| (all) | -1.5 pp | +3.2 pp | no detectable difference (correct: the headline +3.2 pp is noise) |
| extraction | +17.7 pp | +23.8 pp | significant after Holm (correct) |
| dates | -26.4 pp | -21.2 pp | p = 0.031, not significant after Holm (a real effect missed at 16 cases) |
| lists | +3.0 pp | +15.0 pp | raw bootstrap CI excludes 0, sign-flip p = 0.09, Holm 0.27 (the bootstrap alone would have reported a false finding) |

`cheap_model` vs `prompt_a` with `--margin 0.05`: observed +1.2 pp (CI −5.8 to +8.2 pp; the true
difference is −3.0 pp). The verdict is no detectable difference, non-inferiority **FAIL**s
because the data cannot rule out a loss larger than 5 pp, and `--gate` exits 1. The naive pooled
CI has a lower bound of −5.0 pp, right at the margin, because it treats 400 samples as 400 cases.

## Measured results: calibration

From `reports/calibration.md` (2,000 trials per row, seed 0, α = 0.05, ± ≈ 0.005–0.011 one Monte
Carlo SE). Each trial draws a fresh case set from the population. *identical*: A and B are the
same. *mixed_null*: B is +15 pp on half the inputs and −15 pp on the other half, so the
population effect is 0. *gain8*: B is +8 pp on every input.

| scenario | cases × samples | naive pooled z | case bootstrap | sign-flip | evalpair verdict | naive CI coverage | bootstrap CI coverage |
|---|---|---|---|---|---|---|---|
| identical | 60 × 5 | 0.024 | 0.058 | 0.039 | 0.039 | 0.976 | 0.942 |
| mixed_null | 60 × 5 | **0.139** | 0.058 | 0.042 | 0.042 | **0.857** | 0.942 |
| gain8 (power) | 60 × 5 | 0.514 | 0.596 | 0.541 | 0.539 | 0.968 | 0.943 |
| identical | 60 × 1 | 0.020 | 0.041 | 0.025 | 0.025 | 0.978 | 0.959 |
| mixed_null | 60 × 1 | 0.036 | 0.040 | 0.025 | 0.025 | 0.964 | 0.961 |
| gain8 (power) | 60 × 1 | 0.135 | 0.161 | 0.121 | 0.121 | 0.964 | 0.931 |
| identical | 30 × 10 | 0.022 | 0.067 | 0.040 | 0.040 | 0.977 | 0.933 |
| mixed_null | 30 × 10 | **0.245** | 0.072 | 0.048 | 0.048 | **0.750** | 0.928 |
| gain8 (power) | 30 × 10 | 0.493 | 0.585 | 0.498 | 0.498 | 0.966 | 0.936 |

What this shows:

* Under *mixed_null*, the naive pooled-sample test reports a difference 13.9% of the time with
  5 samples per case and 24.5% with 10 samples, and its 95% CI covers the truth only 85.7% and
  75.0% of the time (the 30 × 10 design puts more of its samples into fewer cases). With one
  sample per case it is fine (3.6%), because then samples are cases.
* When the variants are identical, the naive test goes the other way: too cautious (2.0–2.4%).
* The case bootstrap is slightly liberal with few cases (5.8–7.2% false positives). The
  sign-flip test stays at or below level (2.5–4.8%). evalpair's verdict requires both to
  agree, which gives the sign-flip test's error rate: 2.5–4.8%. The bootstrap CI is still
  reported for the size of the effect.
* Repeated samples buy power: detecting +8 pp on 60 cases goes from 12.1% power at k = 1 to
  53.9% at k = 5. Even so, 60 cases are not enough to catch a real 8 pp gain reliably. The
  report's "cases needed" line exists for this reason.

## Design decisions

* **The case is the unit.** Samples are averaged into one pass rate per case before any test
  runs. Repeated samples reduce noise within a case but never count as extra cases.
* **The verdict needs two tests to agree.** The percentile bootstrap gives an interpretable CI
  but was measured to be liberal at 30–60 cases. The sign-flip test is exact under
  exchangeability. An earlier version used the CI alone; the calibration run above is why that
  changed.
* **The sign-flip test is exact when possible.** Per-case differences are rationals with small
  denominators, so the null distribution is computed exactly by dynamic programming over integer
  sums. This is the exact McNemar test when k = 1. Monte Carlo is used only when the grid is
  huge. A test checks it against brute-force enumeration.
* **Non-inferiority is its own question.** `--margin` answers "is B no more than m worse?" using
  the CI's lower bound. "No detectable difference" never passes the gate on its own when a
  margin is set.
* **Holm across tags.** Per-tag p-values are adjusted for the number of tags. The sample report
  shows why: the `lists` slice looks like a gain, and it is noise.
* **Case-level buckets.** A regression means A reliably passed (≥ 80% of samples) and B reliably
  fails (≤ 20%). These are the cases to read first, whatever the average says.
* **The mock writes real text.** Right and wrong answers come with formatting noise (prose
  wrappers, code fences, thousands separators, upper case), so the graders run exactly as they
  would on live outputs. Difficulty is shared across variants; a separately seeded
  variant×case interaction makes variants disagree case by case, as real prompts do.
* **Live mode records who answered.** The Claude backend enables server-side refusal fallbacks.
  Because a fallback model answering would confound the A/B comparison, `served_by` is stored
  per sample and the report warns when a run was served by more than one model. Refusals and API
  errors count as failed samples and are reported, not dropped.
* **Standard library only** for the package, so it runs anywhere an eval does.

## Limitations

* The live Claude backend is implemented and unit-tested against a fake client only. It was not
  run against the API here (no credentials in this environment), and no live results are
  claimed.
* Every measured number above comes from synthetic data: the mock model and the simulation
  scenarios. Real eval sets can have structure these scenarios don't cover, such as near-duplicate
  cases, which make the effective number of cases smaller than the count.
* Graders are deterministic string checks. Open-ended answers need a rubric or an LLM judge, and
  judge noise then adds a variance component that evalpair doesn't model.
* The bootstrap CI is a percentile interval, measured at 92.8–96.1% coverage rather than 95%. BCa or
  studentised intervals would do better with few cases.
* Cases are weighted equally. There is no stratified or importance weighting to match a
  production traffic mix.
* The "cases needed" figure is a normal approximation from the observed per-case SD, so it is a
  rough guide, not a guarantee.
* The thresholds for regression/fix buckets (80% / 20%) and for shifts (40 pp) are fixed
  constants.

## Tests

```bash
python -m pytest        # 43 tests, ~3 s
```

The tests cover: each grader's tolerance and strictness; the exact sign-flip test against
brute-force enumeration and the McNemar special case; the Monte Carlo fallback against the exact
result; hand-computed naive z; Holm; the compare verdict, gate, non-inferiority, buckets, flaky
cases, missing cases and input validation; mock determinism (perfect and hopeless variants
grade as such, tag skill moves only its tag); the Claude request shape with a fake client
(refusal and errors count as failures); byte-for-byte reproduction of the committed sample runs
and expected reports; and the calibration claim on a small seeded run.
