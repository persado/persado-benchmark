# Changelog

Each version's changes, newest first. Versions follow
[semantic versioning](https://semver.org): while the version is 0.x, the
middle number goes up for any change in what a run does or reports.

## 0.10.2

- The detail table's Top-2 (Top-k) column says how many tests it rests on,
  "100.0% of 12", and reads *too few (n)* below 5 tests, as the gap rows do.
  It is scored only on tests with more than k messages, which in an A/B book
  can be a handful: the demo printed 100.0% for all three models on 3 tests,
  where guessing gets 66.7%, and the count was only in a note further down.

## 0.10.1

- `demo` runs the workbook's worked example and prints what Excel shows on
  that sheet: Persado, Opus 5.5 and Astra 6.2, five runs each, 80.0%, 57.7%
  and 50.2% calls the winner. It used to run simulated scorers on synthetic
  tests: numbers that matched nothing a reader could open, under scorer names
  the workbook does not have (`simulated-strong`, `simulated-weak`,
  `shortest-wins`), scored off Persado's scale and once each, so the gap and
  stability rows never showed. The report's banner says what the example is:
  invented campaigns, with each model's scores set to reproduce rates
  measured on real A/B tests, projected onto two-message tests.
- `worked_example.csv` moves from `examples/` into the package, so the demo
  works after `pip install`; the synthetic generator (`demo.py`) and
  `demo --tests` are gone. The demo leaves a copy of the CSV in its output
  directory, to copy the format from.
- The README's demo sample is the worked example's, and its counts-versus-rate
  table says what the report prints for three judged tests, *too few (3)*,
  rather than the 66.7% it no longer shows.

## 0.10.0

The headline follows the model-evaluation workbook as it now stands: three
models side by side (Persado, Opus 5.5, Astra 6.2), five rows each.

- **New headline rows.** Calls the winner is joined by the same figure on
  tests whose score gap (the points between the model's two best scores,
  averaged over runs) is over 20 and over 35, each reading *too few* below
  5 tests; by *Disagreed with itself on the winner* (tests whose runs did not
  all pick the same message); and by *Same message, different score*
  (messages not scored identically by every run). The headline was calls the
  winner, the pooled rank correlation and ranking stability. Ranking
  stability is gone: it failed a test whose lower ranks moved even when every
  run picked the same winner. The rank correlation is now a detail metric:
  on two-message tests it is 2 × the hit rate − 1 and says nothing more.
- **Every run is marked on its own pick.** A run that scores k messages level
  at the top earns 1/k when one of them won. A test is judged on the results
  alone: a scorer that tied its top used to be excused from the test, so a
  scorer that could not separate the messages chose the tests it was marked
  on. The demo's shortest-wins baseline moves from 25.0% of 28 tests to
  25.9% of 29.
- **Missing scores follow the workbook.** A run that left a message unscored
  is skipped for that test rather than marked wrong; a scorer that scored
  fewer than two of a test's messages, or failed on it, is not judged on that
  test, and the report says so beside its count. A test one scorer failed on
  used to be dropped for every scorer, so one scorer's failures decided what
  the others were marked on.
- **The workbook's new layout is read and filled.** Headers on row 14, runs
  in S–W, AE–AI and AQ–AU, "Enter messages" one row higher. `--scorer
  workbook` reads all three models (`workbook:<name>` reads one), and a blank
  run cell stays blank: it used to be filled with Run 1, which weighed Run 1
  twice. On write-back the scorer under test fills Persado's block and the
  baselines the next ones, each block renamed after the model that filled
  it; only Persado's block was filled before. The earlier layout (row 13,
  P–T) is still read.
- **`--baseline default`** runs the workbook's two LLMs, Opus 5.5
  (`llm:anthropic:claude-opus-5-5`) and Astra 6.2
  (`llm:openai:gpt-6-2-astra`), into its Opus and Astra blocks.
- The report flags a scorer whose scores are not on Persado's 0–100 scale,
  where the 20- and 35-point lines mean something else.
- `examples/worked_example.csv` carries the Opus and Astra runs, and the
  parity test holds the harness to the values Excel computed for all three
  models, and to the cases the missing-score rules exist for.

## 0.9.0

- `--llm-temperature T` sends a sampling temperature with every `llm:`
  request, and the report's data line says so ("LLM temperature 0"). No
  temperature was ever sent, so each model sampled at its provider's default
  (1.0 for OpenAI's and Anthropic's chat completions), and the report did not
  say. Without the flag that is still what happens: some models refuse the
  parameter outright (Claude Opus 5.5 answers that it is deprecated), so it is
  sent only when asked for. Replies cached without a temperature, or with
  another, are not reused for a run that sets one.

## 0.8.1

- `llm:openai:<model>` goes to `OPENAI_BASE_URL` when it is set, as OpenAI's
  own SDK does. It always went to `api.openai.com`, so an `OPENAI_API_KEY`
  issued by a gateway that speaks OpenAI's format was refused there.

## 0.8.0

- An `llm:` baseline can name its provider, `llm:anthropic:<model>` or
  `llm:openai:<model>`, and then uses that provider's endpoint and key
  (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`). The endpoint and key came only
  from `LLM_BASE_URL` and `LLM_API_KEY`, which a run sets once, so models
  from two providers could not be compared in one report. `llm:<model>`
  without a provider works as before, and a colon that is part of a model's
  name, as in `llm:llama3:8b`, is not read as a provider.

## 0.7.0

- Country and language are set like channel, industry and brand: `--country`
  and `--language` for the whole run, or optional `country` (`market`) and
  `language` (`lang`) columns for a file that mixes markets. They were read
  only from `PERSADO_COUNTRY` and `PERSADO_LANGUAGE`, against the rule that
  nothing describing the copy comes from the environment.
- With neither given, a run sends `US` and `en`, the API's own defaults; it
  used to send nothing. Checked live, the scores are identical, so scores
  cached before stay valid and are not paid for again. For another country
  with no language given, the API picks the country's language.
- `lock.json`'s `scored_as`, the report's "Sent as" line, and the context
  your own model receives now include the country and language.
- A run that finds `PERSADO_COUNTRY` or `PERSADO_LANGUAGE` set stops and
  names the flag that replaced it. Ignoring them would have changed the
  scores of anyone who set them without a word.

## 0.6.0

- The model-evaluation workbook's Account cell (`B1`) is read as the brand,
  like the Channel and Industry cells below it. It used to be ignored, so a
  Persado run on a workbook needed `--account` even when the workbook named
  its brand.
- A `--account` that names a different brand from that cell stops the run
  before any call, naming both. The cell would otherwise win silently, as a
  file's brand does over the flag, and a cell left over from a copied
  workbook would decide the brand.

## 0.5.0

- A run records the brand, channel and industry its Persado requests carried,
  as sent and with how many tests carried each, in `lock.json` under
  `scored_as`; the report shows the channel and industry on a "Sent as" line.
  A run used to keep none of them except the brand, and that only in
  `results.json`, which `predict` does not write: a scored file could not say
  what its scores were asked for, though industry changes them.

## 0.4.0

- The scored file is named after the input file, with `_scored` before the
  extension: `ab_tests.csv` becomes `ab_tests_scored.csv`. It was
  `scored.csv` whatever the input was called, so copies from different files
  could not be told apart once out of their run folders. A scored file scored
  again keeps its name.

## 0.3.0

- `run` and `predict` write the input file back as `scored.<ext>`, in its own
  format, with a `persado_score` column and one per baseline. A wide file gets
  one per message; the model-evaluation workbook gets Persado's runs in its
  Run 1–Run 5 columns. A run used to leave the scores only in
  `predictions.jsonl`, keyed by message id.
- The README lists every input format the reader accepts: `.ndjson`, `.xlsm`,
  an ordinary spreadsheet table and JSON wrapped under `data` were read but
  not documented.

## 0.2.0

- A call to Persado that times out, or loses its connection, after the
  request was sent is no longer retried. Persado may already have scored and
  charged it, so a retry could pay for the same message again; the test is
  reported as failed instead. A connection that never opened is still retried.
- A connection dropped after sending used to stop the whole run with an error
  trace. It now fails that one test, with a message saying why.
- A run now records how often the API answered `rate_limited` and how long it
  paused for it: printed when scoring ends, even if the run then fails, and
  stored as `meta.rate_limited` in `results.json` and on the report's data
  line.
- `--concurrency` defaults to 1; it was 4. The key's rate limit sets a run's
  pace: on a live key, 30 calls took the same 334 seconds at 4 calls at a
  time as at 1, and met the limit 61 times instead of 25.
- A run at one call at a time records its pacing in `meta.concurrency` and on
  the report's data line; it used to record nothing. The summary no longer
  says "1 calls at a time" or "1 time(s)".
- When the run quota is used up, the message says whether scores already
  received were cached. It used to say they were even under `--no-cache`.

## 0.1.0

First version: score A/B tests blind with Persado's `/v1/performance`, an LLM,
your own model or scores already in the file; lock the predictions; then
measure them with the model-evaluation workbook's rules.
