"""The model-evaluation workbook's headline formulas, transcribed by hand.

Read straight off the formulas in `Score vs response` of
docs/persado_prove_final.xlsx (columns V-AO are the workbook's own working
columns). Nothing here imports the benchmark: it exists so
`test_workbook_parity` can check the harness against an independent reading of
the spreadsheet rather than against itself. That test also checks the eleven
formulas below against the workbook in docs/, so an edit there fails the suite
instead of quietly making this file wrong.

    C5  Calls the winner        = Hit & clear  /  (Hit|Miss) & clear
    C7  Spearman rank corr.     = CORREL(X, Y) over every message
    C8  Ranking stability       = campaigns stable / (stable + unstable)
"""
import math
from collections import OrderedDict

BLANK = None


def _mid_rank_desc(values, v):
    """V/W: COUNTIFS(">"&v) + (COUNTIFS("="&v) + 1) / 2 — rank 1 is the highest."""
    return (sum(1 for x in values if x > v)
            + (sum(1 for x in values if x == v) + 1) / 2)


def _norm_sdist(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def workbook(rows):
    """rows: dicts with campaign, clicks, impressions, runs (list of scores).

    Returns the three headline numbers and the per-campaign columns H..N.
    """
    for r in rows:
        runs = [x for x in r["runs"] if x is not None]
        r["C"] = sum(runs) / len(runs) if runs else BLANK           # C: AVERAGE(P:T)
        d, e = r.get("clicks"), r.get("impressions")                 # F: D/E, guarded
        r["F"] = d / e if (d is not None and e is not None and e > 0 and d <= e) else BLANK

    camps = OrderedDict()
    for r in rows:
        camps.setdefault(r["campaign"], []).append(r)

    per_campaign, xy = [], []
    for name, group in camps.items():
        scores = [r["C"] for r in group if r["C"] is not None]
        rates = [r["F"] for r in group if r["F"] is not None]

        for r in group:                                              # V, W
            r["V"] = _mid_rank_desc(scores, r["C"]) if r["C"] is not None else BLANK
            r["W"] = _mid_rank_desc(rates, r["F"]) if r["F"] is not None else BLANK

        # AJ..AN: two-proportion z between the best and the runner-up by CTR
        z = BLANK
        if len(rates) >= 2 and sum(1 for x in rates if x == max(rates)) == 1:
            best = max(group, key=lambda r: r["F"] if r["F"] is not None else -1)
            rest = [r for r in group if r["F"] is not None and r["F"] < best["F"]]
            up = max(rest, key=lambda r: r["F"])
            c1, n1, c2, n2 = best["clicks"], best["impressions"], up["clicks"], up["impressions"]
            if n1 and n2:
                p = (c1 + c2) / (n1 + n2)
                if 0 < p < 1:
                    z = (c1 / n1 - c2 / n2) / math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))

        if len(rates) < 2:                                           # M: winner clear?
            clear = "—"
        elif sum(1 for x in rates if x == max(rates)) > 1:
            clear = "No"
        elif z is BLANK:
            clear = "—"
        else:
            clear = "Yes" if 2 * (1 - _norm_sdist(abs(z))) < 0.05 else "No"

        if not scores or not rates:                                  # J: winner called?
            called = "—"
        else:
            top_score = [r for r in group if r["V"] == 1]
            top_rate = [r for r in group if r["W"] == 1]
            called = ("Tie" if not top_score or not top_rate
                      else "Hit" if top_score[0] is top_rate[0] else "Miss")

        runs_present = max((len(r["runs"]) for r in group), default=0)
        if runs_present < 2:                                         # L: ranking stable?
            stable = "—"
        else:
            moved = False
            for i in range(runs_present):
                col = [r["runs"][i] for r in group if len(r["runs"]) > i]
                if len(col) != len(group):
                    continue
                if i == 0:
                    first = [_mid_rank_desc(col, v) for v in col]
                else:
                    moved = moved or [_mid_rank_desc(col, v) for v in col] != first
            stable = "No" if moved else "Yes"

        # AO: a two-message campaign without a clear winner carries no ordering
        excluded = len(rates) == 2 and clear != "Yes"
        if not excluded:
            for r in group:
                if r["V"] is not None and r["W"] is not None:
                    xy.append((r["V"] - (len(scores) + 1) / 2,
                               r["W"] - (len(rates) + 1) / 2))
        per_campaign.append({"campaign": name, "called": called, "clear": clear,
                             "stable": stable, "z": z})

    judged = [c for c in per_campaign if c["clear"] == "Yes" and c["called"] in ("Hit", "Miss")]
    hits = [c for c in judged if c["called"] == "Hit"]
    stable = [c for c in per_campaign if c["stable"] in ("Yes", "No")]

    def correl(pairs):
        if len(pairs) < 2:
            return None
        xs, ys = zip(*pairs)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        if vx == 0 or vy == 0:
            return None
        return sum((x - mx) * (y - my) for x, y in pairs) / math.sqrt(vx * vy)

    return {
        "calls_the_winner": len(hits) / len(judged) if judged else None,
        "rank_correlation": correl(xy),
        "stability": (sum(c["stable"] == "Yes" for c in stable) / len(stable)
                      if stable else None),
        "judged": len(judged),
        "campaigns": per_campaign,
    }
