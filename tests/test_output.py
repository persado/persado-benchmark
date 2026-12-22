"""The scored copy: the input file, in its own format, with each scorer's score.

What it promises: every original cell comes back unchanged and in order; each
score lands on the row of the message it belongs to, through pooling, wide
layouts and set-aside rows; an unscored row is empty, never zero; and the
model-evaluation workbook gets Persado's runs where its own formulas read them.
"""
import contextlib
import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from persado_benchmark import output
from persado_benchmark.cli import main

ROOT = Path(__file__).resolve().parents[1]

# A stand-in scorer named Persado (a py: scorer takes its function's name), so
# the workbook path is exercised without the API. It scores by text length.
STANDIN = """
def Persado(texts, context):
    return [float(len(t)) for t in texts]
"""


def tmpdir():
    return Path(tempfile.mkdtemp())


def standin():
    path = tmpdir() / "standin.py"
    path.write_text(STANDIN)
    return f"py:{path}:Persado"


def scored(run_dir):
    """The scored copy a run wrote: <input name>_scored.<ext>."""
    found = list(Path(run_dir).glob("*_scored.*"))
    assert len(found) == 1, found
    return found[0]


def write(path, text):
    Path(path).write_text(text, encoding="utf-8")
    return str(path)


def cli(*args):
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        code = main(list(args))
    return code, err.getvalue()


def read_csv(path, delimiter=","):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f, delimiter=delimiter))


LONG = (
    "campaign,message,unique_clicks,delivered,note\n"
    "Spring,Twenty percent off,412,18000,x\n"
    "Spring,Last call,538,18100,y\n"
    "Solo,Only one message here,90,5000,z\n"            # set aside: not an A/B test
    "Pooled,Same line twice,100,5000,seg1\n"
    "Pooled,Same line twice,120,5000,seg2\n"            # pooled with the row above
    "Pooled,A different line,300,10000,seg3\n"
)


class Names(unittest.TestCase):
    def test_the_copy_is_named_after_the_input(self):
        self.assertEqual(output.scored_name(Path("ab_tests.csv")), "ab_tests_scored.csv")
        self.assertEqual(output.scored_name(Path("Retailer A.xlsx")), "Retailer A_scored.xlsx")
        self.assertEqual(output.scored_name(Path("x_scored.json")), "x_scored.json")

    def test_column_names(self):
        self.assertEqual(output.column_name("Persado"), "persado_score")
        self.assertEqual(output.column_name("LLM"), "llm_score")
        self.assertEqual(output.column_name("shortest-wins"), "shortest_wins_score")
        self.assertEqual(output.column_name("internal_score"), "internal_score")


class PlainFiles(unittest.TestCase):
    def run_cli(self, src, *extra, mode="run"):
        out = tmpdir() / "run"
        quick = ["--bootstrap", "0"] if mode == "run" else []
        code, err = cli(mode, str(src), "--scorer", standin(), "--account", "Acme",
                        *quick, "--out", str(out), *extra)
        self.assertEqual(code, 0, err)
        return out, err

    def test_long_csv_keeps_every_cell_and_adds_the_score(self):
        src = write(tmpdir() / "t.csv", LONG)
        out, err = self.run_cli(src, "--baseline", "length")
        self.assertIn("Scored copy:", err)
        rows = read_csv(scored(out))
        original = read_csv(src)
        self.assertEqual(rows[0], original[0] + ["persado_score", "shortest_wins_score"])
        for got, was in zip(rows[1:], original[1:]):
            self.assertEqual(got[:len(was)], was)          # nothing original changed
        by_text = {r[1]: r for r in rows[1:]}
        self.assertEqual(by_text["Last call"][5], "9")      # len("Last call")
        self.assertEqual(by_text["Last call"][6], "-9")     # shortest wins: -length
        self.assertEqual(by_text["Only one message here"][5:], ["", ""])   # set aside
        pooled = [r for r in rows[1:] if r[1] == "Same line twice"]
        self.assertEqual([r[5] for r in pooled], ["15", "15"])           # both rows

    def test_predict_writes_it_too(self):
        src = write(tmpdir() / "t.csv", "campaign,message\nA,one\nA,three\n")
        out, _ = self.run_cli(src, mode="predict")
        self.assertEqual(read_csv(scored(out))[1:], [["A", "one", "3"],
                                                            ["A", "three", "5"]])

    def test_the_delimiter_is_kept(self):
        src = write(tmpdir() / "t.tsv", LONG.replace(",", "\t"))
        out, _ = self.run_cli(src)
        rows = read_csv(scored(out), delimiter="\t")
        self.assertEqual(rows[0][-1], "persado_score")
        self.assertEqual(len(rows), 7)

    def test_wide_gets_one_column_per_message(self):
        src = ROOT / "examples" / "wide_counts.csv"
        out, _ = self.run_cli(src)
        rows = read_csv(scored(out))
        self.assertEqual(rows[0][-3:], ["persado_score_a", "persado_score_b",
                                        "persado_score_c"])
        first = dict(zip(rows[0], rows[1]))
        self.assertEqual(first["persado_score_a"], str(len(first["creative_a"])))
        self.assertEqual(first["persado_score_c"], "")     # this test had no message C

    def test_json_keeps_its_wrapper_and_writes_null_not_zero(self):
        records = [{"campaign": "A", "message": "one", "clicks": 10, "delivered": 900},
                   {"campaign": "A", "message": "three", "clicks": 30, "delivered": 900},
                   {"campaign": "B", "message": "alone", "clicks": 5, "delivered": 900}]
        src = write(tmpdir() / "t.json", json.dumps({"data": records}))
        out, _ = self.run_cli(src)
        data = json.loads(scored(out).read_text())["data"]
        self.assertEqual([r["persado_score"] for r in data], [3, 5, None])
        self.assertEqual(list(data[0]), ["campaign", "message", "clicks", "delivered",
                                         "persado_score"])

    def test_jsonl_keeps_its_blank_lines(self):
        lines = ['{"campaign": "A", "message": "one", "clicks": 10, "delivered": 900}', "",
                 '{"campaign": "A", "message": "three", "clicks": 30, "delivered": 900}']
        src = write(tmpdir() / "t.jsonl", "\n".join(lines) + "\n")
        out, _ = self.run_cli(src)
        got = scored(out).read_text().splitlines()
        self.assertEqual(got[1], "")
        self.assertEqual([json.loads(got[i])["persado_score"] for i in (0, 2)], [3, 5])

    def test_scoring_a_scored_file_replaces_the_column(self):
        src = write(tmpdir() / "t.csv", LONG)
        first, _ = self.run_cli(src)
        again, _ = self.run_cli(scored(first))
        header = read_csv(scored(again))[0]
        self.assertEqual(header.count("persado_score"), 1)

    def test_scores_read_from_the_file_are_not_written_back(self):
        """They are in it already; rewriting them would blank set-aside rows."""
        out = tmpdir() / "run"
        code, err = cli("run", str(ROOT / "examples" / "long_counts.csv"),
                        "--scorer", "column:internal_score", "--bootstrap", "0",
                        "--out", str(out))
        self.assertEqual(code, 0)
        self.assertEqual(list(out.glob("*_scored.*")), [])
        self.assertNotIn("Scored copy", err)

    def test_a_copy_that_cannot_be_written_does_not_sink_the_run(self):
        src = write(tmpdir() / "t.csv", LONG)
        with mock.patch.object(output, "write_scored", side_effect=OSError("disk full")):
            out, err = self.run_cli(src)
        self.assertIn("could not write the scored copy", err)
        self.assertTrue((out / "lock.json").exists())
        self.assertTrue((out / "report.md").exists())


class Spreadsheets(unittest.TestCase):
    def setUp(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        self.openpyxl = openpyxl

    def test_scoring_a_scored_sheet_again_clears_rows_it_did_not_score(self):
        """openpyxl ignores None passed as a cell's value, which used to leave the
        earlier score in a row that the new run set aside."""
        wb = self.openpyxl.Workbook()
        ws = wb.active
        ws.append(["campaign", "message", "persado_score"])
        ws.append(["A", "one", 7])
        ws.append(["A", "three", 7])
        ws.append(["B", "alone", 7])                       # set aside: one message
        src = tmpdir() / "t.xlsx"
        wb.save(src)
        out = tmpdir() / "run"
        code, err = cli("predict", str(src), "--scorer", standin(), "--account", "Acme",
                        "--out", str(out))
        self.assertEqual(code, 0, err)
        ws = self.openpyxl.load_workbook(scored(out)).active
        self.assertEqual([ws.cell(r, 3).value for r in (2, 3, 4)], [3, 5, None])
        self.assertIsNone(ws["D1"].value)                  # replaced, not added again

    def test_an_ordinary_sheet_gets_a_column_and_keeps_its_formulas(self):
        wb = self.openpyxl.Workbook()
        ws = wb.active
        ws.append(["campaign", "message", "clicks", "delivered", "rate"])
        ws.append(["A", "one", 10, 900, "=C2/D2"])
        ws.append([None, None, None, None, None])           # a blank row is skipped
        ws.append(["A", "three", 30, 900, "=C4/D4"])
        src = tmpdir() / "t.xlsx"
        wb.save(src)
        out = tmpdir() / "run"
        code, err = cli("run", str(src), "--scorer", standin(), "--account", "Acme",
                        "--bootstrap", "0", "--out", str(out))
        self.assertEqual(code, 0, err)
        ws = self.openpyxl.load_workbook(scored(out)).active
        self.assertEqual(ws["F1"].value, "persado_score")
        self.assertEqual((ws["F2"].value, ws["F3"].value, ws["F4"].value), (3, None, 5))
        self.assertEqual(ws["E2"].value, "=C2/D2")

    def workbook(self, rows, runs=None):
        """A model-evaluation workbook in the template's layout."""
        wb = self.openpyxl.Workbook()
        em = wb.active
        em.title = "Enter messages"
        em["A2"], em["B2"], em["A3"], em["B3"] = "Channel", "SMS", "Industry", "Retail"
        sr = wb.create_sheet("Score vs Response")
        sr["A13"], sr["C13"], sr["P13"] = "Campaign", "Persado score", "Run 1"
        for i, (campaign, message, clicks, delivered) in enumerate(rows, 14):
            em.cell(i, 1, campaign)
            em.cell(i, 2, message)
            sr.cell(i, 1, f"='Enter messages'!A{i}")
            sr.cell(i, 2, f"='Enter messages'!B{i}")
            sr.cell(i, 3, f"=IFERROR(AVERAGE(P{i}:T{i}),\"\")")
            sr.cell(i, 4, clicks)
            sr.cell(i, 5, delivered)
            for k in range(5):
                sr.cell(i, 16 + k, (runs or {}).get(i))
        path = tmpdir() / "wb.xlsx"
        wb.save(path)
        return path

    def test_the_workbook_gets_persados_runs_where_its_formulas_read_them(self):
        src = self.workbook([("T1", "one", None, None), ("T1", "three", None, None),
                             ("T2", "alone", None, None)], runs={16: 99})
        out = tmpdir() / "run"
        code, err = cli("predict", str(src), "--scorer", standin(), "--account", "Acme",
                        "--baseline", "length", "--out", str(out))
        self.assertEqual(code, 0, err)
        self.assertIn("Persado in the Persado block", err)
        wb = self.openpyxl.load_workbook(scored(out))
        sr = wb["Score vs Response"]
        self.assertEqual([sr.cell(14, c).value for c in range(16, 21)], [3] * 5)
        self.assertEqual([sr.cell(15, c).value for c in range(16, 21)], [5] * 5)
        # T2 was set aside, so the 99 an earlier scoring left there is cleared,
        # not mixed in with this one.
        self.assertEqual([sr.cell(16, c).value for c in range(16, 21)], [None] * 5)
        self.assertEqual(sr["C14"].value, "=IFERROR(AVERAGE(P14:T14),\"\")")
        other = list(wb["Other scorers"].iter_rows(values_only=True))
        self.assertEqual(other[0], ("Campaign", "Marketing message", "shortest_wins_score"))
        self.assertEqual(other[1:], [("T1", "one", -3), ("T1", "three", -5),
                                     ("T2", "alone", None)])

    def template(self, rows):
        """The workbook in docs/, its "Enter messages" filled as a client would:
        the messages there from row 14, the results on "Score vs Response",
        one row lower, from row 15."""
        wb = self.openpyxl.load_workbook(ROOT / "docs" / "persado_prove_final.xlsx")
        em, sv = wb["Enter messages"], wb["Score vs Response"]
        em["B1"] = "Acme"
        for i, (campaign, message, clicks, delivered) in enumerate(rows):
            em.cell(14 + i, 1, campaign)
            em.cell(14 + i, 2, message)
            sv.cell(15 + i, 6, clicks)
            sv.cell(15 + i, 7, delivered)
        path = tmpdir() / "prove.xlsx"
        wb.save(path)
        return path

    ROWS = [("T1", "one", 10, 1000), ("T1", "three", 30, 1000), ("T2", "fives", 5, 1000),
            ("T2", "sixsix", 9, 1000)]

    def test_each_scorer_fills_its_own_block_of_the_workbook(self):
        """The scorer under test takes Persado's block, the baselines the next
        ones in order, each renamed after the scorer that filled it, and a
        baseline with no block left goes on a sheet of its own."""
        src = self.template(self.ROWS)
        out = tmpdir() / "run"
        code, err = cli("predict", str(src), "--scorer", standin(), "--account", "Acme",
                        "--baseline", "length", "--baseline", "random",
                        "--baseline", "extra=length", "--out", str(out))
        self.assertEqual(code, 0, err)
        wb = self.openpyxl.load_workbook(scored(out))
        sv = wb["Score vs Response"]
        self.assertEqual([sv.cell(15, c).value for c in range(19, 24)], [3] * 5)      # S..W
        # a deterministic scorer runs once; the workbook skips the blank runs
        self.assertEqual([sv.cell(16, c).value for c in range(31, 36)], [-5] + [None] * 4)
        self.assertTrue(all(isinstance(sv.cell(15, c).value, (int, float))
                            for c in range(43, 48)))                                  # AQ..AU
        self.assertEqual((sv["C14"].value, sv["D14"].value, sv["E14"].value),
                         ("Persado score", "shortest-wins score", "random score"))
        self.assertEqual(sv["D6"].value, "shortest-wins")
        self.assertEqual(sv["AE13"].value, "Table 7 · shortest-wins — 5 runs per message")
        self.assertEqual(sv["AL14"].value, "random's top message")
        self.assertEqual(sv["C15"].value, '=IFERROR(AVERAGE(S15:W15),"")')
        other = list(wb["Other scorers"].iter_rows(values_only=True))
        self.assertEqual(other[0], ("Campaign", "Marketing message", "extra_score"))
        # Read back, the file names its three models as the blocks now do
        again = tmpdir() / "again"
        code, err = cli("predict", str(scored(out)), "--scorer", "workbook", "--account",
                        "Acme", "--out", str(again))
        self.assertEqual(code, 0, err)
        lock = json.loads((again / "lock.json").read_text())
        self.assertEqual(lock["scorers"], ["Persado", "shortest-wins", "random"])

    def test_baseline_default_fills_the_opus_and_astra_blocks(self):
        src = self.template(self.ROWS)
        out = tmpdir() / "run"
        keys = {"ANTHROPIC_API_KEY": "test", "OPENAI_API_KEY": "test"}
        with mock.patch.dict(os.environ, keys), \
                mock.patch("persado_benchmark.scorers.LLMScorer.score",
                           lambda self, exp, run=0: [float(len(v.text)) for v in exp.variants]):
            code, err = cli("predict", str(src), "--scorer", standin(), "--account", "Acme",
                            "--baseline", "default", "--no-cache", "--out", str(out))
        self.assertEqual(code, 0, err)
        lock = json.loads((out / "lock.json").read_text())
        self.assertEqual(lock["scorers"], ["Persado", "Opus 5.5", "Astra 6.2"])
        sv = self.openpyxl.load_workbook(scored(out))["Score vs Response"]
        self.assertEqual([sv.cell(15, c).value for c in (19, 31, 43)], [3, 3, 3])
        self.assertEqual((sv["D14"].value, sv["E14"].value),
                         ("Opus 5.5 score", "Astra 6.2 score"), "no rename for its own block")

    def test_baseline_default_without_keys_says_what_it_needs(self):
        src = self.template(self.ROWS)
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True):
            code, err = cli("predict", str(src), "--scorer", standin(), "--account", "Acme",
                            "--baseline", "default", "--out", str(tmpdir() / "run"))
        self.assertNotEqual(code, 0)
        self.assertIn("--baseline default runs Opus 5.5 (llm:anthropic:claude-opus-5-5)", err)
        self.assertIn("ANTHROPIC_API_KEY", err)

    def test_a_filled_workbook_reads_back_to_the_workbooks_own_numbers(self):
        """Fill the worked example's runs through the scored copy, read it back
        with --scorer workbook: the headline must be the workbook's."""
        with open(ROOT / "src" / "persado_benchmark" / "worked_example.csv", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        runs = {r["Marketing message"]: float(r["Run 1"]) for r in rows}
        scorer = tmpdir() / "worked.py"
        scorer.write_text(f"RUNS = {runs!r}\n"
                          "def Persado(texts, context):\n"
                          "    return [RUNS[t] for t in texts]\n")
        src = self.workbook([(r["Campaign"], r["Marketing message"], int(r["Unique clicks"]),
                              int(r["Delivered"])) for r in rows])
        out = tmpdir() / "run"
        code, err = cli("run", str(src), "--scorer", f"py:{scorer}:Persado", "--account",
                        "Example Bank", "--bootstrap", "0", "--out", str(out))
        self.assertEqual(code, 0, err)
        again = tmpdir() / "again"
        code, err = cli("run", str(scored(out)), "--scorer", "workbook",
                        "--account", "Example Bank", "--bootstrap", "0", "--out", str(again))
        self.assertEqual(code, 0, err)
        s = json.loads((again / "results.json").read_text())["result"]["scorers"]["Persado"]
        self.assertAlmostEqual(s["calls_the_winner"]["value"], 48 / 60, places=9)
        self.assertAlmostEqual(s["rank_correlation"]["value"], 0.6521739130434783, places=9)

    def test_charts_that_cannot_be_carried_over_are_named(self):
        from openpyxl.chart import BarChart, Reference
        wb = self.openpyxl.Workbook()
        ws = wb.active
        ws.append(["campaign", "message"])
        ws.append(["A", "one"])
        ws.append(["A", "three"])
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=1, min_row=1, max_row=3))
        ws.add_chart(chart, "D2")
        src = tmpdir() / "chart.xlsx"
        wb.save(src)
        out = tmpdir() / "run"
        code, err = cli("predict", str(src), "--scorer", standin(), "--account", "Acme",
                        "--out", str(out))
        self.assertEqual(code, 0, err)
        self.assertIn("Not carried over: charts", err)


if __name__ == "__main__":
    unittest.main()
