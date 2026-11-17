# PERSADO BENCHMARK RESULTS

- A/B tests: 6
- Messages scored: 13
- Data: Any tool · outcome: click rate · 5 runs per scorer
- Predictions locked: 2026-11-17T12:05:46+00:00  sha256 ec64634bd451… (before results were read)

## HEADLINE (same rules as Persado's model-evaluation workbook)

|  | Calls the winner | Tests judged | Rank correlation |
|---|---|---|---|
| internal_score | 50.0% [16.7, 83.3] | 6 | -0.11 |
| Random baseline | 47.2% |  | 0.00 |

- internal_score: 6 of 6 tests judged (3 called correctly) · 0 tied · 0 too close to call (tied results) — judged without a significance test, see the note below
- Chance of guessing 3 or more of 6 winners: p = 0.604

## ALL 6 TESTS, NOTHING FILTERED

|  | Winner accuracy | Pairwise | Top-2 | Lift captured |
|---|---|---|---|---|
| internal_score | 50.0% [16.7, 83.3] | 55.6% | 0.0% | 45% |
| Random baseline | 47.2% | 50.0% | 66.7% | 0% |

## Notes
- Sending internal_score's top pick instead of an average message: +5.1% click rate.
- Calls the winner: the top-scored message had the highest click rate. A test is judged only when the best result beat the runner-up in a two-proportion test (p < 0.05) and neither the top score nor the top result is tied.
- A rate without counts is a weaker test. With no clicks and deliveries behind it, the two-proportion test cannot run, so every test whose best result was untied has been judged — including differences that are noise. Treat the headline as an upper bound and export counts to get the p < 0.05 gate.
- Rank correlation: Spearman, ranks centred within each test and pooled across tests — -0.11 is inverted (strong ≥0.7 · moderate ≥0.4 · weak ≥0 · inverted <0).
- Brackets are 95% bootstrap confidence intervals over tests.
- Top-2 uses the 1 test with more than 2 messages. Lift captured: share of the gap between picking at random and always picking the winner.
- Random baseline: what guessing scores on these exact tests (below 50% when tests have more than two messages).
- Only 6 tests could be judged. Read the interval rather than the point estimate; about 50 A/B tests is a good starting set.
