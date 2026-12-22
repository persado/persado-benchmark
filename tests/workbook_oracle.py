"""The model-evaluation workbook's headline formulas, transcribed by hand.

Read straight off the formulas in docs/persado_prove_final.xlsx: the main
sheet (`Score vs Response`, with its hidden BA-BJ block) and each model's own
hidden working sheet (`_work Persado`, `_work Opus`, `_work Astra`). Nothing
here imports the benchmark: it exists so `test_workbook_parity` can check the
harness against an independent reading of the spreadsheet rather than against
itself. That test also pins the formulas below against the workbook in docs/,
so an edit there fails the suite instead of quietly making this file wrong.

The headline rows, per model (column C for Persado, D and E for the LLMs):

    C7   Calls the winner                 = AD6 / AC6  (credit / judged campaigns)
    C8   ... score gap over 20 points     = AD5 / AC5
    C9   ... score gap over 35 points     = AD4 / AC4
    C10  Disagreed with itself            = COUNTIF(R, ">0") / COUNTIF(R, ">=0")
    C11  Same message, different score    = 1 - SUM(Z) / COUNT(Z)

C7-C9 read "Too few to report" below 5 judged campaigns; that is presentation,
so this returns the counts and leaves the threshold to the caller.

What belongs to the results (the CTRs, which campaign has a clear winner, the
two-proportion test) is computed once on the main sheet and read by all three
models. What belongs to a model is computed on its own working sheet, and that
is where the rules for missing scores live:

* a model is judged on a campaign only if it scored two or more of its
  messages (S, H);
* a run counts for a campaign only if it scored every message the model
  scored there (K..O, U..Y); a run that scored some of them compared nothing;
* a model needs two counting runs before it can disagree with itself (R), and
  a message needs two scores before it can be scored differently (Z).

A score is "there" when it is a number >= 0, which is how the workbook's
COUNTIFS(...,">=0") reads it: it expects Persado's 0-100 scale.

The rank correlation is not in the workbook. `metrics` keeps it as a detail
metric, which is ours to define, so it is not transcribed here.
"""
import math
from collections import OrderedDict

BLANK = None
RUNS = 5          # the workbook has five run columns per model, and R hard-codes 5


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _there(x):
    """COUNTIFS(..., ">=0"): a number at or above zero."""
    return _num(x) and x >= 0


def _mid_rank_desc(values, v):
    """COUNTIFS(">"&v) + (COUNTIFS("="&v) + 1) / 2 — rank 1 is the highest."""
    return (sum(1 for x in values if x > v)
            + (sum(1 for x in values if x == v) + 1) / 2)


def _norm_sdist(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _clear(group):
    """Main sheet L (winner clear?) and BH (the z behind it)."""
    rates = [r["H"] for r in group if _num(r["H"])]
    z = BLANK
    if len(rates) >= 2 and sum(1 for x in rates if x == max(rates)) == 1:
        best = max((r for r in group if _num(r["H"])), key=lambda r: r["H"])
        up = max((r for r in group if _num(r["H"]) and r["H"] < best["H"]),
                 key=lambda r: r["H"])
        c1, n1, c2, n2 = best["clicks"], best["impressions"], up["clicks"], up["impressions"]
        if n1 and n2:
            p = (c1 + c2) / (n1 + n2)
            if 0 < p < 1:
                z = (c1 / n1 - c2 / n2) / math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if len(rates) < 2:
        return "—"
    if sum(1 for x in rates if x == max(rates)) > 1:
        return "No"
    if z is BLANK:
        return "—"
    return "Yes" if 2 * (1 - _norm_sdist(abs(z))) < 0.05 else "No"


def workbook(rows):
    """rows: dicts with campaign, clicks, impressions and runs — one model's
    five run scores, None where a run left the message unscored.

    Returns the headline numbers, the band table (AC/AD rows 2-6) and the
    per-campaign working columns.
    """
    for r in rows:
        runs = (list(r["runs"]) + [None] * RUNS)[:RUNS]
        r["S:W"] = runs
        present = [x for x in runs if _num(x)]
        r["C"] = sum(present) / len(present) if present else BLANK      # C: AVERAGE(S:W)
        d, e = r.get("clicks"), r.get("impressions")                     # H: F/G, guarded
        r["H"] = d / e if (_num(d) and _num(e) and e > 0 and d <= e) else BLANK

    camps = OrderedDict()
    for r in rows:
        camps.setdefault(r["campaign"], []).append(r)

    per_campaign = []
    for name, group in camps.items():
        clear = _clear(group)
        rates = [r["H"] for r in group if _num(r["H"])]
        means = [r["C"] for r in group if _num(r["C"])]
        for r in group:
            # BA/BB: CTR rank; A/B: mean-score rank; C..G: per run, how many beat it
            r["BA"] = _mid_rank_desc(rates, r["H"]) if _num(r["H"]) else BLANK
            r["A"] = _mid_rank_desc(means, r["C"]) if _num(r["C"]) else BLANK
            r["C:G"] = []
            for j in range(RUNS):
                col = [x["S:W"][j] for x in group if _num(x["S:W"][j])]
                v = r["S:W"][j]
                r["C:G"].append(sum(1 for x in col if x > v) if _num(v) else BLANK)
            # I: the runner-up by mean score (exactly one message above it)
            r["I"] = _num(r["C"]) and sum(1 for x in means if x > r["C"]) == 1

        n_scored = sum(1 for r in group if _there(r["C"]))
        top = [r for r in group if r["A"] == 1]
        second = [r for r in group if r["I"]]
        # H: the score gap, points between the two best-scored messages
        if n_scored < 2:
            gap = BLANK
        elif not top:
            gap = 0                                   # the top is tied
        else:
            gap = top[0]["C"] - second[0]["C"] if second else BLANK

        # A run counts only where it scored every message the model scored
        counts = [sum(1 for r in group if _there(r["S:W"][j])) >= n_scored
                  for j in range(RUNS)]
        winner = next((r for r in group if r["BA"] == 1), None)

        # K..O: each counting run's credit, 1/k when it tied the winner with k-1 others
        credit = []
        for j in range(RUNS):
            if clear != "Yes" or not counts[j] or winner is None:
                credit.append(BLANK)
                continue
            tops = [r for r in group if r["C:G"][j] == 0]
            credit.append(1 / len(tops) if winner["C:G"][j] == 0 else 0)
        # S: what the campaign is worth; J: whether it is judged at all
        got = [c for c in credit if c is not BLANK]
        s = (sum(got) / len(got) if got else BLANK) if clear == "Yes" and n_scored >= 2 else BLANK

        # U..Y: each counting run's pick, the first row it scored highest;
        # a run that does not count gets its own negative number
        picks = []
        for j in range(RUNS):
            first = next((i for i, r in enumerate(group) if r["C:G"][j] == 0), None)
            picks.append(first if counts[j] and first is not None else -(j + 1))
        counting = RUNS - sum(1 for p in picks if p < 0)
        # R: runs that did not pick what most runs picked
        if n_scored < 2 or counting < 2:
            moved = BLANK
        else:
            moved = counting - max(picks.count(p) for p in picks)

        per_campaign.append({"campaign": name, "clear": clear, "gap": gap,
                             "credit": credit, "S": s, "R": moved})

    def band(test):
        hit = [c for c in per_campaign if c["S"] is not BLANK and test(c["gap"])]
        return len(hit), sum(c["S"] for c in hit)

    bands = {                                                       # AC/AD rows 2-6
        "gap_20_or_less": band(lambda g: _num(g) and g <= 20),
        "gap_21_to_35": band(lambda g: _num(g) and 20 < g <= 35),
        "gap_over_35": band(lambda g: _num(g) and g > 35),
        "gap_over_20": band(lambda g: _num(g) and g > 20),
        "all": band(lambda g: True),
    }

    def ratio(key):
        n, credit = bands[key]
        return credit / n if n else None

    r_col = [c["R"] for c in per_campaign if c["R"] is not BLANK]
    z_col = [int(max(r["S:W"][j] for j in range(RUNS) if _num(r["S:W"][j]))
                 == min(r["S:W"][j] for j in range(RUNS) if _num(r["S:W"][j])))
             for r in rows if sum(1 for x in r["S:W"] if _num(x)) >= 2]
    return {
        "calls_the_winner": ratio("all"),
        "gap_over_20": ratio("gap_over_20"),
        "gap_over_35": ratio("gap_over_35"),
        "gap_20_or_less": ratio("gap_20_or_less"),
        "gap_21_to_35": ratio("gap_21_to_35"),
        "disagreed": sum(1 for x in r_col if x > 0) / len(r_col) if r_col else None,
        "disagreed_count": sum(1 for x in r_col if x > 0),
        "disagreed_of": len(r_col),
        "same_message_different_score": 1 - sum(z_col) / len(z_col) if z_col else None,
        "rescored_messages": len(z_col),
        "judged": bands["all"][0],
        "bands": bands,
        "campaigns": per_campaign,
    }
