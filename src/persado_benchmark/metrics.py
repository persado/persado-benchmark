"""Ranking metrics, computed per A/B test and aggregated with bootstrap CIs.

Two families:

* Headline metrics use exactly the rules of Persado's model-evaluation workbook
  (calls the winner, pooled rank correlation, ranking stability), so the
  numbers here and in the workbook agree.
* Detail metrics use every test with nothing filtered out (winner accuracy,
  pairwise accuracy, top-k, lift captured).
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


def score_experiment(rates: Sequence[float], runs: Sequence[Sequence[float]],
                     counts: Optional[Sequence[Optional[tuple]]] = None,
                     k: int = 2, alpha: float = 0.05) -> dict:
    """Compare predicted scores (one list per run) with observed rates for one test."""
    n = len(rates)
    scores = [sum(col) / len(col) for col in zip(*runs)]
    best = max(rates)
    winners = [i for i in range(n) if rates[i] == best]
    top = max(scores)
    picks = [i for i in range(n) if scores[i] == top]

    # ---- workbook rules -------------------------------------------------------
    # A test has a clear winner when the top rate is not tied and it beats the
    # runner-up in a two-proportion test. Without counts the test cannot be run,
    # so an untied top rate is accepted.
    has_counts = bool(counts) and all(c is not None for c in counts)
    p_top_two = None
    if has_counts and len(winners) == 1:
        a, b = sorted(range(n), key=lambda i: -rates[i])[:2]
        p_top_two = two_proportion_p(*counts[a], *counts[b])
    clear = len(winners) == 1 and (p_top_two is None or p_top_two < alpha)
    tied = len(winners) > 1 or len(picks) > 1
    judged = clear and not tied
    rec = {
        "n": n, "has_counts": has_counts, "p_top_two": p_top_two,
        "judged": judged, "tied": tied, "too_close": not clear and not tied,
        "hit": (1.0 if picks[0] == winners[0] else 0.0) if judged else None,
        "hit_chance": 1 / n if judged else None,
    }
    # Pooled rank correlation: ranks centred within the test, pooled across tests.
    # A two-message test without a clear winner carries no ordering and is left out.
    if n == 2 and not clear:
        rec["xy"] = None
    else:
        mid = (n + 1) / 2
        rec["xy"] = ([r - mid for r in ranks(scores)], [r - mid for r in ranks(rates)])
    rec["stable"] = None
    if len(runs) > 1:
        first = ranks(runs[0])
        rec["stable"] = 1.0 if all(ranks(r) == first for r in runs[1:]) else 0.0

    # ---- detail metrics: every test, nothing filtered ---------------------------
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


METRICS = ["calls_the_winner", "rank_correlation", "stability", "winner_accuracy",
           "pairwise_accuracy", "topk_accuracy", "lift_captured", "lift_vs_average"]


def _mean(recs, key):
    vals = [r[key] for r in recs if r.get(key) is not None]
    return sum(vals) / len(vals) if vals else None


def aggregate(recs: List[dict]) -> Dict[str, Optional[float]]:
    if not recs:
        return {m: None for m in METRICS}
    xs = [x for r in recs if r["xy"] for x in r["xy"][0]]
    ys = [y for r in recs if r["xy"] for y in r["xy"][1]]
    pick = sum(r["pick_rate"] for r in recs)
    avg = sum(r["avg_rate"] for r in recs)
    best = sum(r["best_rate"] for r in recs)
    return {
        "calls_the_winner": _mean(recs, "hit"),
        "rank_correlation": pearson(xs, ys),
        "stability": _mean(recs, "stable"),
        "winner_accuracy": _mean(recs, "top1"),
        "pairwise_accuracy": _mean(recs, "pairwise"),
        "topk_accuracy": _mean(recs, "topk"),
        # share of the gap between "pick at random" and "always pick the winner"
        "lift_captured": (pick - avg) / (best - avg) if best > avg else None,
        # response rate of the predicted pick vs. the average message
        "lift_vs_average": pick / avg - 1 if avg > 0 else None,
    }


def chance(recs: List[dict]) -> Dict[str, Optional[float]]:
    """What guessing is expected to score on these exact tests."""
    return {
        "calls_the_winner": _mean(recs, "hit_chance"),
        "rank_correlation": 0.0,
        "stability": None,
        "winner_accuracy": _mean(recs, "chance_top1"),
        "pairwise_accuracy": 0.5 if _mean(recs, "pairwise") is not None else None,
        "topk_accuracy": _mean(recs, "chance_topk"),
        "lift_captured": 0.0,
        "lift_vs_average": 0.0,
    }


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
        "tied": sum(r["tied"] for r in recs),
        "too_close": sum(r["too_close"] for r in recs),
        "hits": int(sum(r["hit"] or 0 for r in recs)),
        "p_vs_guessing": p_vs_guessing(recs),
        "n_topk": sum(r["topk"] is not None for r in recs),
    })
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
    """Paired comparison of winner accuracy on the same tests (a minus b)."""
    diffs = [x["top1"] - y["top1"] for x, y in zip(a, b)]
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
