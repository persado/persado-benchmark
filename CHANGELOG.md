# Changelog

Each version's changes, newest first. Versions follow
[semantic versioning](https://semver.org): while the version is 0.x, the
middle number goes up for any change in what a run does or reports.

## 0.2.0

- A call to Persado that times out, or loses its connection, after the
  request was sent is no longer retried. Persado may already have scored and
  charged it, so a retry could pay for the same message again; the test is
  reported as failed instead. A connection that never opened is still retried.
- A connection dropped after sending used to stop the whole run with an error
  trace. It now fails that one test, with a message saying why.

## 0.1.0

First version: score A/B tests blind with Persado's `/v1/performance`, an LLM,
your own model or scores already in the file; lock the predictions; then
measure them with the model-evaluation workbook's rules.
