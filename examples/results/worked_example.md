# PERSADO BENCHMARK RESULTS

- A/B tests: 5
- Messages scored: 14
- Data: Any tool · outcome: click rate · 5 runs per scorer
- Predictions locked: 2026-11-17T12:05:46+00:00  sha256 abf4773072eb… (before results were read)

## HEADLINE (same rules as Persado's model-evaluation workbook)

|  | Calls the winner | Tests judged | Rank correlation | Ranking stability |
|---|---|---|---|---|
| Persado | 66.7% [0.0, 100.0] | 3 | 0.61 | 100.0% |
| Random baseline | 36.1% |  | 0.00 |  |

- Persado: 3 of 5 tests judged (2 called correctly) · 1 tied · 1 too close to call (p ≥ 0.05)
- Chance of guessing 2 or more of 3 winners: p = 0.292

## ALL 5 TESTS, NOTHING FILTERED

|  | Winner accuracy | Pairwise | Top-2 | Lift captured |
|---|---|---|---|---|
| Persado | 70.0% [30.0, 100.0] | 88.3% | 66.7% | 62% |
| Random baseline | 38.3% | 50.0% | 61.1% | 0% |

## Notes
- Sending Persado's top pick instead of an average message: +8.4% click rate.
- Calls the winner: the top-scored message had the highest click rate. A test is judged only when the best result beat the runner-up in a two-proportion test (p < 0.05) and neither the top score nor the top result is tied.
- Rank correlation: Spearman, ranks centred within each test and pooled across tests — 0.61 is moderate (strong ≥0.7 · moderate ≥0.4 · weak ≥0 · inverted <0).
- Brackets are 95% bootstrap confidence intervals over tests.
- Top-2 uses the 3 tests with more than 2 messages. Lift captured: share of the gap between picking at random and always picking the winner.
- Random baseline: what guessing scores on these exact tests (below 50% when tests have more than two messages).
- Only 3 tests could be judged. Read the interval rather than the point estimate; about 50 A/B tests is a good starting set.
