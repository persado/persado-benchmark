"""Parity: the headline metrics must equal the model-evaluation workbook's.

`workbook_oracle` is an independent transcription of the spreadsheet formulas.
These tests compare it with `metrics` on the workbook's own worked example —
all three models, and the values Excel itself computed — and then on random
data built to hit the awkward cases: ties in the scores, ties in the results,
two-message tests, tests nobody can judge, and scores left blank.

The headline is the workbook's five rows: calls the winner, the same on tests
whose score gap is over 20 and over 35 points, disagreed with itself on the
winner, and same message, different score. The rank correlation and the old
ranking stability left the headline when the workbook dropped them; the rank
correlation is still reported as a detail metric, which is ours to define, so
it is no longer held to the oracle.
"""
import csv
import random
import re
import sys
import unittest
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from persado_benchmark import metrics
from workbook_oracle import workbook

ROOT = Path(__file__).resolve().parents[1]


HEADLINE = ("calls_the_winner", "gap_over_20", "gap_over_35", "gap_20_or_less",
            "gap_21_to_35", "disagreed", "same_message_different_score")


def harness(tests):
    """The headline numbers and their counts, computed the way a run computes them."""
    recs = [metrics.score_experiment(rates=[r["clicks"] / r["impressions"] for r in t],
                                     runs=[[r["runs"][i] for r in t]
                                           for i in range(len(t[0]["runs"]))],
                                     counts=[(r["clicks"], r["impressions"]) for r in t])
            for t in tests]
    s = metrics.summarize(recs, n_boot=0)
    head = {k: s[k]["value"] for k in HEADLINE}
    head.update(judged=s["judged"], disagreed_count=s["disagreed_count"],
                disagreed_of=s["disagreed_of"], rescored_messages=s["rescored_messages"],
                bands={k: (s["n_" + k], s["hits_" + k]) for k in
                       ("gap_20_or_less", "gap_21_to_35", "gap_over_35", "gap_over_20")})
    return head


def assert_same(case, head, book, msg=""):
    for key in HEADLINE:
        a, b = head[key], book[key]
        if a is None or b is None:
            case.assertEqual(a, b, f"{msg}{key}: {a} vs {b}")
        else:
            case.assertAlmostEqual(a, b, places=12, msg=f"{msg}{key}")
    for key in ("judged", "disagreed_count", "disagreed_of", "rescored_messages"):
        case.assertEqual(head[key], book[key], f"{msg}{key}")
    for key, (n, credit) in head["bands"].items():
        case.assertEqual(n, book["bands"][key][0], f"{msg}{key} count")
        case.assertAlmostEqual(credit, book["bands"][key][1], places=9, msg=f"{msg}{key}")


def flatten(tests):
    return [dict(r, campaign=f"t{i}") for i, t in enumerate(tests) for r in t]


WORKBOOK = ROOT / "docs" / "persado_prove_final.xlsx"

# The cells of `Score vs Response` the oracle transcribes, exactly as they
# stand in docs/persado_prove_final.xlsx. If the workbook is edited, the test
# below fails and names the cell — read it, then update the oracle, which is
# what the harness is actually held to.
FORMULAS = {
    'C7': '''IFERROR(IF('_work Persado'!$AC$6<5,"Too few to report",'_work Persado'!$AD$6/'_work Persado'!$AC$6),"Fill clicks + impressions")''',
    'C8': '''IFERROR(IF('_work Persado'!$AC$5<5,"Too few to report",'_work Persado'!$AD$5/'_work Persado'!$AC$5),"Fill clicks + impressions")''',
    'C9': '''IFERROR(IF('_work Persado'!$AC$4<5,"Too few to report",'_work Persado'!$AD$4/'_work Persado'!$AC$4),"Fill clicks + impressions")''',
    'C10': '''IFERROR(TEXT(COUNTIF('_work Persado'!$R$15:$R$1214,">0")/COUNTIF('_work Persado'!$R$15:$R$1214,">=0"),"0.0%")&"  ("&COUNTIF('_work Persado'!$R$15:$R$1214,">0")&")","")''',
    'C11': '''IFERROR(1-SUM('_work Persado'!$Z$15:$Z$1214)/COUNT('_work Persado'!$Z$15:$Z$1214),"")''',
    'D7': '''IFERROR(IF('_work Opus'!$AC$6<5,"Too few to report",'_work Opus'!$AD$6/'_work Opus'!$AC$6),"Fill clicks + impressions")''',
    'E7': '''IFERROR(IF('_work Astra'!$AC$6<5,"Too few to report",'_work Astra'!$AD$6/'_work Astra'!$AC$6),"Fill clicks + impressions")''',
    'D15': '''IFERROR(AVERAGE(AE15:AI15),"")''',
    'H15': '''IF(AND(ISNUMBER($F15),ISNUMBER($G15),$G15>0,$F15<=$G15),$F15/$G15,"")''',
    'L15': '''IF($J15="","",IF(COUNTIFS($A$15:$A$1214,$J15,$H$15:$H$1214,">=0")<2,"—",IF(ISNA(MATCH($J15&"|1",$BB$15:$BB$1214,0)),"No",IF(NOT(ISNUMBER($BH15)),"—",IF((2*(1-NORMSDIST(ABS($BH15))))<0.05,"Yes","No")))))''',
    'M15': '''IF(NOT(ISNUMBER($BH15)),"",IF((2*(1-NORMSDIST(ABS($BH15))))<0.001,"<0.001",TEXT(2*(1-NORMSDIST(ABS($BH15))),"0.000")))''',
    'O15': '''IF($J15="","",IF(OR(ISERROR(MATCH($J15&"|1",'_work Persado'!$B$15:$B$1214,0)),ISERROR(MATCH($J15&"|1",$BB$15:$BB$1214,0))),"Tie",IF(MATCH($J15&"|1",'_work Persado'!$B$15:$B$1214,0)=MATCH($J15&"|1",$BB$15:$BB$1214,0),"Hit","Miss")))''',
    'Q15': '''IF($L15<>"Yes","",'_work Persado'!$S15)''',
    'Y15': '''IF($J15="","",$J15)''',
    'AC15': '''IF($L15<>"Yes","",'_work Opus'!$S15)''',
    'BA15': '''IF(ISNUMBER($H15),COUNTIFS($A$15:$A$1214,$A15,$H$15:$H$1214,">"&$H15)+(COUNTIFS($A$15:$A$1214,$A15,$H$15:$H$1214,"="&$H15)+1)/2,"")''',
    'BB15': '''IF(ISNUMBER($BA15),$A15&"|"&$BA15,"")''',
    'BC15': '''IF($A15="","",IF(COUNTIF($A$15:$A15,$A15)=1,COUNTIF($BC$14:BC14,">0")+1,""))''',
    'BH15': '''IF(OR(NOT(ISNUMBER($BE15)),NOT(ISNUMBER($BG15)),$BF15=0,$BI15=0),"",IF(OR((($BE15+$BG15)/($BF15+$BI15))<=0,(($BE15+$BG15)/($BF15+$BI15))>=1),"",($BE15/$BF15-$BG15/$BI15)/SQRT((($BE15+$BG15)/($BF15+$BI15))*(1-(($BE15+$BG15)/($BF15+$BI15)))*(1/$BF15+1/$BI15))))''',
    'BJ15': '''IF($J15="","",IF(AND(COUNTIFS($A$15:$A$1214,$J15,$H$15:$H$1214,">=0")>=2,ISNA(MATCH($J15&"|1",$BB$15:$BB$1214,0))),1,0))''',
}

# Persado's own working sheet. One of three, one per model: what belongs to a
# scorer lives there, what belongs to the results stays on the main sheet and
# is computed once for all three.
WORK_FORMULAS = {
    'A15': '''IF(ISNUMBER('Score vs Response'!$C15),COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$A15,'Score vs Response'!$C$15:$C$1214,">"&'Score vs Response'!$C15)+(COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$A15,'Score vs Response'!$C$15:$C$1214,"="&'Score vs Response'!$C15)+1)/2,"")''',
    'B15': '''IF(ISNUMBER($A15),'Score vs Response'!$A15&"|"&$A15,"")''',
    'C15': '''IF(ISNUMBER('Score vs Response'!$S15),'Score vs Response'!$A15&"|"&COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$A15,'Score vs Response'!$S$15:$S$1214,">"&'Score vs Response'!$S15),"")''',
    'H15': '''IF('Score vs Response'!$J15="","",IF(COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$J15,'Score vs Response'!$C$15:$C$1214,">=0")<2,"",IF(ISNA(MATCH('Score vs Response'!$J15&"|1",$B$15:$B$1214,0)),0,IFERROR(INDEX('Score vs Response'!$C$15:$C$1214,MATCH('Score vs Response'!$J15&"|1",$B$15:$B$1214,0))-INDEX('Score vs Response'!$C$15:$C$1214,MATCH('Score vs Response'!$J15&"|2nd",$I$15:$I$1214,0)),""))))''',
    'I15': '''IF(AND(ISNUMBER('Score vs Response'!$C15),COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$A15,'Score vs Response'!$C$15:$C$1214,">"&'Score vs Response'!$C15)=1),'Score vs Response'!$A15&"|2nd","")''',
    'J15': '''IF(ISNUMBER($S15),1,0)''',
    'K15': '''IF(OR('Score vs Response'!$L15<>"Yes",COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$J15,'Score vs Response'!$S$15:$S$1214,">=0")<COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$J15,'Score vs Response'!$C$15:$C$1214,">=0")),"",IFERROR(IF(INDEX($C$15:$C$1214,MATCH('Score vs Response'!$J15&"|1",'Score vs Response'!$BB$15:$BB$1214,0))='Score vs Response'!$J15&"|0",1/COUNTIF($C$15:$C$1214,'Score vs Response'!$J15&"|0"),0),""))''',
    'R15': '''IF(OR('Score vs Response'!$J15="",COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$J15,'Score vs Response'!$C$15:$C$1214,">=0")<2,(5-COUNTIF($U15:$Y15,"<0"))<2),"",(5-COUNTIF($U15:$Y15,"<0"))-MAX(COUNTIF($U15:$Y15,$U15),COUNTIF($U15:$Y15,$V15),COUNTIF($U15:$Y15,$W15),COUNTIF($U15:$Y15,$X15),COUNTIF($U15:$Y15,$Y15)))''',
    'S15': '''IF(OR('Score vs Response'!$L15<>"Yes",COUNTIFS('Score vs Response'!$A$15:$A$1214,'Score vs Response'!$J15,'Score vs Response'!$C$15:$C$1214,">=0")<2),"",IFERROR(AVERAGE($K15:$O15),""))''',
}


def sheet_path(path, name):
    """Resolve a sheet by name. File order is not display order, and this
    workbook has nine sheets, so sheet2.xml guarantees nothing. A target may be
    absolute inside the package, relative to xl/, or reach out with ../, and
    which one you get depends on what last wrote the file."""
    import html as _html
    import posixpath
    import re
    import zipfile
    attr = re.compile(r'(\w+(?::\w+)?)="([^"]*)"')
    z = zipfile.ZipFile(path)
    rid = {}
    for m in re.finditer(r"<Relationship\b[^>]*>",
                         z.read("xl/_rels/workbook.xml.rels").decode()):
        a = dict(attr.findall(m.group(0)))
        if "Id" in a and "Target" in a:
            t = a["Target"].replace("\\", "/")
            rid[a["Id"]] = (t.lstrip("/") if t.startswith("/")
                            else posixpath.normpath("xl/" + t))
    for m in re.finditer(r"<sheet\b[^>]*>", z.read("xl/workbook.xml").decode()):
        a = dict(attr.findall(m.group(0)))
        if _html.unescape(a.get("name", "")) == name:
            return rid[a["r:id"]]
    raise AssertionError(f"no sheet named {name!r}")


def sheet_formulas(path, sheet="Score vs Response"):
    import html as _html
    import re
    import zipfile
    xml = zipfile.ZipFile(path).read(sheet_path(path, sheet)).decode()
    out = {}
    for m in re.finditer(r'<c r="([A-Z]+\d+)"[^>]*>(?:<f[^>]*>(.*?)</f>)?', xml):
        if m.group(2):
            out.setdefault(m.group(1), _html.unescape(m.group(2)))
    return out


class WorkbookUnchanged(unittest.TestCase):
    """The oracle is a transcription. Transcriptions go stale silently."""

    def test_the_formulas_the_oracle_transcribes_are_still_the_workbook_s(self):
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        live = sheet_formulas(WORKBOOK)
        for cell, expected in FORMULAS.items():
            with self.subTest(cell):
                self.assertEqual(live.get(cell), expected,
                                 f"{cell} has changed in the workbook. Re-read it and "
                                 f"update tests/workbook_oracle.py, then this fixture.")

    def test_each_model_s_working_sheet_is_still_the_workbook_s(self):
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        live = sheet_formulas(WORKBOOK, "_work Persado")
        for cell, expected in WORK_FORMULAS.items():
            with self.subTest(cell):
                self.assertEqual(live.get(cell), expected,
                                 f"{cell} has changed on the working sheet.")

    def test_the_three_models_are_marked_on_the_same_campaigns(self):
        """Admission belongs to the results, so it is computed once on the main
        sheet and every model reads it. A model must not be able to decide
        which campaigns it is marked on."""
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        for sheet in ("_work Persado", "_work Opus", "_work Astra"):
            live = sheet_formulas(WORKBOOK, sheet)
            with self.subTest(sheet):
                self.assertIn("'Score vs Response'!$L15", live["S15"],
                              "credit must be gated on the shared clear-winner column")
                self.assertNotIn("COUNTIFS($D", live.get("S15", ""),
                                 "a model must not compute its own admission")

    def test_a_run_counts_only_where_it_scored_every_message(self):
        """A run that did not score every message the model scored in a
        campaign compared nothing: its pick is whatever it happened to score.
        It must be skipped in K..O and in U..Y, or it votes on a comparison it
        never made — two of three messages is the same defect as one of two.
        And a model with one run cannot disagree with itself, so R must be
        blank rather than zero."""
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        scored = ('COUNTIFS(\'Score vs Response\'!$A$15:$A$1214,'
                  '\'Score vs Response\'!$J15,\'Score vs Response\'!')
        for sheet, runs, score in (("_work Persado", "$S", "$C"),
                                   ("_work Opus", "$AE", "$D"),
                                   ("_work Astra", "$AQ", "$E")):
            live = sheet_formulas(WORKBOOK, sheet)
            whole = f'<{scored}{score}$15:{score}$1214,">=0")'
            with self.subTest(sheet):
                self.assertIn(whole, live["K15"],
                              "a partly scored run must earn nothing")
                self.assertIn(whole, live["U15"],
                              "and must not count as a pick either")
                self.assertIn('5-COUNTIF($U15:$Y15,"<0")', live["R15"],
                              "disagreement must count the runs that are there")
                self.assertIn('<2),""', live["R15"],
                              "one run cannot disagree with itself")

    def test_every_model_is_scored_by_the_same_formulas(self):
        """Three sheets, one per model, differing only in which score column
        and which run table they read."""
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        shape = {}
        for sheet, score, run in (("_work Persado", "$C", "$S"),
                                  ("_work Opus", "$D", "$AE"),
                                  ("_work Astra", "$E", "$AQ")):
            live = sheet_formulas(WORKBOOK, sheet)
            shape[sheet] = {k: v.replace(score, "<score>").replace(run, "<run1>")
                            for k, v in live.items() if k in ("A15", "S15", "R15")}
            shape[sheet] = {k: v.replace("'Model comparison'", "'<runs>'")
                               .replace("'Score vs Response'", "'<runs>'")
                            for k, v in shape[sheet].items()}
        first = shape["_work Persado"]
        for sheet in ("_work Opus", "_work Astra"):
            for cell in first:
                with self.subTest(sheet=sheet, cell=cell):
                    self.assertEqual(shape[sheet][cell], first[cell],
                                     f"{sheet} is not scored like Persado")

    def test_table_3_has_a_row_for_every_message_row(self):
        """Table 3 used to stop at 300 campaigns while Table 2 held 1,200
        messages. Past the 300th a campaign had no row at all — not scored,
        not judged, not in any denominator, and nothing said so."""
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        live = sheet_formulas(WORKBOOK)
        self.assertIn("J1213", live, "Table 3 no longer reaches row 1213")
        stale = sorted(c for c, f in live.items() if re.search(r"\$[A-Z]{1,2}\$313\b", f))
        self.assertEqual(stale, [], f"these still count to row 313 only: {stale}")

    def test_the_rank_correlation_is_gone_from_the_workbook(self):
        if not WORKBOOK.exists():
            self.skipTest(f"{WORKBOOK.name} is not in docs/")
        live = sheet_formulas(WORKBOOK)
        self.assertNotIn("MAXIFS", "".join(live.values()),
                         "MAXIFS is back in the workbook. It needs Excel 2019+ and "
                         "fails silently on anything older.")
        self.assertNotIn("CORREL", "".join(live.values()),
                         "the workbook is computing a correlation again — if that is "
                         "deliberate, pin the cell here and say what it is for.")


MODELS = {"Persado": "Run {}", "Opus 5.5": "Opus 5.5 Run {}", "Astra 6.2": "Astra 6.2 Run {}"}

# What Excel computed for the Worked Example sheet, recalculated in Excel
# itself on 2026-12-22: calls the winner (credit, judged), the over-20 and
# over-35 bands (judged, credit), disagreed (count, of), and same message,
# different score (moved, of). Not the oracle's reading: the spreadsheet's own.
EXCEL = {
    "Persado": {"all": (60, 48), "over_20": (23, 21), "over_35": (17, 16),
                "disagreed": (0, 70), "same": (0, 143)},
    "Opus 5.5": {"all": (60, 34.6), "over_20": (1, 0), "over_35": (0, 0),
                 "disagreed": (10, 70), "same": (103, 143)},
    "Astra 6.2": {"all": (60, 30.1), "over_20": (2, 2), "over_35": (0, 0),
                  "disagreed": (9, 70), "same": (141, 143)},
}


def worked_example(model="Persado"):
    out = []
    with open(ROOT / "src" / "persado_benchmark" / "worked_example.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.append({"campaign": r["Campaign"], "message": r["Marketing message"],
                        "clicks": float(r["Unique clicks"]),
                        "impressions": float(r["Delivered"]),
                        "runs": [float(r[MODELS[model].format(i)])
                                 if r[MODELS[model].format(i)] != "" else None
                                 for i in range(1, 6)]})
    return out


def by_campaign(rows):
    tests = OrderedDict()
    for r in rows:
        tests.setdefault(r["campaign"], []).append(r)
    return list(tests.values())


class WorkedExample(unittest.TestCase):
    def test_the_oracle_reproduces_what_excel_computed(self):
        for model, want in EXCEL.items():
            got = workbook(worked_example(model))
            with self.subTest(model):
                self.assertEqual(got["judged"], want["all"][0])
                self.assertAlmostEqual(got["bands"]["all"][1], want["all"][1], places=9)
                self.assertEqual(got["bands"]["gap_over_20"][0], want["over_20"][0])
                self.assertAlmostEqual(got["bands"]["gap_over_20"][1], want["over_20"][1])
                self.assertEqual(got["bands"]["gap_over_35"][0], want["over_35"][0])
                self.assertAlmostEqual(got["bands"]["gap_over_35"][1], want["over_35"][1])
                self.assertEqual((got["disagreed_count"], got["disagreed_of"]),
                                 want["disagreed"])
                self.assertAlmostEqual(got["same_message_different_score"],
                                       want["same"][0] / want["same"][1], places=12)

    def test_harness_agrees_with_the_workbook(self):
        for model in MODELS:
            rows = worked_example(model)
            with self.subTest(model):
                assert_same(self, harness(by_campaign(rows)), workbook(rows), f"{model}: ")


class MissingScores(unittest.TestCase):
    """The cases the workbook's missing-score rules exist for, each one
    blanked in a copy of the Worked Example and recalculated in Excel."""

    def blank(self, model, test):
        rows = worked_example(model)
        for r in rows:
            for i in range(5):
                if test(r, i):
                    r["runs"][i] = None
        return rows

    def check(self, rows, credit, judged, disagreed, same):
        book, head = workbook(rows), harness(by_campaign(rows))
        assert_same(self, head, book)
        self.assertEqual(book["judged"], judged)
        self.assertAlmostEqual(book["bands"]["all"][1], credit, places=9)
        self.assertEqual((book["disagreed_count"], book["disagreed_of"]), disagreed)
        if same is None:
            self.assertIsNone(book["same_message_different_score"])
        else:
            self.assertAlmostEqual(book["same_message_different_score"],
                                   same[0] / same[1], places=12)

    def test_a_model_with_one_run_is_not_marked_down(self):
        # Excel: 0.8, both stability rows blank — one run cannot disagree
        self.check(self.blank("Persado", lambda r, i: i > 0), 48, 60, (0, 0), None)

    def test_a_missing_run_is_skipped(self):
        # Excel: 0.577083 (34.625/60), disagreed 8 of 70, 101 of 143 moved
        self.check(self.blank("Opus 5.5", lambda r, i: i == 2), 34.625, 60, (8, 70),
                   (101, 143))

    def test_a_model_that_scored_one_message_is_not_judged_on_that_campaign(self):
        # Excel: 47/59 for Persado alone
        rows = self.blank("Persado", lambda r, i: r["campaign"] == "Switching"
                          and r["message"] != "Last chance to claim your £175 switching offer")
        self.check(rows, 47, 59, (0, 69), (0, 141))

    def test_a_run_that_missed_a_message_does_not_count_for_that_campaign(self):
        # Excel: unchanged at 34.6/60 and 10 disagreed, for two messages and three
        for campaign in ("Switching", "Savings rates"):
            first = next(r["message"] for r in worked_example() if r["campaign"] == campaign)
            rows = self.blank("Opus 5.5", lambda r, i, c=campaign, m=first:
                              r["campaign"] == c and r["message"] == m and i == 1)
            with self.subTest(campaign):
                self.check(rows, 34.6, 60, (10, 70), (103, 143))


class Fuzz(unittest.TestCase):
    """Random tests, weighted towards the cases the rules exist for."""

    def dataset(self, rng):
        tests = []
        for _ in range(rng.randint(1, 12)):
            n = rng.choice([2, 2, 3, 3, 4, 5, 8])
            impressions = rng.choice([800, 5000, 40000])
            n_runs = rng.choice([1, 2, 3, 5, 5])
            rows = []
            for _ in range(n):
                clicks = rng.randint(0, impressions // 10)
                score = float(rng.choice([10, 20, 40, 60, 75, 90]))  # gaps across the bands
                runs = [score] * n_runs
                if rng.random() < 0.25:                              # an unstable message
                    # kept on the workbook's 0-100 scale: it reads a negative
                    # score as a blank (COUNTIFS ">=0"), where the harness reads
                    # any number as a score
                    runs[rng.randrange(n_runs)] = max(0.0, score + rng.choice([-25, -5, 5, 25]))
                if rng.random() < 0.15:                              # a blank score
                    runs[rng.randrange(n_runs)] = None
                if rng.random() < 0.05:                              # never scored
                    runs = [None] * n_runs
                rows.append({"clicks": float(clicks), "impressions": float(impressions),
                             "runs": runs})
            if rng.random() < 0.2 and n >= 2:                        # a tie in the results
                rows[1]["clicks"] = rows[0]["clicks"]
            tests.append(rows)
        return tests

    def test_headline_metrics_match_on_random_data(self):
        checked = 0
        for seed in range(400):
            tests = self.dataset(random.Random(seed))
            assert_same(self, harness(tests), workbook(flatten(tests)), f"seed {seed}: ")
            checked += 1
        self.assertEqual(checked, 400)


if __name__ == "__main__":
    unittest.main()
