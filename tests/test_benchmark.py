import csv
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from persado_benchmark import harness, metrics, report, scorers
from persado_benchmark.cli import main
from persado_benchmark.data import BlindExperiment, DataError, load

ROOT = Path(__file__).resolve().parents[1]


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


class Metrics(unittest.TestCase):
    def test_spearman(self):
        self.assertAlmostEqual(metrics.spearman([1, 2, 3], [10, 20, 30]), 1.0)
        self.assertAlmostEqual(metrics.spearman([1, 2, 3], [3, 2, 1]), -1.0)
        self.assertAlmostEqual(metrics.spearman([1, 2, 3, 4], [1, 3, 2, 4]), 0.8)
        self.assertIsNone(metrics.spearman([1, 1, 1], [1, 2, 3]))
        self.assertEqual(metrics.ranks([5, 1, 5]), [2.5, 1.0, 2.5])

    def test_perfect_and_inverted(self):
        rates = [0.01, 0.03, 0.02]
        good = metrics.score_experiment(rates, [[1, 9, 5]])
        bad = metrics.score_experiment(rates, [[9, 1, 5]])
        self.assertEqual((good["top1"], good["pairwise"], good["hit"]), (1.0, 1.0, 1.0))
        self.assertEqual((bad["top1"], bad["pairwise"], bad["hit"]), (0.0, 0.0, 0.0))
        self.assertAlmostEqual(metrics.aggregate([good])["rank_correlation"], 1.0)
        self.assertAlmostEqual(metrics.aggregate([bad])["rank_correlation"], -1.0)
        self.assertAlmostEqual(good["chance_top1"], 1 / 3)
        self.assertAlmostEqual(good["chance_topk"], 2 / 3)

    def test_constant_scorer_gets_exactly_chance(self):
        rec = metrics.score_experiment([0.01, 0.03, 0.02, 0.02], [[7, 7, 7, 7]])
        self.assertAlmostEqual(rec["top1"], rec["chance_top1"])
        self.assertAlmostEqual(rec["pairwise"], 0.5)
        self.assertAlmostEqual(rec["pick_rate"], rec["avg_rate"])
        self.assertFalse(rec["tied"])        # the results are not tied; the scorer is
        self.assertTrue(rec["judged"])       # and that is no reason to excuse it
        # it ties all four, so it is making a four-way coin flip and is marked
        # as one — exactly chance, rather than being left out of the count
        self.assertAlmostEqual(rec["hit"], rec["hit_chance"])
        self.assertAlmostEqual(rec["hit"], 1 / 4)

    def test_a_run_is_marked_on_its_own_pick(self):
        """Three runs, two right and one wrong: two thirds, not all or nothing."""
        rec = metrics.score_experiment([0.03, 0.02], [[9, 1], [1, 9], [9, 1]],
                                       [(600, 20000), (400, 20000)])
        self.assertTrue(rec["judged"])
        self.assertAlmostEqual(rec["hit"], 2 / 3)
        # averaging the runs first would have rounded this to a confident 1.0
        self.assertEqual([sum(c) / len(c) for c in zip(*[[9, 1], [1, 9], [9, 1]])],
                         [19 / 3, 11 / 3])

    def test_significance_decides_what_is_judged(self):
        self.assertLess(metrics.two_proportion_p(600, 20000, 400, 20000), 0.001)
        self.assertGreater(metrics.two_proportion_p(405, 20000, 400, 20000), 0.5)
        rec = metrics.score_experiment([0.03, 0.02], [[1, 0]], [(600, 20000), (400, 20000)])
        self.assertTrue(rec["judged"])
        rec = metrics.score_experiment([0.0203, 0.02], [[1, 0]], [(406, 20000), (400, 20000)])
        self.assertTrue(rec["too_close"])
        self.assertIsNone(rec["xy"])  # two messages, no clear winner: no ordering to learn

    def test_p_vs_guessing(self):
        recs = [metrics.score_experiment([0.01, 0.02], [[0, 1]]) for _ in range(10)]
        self.assertAlmostEqual(metrics.p_vs_guessing(recs), 0.5 ** 10)

    def test_disagreed_with_itself_is_about_the_pick_not_the_ranking(self):
        """The old ranking stability failed a test whose lower ranks moved;
        the workbook asks only whether every run picked the same message."""
        self.assertFalse(metrics.score_experiment([1, 2, 3], [[1, 2, 3], [2, 1, 9]])["disagreed"])
        self.assertTrue(metrics.score_experiment([1, 2, 3], [[1, 2, 3], [2, 9, 1]])["disagreed"])
        # a run that ties its top picks the first of them, as the workbook's MATCH does
        self.assertFalse(metrics.score_experiment([1, 2, 3], [[5, 5, 1], [5, 4, 1]])["disagreed"])
        self.assertIsNone(metrics.score_experiment([1, 2, 3], [[1, 2, 3]])["disagreed"])

    def test_same_message_different_score_counts_messages(self):
        rec = metrics.score_experiment([1, 2, 3], [[1, 2, 3], [1, 2, 4], [1, 2, 3]])
        self.assertEqual((rec["moved"], rec["rescored"]), (1, 3))
        s = metrics.summarize([rec], n_boot=0)
        self.assertAlmostEqual(s["same_message_different_score"]["value"], 1 / 3)

    def test_the_score_gap_is_between_the_two_best_averaged_scores(self):
        self.assertEqual(metrics.score_experiment([1, 2, 3], [[10, 50, 80], [20, 50, 90]])["gap"],
                         35)
        self.assertEqual(metrics.score_experiment([1, 2, 3], [[80, 50, 80]])["gap"], 0)

    def test_gap_bands_split_the_judged_tests(self):
        counts = [(100, 10000), (300, 10000)]
        recs = [metrics.score_experiment([0.01, 0.03], [[10, 50]], counts),    # gap 40, right
                metrics.score_experiment([0.01, 0.03], [[60, 30]], counts),    # gap 30, wrong
                metrics.score_experiment([0.01, 0.03], [[45, 50]], counts)]    # gap 5, right
        s = metrics.summarize(recs, n_boot=0)
        self.assertEqual((s["n_gap_over_20"], s["hits_gap_over_20"]), (2, 1))
        self.assertEqual((s["n_gap_over_35"], s["hits_gap_over_35"]), (1, 1))
        self.assertEqual(s["n_gap_20_or_less"] + s["n_gap_over_20"], s["judged"])

    def test_a_missing_run_is_skipped_not_marked_wrong(self):
        counts = [(100, 10000), (300, 10000)]
        five = metrics.score_experiment([0.01, 0.03], [[1, 9]] * 5, counts)
        one = metrics.score_experiment([0.01, 0.03], [[1, 9]] + [[None, None]] * 4, counts)
        self.assertEqual(five["hit"], one["hit"])
        self.assertIsNone(one["disagreed"])

    def test_a_run_that_missed_a_message_does_not_vote(self):
        counts = [(100, 10000), (300, 10000), (200, 10000)]
        rec = metrics.score_experiment([0.01, 0.03, 0.02],
                                       [[1, 9, 5], [8, None, 5], [1, 9, 5]], counts)
        self.assertEqual(rec["hit"], 1.0)
        self.assertFalse(rec["disagreed"])

    def test_a_scorer_that_scored_one_message_is_not_judged(self):
        counts = [(100, 10000), (300, 10000)]
        rec = metrics.score_experiment([0.01, 0.03], [[None, 9]] * 5, counts)
        self.assertFalse(rec["judged"])
        self.assertTrue(rec["unscored"])
        self.assertIsNone(rec["top1"], "a partly scored test has no ordering to compare")

    def test_aggregate_and_ci(self):
        recs = [metrics.score_experiment([0.01, 0.02], [[0, 1]]) for _ in range(30)]
        recs += [metrics.score_experiment([0.01, 0.02], [[1, 0]]) for _ in range(10)]
        s = metrics.summarize(recs, n_boot=300)
        self.assertAlmostEqual(s["winner_accuracy"]["value"], 0.75)
        lo, hi = s["winner_accuracy"]["ci"]
        self.assertTrue(lo < 0.75 < hi)
        self.assertAlmostEqual(s["lift_captured"]["value"], 0.5)
        h = metrics.head_to_head(recs, list(reversed(recs)), n_boot=200)
        self.assertAlmostEqual(h["diff"], 0.0)

    def test_a_single_run_scores_the_same_as_five_identical_ones(self):
        """A scorer that returns the same numbers every time must not be marked
        down for being asked once. The workbook got this wrong by averaging
        every run slot rather than the runs that were there, which turned 80%
        into 16% on a sheet with one column filled."""
        counts = [(40, 1000), (120, 1000)]
        rates = [c / d for c, d in counts]
        one = metrics.score_experiment(rates, [[10, 20]], counts=counts)
        five = metrics.score_experiment(rates, [[10, 20]] * 5, counts=counts)
        self.assertEqual((one["hit"], one["judged"]), (five["hit"], five["judged"]))
        self.assertEqual(one["hit"], 1.0)

    def test_head_to_head_counts_only_judged_tests(self):
        """A test the results cannot separate has no winner to call, so it must
        not dilute the difference between two scorers."""
        apart = [(40, 1000), (120, 1000)]       # the results separate these
        close = [(60, 1000), (61, 1000)]        # these they do not
        def rec(run, counts):
            return metrics.score_experiment([c / d for c, d in counts],
                                            [run], counts=counts)
        a = [rec([0, 1], apart)] + [rec([0, 1], close)] * 20   # picks the winner
        b = [rec([1, 0], apart)] + [rec([1, 0], close)] * 20   # picks the loser
        h = metrics.head_to_head(a, b, n_boot=0)
        self.assertEqual((h["wins"], h["losses"]), (1, 0))
        self.assertAlmostEqual(h["diff"], 1.0)


class Loading(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def p(self, name):
        return os.path.join(self.tmp, name)

    def test_wide_example(self):
        ds = load(ROOT / "examples/wide_rate.csv")
        self.assertEqual(ds.layout, "wide")
        self.assertEqual([e.id for e in ds.experiments],
                         ["t-001", "t-002", "t-003", "t-004", "t-005", "t-006"])
        self.assertAlmostEqual(ds.outcomes["t-001"]["B"].rate, 0.029)
        self.assertEqual(ds.experiments[0].variants[0].text, "Your order ships free today")

    def test_long_example_counts(self):
        ds = load(ROOT / "examples/long_counts.csv")
        self.assertEqual(len(ds.experiments), 6)
        self.assertEqual(ds.outcomes["t-003"]["B"].trials, 20000)

    def test_klaviyo_style(self):
        path = write_csv(self.p("k.csv"),
                         ["Campaign Name", "Variant Name", "Subject", "Total Recipients",
                          "Successful Deliveries", "Unique Clicks", "Click Rate"],
                         [["Spring", "Variation A", "Hello", "1,020", "1,000", "30", "3.0%"],
                          ["Spring", "Variation B", "Hi there", "1,020", "1,000", "45", "4.5%"],
                          ["Newsletter", "", "Monthly news", "5000", "4900", "100", "2.0%"]])
        ds = load(path, source="klaviyo")
        self.assertEqual(len(ds.experiments), 1)
        self.assertEqual(ds.mapping["delivered"], "Successful Deliveries")
        self.assertAlmostEqual(ds.outcomes["Spring"]["Variation B"].rate, 0.045)
        self.assertEqual(ds.set_aside["not an A/B test (one distinct creative)"], 1)

    def test_salesforce_style_and_metric_switch(self):
        path = write_csv(self.p("s.csv"),
                         ["JobID", "AB Test Name", "EmailSubject", "NumberSent",
                          "NumberDelivered", "UniqueClicks", "UniqueOpens"],
                         [["101", "Test 1", "Save now", "2000", "1900", "38", "500"],
                          ["102", "Test 1", "Your savings inside", "2000", "1900", "57", "400"]])
        ds = load(path, source="salesforce")
        self.assertEqual(ds.mapping["text"], "EmailSubject")
        self.assertAlmostEqual(ds.outcomes["Test 1"]["102"].rate, 57 / 1900)
        opens = load(path, source="salesforce", metric="open")
        self.assertAlmostEqual(opens.outcomes["Test 1"]["101"].rate, 500 / 1900)

    def test_sailthru_style_with_map(self):
        path = write_csv(self.p("st.csv"),
                         ["blast_id", "name", "subject", "email_count", "click_unique"],
                         [["1", "Promo wk12", "A", "1000", "10"],
                          ["2", "Promo wk12", "B", "1000", "25"]])
        ds = load(path, source="sailthru")
        self.assertEqual(ds.mapping["experiment"], "name")
        self.assertAlmostEqual(ds.outcomes["Promo wk12"]["2"].rate, 0.025)

    def test_same_creative_sent_to_segments_is_pooled(self):
        path = write_csv(self.p("d.csv"), ["test", "text", "clicks", "delivered"],
                         [["t", "A", "10", "1000"], ["t", "A", "30", "1000"],
                          ["t", "B", "25", "1000"]])
        ds = load(path)
        rates = sorted(o.rate for o in ds.outcomes["t"].values())
        self.assertEqual(rates, [0.02, 0.025])

    def test_percent_column_without_sign(self):
        path = write_csv(self.p("r.csv"), ["test", "text", "ctr"],
                         [["t", "A", "2.5"], ["t", "B", "3.5"]])
        self.assertAlmostEqual(load(path).outcomes["t"]["v" + _h("A")].rate, 0.025)

    def test_qualification(self):
        path = write_csv(self.p("q.csv"), ["test", "text", "clicks", "delivered"],
                         [["tie", "A", "10", "1000"], ["tie", "B", "10", "1000"],
                          ["small", "A", "1", "50"], ["small", "B", "3", "50"],
                          ["ok", "A", "10", "1000"], ["ok", "B", "20", "1000"]])
        ds = load(path, min_trials=100)
        self.assertEqual([e.id for e in ds.experiments], ["ok"])
        self.assertEqual(sum(ds.set_aside.values()), 2)

    def test_helpful_error(self):
        path = write_csv(self.p("e.csv"), ["foo", "bar"], [["1", "2"]])
        with self.assertRaises(DataError) as ctx:
            load(path)
        self.assertIn("--map", str(ctx.exception))


def _h(text):
    import hashlib
    return hashlib.sha1(json.dumps((("text", text),)).encode()).hexdigest()[:10]


class Spy(scorers.Scorer):
    name = "spy"

    def __init__(self):
        self.seen = []

    def score(self, exp, run=0):
        self.seen.append(exp)
        return [float(len(v.text)) for v in exp.variants]


class Pacing(unittest.TestCase):
    """How many calls a run had in flight is part of what the run was."""

    class Net(Spy):
        name, cacheable = "net", True

    class Local(Spy):
        name, cacheable = "local", False

    def workers(self, scorer, concurrency):
        ds = load(ROOT / "examples/long_counts.csv")
        used = {}
        harness.score_all(ds.experiments, [scorer], concurrency=concurrency,
                          quiet=True, workers_used=used)
        return used[scorer.name]

    def test_a_network_scorer_runs_on_the_threads_it_was_given(self):
        self.assertEqual(self.workers(self.Net(), 4), 4)
        self.assertEqual(self.workers(self.Net(), 1), 1)

    def test_a_local_scorer_is_never_parallelised(self):
        self.assertEqual(self.workers(self.Local(), 4), 1)

    def test_the_run_records_the_pacing_only_when_there_was_any(self):
        tmp = tempfile.mkdtemp()
        self.assertEqual(main(["run", str(ROOT / "examples/long_counts.csv"),
                               "--scorer", "column:internal_score",
                               "--bootstrap", "0", "--out", tmp]), 0)
        meta = json.loads(Path(tmp, "results.json").read_text())["meta"]
        self.assertIn("concurrency", meta)       # the key is always there …
        self.assertIsNone(meta["concurrency"])   # … and null when nothing was paced


class FailedTests(unittest.TestCase):
    def test_a_scorer_that_failed_a_test_loses_only_that_test(self):
        """The workbook leaves a model's blank cells out of that model's
        figures only. Dropping the test for every scorer let one scorer's
        failures choose the campaigns the others are marked on."""
        from persado_benchmark.data import Outcome
        ids = {f"t{i}": ["a", "b"] for i in range(6)}
        outcomes = {e: {"a": Outcome(0.01, 100, 10000), "b": Outcome(0.03, 300, 10000)}
                    for e in ids}
        preds = {"A": {e: [[1, 9]] for e in ids},
                 "B": {e: [[1, 9]] for e in list(ids)[:4]}}
        r = harness.evaluate(ids, outcomes, preds, n_boot=0)
        self.assertEqual(r["experiments"], 6)
        self.assertEqual((r["scorers"]["A"]["judged"], r["scorers"]["B"]["judged"]), (6, 4))
        self.assertEqual(r["scorers"]["B"]["unscored"], 2)
        self.assertEqual(r["head_to_head"]["B"]["diff"], 0.0)
        self.assertEqual(r["skipped"], {}, "no test is dropped for everyone")


class HeadlineReport(unittest.TestCase):
    """What a reader is told next to the workbook's rows."""

    def render(self, preds, n=8, runs=5):
        from persado_benchmark.data import Outcome
        ids = {f"t{i}": ["a", "b"] for i in range(n)}
        outcomes = {e: {"a": Outcome(0.01, 100, 10000), "b": Outcome(0.03, 300, 10000)}
                    for e in ids}
        preds = {name: {e: f(i) for i, e in enumerate(ids) if f(i) is not None}
                 for name, f in preds.items()}
        r = harness.evaluate(ids, outcomes, preds, n_boot=0)
        return report.render(r, {"runs": runs})

    def test_fewer_than_five_in_a_band_is_too_few_to_report(self):
        text = self.render({"A": lambda i: [[10, 90]] if i < 3 else [[50, 55]]})
        self.assertIn("too few (3)", text)                 # over 20: three tests
        self.assertIn("score gap over 20 points", text)

    def test_a_scorer_judged_on_fewer_tests_is_said_to_be(self):
        text = self.render({"A": lambda i: [[10, 90]] * 5,
                            "B": lambda i: [[10, 90]] * 5 if i < 6 else None})
        self.assertIn("B left 2 tests with a clear winner unscored", text)

    def test_a_score_off_the_0_100_scale_is_flagged_beside_the_gap(self):
        text = self.render({"A": lambda i: [[0.1, 0.9]]}, runs=1)
        self.assertIn("not on Persado's 0-100 scale", text)
        self.assertIn("neither stability row can be measured", text)

    def test_the_stability_rows_appear_when_runs_vary(self):
        text = self.render({"A": lambda i: [[10, 90], [90, 10], [10, 90]]})
        self.assertIn("Disagreed with itself on the winner", text)
        self.assertIn("100.0% (8 of 8)", text)
        self.assertIn("Same message, different score", text)


class Protocol(unittest.TestCase):
    def test_scorer_never_receives_outcomes(self):
        ds = load(ROOT / "examples/long_counts.csv")
        spy = Spy()
        harness.score_all(ds.experiments, [spy], quiet=True)
        for exp in spy.seen:
            self.assertIsInstance(exp, BlindExperiment)
            blob = repr(exp)
            for outs in ds.outcomes.values():
                for o in outs.values():
                    self.assertNotIn(str(int(o.successes)), blob)
        self.assertFalse(any("rate" in f or "outcome" in f
                             for f in BlindExperiment.__dataclass_fields__))

    def test_a_scorer_that_sends_no_context_records_none(self):
        out = os.path.join(tempfile.mkdtemp(), "run")
        self.assertEqual(main(["predict", str(ROOT / "examples/long_counts.csv"),
                               "--scorer", "length", "--out", out]), 0)
        self.assertNotIn("scored_as", json.loads(Path(out, "lock.json").read_text()))

    def test_reveal_requires_lock(self):
        sealed = harness.SealedOutcomes({})
        with self.assertRaises(harness.ProtocolError):
            sealed.reveal({})

    def test_two_step_and_tamper_detection(self):
        tmp = tempfile.mkdtemp()
        blind = write_csv(os.path.join(tmp, "blind.csv"), ["test", "variant_id", "text"],
                          [["t1", "A", "short"], ["t1", "B", "a much longer line"],
                           ["t2", "A", "tiny"], ["t2", "B", "quite a bit longer"]])
        full = write_csv(os.path.join(tmp, "full.csv"),
                         ["test", "variant_id", "text", "clicks", "delivered"],
                         [["t1", "A", "short", "10", "1000"],
                          ["t1", "B", "a much longer line", "30", "1000"],
                          ["t2", "A", "tiny", "40", "1000"],
                          ["t2", "B", "quite a bit longer", "20", "1000"]])
        run = os.path.join(tmp, "run")
        self.assertEqual(main(["predict", blind, "--scorer", "length", "--out", run]), 0)
        self.assertEqual(main(["evaluate", run, full, "--bootstrap", "50"]), 0)
        res = json.loads(Path(run, "results.json").read_text())["result"]
        acc = res["scorers"]["shortest-wins"]["winner_accuracy"]["value"]
        self.assertEqual(acc, 0.5)
        with open(os.path.join(run, "predictions.jsonl"), "a") as f:
            f.write("\n")
        self.assertEqual(main(["evaluate", run, full]), 2)

    def test_run_with_column_py_and_cmd_baselines(self):
        tmp = tempfile.mkdtemp()
        code = main(["run", str(ROOT / "examples/long_counts.csv"),
                     "--scorer", "column:internal_score",
                     "--baseline", f"mine=py:{ROOT / 'examples/my_model.py'}:score",
                     "--baseline", f"shell=cmd:{ROOT / 'examples/score.sh'}",
                     "--bootstrap", "50", "--out", tmp])
        self.assertEqual(code, 0)
        res = json.loads(Path(tmp, "results.json").read_text())["result"]
        self.assertEqual(res["experiments"], 6)
        self.assertEqual(set(res["scorers"]),
                         {"internal_score", "mine", "shell"})

    def test_wide_file_with_per_variant_score_columns(self):
        tmp = tempfile.mkdtemp()
        self.assertEqual(main(["run", str(ROOT / "examples/wide_rate.csv"), "--scorer",
                               "column:model_score", "--bootstrap", "50", "--out", tmp]), 0)
        res = json.loads(Path(tmp, "results.json").read_text())["result"]
        acc = res["scorers"]["model_score"]["winner_accuracy"]["value"]
        self.assertAlmostEqual(acc, 1 / 2)

    def test_the_demo_is_the_worked_example(self):
        """The demo once ran simulated scorers on synthetic tests: numbers that
        matched nothing a reader could open, under scorer names the workbook
        does not have. It runs the workbook's worked example now, so it must
        print what Excel prints on that sheet, for all three models."""
        tmp = tempfile.mkdtemp()
        self.assertEqual(main(["demo", "--bootstrap", "0", "--out", tmp]), 0)
        got = json.loads(Path(tmp, "results.json").read_text())["result"]["scorers"]
        self.assertEqual(list(got), list(Workbook.EXPECTED))
        for model, want in Workbook.EXPECTED.items():
            for key, value in want.items():
                with self.subTest(model=model, metric=key):
                    self.assertAlmostEqual(got[model][key]["value"], value, places=9)
        report = Path(tmp, "report.md").read_text()
        self.assertIn("campaigns, messages and volumes are invented", report)
        self.assertTrue(Path(tmp, "worked_example.csv").is_file())

    def test_top_k_says_how_many_tests_it_rests_on(self):
        """Top-2 is scored only on tests with more than two messages. The demo
        printed 100.0% for every model on three such tests, with the count only
        in a note: the figure must carry its count, and below the workbook's
        threshold read "too few", as the gap rows do."""
        from persado_benchmark.report import _topk
        self.assertEqual(_topk(1.0, 3), "too few (3)")
        self.assertEqual(_topk(0.75, 12), "75.0% of 12")
        self.assertEqual(_topk(None, 0), "n/a")
        tmp = tempfile.mkdtemp()
        self.assertEqual(main(["demo", "--bootstrap", "0", "--out", tmp]), 0)
        report = Path(tmp, "report.md").read_text()
        self.assertEqual(report.count("| too few (3) |"), 3)
        self.assertNotIn("100.0% |", report.split("NOTHING FILTERED")[1].split("\n\n")[1])

    def test_the_worked_example_ships_with_the_package(self):
        """`pip install` carries the package only, so the demo's data has to
        be inside it, not in examples/."""
        from importlib import resources
        self.assertTrue(resources.files("persado_benchmark")
                        .joinpath("worked_example.csv").is_file())
        toml = (ROOT / "pyproject.toml").read_text()
        self.assertIn('persado_benchmark = ["worked_example.csv"]', toml)


class Workbook(unittest.TestCase):
    """The harness must reproduce the numbers of Persado's model-evaluation workbook."""

    # What Excel computed on the workbook's Worked Example sheet, recalculated
    # in Excel itself; the rank correlation is ours (a detail metric), kept as
    # the value the workbook's formulas produced when it still reported one.
    EXPECTED = {
        "Persado": {"calls_the_winner": 48 / 60, "gap_over_20": 21 / 23,
                    "gap_over_35": 16 / 17, "disagreed": 0.0,
                    "same_message_different_score": 0.0,
                    "rank_correlation": 0.6521739130434783},
        "Opus 5.5": {"calls_the_winner": 34.6 / 60, "disagreed": 10 / 70,
                     "same_message_different_score": 103 / 143},
        "Astra 6.2": {"calls_the_winner": 30.1 / 60, "disagreed": 9 / 70,
                      "same_message_different_score": 141 / 143},
    }

    def check(self, path, extra=(), models=("Persado", "Opus 5.5", "Astra 6.2")):
        tmp = tempfile.mkdtemp()
        self.assertEqual(main(["run", str(path), "--scorer", "workbook", "--bootstrap", "50",
                               "--out", tmp, *extra]), 0)
        got = json.loads(Path(tmp, "results.json").read_text())["result"]["scorers"]
        self.assertEqual(list(got), list(models))
        for model in models:
            for metric, value in self.EXPECTED[model].items():
                with self.subTest(model=model, metric=metric):
                    self.assertAlmostEqual(got[model][metric]["value"], value, places=9)
        s = got["Persado"]
        self.assertEqual((s["judged"], s["tied"], s["too_close"]), (60, 0, 10))

    def test_worked_example_csv(self):
        self.check(ROOT / "src/persado_benchmark/worked_example.csv")

    def test_the_workbook_itself(self):
        """The Worked Example sheet of the workbook in docs/, read as it is:
        three models, headers on row 14, runs in S, AE and AQ."""
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl not installed")
        self.check(ROOT / "docs/persado_prove_final.xlsx", ["--sheet", "Worked Example"])

    def workbook(self, account=None):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        rows = list(csv.reader(open(ROOT / "src/persado_benchmark/worked_example.csv")))[1:]
        wb = openpyxl.Workbook()
        em = wb.active
        em.title = "Enter messages"
        em["A1"], em["B1"] = "Account", account
        em["A2"], em["B2"], em["A3"], em["B3"] = "Channel", "Email Subject Line", "Industry", "FS"
        sr = wb.create_sheet("Score vs Response")
        sr["A13"], sr["P13"] = "Campaign", "Run 1"
        for i, r in enumerate(rows, 14):
            em.cell(i, 1, r[0]); em.cell(i, 2, r[1])
            sr.cell(i, 1, f"='Enter messages'!A{i}")
            sr.cell(i, 4, int(r[2])); sr.cell(i, 5, int(r[3]))
            for k in range(5):
                sr.cell(i, 16 + k, float(r[4 + k]))
        path = os.path.join(tempfile.mkdtemp(), "wb.xlsx")
        wb.save(path)
        return path

    def test_the_earlier_workbook_layout_is_still_read(self):
        """Headers on row 13, Persado's runs in P..T: workbooks sent out before
        the three-model layout still come back in it."""
        path = self.workbook()
        self.check(path, models=("Persado",))
        self.assertEqual(load(path).experiments[0].channel, "Email Subject Line")

    def test_the_account_cell_is_the_brand(self):
        """B1 used to be ignored, so every workbook run needed --account."""
        ds = load(self.workbook("Acme Bank"))
        self.assertEqual(ds.accounts, ["Acme Bank"])

    def test_an_account_flag_that_agrees_with_the_cell_is_accepted(self):
        ds = load(self.workbook("Acme Bank"), default_account=" acme bank ")
        self.assertEqual(ds.accounts, ["Acme Bank"])

    def test_an_account_flag_that_disagrees_with_the_cell_is_refused(self):
        """The cell would win silently: a workbook copied from another
        client's kept its B1, and --account could not override it."""
        with self.assertRaises(DataError) as cm:
            load(self.workbook("Other Brand"), default_account="Acme Bank")
        self.assertIn("'Other Brand'", str(cm.exception))
        self.assertIn("'Acme Bank'", str(cm.exception))
        self.assertIn("Enter messages!B1", str(cm.exception))

    def test_the_flag_fills_an_empty_account_cell(self):
        ds = load(self.workbook(), default_account="Flag Brand")
        self.assertEqual(ds.accounts, ["Flag Brand"])


class LLMPrompt(unittest.TestCase):
    def test_prompt_has_content_but_no_results(self):
        from persado_benchmark import prompts
        ds = load(ROOT / "src/persado_benchmark/worked_example.csv")
        text = prompts.render_batch(ds.experiments, "click")
        self.assertIn("Last chance to claim your £175 switching offer", text)
        self.assertIn("click-through rate", text)
        for outs in ds.outcomes.values():
            for o in outs.values():
                self.assertNotIn(str(int(o.successes)), text)
                self.assertNotIn(str(int(o.trials)), text)
        single = prompts.render_single(ds.experiments[0], "click")
        self.assertIn(f"exactly {len(ds.experiments[0].variants)} numbers", single)
        self.assertNotIn("{", single.replace('{"scores"', ""))  # no unfilled placeholders

    def test_paste_flow_round_trip(self):
        from persado_benchmark import prompts
        tmp = tempfile.mkdtemp()
        src = str(ROOT / "src/persado_benchmark/worked_example.csv")
        self.assertEqual(main(["prompt", src, "--batch", "2", "--out", tmp]), 0)
        self.assertEqual(len(list(Path(tmp).glob("prompt_*.txt"))), 35)
        ds = load(src)
        # a chatty assistant: fences, commentary, and scores that prefer longer messages
        reply = "Sure! Here you go:\n```json\n" + "\n".join(
            json.dumps({"test": prompts.test_key(e), "scores": [len(v.text) for v in e.variants]})
            for e in ds.experiments) + "\n```\nLet me know if you need anything else."
        Path(tmp, "replies.txt").write_text(reply)
        out = tempfile.mkdtemp()
        self.assertEqual(main(["run", src, "--scorer", "workbook", "--baseline",
                               f"LLM=reply:{tmp}/replies.txt", "--bootstrap", "50",
                               "--out", out]), 0)
        res = json.loads(Path(out, "results.json").read_text())["result"]
        self.assertIn("LLM", res["scorers"])
        self.assertIn("LLM", res["head_to_head"])

    def _llm_env(self, **env):
        from unittest import mock
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("LLM_API_KEY", "LLM_BASE_URL", "OPENAI_API_KEY",
                              "OPENAI_BASE_URL", "ANTHROPIC_API_KEY",
                              "ANTHROPIC_BASE_URL")}
        clean.update(env)
        return mock.patch.dict(os.environ, clean, clear=True)

    def test_provider_brings_its_own_endpoint_and_key(self):
        ds = load(ROOT / "src/persado_benchmark/worked_example.csv")
        with self._llm_env(OPENAI_API_KEY="o-key", ANTHROPIC_API_KEY="a-key",
                           LLM_BASE_URL="https://elsewhere/v1", LLM_API_KEY="l-key"):
            a = scorers.build("llm:anthropic:claude-x", ds)
            o = scorers.build("llm:OpenAI:gpt-x", ds)
            plain = scorers.build("llm:gpt-x", ds)
        self.assertEqual((a.base, a.key, a.model, a.name),
                         ("https://api.anthropic.com/v1", "a-key", "claude-x", "claude-x"))
        self.assertEqual((o.base, o.key, o.model), ("https://api.openai.com/v1", "o-key", "gpt-x"))
        # without a provider, nothing changes: LLM_BASE_URL and LLM_API_KEY decide
        self.assertEqual((plain.base, plain.key, plain.model),
                         ("https://elsewhere/v1", "l-key", "gpt-x"))
        # different endpoints never share cached scores
        self.assertNotEqual(a.identity(), plain.identity())

    def test_openai_base_url_moves_the_openai_provider_only(self):
        # a key issued by a gateway is useless at api.openai.com
        ds = load(ROOT / "src/persado_benchmark/worked_example.csv")
        with self._llm_env(OPENAI_API_KEY="o-key", OPENAI_BASE_URL="https://gateway/",
                           ANTHROPIC_API_KEY="a-key", ANTHROPIC_BASE_URL="https://x"):
            o = scorers.build("llm:openai:gpt-x", ds)
            a = scorers.build("llm:anthropic:claude-x", ds)
        self.assertEqual(o.base, "https://gateway")
        self.assertEqual(a.base, "https://api.anthropic.com/v1")

    def test_colon_in_a_model_name_is_not_a_provider(self):
        ds = load(ROOT / "src/persado_benchmark/worked_example.csv")
        with self._llm_env(LLM_API_KEY="l-key", LLM_BASE_URL="http://localhost:11434/v1"):
            s = scorers.build("llm:llama3:8b", ds)
        self.assertEqual((s.model, s.base), ("llama3:8b", "http://localhost:11434/v1"))

    def test_provider_without_its_key_names_the_variable(self):
        ds = load(ROOT / "src/persado_benchmark/worked_example.csv")
        with self._llm_env(LLM_API_KEY="l-key", OPENAI_API_KEY="o-key"):
            with self.assertRaises(scorers.ScorerError) as e:
                scorers.build("llm:anthropic:claude-x", ds)
        self.assertIn("ANTHROPIC_API_KEY", str(e.exception))

    def test_two_providers_in_one_run(self):
        from unittest import mock
        seen = []

        def fake_post(url, body, headers, *a, **k):
            seen.append((url, headers["Authorization"], body["model"]))
            import re
            n = len(re.findall(r"(?m)^\d+\. ", body["messages"][1]["content"]))
            return {"choices": [{"message": {"content": json.dumps(
                {"scores": list(range(n, 0, -1))})}}]}

        src = str(ROOT / "src/persado_benchmark/worked_example.csv")
        out = tempfile.mkdtemp()
        with self._llm_env(OPENAI_API_KEY="o-key", ANTHROPIC_API_KEY="a-key"), \
                mock.patch.object(scorers, "post_json", fake_post):
            self.assertEqual(main(["run", src, "--scorer", "workbook", "--runs", "1",
                                   "--baseline", "Claude=llm:anthropic:claude-x",
                                   "--baseline", "GPT=llm:openai:gpt-x",
                                   "--no-cache", "--bootstrap", "50", "--out", out]), 0)
        self.assertEqual({(u, h) for u, h, _ in seen},
                         {("https://api.anthropic.com/v1/chat/completions", "Bearer a-key"),
                          ("https://api.openai.com/v1/chat/completions", "Bearer o-key")})
        res = json.loads(Path(out, "results.json").read_text())["result"]
        self.assertTrue({"Claude", "GPT"} <= set(res["scorers"]))

    def _temperature_run(self, *flags):
        from unittest import mock
        bodies = []

        def fake_post(url, body, headers, *a, **k):
            bodies.append(body)
            import re
            n = len(re.findall(r"(?m)^\d+\. ", body["messages"][1]["content"]))
            return {"choices": [{"message": {"content": json.dumps(
                {"scores": list(range(n, 0, -1))})}}]}

        src = str(ROOT / "src/persado_benchmark/worked_example.csv")
        out = tempfile.mkdtemp()
        with self._llm_env(OPENAI_API_KEY="o-key"), \
                mock.patch.object(scorers, "post_json", fake_post):
            self.assertEqual(main(["run", src, "--scorer", "workbook", "--runs", "1",
                                   "--baseline", "GPT=llm:openai:gpt-x", *flags,
                                   "--no-cache", "--bootstrap", "50", "--out", out]), 0)
        return bodies, Path(out, "report.md").read_text()

    def test_llm_temperature_is_sent_and_reported_only_when_given(self):
        # Some models refuse the parameter (Claude Opus 5.5 calls it deprecated),
        # so it must stay out of the request unless asked for.
        bodies, text = self._temperature_run()
        self.assertTrue(bodies and all("temperature" not in b for b in bodies))
        self.assertNotIn("LLM temperature", text)
        bodies, text = self._temperature_run("--llm-temperature", "0")
        self.assertTrue(bodies and all(b["temperature"] == 0 for b in bodies))
        self.assertIn("LLM temperature 0", text)

    def test_llm_temperature_is_part_of_the_cache_identity(self):
        ds = load(ROOT / "src/persado_benchmark/worked_example.csv")
        with self._llm_env(OPENAI_API_KEY="o-key"):
            ids = {scorers.build("llm:openai:gpt-x", ds, llm_temperature=t).identity()
                   for t in (None, 0.0, 1.0)}
        self.assertEqual(len(ids), 3)

    def test_template(self):
        path = os.path.join(tempfile.mkdtemp(), "t.csv")
        self.assertEqual(main(["template", "--out", path]), 0)
        self.assertEqual(len(load(path, need_outcomes=False).experiments), 2)


class FakePersado(BaseHTTPRequestHandler):
    """POST /v1/performance as the reference documents it.

    Synchronous; ``results[i]`` echoes the variant's text and carries a
    two-decimal ``performance``. Each score is 50 + the text's length + 0.4, so
    rounding lands on a whole number a test can predict.
    """
    requests = []
    throttle = 0                   # when > 0, that many POSTs are answered 429 first
    throttle_code = "rate_limited"
    reverse = False                # answer with the results in reverse order
    delay = 0.0                    # seconds to sit on a request before answering
    codes = []                     # 429 codes to answer with first, in this order

    def _send(self, code, payload, headers=()):
        body = json.dumps(payload).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass                   # the client gave up waiting, as a test intended

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakePersado.requests.append((dict(self.headers), body, self.path))
        if FakePersado.delay:
            time.sleep(FakePersado.delay)
        if FakePersado.codes and self.path == "/v1/performance":
            code = FakePersado.codes.pop(0)
            return self._send(429, {"error": {"code": code, "message": code}},
                              [("Retry-After", "0")] if code == "rate_limited" else [])
        if self.path != "/v1/performance":
            return self._send(404, {"error": {"code": "not_found"}})
        if FakePersado.throttle > 0:
            FakePersado.throttle -= 1
            code = FakePersado.throttle_code
            return self._send(429, {"error": {"code": code, "message": code}},
                              [("Retry-After", "0")] if code == "rate_limited" else [])
        if not 1 <= len(body.get("variants", [])) <= 10:
            return self._send(400, {"error": {"code": "invalid_request"}})
        texts = ["\n".join(tp.values()) for tp in body["variants"]]
        if any("@" in t for t in texts):
            return self._send(422, {"error": {"code": "sensitive_data_detected"}})
        results = [{"text": t, "performance": round(50 + len(t) + 0.4, 2)} for t in texts]
        if FakePersado.reverse:
            results.reverse()
        self._send(200, {"model": "SL", "resolvedLanguage": "en",
                         "localeSource": "account_language", "clientModel": False,
                         "results": results})

    def log_message(self, *a):
        pass


def variants(*texts):
    from persado_benchmark.data import Variant
    return tuple(Variant(f"v{i}", (("text", t),)) for i, t in enumerate(texts))


class PersadoClient(unittest.TestCase):
    def setUp(self):
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        FakePersado.requests, FakePersado.throttle = [], 0
        FakePersado.throttle_code, FakePersado.reverse = "rate_limited", False
        FakePersado.delay, FakePersado.codes = 0.0, []
        scorers.RATE_LIMIT.clear()
        self.server = HTTPServer(("127.0.0.1", 0), FakePersado)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def client(self, **kw):
        kw.setdefault("api_key", "k")
        kw.setdefault("account", "Acme Bank")
        kw.setdefault("url", self.url)
        return scorers.PersadoScorer(**kw)

    def test_request_carries_content_and_account_only(self):
        ds = load(ROOT / "examples/long_counts.csv")
        exp = ds.experiments[2]
        s = self.client(channel="email subject line", industry="Financial Services",
                        country="US", language="en")
        self.assertEqual(s.score(exp), [50.0 + len(v.text) for v in exp.variants])
        headers, body, path = FakePersado.requests[-1]
        self.assertEqual(headers["Authorization"], "Bearer k")
        self.assertEqual(path, "/v1/performance")
        self.assertEqual(set(body), {"channel", "account", "variants"})
        self.assertEqual(body["channel"], "EMAIL_SUBJECT")          # alias resolved
        self.assertEqual(body["account"], {"name": "Acme Bank", "industry": "FINANCIAL_SERVICES",
                                           "country": "US", "language": "en"})
        self.assertEqual(body["variants"], [{"text": v.text} for v in exp.variants])

    def request_for(self, exp=None, **kw):
        exp = exp or load(ROOT / "examples/long_counts.csv").experiments[2]
        self.client(**kw).score(exp)
        return FakePersado.requests[-1][1]["account"]

    def test_country_and_language_default_to_the_apis_own(self):
        """US and en, sent explicitly so the run's record names them. Live,
        they scored exactly as sending neither did."""
        account = self.request_for()
        self.assertEqual((account["country"], account["language"]), ("US", "en"))

    def test_another_country_leaves_the_language_to_the_api(self):
        """A fixed "en" would score German copy as English: the API picks the
        country's language when none is given."""
        account = self.request_for(country="de")
        self.assertEqual(account["country"], "DE")
        self.assertNotIn("language", account)

    def test_the_file_wins_over_the_flags_for_country_and_language(self):
        from dataclasses import replace
        exp = replace(load(ROOT / "examples/long_counts.csv").experiments[2],
                      country="gb", language="EN")
        account = self.request_for(exp, country="US", language="es")
        self.assertEqual((account["country"], account["language"]), ("GB", "en"))

    def test_the_old_environment_variables_stop_the_run(self):
        """Ignoring them would change scores without a word."""
        os.environ["PERSADO_COUNTRY"] = "DE"
        try:
            with self.assertRaises(scorers.ScorerError) as cm:
                self.client()
        finally:
            os.environ.pop("PERSADO_COUNTRY")
        self.assertIn("--country DE", str(cm.exception))

    def test_a_cache_from_before_country_and_language_is_still_read(self):
        """Tests that name neither keep the key they had, so a rerun does not
        pay again for scores the defaults would reproduce."""
        exp = load(ROOT / "examples/long_counts.csv").experiments[2]
        cached = scorers.Cached(self.client(), tempfile.mkdtemp())
        old_key = hashlib.sha256(json.dumps(
            [cached.identity(), exp.channel, exp.industry, exp.account, 0,
             [v.fields for v in exp.variants]], ensure_ascii=False).encode()).hexdigest()
        Path(cached.dir, f"{old_key}.json").write_text("[1, 2]")
        self.assertEqual(cached.score(exp), [1, 2])
        self.assertEqual(FakePersado.requests, [])

    def test_a_country_column_is_read_and_the_flag_fills_blanks(self):
        path = os.path.join(tempfile.mkdtemp(), "tests.csv")
        write_csv(path, ["market", "lang", "experiment_id", "text", "unique_clicks", "delivered"],
                  [[c, l, f"t{i}", f"message {i}{v}", 100 + 50 * v, 5000]
                   for i, (c, l) in enumerate([("DE", "de"), ("", "")]) for v in (0, 1)])
        ds = load(path, default_country="FR", default_language="fr")
        self.assertEqual([(e.country, e.language) for e in ds.experiments],
                         [("DE", "de"), ("FR", "fr")])

    def test_an_endpoint_url_is_reduced_to_its_base(self):
        """PERSADO_API_URL is the base; a pasted endpoint URL is reduced to it."""
        for given in (self.url, self.url + "/", self.url + "/v1/performance",
                      self.url + "/v1/catalogue", self.url + "/v1/performance?x=1"):
            self.assertEqual(self.client(url=given).url, self.url + "/v1/performance", given)

    def test_more_than_ten_variants_are_split_across_calls(self):
        exp = BlindExperiment("T", variants(*["m" * (i + 1) for i in range(13)]),
                              "EMAIL_SUBJECT")
        self.assertEqual(self.client().score(exp), [50.0 + (i + 1) for i in range(13)])
        self.assertEqual([len(b["variants"]) for _, b, _ in FakePersado.requests], [10, 3])

    def test_two_decimals_are_rounded_half_up(self):
        r = scorers.round_half_up
        self.assertEqual([r(64.5), r(64.49), r(64.51), r(22.22), r(0.5), r(1.5), r(2.5),
                          r(99.99), r(0), r(100)],
                         [65, 64, 65, 22, 1, 2, 3, 100, 0, 100])

    def test_scores_that_round_to_the_same_integer_tie(self):
        """The workbook sees integers; 64.6 and 65.4 are the same score there."""
        resp = {"results": [{"text": "a", "performance": 64.6},
                            {"text": "b", "performance": 65.4}]}
        self.assertEqual(self.client().parse_response(resp, variants("a", "b")), [65.0, 65.0])

    def test_null_performance_is_not_read_as_zero(self):
        resp = {"results": [{"text": "a", "performance": 22.22},
                            {"text": "b", "performance": None}]}
        with self.assertRaises(scorers.ScorerError) as cm:
            self.client().parse_response(resp, variants("a", "b"))
        self.assertIn("not a zero", str(cm.exception))

    def test_a_result_count_that_does_not_match_is_refused(self):
        with self.assertRaises(scorers.ScorerError):
            self.client().parse_response({"results": [{"text": "a", "performance": 50}]},
                                         variants("a", "b"))

    def test_results_out_of_order_are_refused_not_misattributed(self):
        FakePersado.reverse = True
        with self.assertRaises(scorers.ScorerError) as cm:
            self.client().score(BlindExperiment("T", variants("short", "a longer one")))
        self.assertIn("out of order", str(cm.exception))

    def test_an_echo_the_service_normalised_is_still_read_by_position(self):
        resp = {"results": [{"text": "Hello  world", "performance": 40},
                            {"text": "b", "performance": 60}]}
        self.assertEqual(self.client().parse_response(resp, variants("Hello world", "b")),
                         [40.0, 60.0])

    def test_personal_data_is_refused_with_the_api_error_code(self):
        with self.assertRaises(scorers.ScorerError) as cm:
            self.client().score(BlindExperiment("T", variants("write to a@b.com", "hi")))
        self.assertIn("422", str(cm.exception))
        self.assertIn("sensitive_data_detected", str(cm.exception))

    def one_variant(self, text):
        return BlindExperiment(id="e1", channel="EMAIL_SUBJECT", variants=variants(text))

    def test_a_run_records_the_calls_it_had_in_flight(self):
        tmp = tempfile.mkdtemp()
        csv_path = os.path.join(tmp, "tests.csv")
        write_csv(csv_path, ["experiment_id", "text", "unique_clicks", "delivered"],
                  [[f"t{i}", f"message {i}{v}", 100 + i * 10 + v, 5000]
                   for i in range(4) for v in (0, 1)])
        env = {k: os.environ.get(k) for k in ("PERSADO_API_KEY", "PERSADO_API_URL")}
        os.environ["PERSADO_API_KEY"], os.environ["PERSADO_API_URL"] = "k", self.url
        try:
            out = os.path.join(tmp, "run")
            self.assertEqual(main(["run", csv_path, "--scorer", "persado",
                                   "--account", "Acme Bank", "--concurrency", "3",
                                   "--no-cache", "--bootstrap", "0", "--out", out]), 0)
        finally:
            for k, v in env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        meta = json.loads(Path(out, "results.json").read_text())["meta"]
        self.assertEqual(meta["concurrency"], 3)
        self.assertIn("3 calls at a time", Path(out, "report.md").read_text())

    def test_a_rate_limited_call_is_waited_out_not_lost(self):
        FakePersado.throttle = 3
        s = self.client()
        got = s.score(self.one_variant("hello"))
        self.assertEqual(len(got), 1)
        self.assertEqual(len(FakePersado.requests), 4)   # 3 refused, 1 served

    def test_a_rate_limit_that_never_lifts_says_what_to_do(self):
        FakePersado.throttle = scorers.RATE_LIMIT_RETRIES + 1
        s = self.client()
        with self.assertRaises(scorers.ScorerError) as cm:
            s.score(self.one_variant("hi"))
        self.assertIn("429", str(cm.exception))
        self.assertIn("rate_limited", str(cm.exception))
        self.assertIn("lower --concurrency", str(cm.exception))

    def test_an_exhausted_quota_is_not_retried(self):
        """quota_exhausted has no Retry-After: waiting cannot help, so do not wait."""
        FakePersado.throttle, FakePersado.throttle_code = 100, "quota_exhausted"
        with self.assertRaises(scorers.QuotaExhausted) as cm:
            self.client().score(self.one_variant("hi"))
        self.assertEqual(len(FakePersado.requests), 1)
        self.assertIn("run quota is used up", str(cm.exception))

    def test_an_exhausted_quota_stops_the_run(self):
        """Every remaining call would be refused, so the run ends at the first."""
        FakePersado.throttle, FakePersado.throttle_code = 100, "quota_exhausted"
        tmp = tempfile.mkdtemp()
        csv_path = os.path.join(tmp, "tests.csv")
        write_csv(csv_path, ["experiment_id", "text", "unique_clicks", "delivered"],
                  [[f"t{i}", f"message {i}{v}", 100 + i * 10 + v, 5000]
                   for i in range(20) for v in (0, 1)])
        env = {k: os.environ.get(k) for k in ("PERSADO_API_KEY", "PERSADO_API_URL")}
        os.environ["PERSADO_API_KEY"], os.environ["PERSADO_API_URL"] = "k", self.url
        try:
            out = os.path.join(tmp, "run")
            code = main(["run", csv_path, "--scorer", "persado", "--account", "Acme Bank",
                         "--concurrency", "1", "--no-cache", "--out", out])
        finally:
            for k, v in env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertEqual(code, 2)
        # 40 calls were queued. The worker may pick up the next one before the
        # first refusal is seen, so at most one more than the calls in flight.
        self.assertLessEqual(len(FakePersado.requests), 2)
        self.assertFalse(Path(out, "lock.json").exists())

    def test_a_timeout_after_sending_is_not_retried(self):
        """The server got the request and may have scored and charged it. It used
        to be retried five times, each attempt paid for again."""
        FakePersado.delay = 1.0
        with self.assertRaises(scorers.ScorerError) as cm:
            self.client(timeout=0.2).score(self.one_variant("slow"))
        self.assertEqual(len(FakePersado.requests), 1)
        self.assertIn("not retried", str(cm.exception))

    def test_a_connection_that_never_opens_is_retried(self):
        """Nothing reached the server, so nothing was charged: trying again is safe."""
        import urllib.error
        from unittest import mock
        calls = []

        def refuse(*a, **kw):
            calls.append(1)
            raise urllib.error.URLError(ConnectionRefusedError("refused"))

        with mock.patch.object(scorers.urllib.request, "urlopen", refuse), \
                mock.patch.object(scorers.time, "sleep", lambda s: None):
            with self.assertRaises(scorers.ScorerError) as cm:
                self.client().score(self.one_variant("hi"))
        self.assertEqual(len(calls), 6)                  # first try + 5 retries
        self.assertIn("Could not reach", str(cm.exception))

    def test_a_dropped_response_is_reported_not_crashed(self):
        """A connection closed after the request was sent used to escape as an
        uncaught exception and stop the run with a traceback."""
        import http.client
        from unittest import mock
        calls = []

        def drop(*a, **kw):
            calls.append(1)
            raise http.client.RemoteDisconnected("closed without response")

        with mock.patch.object(scorers.urllib.request, "urlopen", drop):
            with self.assertRaises(scorers.ScorerError) as cm:
                self.client().score(self.one_variant("hi"))
        self.assertEqual(len(calls), 1)
        self.assertIn("may have been scored and charged", str(cm.exception))

    def test_one_workers_rate_limit_holds_the_others_back(self):
        scorers.RATE_LIMIT.hold(0.4)
        started = time.monotonic()
        s = self.client()
        s.score(self.one_variant("hi"))
        self.assertGreaterEqual(time.monotonic() - started, 0.4)

    def test_missing_api_key(self):
        os.environ.pop("PERSADO_API_KEY", None)
        with self.assertRaises(scorers.ScorerError):
            scorers.PersadoScorer(url=self.url)

    def test_account_from_the_file_wins_over_the_flag(self):
        from persado_benchmark.data import BlindExperiment, Variant
        v = (Variant("a", (("text", "one"),)), Variant("b", (("text", "two"),)))
        s = self.client(account="Flag Brand")
        self.assertEqual(
            s.build_request(BlindExperiment("T", v, "EMAIL_SUBJECT", None, "File Brand"))
             ["account"]["name"], "File Brand")
        self.assertEqual(
            s.build_request(BlindExperiment("T", v, "EMAIL_SUBJECT", None, None))
             ["account"]["name"], "Flag Brand")

    def test_no_account_anywhere_is_refused_before_any_call(self):
        from persado_benchmark.data import BlindExperiment, Variant
        v = (Variant("a", (("text", "one"),)),)
        s = scorers.PersadoScorer(api_key="k", url=self.url)        # no account at all
        with self.assertRaises(scorers.ScorerError) as cm:
            s.build_request(BlindExperiment("T", v, "EMAIL_SUBJECT", None, None))
        self.assertIn("--account", str(cm.exception))
        self.assertEqual(FakePersado.requests, [])                  # nothing was sent

    def run_cli(self, csv_path, *extra):
        env = {k: os.environ.get(k) for k in ("PERSADO_API_KEY", "PERSADO_API_URL")}
        os.environ["PERSADO_API_KEY"], os.environ["PERSADO_API_URL"] = "k", self.url
        out = os.path.join(tempfile.mkdtemp(), "run")
        try:
            code = main(["run", str(csv_path), "--scorer", "persado", "--no-cache",
                         "--runs", "1", "--bootstrap", "0", "--out", out, *extra])
        finally:
            for k, v in env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        return code, Path(out)

    def brand_file(self, brands):
        path = os.path.join(tempfile.mkdtemp(), "tests.csv")
        write_csv(path, ["brand", "experiment_id", "text", "unique_clicks", "delivered"],
                  [[b, f"t{i}", f"message {i}{v}", 100 + 50 * v, 5000]
                   for i, b in enumerate(brands) for v in (0, 1)])
        return path

    def test_a_small_file_with_no_brand_is_refused_not_reported_empty(self):
        """It used to exit 0 with an empty report: three failures never reach
        the five-in-a-row abort."""
        code, out = self.run_cli(ROOT / "examples/long_counts.csv", "--limit", "3")
        self.assertEqual(code, 2)
        self.assertEqual(FakePersado.requests, [])
        self.assertFalse((out / "lock.json").exists())

    def test_blank_account_cells_are_named_not_dropped_from_the_headline(self):
        """It used to score the rest and drop these from the headline."""
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = self.run_cli(self.brand_file(["", "Acme Bank", "", "Acme Bank"]))
        self.assertEqual(code, 2)
        self.assertEqual(FakePersado.requests, [])
        self.assertIn("2 of 4 tests have no brand", err.getvalue())
        self.assertIn("t0, t2", err.getvalue())

    def test_the_flag_fills_blank_account_cells(self):
        code, out = self.run_cli(self.brand_file(["", "Acme Bank"]), "--account", "Flag Brand")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(b["account"]["name"] for _, b, _ in FakePersado.requests),
                         ["Acme Bank", "Flag Brand"])

    def test_the_lock_records_the_brand_channel_and_industry_sent(self):
        """A run used to keep none of them: a scored workbook could not say
        which brand or industry its scores were asked for."""
        code, out = self.run_cli(self.brand_file(["Acme Bank", "Acme Bank", "Other Bank"]),
                                 "--channel", "email", "--industry", "retail ecommerce")
        self.assertEqual(code, 0)
        sent = json.loads((out / "lock.json").read_text())["scored_as"]["Persado"]
        self.assertEqual(sent, [
            {"brand": "Acme Bank", "channel": "EMAIL_SUBJECT", "industry": "RETAIL_ECOMMERCE",
             "country": "US", "language": "en", "tests": 2},
            {"brand": "Other Bank", "channel": "EMAIL_SUBJECT", "industry": "RETAIL_ECOMMERCE",
             "country": "US", "language": "en", "tests": 1}])
        # What the lock says is what the requests carried.
        self.assertEqual(
            sorted({(b["account"]["name"], b["channel"], b["account"]["industry"])
                    for _, b, _ in FakePersado.requests}),
            sorted({(c["brand"], c["channel"], c["industry"]) for c in sent}))
        self.assertIn("Sent as: EMAIL_SUBJECT · RETAIL_ECOMMERCE · US · en",
                      (out / "report.md").read_text())

    def test_a_run_without_an_industry_says_none_was_sent(self):
        code, out = self.run_cli(self.brand_file(["Acme Bank"]))
        self.assertEqual(code, 0)
        sent = json.loads((out / "lock.json").read_text())["scored_as"]["Persado"]
        self.assertIsNone(sent[0]["industry"])
        self.assertIn("no industry sent", (out / "report.md").read_text())

    def test_predict_records_what_was_sent_too(self):
        """predict writes no results.json, so the lock is the only record."""
        env = {k: os.environ.get(k) for k in ("PERSADO_API_KEY", "PERSADO_API_URL")}
        os.environ["PERSADO_API_KEY"], os.environ["PERSADO_API_URL"] = "k", self.url
        out = os.path.join(tempfile.mkdtemp(), "run")
        try:
            code = main(["predict", self.brand_file(["", ""]), "--scorer", "persado",
                         "--account", "Flag Brand", "--industry", "healthcare",
                         "--no-cache", "--runs", "1", "--out", out])
        finally:
            for k, v in env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertEqual(code, 0)
        lock = json.loads(Path(out, "lock.json").read_text())
        self.assertEqual(lock["scored_as"]["Persado"][0]["brand"], "Flag Brand")
        self.assertEqual(lock["scored_as"]["Persado"][0]["industry"], "HEALTHCARE")
        self.assertEqual(lock["scored_as"]["Persado"][0]["tests"], 2)

    def test_overlapping_pauses_are_counted_as_the_time_they_cost(self):
        """Workers hitting the limit together share one window; the run lost
        that window's length, not the length once per worker."""
        t = scorers._Throttle()
        t.hold(10)
        t.hold(4)                  # inside the running window: costs nothing more
        t.hold(12)                 # reaches past it by about 2s
        self.assertEqual(t.stats()["responses"], 3)
        self.assertAlmostEqual(t.stats()["paused_seconds"], 12, places=0)

    def test_a_run_records_how_often_it_was_rate_limited(self):
        """A run that met the limit used to say nothing about it: 145 seconds
        of a stopped run went unexplained."""
        FakePersado.codes = ["rate_limited", "rate_limited"]
        code, out = self.run_cli(self.brand_file(["Acme Bank", "Acme Bank"]),
                                 "--concurrency", "1")
        self.assertEqual(code, 0)
        meta = json.loads((out / "results.json").read_text())["meta"]
        self.assertEqual(meta["rate_limited"], {"responses": 2, "paused_seconds": 0})
        self.assertIn("rate limited 2×", (out / "report.md").read_text())

    def test_a_run_at_the_default_records_one_call_at_a_time(self):
        """At one call at a time the run used to record no pacing at all, and the
        summary said "1 calls at a time" and "1 time(s)"."""
        import contextlib
        import io
        FakePersado.codes = ["rate_limited"]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = self.run_cli(self.brand_file(["Acme Bank"]))
        self.assertEqual(code, 0)
        meta = json.loads((out / "results.json").read_text())["meta"]
        self.assertEqual(meta["concurrency"], 1)
        self.assertIn("1 call at a time", (out / "report.md").read_text())
        self.assertIn("Rate limited 1 time; ", err.getvalue())
        self.assertIn("at 1 call at a time.", err.getvalue())

    def test_counts_read_as_english(self):
        self.assertEqual(report.calls_at_a_time(1), "1 call at a time")
        self.assertEqual(report.calls_at_a_time(4), "4 calls at a time")
        self.assertEqual(report.times(1), "1 time")
        self.assertEqual(report.times(61), "61 times")

    def test_a_run_never_rate_limited_says_so_quietly(self):
        code, out = self.run_cli(self.brand_file(["Acme Bank"]))
        meta = json.loads((out / "results.json").read_text())["meta"]
        self.assertEqual(meta["rate_limited"], {"responses": 0, "paused_seconds": 0})
        self.assertNotIn("rate limited", (out / "report.md").read_text())

    def test_a_run_stopped_by_the_quota_still_reports_its_pauses(self):
        """The incident: rate limited first, then out of quota. Both are told."""
        import contextlib
        import io
        FakePersado.codes = ["rate_limited", "quota_exhausted"]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = self.run_cli(self.brand_file(["Acme Bank"]), "--concurrency", "1")
        self.assertEqual(code, 2)
        self.assertIn("Rate limited 1 time;", err.getvalue())
        self.assertIn("quota_exhausted", err.getvalue())
        self.assertIn("Nothing was cached (--no-cache)", err.getvalue())

    def test_the_quota_message_says_what_was_cached(self):
        """It used to say scores were cached even under --no-cache."""
        import contextlib
        import io
        FakePersado.throttle, FakePersado.throttle_code = 100, "quota_exhausted"
        env = {k: os.environ.get(k) for k in ("PERSADO_API_KEY", "PERSADO_API_URL")}
        os.environ["PERSADO_API_KEY"], os.environ["PERSADO_API_URL"] = "k", self.url
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                code = main(["run", self.brand_file(["Acme Bank"]), "--scorer", "persado",
                             "--concurrency", "1", "--cache-dir", tempfile.mkdtemp(),
                             "--out", os.path.join(tempfile.mkdtemp(), "run")])
        finally:
            for k, v in env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertEqual(code, 2)
        self.assertIn("Scores already received are cached", err.getvalue())

    def test_two_brands_do_not_share_a_cached_score(self):
        from persado_benchmark.data import BlindExperiment, Variant
        v = (Variant("a", (("text", "one"),)),)
        a = BlindExperiment("T", v, "EMAIL_SUBJECT", None, "Brand A")
        b = BlindExperiment("T", v, "EMAIL_SUBJECT", None, "Brand B")
        with tempfile.TemporaryDirectory() as tmp:
            cached = scorers.Cached(self.client(), Path(tmp))
            cached.score(a, 0)
            cached.score(b, 0)
        self.assertEqual([body["account"]["name"] for _, body, _ in FakePersado.requests],
                         ["Brand A", "Brand B"])


if __name__ == "__main__":
    unittest.main()
