# PERSADO BENCHMARK RESULTS

- A/B tests: 70
- Messages scored: 143
- Data: Any tool · outcome: click rate · 5 runs per scorer
- Predictions locked: 2026-12-22T13:25:47+00:00  sha256 59f6794e05ed… (before results were read)

## HEADLINE (same rules as Persado's model-evaluation workbook)

|  | Persado | Opus 5.5 | Astra 6.2 | Random |
|---|---|---|---|---|
| Calls the winner | 80.0% [69.1, 88.9] | 57.7% [45.9, 69.3] | 50.2% [37.8, 62.3] | 49.2% |
| - score gap over 20 points | 91.3% of 23 | too few (1) | too few (2) |  |
| - score gap over 35 points | 94.1% of 17 | too few (0) | too few (0) |  |
| Tests judged | 60 | 60 | 60 |  |
| Disagreed with itself on the winner | 0.0% (0 of 70) | 14.3% (10 of 70) | 12.9% (9 of 70) |  |
| Same message, different score | 0.0% of 143 | 72.0% of 143 | 98.6% of 143 |  |

- Persado: 60 of 70 tests judged (48 called correctly) · 0 tied · 10 too close to call (p ≥ 0.05)
- Chance of guessing 48 or more of 60 winners: p < 0.001

## ALL 70 TESTS, NOTHING FILTERED

|  | Winner accuracy | Pairwise | Top-2 | Lift captured | Rank correlation |
|---|---|---|---|---|---|
| Persado | 80.7% [71.4, 88.6] | 80.7% | too few (3) | 56% | 0.65 |
| Opus 5.5 | 58.6% [47.9, 69.3] | 59.5% | too few (3) | 7% | 0.20 |
| Astra 6.2 | 47.1% [35.7, 59.3] | 49.5% | too few (3) | -4% | 0.07 |
| Random baseline | 49.3% | 50.0% |  | 0% | 0.00 |

- Persado calls the winner by score gap: 20 or less 73.0% of 37 · 21 to 35 83.3% of 6 · over 35 94.1% of 17
- Opus 5.5 calls the winner by score gap: 20 or less 58.6% of 59 · 21 to 35 0.0% of 1 · over 35 n/a
- Astra 6.2 calls the winner by score gap: 20 or less 48.4% of 58 · 21 to 35 100.0% of 2 · over 35 n/a
- Persado vs Opus 5.5: +22.3 pts calls the winner [+6.3, +36.7], p = 0.011 (better on 23 tests, worse on 8)
- Persado vs Astra 6.2: +29.8 pts calls the winner [+14.2, +44.3], p < 0.001 (better on 25 tests, worse on 6)

## Notes
- Sending Persado's top pick instead of an average message: +6.4% click rate.
- Calls the winner: the top-scored message had the highest click rate. A test is judged only when the best result beat the runner-up in a two-proportion test (p < 0.05), the top result is not tied, and the model scored two or more of its messages. Every run is marked on its own pick, and a run that scores k messages level at the top earns 1/k when one of them won.
- Score gap: the points between a model's two best-scored messages, its scores averaged over runs (0 when its top is tied). The gap lines split the judged tests, they do not select them: 20 or less plus over 20 is every judged test. Below 5 tests a line reads "too few", as in the workbook.
- Disagreed with itself on the winner: the share of tests whose runs did not all pick the same message, over tests with two or more scored messages, judged or not. Same message, different score: the share of messages not scored identically by every run. A deterministic scorer reads zero on both. Neither discounts calls the winner, which already charges a swinging test for every run it got wrong.
- Rank correlation (a detail metric): Spearman, ranks centred within each test and pooled across tests — 0.65 is moderate (strong ≥0.7 · moderate ≥0.4 · weak ≥0 · inverted <0).
- Brackets are 95% bootstrap confidence intervals over tests.
- Top-2 uses the 3 tests with more than 2 messages; below 5 it reads "too few". Lift captured: share of the gap between picking at random and always picking the winner.
- Random baseline: what guessing scores on these exact tests (below 50% when tests have more than two messages).
