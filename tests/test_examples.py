"""Every example file runs, and its committed report is the report it produces.

The four CSVs are one dataset in four shapes: long or wide, counts or a rate.
Layout must make no difference to any number; the outcome type must make the
documented difference, and only that one.
"""
import json
import tempfile
import unittest
from pathlib import Path

from persado_benchmark.cli import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {
    "long_counts": "column:internal_score",
    "long_rate": "column:internal_score",
    "wide_counts": "column:model_score",
    "wide_rate": "column:model_score",
    "worked_example": "workbook",
}


def source(name):
    """The worked example lives in the package, because the demo runs on it."""
    if name == "worked_example":
        return ROOT / "src" / "persado_benchmark" / "worked_example.csv"
    return ROOT / "examples" / f"{name}.csv"


def run(name):
    out = Path(tempfile.mkdtemp()) / "run"
    code = main(["run", str(source(name)),
                 "--scorer", EXAMPLES[name], "--out", str(out)])
    assert code == 0, f"{name} exited {code}"
    return ((out / "report.md").read_text(),
            json.loads((out / "results.json").read_text()))


def stable(report):
    """The report without the one line that changes on every run."""
    return [l for l in report.splitlines() if "Predictions locked" not in l]


class Examples(unittest.TestCase):
    def test_each_example_matches_its_committed_report(self):
        for name in EXAMPLES:
            with self.subTest(name):
                report, _ = run(name)
                committed = (ROOT / "examples" / "results" / f"{name}.md").read_text()
                self.assertEqual(stable(report), stable(committed),
                                 f"examples/results/{name}.md is stale — regenerate it")

    def test_layout_changes_nothing(self):
        for shape in ("counts", "rate"):
            with self.subTest(shape):
                _, long = run(f"long_{shape}")
                _, wide = run(f"wide_{shape}")
                a = next(iter(long["result"]["scorers"].values()))
                b = next(iter(wide["result"]["scorers"].values()))
                self.assertEqual(a, b, "long and wide disagree on the same data")
                self.assertEqual(long["result"]["experiments"], wide["result"]["experiments"])

    def test_counts_apply_the_significance_gate_and_a_rate_cannot(self):
        _, counts = run("long_counts")
        _, rate = run("long_rate")
        self.assertTrue(counts["result"]["counts_available"])
        self.assertFalse(rate["result"]["counts_available"])
        # Same six tests: with counts only the decisive three are judged.
        self.assertEqual(counts["result"]["scorers"]["internal_score"]["judged"], 3)
        self.assertEqual(rate["result"]["scorers"]["internal_score"]["judged"], 6)

    def test_the_weaker_test_is_spelled_out_in_the_report(self):
        for name in ("long_rate", "wide_rate"):
            with self.subTest(name):
                report, _ = run(name)
                self.assertIn("weaker test", report)
                self.assertIn("judged without a significance test", report)
        for name in ("long_counts", "wide_counts"):
            with self.subTest(name):
                report, _ = run(name)
                self.assertNotIn("weaker test", report)


if __name__ == "__main__":
    unittest.main()
