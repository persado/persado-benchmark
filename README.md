# persado-benchmark

**Don't take our word for it. Run Persado against your own A/B tests and try to prove us wrong.**

`persado-benchmark` takes A/B tests you have already run, hides the results, asks
Persado's prediction API which message would win, puts a general-purpose LLM
through the same test, locks every prediction, and only then checks them against
what actually happened.

- Bring messages from any tool: four columns in a CSV are enough
- About 50 past A/B tests is a good starting set
- Only message text leaves your machine. Results never do
- Same rules as Persado's model-evaluation workbook, so the numbers match
- Zero dependencies: Python 3.9+ standard library only

## Install

```bash
pip install persado-benchmark          # or: git clone … && pip install -e .
persado-benchmark demo                 # the workbook's worked example, no API key needed
```

## Quick start

Four steps, from no key to a verdict. Before you start: the A/B tests you
already ran, with each message's text and its result. About 50 tests is a
good starting set; fewer still runs, with wider intervals.

### 1. Get an API key

Create an account and a key at
[api.persado.com/developers](https://api.persado.com/developers); the API's
documentation is at [api.persado.com/api](https://api.persado.com/api). Put
the key in your environment, not in a file:

```bash
export PERSADO_API_KEY=pmk_…
```

Each test costs one call per message per run. A run scores every test 5
times, to check the rankings hold, so a 50-test file of two messages each
spends 500 run units. `--runs 1` spends a fifth of that.

### 2. Fill in the template

```bash
persado-benchmark template             # writes ab_tests.csv
```

```csv
campaign,message,unique_clicks,delivered
Spring sale reminder,Your spring picks are 20% off until Sunday,412,18000
Spring sale reminder,Last call: 20% off ends Sunday,538,18100
Welcome email,Welcome! Here is what to do first,1210,9400
Welcome email,You're in. Start with these three things,1105,9350
```

One row per message; rows with the same campaign name form one A/B test.
Replace the example rows with your own, copying the text and the two numbers
from whatever tool sent the messages. A file you already have works too, in
most layouts and formats: see [Your data](#your-data), and run
`persado-benchmark inspect <file>` to see how it will be read.

### 3. Score

```bash
persado-benchmark run ab_tests.csv --account "Your Brand" --industry "Financial Services"
```

Persado scores each message without seeing any result. The scores are locked
(hashed and written to disk) before the results are read, so nothing can be
adjusted after the fact.

- `--account` is required: the API scores copy for a brand. Use the real
  name; it matters only if Persado already works with that brand.
- `--industry` changes the score, so give the one the copy was written for.
- `--channel` defaults to email subject lines; for texts, pass `--channel sms`.
- Country and language default to the US and English: `--country` and
  `--language` change them.

Each can be a column in the file instead, for a file that mixes them. To put
an LLM through the same test, add `--baseline LLM=llm:<model-name>` with
`LLM_API_KEY` set; your own model joins the same way (see
[Compare with your own model](#compare-with-your-own-model)).

If the run stops (the key's quota, a lost connection), run the same command
again: scores already received are cached and are not paid for twice.

### 4. Read the report

The report is printed when scoring ends. It has this shape; the numbers below
come from `persado-benchmark demo`, which runs the workbook's worked example
and prints what Excel shows on that sheet. Its campaigns, messages and volumes
are invented. Each model's scores are set so that it calls the winner as often
as it did across real A/B tests from Persado accounts, and, for Persado, so
that this changes with the score gap as it did there. Those rates were
projected onto two-message tests: read them as a measurement replayed, not as
a fresh one.

```
A/B tests:           70
Messages scored:     143
Predictions locked:  2026-12-22T21:01:19+00:00  sha256 59f6794e05ed… (before results were read)

HEADLINE (same rules as Persado's model-evaluation workbook)
                                                  Persado            Opus 5.5           Astra 6.2  Random
  Calls the winner                     80.0% [69.1, 88.9]  57.7% [45.9, 69.3]  50.2% [37.8, 62.3]   49.2%
    score gap over 20 points                  91.3% of 23         too few (1)         too few (2)
    score gap over 35 points                  94.1% of 17         too few (0)         too few (0)
  Tests judged                                         60                  60                  60
  Disagreed with itself on the winner      0.0% (0 of 70)    14.3% (10 of 70)     12.9% (9 of 70)
  Same message, different score               0.0% of 143        72.0% of 143        98.6% of 143

  Persado: 60 of 70 tests judged (48 called correctly) · 0 tied · 10 too close to call (p ≥ 0.05)
  Chance of guessing 48 or more of 60 winners: p < 0.001

ALL 70 TESTS, NOTHING FILTERED
                      Winner accuracy  Pairwise        Top-2  Lift captured  Rank correlation
  Persado          80.7% [71.4, 88.6]     80.7%  too few (3)            56%              0.65
  Opus 5.5         58.6% [47.9, 69.3]     59.5%  too few (3)             7%              0.20
  Astra 6.2        47.1% [35.7, 59.3]     49.5%  too few (3)            -4%              0.07
  …
```

Start with **Calls the winner**: how often the top-scored message was the one
that won. It counts only tests with a clear winner, which is why fewer tests
are judged than were scored, and the bracket is its 95% confidence interval.
Compare it with the **Random baseline**, what guessing would score on the same
tests. The two lines under it are the same figure on the tests where the
model's two best scores were more than 20 and more than 35 points apart, on
Persado's 0–100 scale; below 5 tests they read *too few*, as in the workbook.
A model whose scores sit close together rarely opens a gap that wide: above,
Opus 5.5 and Astra 6.2 do on one or two tests, so those lines read *too few*.
That blank is a finding, not missing data. A scorer run more than once also
gets two stability rows, **Disagreed with itself on the winner** and **Same
message, different score**; a scorer that gives one fixed score reads zero on
both, as Persado does here. [Metrics](#metrics) explains every number, and
[Reading the result fairly](#reading-the-result-fairly) what a good result
does and does not show.

Everything is saved in `runs/<timestamp>/`: `report.md`, `results.json`, and
`predictions.jsonl` with `lock.json`, the record of what was predicted before
the results were read. Next to them is your own file again with a
`persado_score` column added (see [The scored file](#the-scored-file)).

## Your data

Anything that gives you the message text and a result per message works:
an ESP, a CRM, an ad platform, an experimentation tool, a spreadsheet someone
kept. It reads:

- **delimited text**: `.csv` and `.tsv`; commas, semicolons, tabs and pipes
  are told apart on their own;
- **JSON**: `.json`, a list of records or one under `data`, `results`,
  `records`, `rows` or `items`; and `.jsonl` / `.ndjson`, one record a line;
- **spreadsheets**: `.xlsx` and `.xlsm`, either the Persado model-evaluation
  workbook or any sheet whose first row is the header (`--sheet` picks one).
  These need `pip install 'persado-benchmark[excel]'`.

### Supported data formats

Two choices, independent of each other: how the rows are laid out, and what the
outcome column holds. All four combinations are supported and shipped as
examples — the same six A/B tests written four ways.

|  | **Counts** (`unique_clicks` + `delivered`) | **A rate** (`click_rate`, `ctr`, `response_rate`) |
|---|---|---|
| **Long** — one message per row | [`long_counts.csv`](https://github.com/persado/persado-benchmark/blob/main/examples/long_counts.csv) | [`long_rate.csv`](https://github.com/persado/persado-benchmark/blob/main/examples/long_rate.csv) |
| **Wide** — one test per row, `_a` / `_b` / `_c` suffixes | [`wide_counts.csv`](https://github.com/persado/persado-benchmark/blob/main/examples/wide_counts.csv) | [`wide_rate.csv`](https://github.com/persado/persado-benchmark/blob/main/examples/wide_rate.csv) |

A filled-in model-evaluation workbook (`.xlsx`) is a fifth input and reads as
long + counts, with the runs of all three of its models; [`worked_example.csv`](https://github.com/persado/persado-benchmark/blob/main/src/persado_benchmark/worked_example.csv), the demo's
data, is the workbook's worked example as a CSV: Persado's runs in `Run 1`–`Run 5`, each LLM's in
`<name> Run 1`–`<name> Run 5`.

Every one of those runs is in [`examples/results/`](https://github.com/persado/persado-benchmark/tree/main/examples/results), and the
test suite re-runs each example and compares it with the committed report, so
the files below are what the tool actually prints today.

**Layout changes nothing.** `long_counts` and `wide_counts` are the same six
tests and produce identical numbers, as do `long_rate` and `wide_rate`. Use
whichever shape your export already has.

**The outcome column changes what can be concluded.** On those six tests:

| | Tests judged | Called correctly | The report's headline |
|---|---|---|---|
| counts | 3 of 6 | 2 of 3 | *too few (3)*: below 5 judged tests, as in the workbook |
| a rate | 6 of 6 | 3 of 6 | 50.0% |

Same data, same scores. With counts, a test is judged only once its best
message beat the runner-up in a two-proportion test (p < 0.05), and three of
the six differences are too small to call. With a rate alone that test cannot
be run — a 2.02% against a 2.00% could be ten thousand sends or ten — so every
test with an untied best result is judged, noise included, and the headline is
diluted by tests the data cannot settle.

So **counts are the real test and a rate is a weaker one.** A rate-only file
still runs, and the report says plainly in its notes that the significance gate
was not applied, but a benchmark meant to prove or disprove a model should be
exported with clicks and deliveries.

Column names are matched loosely (`Campaign Name`, `Subject`, `Unique Clicks`,
`Delivered` and many variations). Check how a file is read before spending API calls:

```bash
persado-benchmark inspect my_export.csv
```

If a column is not recognised, name it:

```bash
persado-benchmark run my_export.csv \
    --map experiment="Test Name" --map text="Headline" \
    --map successes="Conversions" --map delivered="Impressions" --metric conversion
```

Fields: `experiment`, `variant`, `text`, `preheader`, `headline`, `body`, `cta`,
`successes`, `delivered`, `sent`, `rate`, `channel`, `industry`, `account`,
`country`, `language`. The last five are optional: a flag of the same name
sets them for the whole run.

For a few platforms there are optional presets that already know the export's
column names: `--source salesforce | klaviyo | sailthru | braze | iterable`
(`persado-benchmark sources` lists them). They are shortcuts, not requirements.

**Which result to use.** `--metric click` (default), `open` or `conversion`.
Use the same basis for every message of a test, and counts rather than a rate
wherever the export has them (see above). Avoid open rates, which automatic
mail-privacy opens make unreliable.

**No need to prefilter.** Put in every test from a period. The report lists what
was set aside and why: campaigns with a single message, tests with a missing
result, exact ties. The same message sent to several segments is pooled.

### How many tests?

About **50 A/B tests** is enough to start. Not all of them will be judged: a test
only counts toward "calls the winner" when its best message clearly beat the
runner-up, and typically a third to a half are too close to call. Fifty tests
usually leaves 25 to 35 judged, which is enough to tell a model that calls most
winners from one that is guessing, and the report prints the exact probability
that guessing would do as well. It is not enough to separate two models that
are a few points apart; for that, add more tests. Fewer than 50 still runs.

## Compare with an LLM

The same prompt is used either way. It gives the LLM the messages, the channel
and industry, and a clear target, and nothing about results.

**With an API key** (any OpenAI-compatible endpoint; set `LLM_BASE_URL` for
providers other than OpenAI):

```bash
persado-benchmark run ab_tests.csv --baseline LLM=llm:<model-name>
```

To compare models from more than one provider in one run, name the provider:
each uses its own key, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`, so the run
needs no `LLM_*` variables. `OPENAI_BASE_URL`, if set, sends the `openai` ones
to that address instead, as it does for OpenAI's own SDK: for a key issued by
a gateway that speaks OpenAI's format.

```bash
persado-benchmark run ab_tests.csv \
  --baseline Claude=llm:anthropic:<model-name> \
  --baseline GPT=llm:openai:<model-name>
```

`--baseline default` runs the two LLMs the model-evaluation workbook compares
Persado with, Opus 5.5 (`llm:anthropic:claude-opus-5-5`) and Astra 6.2
(`llm:openai:gpt-6-2-astra`), and needs both keys. Run on the workbook, their
runs fill its Opus and Astra blocks; any other LLM, named as above, fills the
next free block instead and the block takes its name.

**Without an API key**, paste the prompt into any chat assistant:

```bash
persado-benchmark prompt ab_tests.csv          # writes llm_prompts/prompt_01.txt …
# paste each prompt into a new chat, save all replies in llm_prompts/replies.txt
persado-benchmark run ab_tests.csv --baseline LLM=reply:llm_prompts/replies.txt
```

The prompt (`prompts.py`):

```text
You are an expert direct-response marketer. You predict which marketing message
will get the best response from its audience.

Below are marketing messages from past A/B tests (channel: …, industry: …).
Within each test, the messages went to comparable random splits of the same
audience at the same time, so differences in response come from the wording.

For every message, predict its click-through rate relative to the other messages
in the same test. Give each message a score from 0 to 100, where a higher score
means a higher click-through rate. Scores are only compared within a test, never
across tests.

Rules
- Judge only the text shown. You have not been given results; do not ask for
  them or search for them.
- Consider what drives response on this channel: clarity of the offer,
  relevance, emotional appeal, urgency, specificity, length and tone.
- Score every message. Keep the messages in the order given.
- Reply with JSON only. No explanation, no markdown.

Reply format: one line per test, {"test": "<test id>", "scores": [s1, s2, ...]},
with one number per message in the order given. Copy each test id exactly.

Test T720430
1. Your February statement is ready
2. Your overdraft terms are changing on 1 October
…
```

Think a better prompt would beat Persado? Copy `TEMPLATE` from `prompts.py` into
a file, edit it, and pass `--llm-prompt my_prompt.txt`. Each scorer is run five
times by default (`--runs`), which is what the two stability rows measure;
for the paste flow, repeat in fresh chats and pass the reply files comma separated.
Each model samples at its provider's default temperature; `--llm-temperature 0`
sends one with every request, for models that accept it (Claude Opus 5.5 does
not).

## Compare with your own model

If you already predict which message will win, put your model in the run as a
baseline. It gets exactly what Persado gets — the messages, channel, industry
and brand, never the results — its predictions are locked alongside Persado's,
and the report measures both the same way, side by side, with a head-to-head
line saying which one called more winners and whether the gap is more than
chance.

Your model can come in four ways:

```bash
--baseline internal=column:model_score                # scores already logged in your file
--baseline internal=py:examples/my_model.py:score     # a Python function
--baseline internal="cmd:./examples/score.sh"         # any program, in any language
--baseline length                                     # "shortest wins" sanity floor
```

The two files in [`examples/`](https://github.com/persado/persado-benchmark/tree/main/examples)
are working starting points; copy one and replace its scoring with a call to
your model:

- [`my_model.py`](https://github.com/persado/persado-benchmark/blob/main/examples/my_model.py)
  defines `score(texts, context)`, which returns one number per message,
  higher meaning predicted to perform better. Its placeholder counts urgency
  words.
- [`score.sh`](https://github.com/persado/persado-benchmark/blob/main/examples/score.sh)
  reads one test as JSON on stdin and prints a JSON list of scores. Its
  placeholder scores by length.

Both receive the same context for each test: `experiment_id`, `channel`,
`industry`, `account`, `country`, `language` (`null` where neither the file
nor a flag gives one), and `variants`, each with its `id`, `text`, and all
its content parts (text, preheader and so on) as `fields`. Scores are only compared within a test, so
any scale works.

`--scorer` takes the same specs. `--scorer workbook` uses the scores in a
model-evaluation workbook that Persado has already returned, so the LLM
comparison can be run on it without API access. The workbook's other models
come along with it, read from their own blocks; `workbook:<name>` reads one
of them alone. A blank run cell stays blank: the workbook skips that run.

## How the blind test works

1. **Split.** The loader separates message text from results. Scorers receive
   `BlindExperiment` objects, which have no result fields at all.
2. **Score.** Every scorer ranks the messages within each test.
3. **Lock.** Predictions are written to `predictions.jsonl` and their SHA-256
   goes into `lock.json`. So do the brand, channel, industry, country and
   language each request to Persado carried (`scored_as`), as sent, with how
   many tests carried each: industry changes Persado's score, so a score is
   only reproducible with them. The report shows them on its "Sent as" line.
4. **Reveal.** Results are read only after the lock exists. `evaluate` refuses
   to run if the predictions were edited afterwards.
5. **Measure.** Metrics and confidence intervals are computed.

If you would rather not trust our code with step 1, do it yourself. Delete the
result columns from a copy of your file, then:

```bash
persado-benchmark predict  blind_copy.csv --out runs/blind
persado-benchmark evaluate runs/blind ab_tests.csv
```

The request body is built in one function, `PersadoScorer.build_request`, and
contains the message texts plus channel and industry. Nothing else.

### The scored file

`run` and `predict` also write your file back into the run folder, named
after it with `_scored` added (`ab_tests.csv` → `ab_tests_scored.csv`), with
each scorer's score next to each message,
so you can sort and filter the predictions in the tool you exported from.
Every original cell is kept as it was, in the same order; the scores are added:

| Your file | What is added |
|---|---|
| CSV, TSV, JSON, JSONL, a spreadsheet table | a `persado_score` column after the last one, and one for each baseline you ran (`--baseline LLM=…` adds `llm_score`) |
| a wide file, one test per row | one column per message: `persado_score_a`, `persado_score_b`, … |
| the model-evaluation workbook | each scorer's runs in a model block's Run 1–Run 5 columns, where the workbook's own formulas read them: the scorer under test in Persado's, the baselines in the next blocks (a block filled by another model takes its name), and any beyond the three on a sheet of their own, *Other scorers* |

- A score is the average of a message's runs. Persado's are whole numbers, and
  every run gives the same one.
- A message that was not scored has an empty cell (`null` in JSON), never a
  zero: a campaign with a single message, a test that was set aside, or one
  the scorer failed on. The same message sent to several segments gets its
  score on every row.
- Scores that came from the file itself (`column:` or `workbook`) are already
  in it, so they are not written again.
- Scoring a scored file again replaces its score columns rather than adding a
  second set.
- A spreadsheet's cells, formulas, styles and conditional formatting are kept,
  and formulas recalculate when the file is opened. Charts and pictures cannot
  be carried over; if the file has any, the run says so, and your original
  still has them.

The scored file is a convenience copy, written after the predictions are
locked. `predictions.jsonl` and `lock.json` remain the record of what was
predicted, and they are what `evaluate` checks.

## Metrics

**Headline, identical to the model-evaluation workbook.** Not a claim but a
test: `tests/workbook_oracle.py` is the spreadsheet's own formulas transcribed
by hand, and `tests/test_workbook_parity.py` holds the two implementations to
the same numbers — on the workbook's worked example, for all three of its
models and against the values Excel itself computed, and on 400 random
datasets built to land on the awkward cases (ties in the scores, ties in the
results, two-message tests, tests nobody can judge, scores left blank).

Where the harness knowingly goes beyond the workbook, it says so in the report:
a file carrying rates but no clicks and deliveries cannot have the
two-proportion test applied, so an untied best result is accepted and a note
records it.

| Metric | Meaning |
|---|---|
| Calls the winner | Share of judged tests where the top-scored message had the best result. A test is judged when its best message beat the runner-up in a two-proportion test (`--alpha`, default 0.05), the top result is not tied, and the model scored two or more of its messages. Each run is marked on its own pick; a run that scores k messages level at the top earns 1/k when one of them won |
| … score gap over 20 / over 35 points | Calls the winner on the judged tests where the model's two best scores, averaged over runs, are more than 20 / 35 points apart (0 when its top is tied). *Too few* below 5 tests |
| Disagreed with itself on the winner | Share of tests whose runs did not all pick the same message, over tests with two or more scored messages and two or more runs |
| Same message, different score | Share of messages not scored identically by every run that scored them |

A run that left a message unscored is skipped for that test, as the workbook
skips it, rather than marked wrong; a scorer that scored fewer than two of a
test's messages, or failed on it, is not judged on that test, and the report
says so beside its count.

**Detail, ours.**

| Metric | Meaning |
|---|---|
| … score gap of 20 or less / 21 to 35 | The other two gap bands, from the workbook's hidden working sheets |
| Rank correlation | Spearman: ranks centred within each test, pooled across tests. Two-message tests without a clear winner are left out |
| Winner accuracy | The top pick of the scores averaged over runs, on every test, judged or not; a scorer that ties its top picks gets partial credit. This and the rows below need every message scored, so a test a scorer left partly unscored is left out of them |
| Pairwise accuracy | Share of message pairs within a test ordered correctly |
| Top-k accuracy | The winner is among the top k predictions (`--top-k`, default 2) |
| Lift captured | How much of the gap between "pick at random" and "always pick the winner" the scorer closes |
| Random baseline | What guessing scores on these exact tests. Below 50% once tests have more than two messages |
| Head to head | Paired difference between the primary scorer and each baseline, with an interval and an exact sign test |

Brackets are 95% bootstrap intervals that resample whole tests.

`results.json` records how the run was paced: `meta.runs` (repeat scorings per
message), `meta.concurrency` (calls in flight at once, `--concurrency`,
default 1) and `meta.rate_limited` (how many times the API answered
`rate_limited`, and the seconds the run paused for it). Only scorers that go
over the network are paced, so a run with none records `null`. When a rate
limit is what failed a run, the pacing is the first thing to look at, and the
report prints it beside the data line. If you raised `--concurrency`, lower it
and run again; at one call at a time, run again later.

## Reading the result fairly

- **Scores compare within a test.** A 70 in one campaign and a 60 in another
  says nothing about which campaign did better.
- **Wording tests only.** If messages also differed in audience, send time,
  offer or imagery, the result measures those too.
- **History the model may have seen.** If Persado already works with your brand,
  ask which campaigns were in its training data and leave those out.
- **Use every test in a period**, not a hand-picked set.

## Persado API

The Persado scorer calls `POST /v1/performance` of the Martech API
([reference](https://api.persado.com/api/reference.html)), up to 10 messages
per call. [docs/api-contract.md](https://github.com/persado/persado-benchmark/blob/main/docs/api-contract.md) describes the request,
the response and the errors.

```bash
export PERSADO_API_KEY=pmk_…            # from the developer dashboard
export PERSADO_API_URL=…                # optional, the API base; defaults to https://api.persado.com/api
```

The request carries copy, channel and account identity. Unknown fields are
rejected by the API with `400`, so nothing else can be sent by accident.

**Scores are whole numbers**, rounded half up from the API's two decimals
(64.5 → 65, 64.49 → 64) — the same scores the model-evaluation workbook uses,
so the same messages count as tied.

What to expect from a run:

- **A test with more than 10 messages** is split across calls; each message
  is scored on its own, so no score changes.
- **A missing score is an error**, never read as zero.
- **A call that times out after it was sent is not retried.** Persado may
  already have scored and charged it, so a retry could pay twice; the test is
  reported as failed. A connection that never opened is retried.
- **Copy with personal data is refused** (`422 sensitive_data_detected`), and
  the run reports it as a scorer error for that test.
- **`429 rate_limited` is waited out**; **`429 quota_exhausted` stops the run
  at once**, because the key's run budget is spent and no wait will help. What
  had come back is cached, so a rerun with a funded key does not pay for it
  again.

**Industry changes the score; the brand name matters only to existing Persado
customers.** Set the industry on every run, with `--industry` or an industry
column, and pick the one the copy was written for: it is a measurement
setting, not a label. For a brand Persado does not already work with, the name
changes nothing; for an existing customer it may, so use the real brand name.

The API requires `account.name`, so a run needs a brand, given the same way as
channel and industry — a column in the file, or a flag for the whole run:

```bash
persado-benchmark run ab_tests.csv --account "Acme Bank"
```

```csv
brand,campaign,message,unique_clicks,delivered
Acme Bank,Spring sale reminder,Your spring picks are 20% off until Sunday,412,18000
```

The column wins where both are given, and is read as `account`, `brand`,
`client`, `advertiser` or `company`; `--account` also fills any blank cells in
that column. In the model-evaluation workbook the brand is the Account cell
(`B1`), read like the Channel and Industry cells below it; there, a
`--account` that names another brand stops the run, since a cell left over
from the workbook it was copied from is as likely to be the mistake as the
flag. If any test is left without a brand, the run stops before spending a
single API call and names those tests. The brand appears in the report header
and in `lock.json`, so a saved run always says which brand it was scored for.

Country and language work the same way, with defaults: `--country` and
`--language`, or `country` (also `market`) and `language` (also `lang`)
columns for a file that mixes markets. Neither is needed for US English. A
run sends `US` and `en` unless told otherwise, the API's own defaults; for any
other country without a language, the API uses that country's language,
since a fixed `en` would score German copy as English. Both go into
`lock.json` and the report's "Sent as" line. `PERSADO_COUNTRY` and
`PERSADO_LANGUAGE` are no longer read; a run that finds them set stops and
names the flag to use.

Responses are cached in `.persado-benchmark/cache`, so an interrupted run
resumes without paying twice.

## Development

```bash
pip install -e '.[excel]'
python -m unittest discover -s tests -v
```

## Licence

[PolyForm Internal Use 1.0.0](https://github.com/persado/persado-benchmark/blob/main/LICENSE).
The source is open to read, but this is not an open-source licence. You may
use and change the tool for the internal business operations of your company,
which includes benchmarking Persado on your own A/B tests. You may not
distribute it, sell it, or offer it to others as a product or service.
