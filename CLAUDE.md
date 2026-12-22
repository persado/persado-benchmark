# Working in this repo

A blind benchmark: does a model's score predict which message won a real A/B
test? The headline metrics must stay identical to Persado's model-evaluation
workbook ("Prove It Yourself"), which is the whole point of the tool.

## Commands

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t .   # the suite (~20s)
PYTHONPATH=src python3 -m persado_benchmark.cli inspect FILE # how a file is read
PYTHONPATH=src python3 -m persado_benchmark.cli run FILE --scorer …
```

The suite is plain `unittest` and has no third-party dependencies;
`pytest tests/` works too, if you have it installed.
`pip install -e .` makes the `persado-benchmark` entry point available if you
prefer it to `PYTHONPATH`. `tests/__init__.py` exists so that discovery works —
don't delete it.

Releasing: the version lives only in `src/persado_benchmark/__init__.py`. Bump
it and add the version's entry to `CHANGELOG.md` in the same commit. CI and
release run on GitLab (`origin`, `.gitlab-ci.yml`); the `github` remote is the
public mirror and runs nothing. A tag `vX.Y.Z` pushed to `origin` tests, checks
the tag against the version and builds; publishing to PyPI is a manual job in
that pipeline, so push a tag only to release. It refuses while `LICENSE` is
MIT (commercial use is ruled out). Running the pipeline by hand on a branch
offers the build to TestPyPI instead. Publishing uses API tokens held as
masked, protected CI/CD variables (`PYPI_API_TOKEN`, `TESTPYPI_API_TOKEN`):
PyPI's trusted publishing does not accept a self-hosted GitLab. The sdist
carries the package only (`MANIFEST.in`): tests run from the repository.

## Rules that are not negotiable

- **The headline metrics follow the workbook, not our judgement.**
  The workbook is `docs/persado_prove_final.xlsx`;
  `tests/workbook_oracle.py` is its formulas transcribed by hand;
  `tests/test_workbook_parity.py` holds `metrics.py` to them on the worked
  example and on 400 random datasets, and checks the transcription against the
  workbook itself. Change a headline metric and that test must change first,
  with a reason. Detail metrics (pairwise, top-k, lift) are ours and may grow
  freely.
- **The scorer never sees outcomes.** It receives a `BlindExperiment` —
  content only. Predictions are written and hashed into `lock.json` before any
  result is read. `tests/test_benchmark.py::Protocol` guards this; do not add
  a convenience that passes rates or counts into a scorer.
- **No client data in git.** `runs/` and `.persado-benchmark/` are gitignored
  because they hold real campaign copy and results. Scripts that build
  datasets from client sources, and the files they write, stay outside git
  as well.
- **No credentials in files, ever.** `PERSADO_API_KEY` comes from the
  environment. Nothing else is read from the environment for identity: the
  brand is `--account` or an account column, by design.

## Shape of the code

| file | holds |
|---|---|
| `data.py` | reading any file into blind experiments + sealed outcomes; column aliases; long/wide layouts |
| `scorers.py` | everything that turns copy into scores, Persado's API client included |
| `harness.py` | the blind protocol: score, lock, reveal |
| `metrics.py` | the workbook's headline rows (calls the winner, by score gap, the two stability rows), plus the detail ones |
| `report.py` | rendering; the only place that decides what a reader is told |
| `output.py` | the input file written back in its own format, with each scorer's score |

## Conventions

- Prose in docs, reports and comments explains *why*, in plain sentences. The
  report is read by people deciding whether to trust a model: when a number is
  weaker than it looks, the report says so next to the number, not in a
  footnote.
- A new behaviour arrives with a test. A fixed bug arrives with the test that
  would have caught it.
- Commit messages say what changed and what it was like before.
