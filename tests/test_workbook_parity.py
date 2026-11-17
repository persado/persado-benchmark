"""Parity: the headline metrics must equal the model-evaluation workbook's.

`workbook_oracle` is an independent transcription of the spreadsheet formulas.
These tests compare it with `metrics` on the workbook's own worked example and
then on random data built to hit the awkward cases — ties in the scores, ties
in the results, two-message tests, tests nobody can judge.
"""
import csv
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from persado_benchmark import metrics
from workbook_oracle import workbook

ROOT = Path(__file__).resolve().parents[1]


def harness(tests):
    """The three headline numbers, computed the way a run computes them."""
    recs = [metrics.score_experiment(rates=[r["clicks"] / r["impressions"] for r in t],
                                     runs=[[r["runs"][i] for r in t]
                                           for i in range(len(t[0]["runs"]))],
                                     counts=[(r["clicks"], r["impressions"]) for r in t])
            for t in tests]
    agg = metrics.aggregate(recs)
    return ({k: agg[k] for k in ("calls_the_winner", "rank_correlation", "stability")},
            sum(r["judged"] for r in recs))


def flatten(tests):
    return [dict(r, campaign=f"t{i}") for i, t in enumerate(tests) for r in t]


# The eleven cells of `Score vs response` that workbook_oracle.py transcribes,
# exactly as they stand in docs/persado_prove_final.xlsx. If the workbook is
# edited, the test below fails and names the cell — read it, then update the
# oracle, which is what the harness is actually held to.
WORKBOOK = ROOT / "docs" / "persado_prove_final.xlsx"
FORMULAS = {
    'C5': 'IFERROR(COUNTIFS($J$14:$J$313,"Hit",$M$14:$M$313,"Yes")/(COUNTIFS($J$14:$J$313,"Hit",$M$14:$M$313,"Yes")+COUNTIFS($J$14:$J$313,"Miss",$M$14:$M$313,"Yes")),"Fill clicks + impressions")',
    'C7': 'IFERROR(CORREL($X$14:$X$1213,$Y$14:$Y$1213),"Fill clicks + impressions")',
    'C8': 'IFERROR(COUNTIF($L$14:$L$313,"Yes")/(COUNTIF($L$14:$L$313,"Yes")+COUNTIF($L$14:$L$313,"No")),"Score 2+ runs")',
    'V14': 'IF(ISNUMBER($C14),COUNTIFS($A$14:$A$1213,$A14,$C$14:$C$1213,">"&$C14)+(COUNTIFS($A$14:$A$1213,$A14,$C$14:$C$1213,"="&$C14)+1)/2,"")',
    'X14': 'IF(OR(NOT(ISNUMBER($V14)),$AO14=1),"",$V14-(COUNTIFS($A$14:$A$1213,$A14,$C$14:$C$1213,">=0")+1)/2)',
    'AH14': 'IF(COUNT($AC14:$AG14)<2,"",IF(MAX($AC14:$AG14)=MIN($AC14:$AG14),0,1))',
    'AN14': 'IF(OR(NOT(ISNUMBER($AJ14)),NOT(ISNUMBER($AL14)),$AK14=0,$AM14=0),"",IF(OR((($AJ14+$AL14)/($AK14+$AM14))<=0,(($AJ14+$AL14)/($AK14+$AM14))>=1),"",($AJ14/$AK14-$AL14/$AM14)/SQRT((($AJ14+$AL14)/($AK14+$AM14))*(1-(($AJ14+$AL14)/($AK14+$AM14)))*(1/$AK14+1/$AM14))))',
    'AO14': 'IF($A14="","",IF(AND(COUNTIFS($A$14:$A$1213,$A14,$F$14:$F$1213,">=0")=2,IFERROR(INDEX($M$14:$M$313,MATCH($A14,$H$14:$H$313,0)),"Yes")<>"Yes"),1,0))',
    'J14': 'IF($H14="","",IF(OR(COUNTIFS($A$14:$A$1213,$H14,$C$14:$C$1213,">=0")=0,COUNTIFS($A$14:$A$1213,$H14,$F$14:$F$1213,">=0")=0),"—",IF(OR(ISERROR(MATCH($H14&"|1",$Z$14:$Z$1213,0)),ISERROR(MATCH($H14&"|1",$AA$14:$AA$1213,0))),"Tie",IF(MATCH($H14&"|1",$Z$14:$Z$1213,0)=MATCH($H14&"|1",$AA$14:$AA$1213,0),"Hit","Miss"))))',
    'L14': 'IF($H14="","",IF((--(COUNTIFS($A$14:$A$1213,$H14,$P$14:$P$1213,">=0")>0)+--(COUNTIFS($A$14:$A$1213,$H14,$Q$14:$Q$1213,">=0")>0)+--(COUNTIFS($A$14:$A$1213,$H14,$R$14:$R$1213,">=0")>0)+--(COUNTIFS($A$14:$A$1213,$H14,$S$14:$S$1213,">=0")>0)+--(COUNTIFS($A$14:$A$1213,$H14,$T$14:$T$1213,">=0")>0))<2,"—",IF(SUMIFS($AH$14:$AH$1213,$A$14:$A$1213,$H14)=0,"Yes","No")))',
    'M14': 'IF($H14="","",IF(COUNTIFS($A$14:$A$1213,$H14,$F$14:$F$1213,">=0")<2,"—",IF(COUNTIFS($A$14:$A$1213,$H14,$F$14:$F$1213,_xlfn.MAXIFS($F$14:$F$1213,$A$14:$A$1213,$H14))>1,"No",IF(NOT(ISNUMBER($AN14)),"—",IF((2*(1-NORMSDIST(ABS($AN14))))<0.05,"Yes","No")))))',
}


def sheet_formulas(path, sheet="xl/worksheets/sheet2.xml"):
    import html as _html
    import re
    import zipfile
    xml = zipfile.ZipFile(path).read(sheet).decode()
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


class WorkedExample(unittest.TestCase):
    def rows(self):
        out = []
        with open(ROOT / "examples" / "worked_example.csv") as f:
            for r in csv.DictReader(f):
                out.append({"campaign": r["Campaign"],
                            "clicks": float(r["Unique clicks"]),
                            "impressions": float(r["Delivered"]),
                            "runs": [float(r[f"Run {i}"]) for i in range(1, 6)]})
        return out

    def test_the_workbook_numbers_are_reproduced(self):
        got = workbook(self.rows())
        self.assertAlmostEqual(got["calls_the_winner"], 2 / 3, places=12)
        self.assertAlmostEqual(got["rank_correlation"], 0.612056372482123, places=9)
        self.assertEqual(got["stability"], 1.0)
        self.assertEqual(got["judged"], 3)

    def test_harness_agrees_with_the_workbook(self):
        rows = self.rows()
        tests, order = {}, []
        for r in rows:
            if r["campaign"] not in tests:
                order.append(r["campaign"])
            tests.setdefault(r["campaign"], []).append(r)
        head, judged = harness([tests[c] for c in order])
        book = workbook(rows)
        for key in head:
            self.assertAlmostEqual(head[key], book[key], places=12, msg=key)
        self.assertEqual(judged, book["judged"])


class Fuzz(unittest.TestCase):
    """Random tests, weighted towards the cases the rules exist for."""

    def dataset(self, rng):
        tests = []
        for _ in range(rng.randint(1, 12)):
            n = rng.choice([2, 2, 3, 3, 4, 5, 8])
            impressions = rng.choice([800, 5000, 40000])
            rows = []
            for _ in range(n):
                clicks = rng.randint(0, impressions // 10)
                score = float(rng.choice([10, 20, 20, 30, 40, 50]))  # ties on purpose
                runs = [score] * 3
                if rng.random() < 0.15:                              # an unstable message
                    runs[rng.randrange(3)] = score + rng.choice([-5, 5])
                rows.append({"clicks": float(clicks), "impressions": float(impressions),
                             "runs": runs})
            if rng.random() < 0.2 and n >= 2:                        # a tie in the results
                rows[1]["clicks"] = rows[0]["clicks"]
            tests.append(rows)
        return tests

    def test_headline_metrics_match_on_random_data(self):
        checked = 0
        for seed in range(400):
            rng = random.Random(seed)
            tests = self.dataset(rng)
            head, judged = harness(tests)
            book = workbook(flatten(tests))
            for key in head:
                a, b = head[key], book[key]
                if a is None or b is None:
                    self.assertEqual(a, b, f"seed {seed}: {key} {a} vs {b}")
                else:
                    self.assertAlmostEqual(a, b, places=12, msg=f"seed {seed}: {key}")
            self.assertEqual(judged, book["judged"], f"seed {seed}: judged")
            checked += 1
        self.assertEqual(checked, 400)


if __name__ == "__main__":
    unittest.main()
