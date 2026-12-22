# PERSADO BENCHMARK RESULTS

- A/B tests: 6
- Messages scored: 13
- Data: Any tool · outcome: click rate · 5 runs per scorer
- Predictions locked: 2026-12-22T13:25:47+00:00  sha256 ec64634bd451… (before results were read)

## HEADLINE (same rules as Persado's model-evaluation workbook)

|  | internal_score | Random |
|---|---|---|
| Calls the winner | 50.0% [16.7, 83.3] | 47.2% |
| - score gap over 20 points | too few (0) |  |
| - score gap over 35 points | too few (0) |  |
| Tests judged | 6 |  |

- internal_score: 6 of 6 tests judged (3 called correctly) · 0 tied · 0 too close to call (tied results) — judged without a significance test, see the note below
- Chance of guessing 3 or more of 6 winners: p = 0.604

## ALL 6 TESTS, NOTHING FILTERED

|  | Winner accuracy | Pairwise | Top-2 | Lift captured | Rank correlation |
|---|---|---|---|---|---|
| internal_score | 50.0% [16.7, 83.3] | 55.6% | too few (1) | 45% | -0.11 |
| Random baseline | 47.2% | 50.0% |  | 0% | 0.00 |

- internal_score calls the winner by score gap: 20 or less 50.0% of 6 · 21 to 35 n/a · over 35 n/a

## Notes
- Sending internal_score's top pick instead of an average message: +5.1% click rate.
- Calls the winner: the top-scored message had the highest click rate. A test is judged only when the best result beat the runner-up in a two-proportion test (p < 0.05), the top result is not tied, and the model scored two or more of its messages. Every run is marked on its own pick, and a run that scores k messages level at the top earns 1/k when one of them won.
- A rate without counts is a weaker test. With no clicks and deliveries behind it, the two-proportion test cannot run, so every test whose best result was untied has been judged — including differences that are noise. Treat the headline as an upper bound and export counts to get the p < 0.05 gate.
- Score gap: the points between a model's two best-scored messages, its scores averaged over runs (0 when its top is tied). The gap lines split the judged tests, they do not select them: 20 or less plus over 20 is every judged test. Below 5 tests a line reads "too few", as in the workbook.
- internal_score's scores run from 0.3 to 0.71, not on Persado's 0-100 scale, so its 20- and 35-point gap lines are in its own units and are not comparable with Persado's.
- Every scorer gave one score per message, so neither stability row can be measured: one run cannot disagree with itself. A scorer that can answer differently each time (Persado, an LLM) is run --runs times, 5 by default, as in the workbook.
- Rank correlation (a detail metric): Spearman, ranks centred within each test and pooled across tests — -0.11 is inverted (strong ≥0.7 · moderate ≥0.4 · weak ≥0 · inverted <0).
- Brackets are 95% bootstrap confidence intervals over tests.
- Top-2 uses the 1 test with more than 2 messages; below 5 it reads "too few". Lift captured: share of the gap between picking at random and always picking the winner.
- Random baseline: what guessing scores on these exact tests (below 50% when tests have more than two messages).
- Only 6 tests could be judged. Read the interval rather than the point estimate; about 50 A/B tests is a good starting set.
