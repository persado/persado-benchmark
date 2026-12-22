"""Ranking metrics, computed per A/B test and aggregated with bootstrap CIs.

Two families:

* Headline metrics use exactly the rules of Persado's model-evaluation workbook,
  so the numbers here and in the workbook agree: calls the winner, the same
  on tests where the score gap is over 20 and over 35 points, disagreed with
  itself on the winner, and same message, different score.
* Detail metrics are ours: the two lower gap bands, the pooled rank
  correlation, and metrics over every test with nothing filtered out (winner
  accuracy, pairwise accuracy, top-k, lift captured).

The gap bands assume Persado's 0-100 scale, as the workbook does; on another
scale 20 points means something else, and the report says so.
"""
from __future__ import annotations

import math
import random
from typing import Dict, List, Optional, Sequence


def ranks(xs: Sequence[float]) -> List[float]:
    """Average ranks, ascending (ties share the mean rank)."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def pearson(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    if len(a) < 2:
        return None
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    if va == 0 or vb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def spearman(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    return pearson(ranks(a), ranks(b))


def two_proportion_p(s1: float, n1: float, s2: float, n2: float) -> float:
    """Two-sided p-value of a pooled two-proportion z-test."""
    p = (s1 + s2) / (n1 + n2)
    if p <= 0 or p >= 1:
        return 1.0
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    return math.erfc(abs(s1 / n1 - s2 / n2) / se / math.sqrt(2))


def score_experiment(rates: Sequence[float], runs: Sequence[Sequence[Optional[float]]],
                     counts: Optional[Sequence[Optional[tuple]]] = None,
                     k: int = 2, alpha: float = 0.05) -> dict:
    """Compare predicted scores (one list per run) with observed rates for one test.

    A score may be None: a run that left a message unscored, as a workbook
    with blank run cells does. ``runs`` may be empty: a scorer that failed on
    the test. The headline rules below are the workbook's for both.
    """
    n = len(rates)
    runs = [list(r) for r in runs]
    present = [[r[i] for r in runs if r[i] is not None] for i in range(n)]
    scores = [sum(p) / len(p) if p else None for p in present]
    scored = [i for i in range(n) if scores[i] is not None]
    best = max(rates)
    winners = [i for i in range(n) if rates[i] == best]

    # ---- workbook rules -------------------------------------------------------
    # A test has a clear winner when the top rate is not tied and it beats the
    # runner-up in a two-proportion test. Without counts the test cannot be run,
    # so an untied top rate is accepted. Admission depends on the results: a
    # scorer is never excused from a test because it could not separate the
    # messages. It is excused only when it did not score them — fewer than
    # two of the test's messages, or none in a run that counts — because then
    # there is no pick to mark.
    has_counts = bool(counts) and all(c is not None for c in counts)
    p_top_two = None
    if has_counts and len(winners) == 1:
        a, b = sorted(range(n), key=lambda i: -rates[i])[:2]
        p_top_two = two_proportion_p(*counts[a], *counts[b])
    clear = len(winners) == 1 and (p_top_two is None or p_top_two < alpha)
    tied = len(winners) > 1

    # A run counts only where it scored every message the scorer scored: a run
    # that scored two of three messages compared two, and its "pick" is
    # whatever it happened to score.
    counting = [r for r in runs if all(r[i] is not None for i in scored)] \
        if len(scored) >= 2 else []
    judged = clear and bool(counting)

    # Every run is marked on its own pick, because one call is what gets sent.
    # Averaging the runs first and marking the average asks what the ensemble
    # believes; nobody ships an ensemble. A run that ties its own top shares
    # the credit, so a scorer that cannot separate two messages earns the
    # coin-flip it is really making.
    def run_top(run):
        top = max(run[i] for i in scored)
        return [i for i in scored if run[i] == top]

    def run_credit(run):
        chosen = run_top(run)
        return sum(i in winners for i in chosen) / len(chosen)

    # The score gap: points between the two best-scored messages, from the
    # scores averaged over runs, and 0 when the top is tied.
    gap = None
    if len(scored) >= 2:
        ordered = sorted((scores[i] for i in scored), reverse=True)
        gap = 0.0 if ordered[0] == ordered[1] else ordered[0] - ordered[1]

    # Disagreed with itself: some counting run picked another message than the
    # most common pick. A run that ties its top picks the first tied message,
    # as the workbook's MATCH does.
    disagreed = None
    if len(counting) >= 2:
        picks = [run_top(r)[0] for r in counting]
        disagreed = len(counting) - max(picks.count(p) for p in picks) > 0
    rescored = [p for p in present if len(p) >= 2]

    rec = {
        "n": n, "has_counts": has_counts, "p_top_two": p_top_two, "scored": len(scored),
        "judged": judged, "tied": tied, "too_close": not clear and not tied,
        "unscored": clear and not judged,
        "hit": sum(run_credit(r) for r in counting) / len(counting) if judged else None,
        "hit_chance": 1 / n if judged else None,
        "gap": gap, "disagreed": disagreed,
        "rescored": len(rescored), "moved": sum(max(p) != min(p) for p in rescored),
        "low": min((x for p in present for x in p), default=None),
        "high": max((x for p in present for x in p), default=None),
    }

    # ---- detail metrics: every test, nothing filtered ---------------------------
    # They need a score for every message. A test the scorer left partly
    # unscored has no ordering to compare, so it is left out of them.
    if len(scored) < n:
        rec.update({k_: None for k_ in ("xy", "top1", "chance_top1", "pick_rate", "avg_rate",
                                        "best_rate", "pairwise", "topk", "chance_topk")})
        return rec
    top = max(scores)
    picks = [i for i in range(n) if scores[i] == top]
    # Pooled rank correlation: ranks centred within the test, pooled across tests.
    # A two-message test without a clear winner carries no ordering and is left out.
    if n == 2 and not clear:
        rec["xy"] = None
    else:
        mid = (n + 1) / 2
        rec["xy"] = ([r - mid for r in ranks(scores)], [r - mid for r in ranks(rates)])
    # Ties never get free credit: a scorer that ties its top picks earns the
    # fraction of them that actually won, so a constant scorer lands on chance.
    rec.update({
        "top1": sum(i in winners for i in picks) / len(picks),
        "chance_top1": len(winners) / n,
        "pick_rate": sum(rates[i] for i in picks) / len(picks),
        "avg_rate": sum(rates) / n,
        "best_rate": best,
    })
    agree, pairs = 0.0, 0
    for i in range(n):
        for j in range(i + 1, n):
            if rates[i] == rates[j]:
                continue
            pairs += 1
            d = (scores[i] - scores[j]) * (rates[i] - rates[j])
            agree += 1.0 if d > 0 else 0.5 if d == 0 else 0.0
    rec["pairwise"] = agree / pairs if pairs else None
    if n > k:
        desc = ranks([-s for s in scores])
        rec["topk"] = 1.0 if min(desc[i] for i in winners) <= k else 0.0
        rec["chance_topk"] = 1 - math.comb(n - len(winners), k) / math.comb(n, k)
    else:
        rec["topk"] = rec["chance_topk"] = None
    return rec


#: The workbook's score-gap bands: (key, label, test on the gap).
GAP_BANDS = [
    ("gap_over_20", "score gap over 20 points", lambda g: g > 20),
    ("gap_over_35", "score gap over 35 points", lambda g: g > 35),
    ("gap_20_or_less", "score gap of 20 points or less", lambda g: g <= 20),
    ("gap_21_to_35", "score gap of 21 to 35 points", lambda g: 20 < g <= 35),
]
#: Below this many judged tests the workbook prints "Too few to report".
TOO_FEW = 5


HEADLINE = ["calls_the_winner", "gap_over_20", "gap_over_35", "disagreed",
            "same_message_different_score"]
DETAIL = ["gap_20_or_less", "gap_21_to_35", "rank_correlation", "winner_accuracy",
          "pairwise_accuracy", "topk_accuracy", "lift_captured", "lift_vs_average"]
METRICS = HEADLINE + DETAIL


def _mean(recs, key):
    vals = [r[key] for r in recs if r.get(key) is not None]
    return sum(vals) / len(vals) if vals else None


def _band(recs, test):
    return [r for r in recs if r["judged"] and test(r["gap"])]


def aggregate(recs: List[dict]) -> Dict[str, Optional[float]]:
    if not recs:
        return {m: None for m in METRICS}
    xs = [x for r in recs if r["xy"] for x in r["xy"][0]]
    ys = [y for r in recs if r["xy"] for y in r["xy"][1]]
    full = [r for r in recs if r["pick_rate"] is not None]
    pick = sum(r["pick_rate"] for r in full)
    avg = sum(r["avg_rate"] for r in full)
    best = sum(r["best_rate"] for r in full)
    rescored = sum(r["rescored"] for r in recs)
    out = {
        "calls_the_winner": _mean(recs, "hit"),
        # the share of tests whose counting runs did not all pick alike, and the
        # share of messages not scored identically by every run that scored them
        "disagreed": _mean([{"d": float(r["disagreed"])} for r in recs
                            if r["disagreed"] is not None], "d"),
        "same_message_different_score": (sum(r["moved"] for r in recs) / rescored
                                         if rescored else None),
        "rank_correlation": pearson(xs, ys),
        "winner_accuracy": _mean(recs, "top1"),
        "pairwise_accuracy": _mean(recs, "pairwise"),
        "topk_accuracy": _mean(recs, "topk"),
        # share of the gap between "pick at random" and "always pick the winner"
        "lift_captured": (pick - avg) / (best - avg) if full and best > avg else None,
        # response rate of the predicted pick vs. the average message
        "lift_vs_average": pick / avg - 1 if full and avg > 0 else None,
    }
    for key, _, test in GAP_BANDS:
        out[key] = _mean(_band(recs, test), "hit")
    return {m: out[m] for m in METRICS}


def chance(recs: List[dict]) -> Dict[str, Optional[float]]:
    """What guessing is expected to score on these exact tests."""
    out = {m: None for m in METRICS}
    out.update({
        "calls_the_winner": _mean(recs, "hit_chance"),
        "rank_correlation": 0.0,
        "winner_accuracy": _mean(recs, "chance_top1"),
        "pairwise_accuracy": 0.5 if _mean(recs, "pairwise") is not None else None,
        "topk_accuracy": _mean(recs, "chance_topk"),
        "lift_captured": 0.0,
        "lift_vs_average": 0.0,
    })
    return out


def p_vs_guessing(recs: List[dict]) -> Optional[float]:
    """Exact chance of guessing at least this many winners on the judged tests."""
    probs = [r["hit_chance"] for r in recs if r["judged"]]
    hits = int(sum(r["hit"] for r in recs if r["judged"]))
    if not probs:
        return None
    dist = [1.0]  # dist[h] = P(h hits so far)
    for p in probs:
        dist = [(dist[h] if h < len(dist) else 0) * (1 - p) + (dist[h - 1] if h else 0) * p
                for h in range(len(dist) + 1)]
    return min(1.0, sum(dist[hits:]))


def summarize(recs: List[dict], n_boot: int = 1000, seed: int = 7) -> dict:
    """Point estimates with 95% percentile-bootstrap CIs over tests."""
    point = aggregate(recs)
    out = {m: {"value": v, "ci": None} for m, v in point.items()}
    out.update({
        "n": len(recs),
        "judged": sum(r["judged"] for r in recs),
        "hit_credit": sum(r["hit"] or 0 for r in recs),
        "tied": sum(r["tied"] for r in recs),
        "too_close": sum(r["too_close"] for r in recs),
        "hits": int(sum(r["hit"] or 0 for r in recs)),
        "unscored": sum(r["unscored"] for r in recs),
        "disagreed_count": sum(bool(r["disagreed"]) for r in recs),
        "disagreed_of": sum(r["disagreed"] is not None for r in recs),
        "rescored_messages": sum(r["rescored"] for r in recs),
        "moved_messages": sum(r["moved"] for r in recs),
        # the lowest and highest score given: the gap bands assume 0-100
        "score_range": ([min(r["low"] for r in recs if r["low"] is not None),
                         max(r["high"] for r in recs if r["high"] is not None)]
                        if any(r["low"] is not None for r in recs) else None),
        "p_vs_guessing": p_vs_guessing(recs),
        "n_topk": sum(r["topk"] is not None for r in recs),
    })
    for key, _, test in GAP_BANDS:
        band = _band(recs, test)
        out["n_" + key] = len(band)
        out["hits_" + key] = sum(r["hit"] for r in band)
    if len(recs) < 2 or n_boot <= 0:
        return out
    rng = random.Random(seed)
    samples = {m: [] for m in METRICS}
    for _ in range(n_boot):
        agg = aggregate(rng.choices(recs, k=len(recs)))
        for m in METRICS:
            if agg[m] is not None:
                samples[m].append(agg[m])
    for m in METRICS:
        s = sorted(samples[m])
        if point[m] is not None and len(s) >= n_boot * 0.9:
            out[m]["ci"] = [s[int(0.025 * (len(s) - 1))], s[int(0.975 * (len(s) - 1))]]
    return out


def head_to_head(a: List[dict], b: List[dict], n_boot: int = 1000, seed: int = 7) -> dict:
    """Paired comparison of calls the winner on the same tests (a minus b).

    Only the judged tests count, the same ones the headline is built on, and
    the comparison is of `hit` — what the headline reports — not of `top1`,
    which is scored on every test whether the results separated it or not.

    A test the results cannot separate has no winner to call: both scorers sit
    near chance on it, so the pair contributes nothing but noise and drags the
    average difference towards zero. On a book where only a third of the
    tests can be judged, a difference measured over every test can read a
    fraction of the one measured over the judged tests alone. Significance
    does not always improve — the sign test has fewer pairs to work with —
    but the magnitude stops being diluted.
    """
    diffs = [x["hit"] - y["hit"] for x, y in zip(a, b)
             if x["hit"] is not None and y["hit"] is not None]
    if not diffs:
        return {"diff": None, "ci": None, "p": None, "wins": 0, "losses": 0}
    rng = random.Random(seed)
    boots = sorted(sum(rng.choices(diffs, k=len(diffs))) / len(diffs) for _ in range(n_boot))
    wins = sum(d > 0 for d in diffs)
    losses = sum(d < 0 for d in diffs)
    m = wins + losses
    p = 1.0
    if m:  # exact two-sided sign test on the tests where the two scorers differ
        tail = sum(math.comb(m, i) for i in range(min(wins, losses) + 1))
        p = min(1.0, 2 * tail / 2 ** m)
    return {"diff": sum(diffs) / len(diffs),
            "ci": [boots[int(0.025 * (n_boot - 1))], boots[int(0.975 * (n_boot - 1))]]
            if n_boot > 0 and len(diffs) > 1 else None,
            "p": p, "wins": wins, "losses": losses}
