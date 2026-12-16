"""Terminal and Markdown reports."""
from __future__ import annotations

import re
from typing import List, Optional


def _pct(v: Optional[float], digits: int = 1) -> str:
    return "n/a" if v is None else f"{v * 100:.{digits}f}%"


def _num(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v:.2f}"


def _ci(cell: dict, fmt) -> str:
    if cell["value"] is None:
        return "n/a"
    if not cell["ci"]:
        return fmt(cell["value"])
    lo, hi = cell["ci"]
    return f"{fmt(cell['value'])} [{fmt(lo).rstrip('%')}, {fmt(hi).rstrip('%')}]"


def sent_as(combos: list) -> str:
    """The channel, industry, country and language the scores were asked for.
    Industry changes Persado's score, so a run sent without one says so rather
    than leaving a blank a reader would take for "any"."""
    pairs = []
    for c in combos:
        pair = " · ".join([c["channel"], c.get("industry") or "no industry sent"]
                          + [v for v in (c.get("country"), c.get("language")) if v])
        if pair not in pairs:
            pairs.append(pair)
    if len(pairs) == 1:
        return pairs[0]
    return f"{len(pairs)} combinations: " + "; ".join(pairs[:3]) + (
        " …" if len(pairs) > 3 else "") + " (lock.json lists each)"


def calls_at_a_time(n: int) -> str:
    return f"{n} call{'' if n == 1 else 's'} at a time"


def times(n: int) -> str:
    return f"{n:,} time{'' if n == 1 else 's'}"


def _p(p: float) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def _band(rho):
    """The workbook's reading of a rank correlation, in its own words."""
    if rho is None:
        return ""
    name = ("strong" if rho >= 0.7 else "moderate" if rho >= 0.4
            else "weak" if rho >= 0 else "inverted")
    return (f" — {rho:.2f} is {name} (strong \u22650.7 \u00b7 moderate \u22650.4 "
            "\u00b7 weak \u22650 \u00b7 inverted <0)")


def _table(rows: List[List[str]], markdown: bool) -> List[str]:
    if markdown:
        return ["", "| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])] + \
               ["| " + " | ".join(r) + " |" for r in rows[1:]]
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return ["  " + "  ".join(c.ljust(w) if i == 0 else c.rjust(w)
                             for i, (c, w) in enumerate(zip(r, widths))).rstrip()
            for r in rows]


def render(result: dict, meta: dict, markdown: bool = False) -> str:
    k, primary = result["top_k"], result["primary"]
    scorers, chance = result["scorers"], result["chance"]
    bullet = "- " if markdown else "  "
    L: List[str] = []
    title = meta.get("title", "PERSADO BENCHMARK RESULTS")
    L += [f"# {title}" if markdown else title, ""]
    if meta.get("banner"):
        L += [meta["banner"], ""]
    info = [f"A/B tests:           {result['experiments']:,}",
            f"Messages scored:     {result['variants']:,}"]
    bits = [b for b in (meta.get("source"), meta.get("metric") and f"outcome: {meta['metric']}",
                        meta.get("runs") and f"{meta['runs']} runs per scorer",
                        (meta.get("lock") or {}).get("llm_temperature") is not None
                        and f"LLM temperature {meta['lock']['llm_temperature']:g}",
                        meta.get("concurrency")
                        and calls_at_a_time(meta["concurrency"]),
                        (meta.get("rate_limited") or {}).get("responses")
                        and f"rate limited {meta['rate_limited']['responses']:,}× "
                            f"({meta['rate_limited']['paused_seconds']:g}s paused)") if b]
    if bits:
        info.append("Data:                " + " · ".join(bits))
    if meta.get("accounts"):
        brands = meta["accounts"]
        info.append("Brand scored as:     " + (brands[0] if len(brands) == 1 else
                    f"{len(brands)} brands: " + ", ".join(brands[:4])
                    + (" …" if len(brands) > 4 else "")))
    for name, combos in ((meta.get("lock") or {}).get("scored_as") or {}).items():
        info.append(f"{'Sent as' if len(meta['lock']['scored_as']) == 1 else name + ' sent as'}:"
                    .ljust(21) + sent_as(combos))
    if meta.get("lock"):
        info.append(f"Predictions locked:  {meta['lock']['locked_at']}  sha256 "
                    f"{meta['lock']['predictions_sha256'][:12]}… (before results were read)")
    L += ["- " + re.sub(r":\s+", ": ", i, count=1) for i in info] if markdown else info
    L.append("")

    # ---- headline: the workbook's three numbers
    head = "HEADLINE (same rules as Persado's model-evaluation workbook)"
    L.append(f"## {head}" if markdown else head)
    stab = any(s["stability"]["value"] is not None for s in scorers.values())
    rows = [["", "Calls the winner", "Tests judged", "Rank correlation"] +
            (["Ranking stability"] if stab else [])]
    for name, s in scorers.items():
        rows.append([name, _ci(s["calls_the_winner"], _pct), f"{s['judged']:,}",
                     _num(s["rank_correlation"]["value"])] +
                    ([_pct(s["stability"]["value"])] if stab else []))
    rows.append(["Random baseline", _pct(chance["calls_the_winner"]), "",
                 _num(chance["rank_correlation"])] + ([""] if stab else []))
    L += _table(rows, markdown) + [""]
    s = scorers[primary]
    why = "p ≥ %g" % result["alpha"] if result["counts_available"] else "tied results"
    line = (f"{primary}: {s['judged']:,} of {result['experiments']:,} tests judged "
            f"({s['hits']:,} called correctly) · {s['tied']:,} tied · "
            f"{s['too_close']:,} too close to call ({why})")
    if not result["counts_available"]:
        line += " — judged without a significance test, see the note below"
    L.append(bullet + line)
    if s["p_vs_guessing"] is not None:
        L.append(bullet + f"Chance of guessing {s['hits']:,} or more of {s['judged']:,} "
                          f"winners: {_p(s['p_vs_guessing'])}")
    L.append("")

    # ---- detail: every test
    head = f"ALL {result['experiments']:,} TESTS, NOTHING FILTERED"
    L.append(f"## {head}" if markdown else head)
    rows = [["", "Winner accuracy", "Pairwise", f"Top-{k}", "Lift captured"]]
    for name, s2 in scorers.items():
        rows.append([name, _ci(s2["winner_accuracy"], _pct),
                     _pct(s2["pairwise_accuracy"]["value"]),
                     _pct(s2["topk_accuracy"]["value"]), _pct(s2["lift_captured"]["value"], 0)])
    rows.append(["Random baseline", _pct(chance["winner_accuracy"]),
                 _pct(chance["pairwise_accuracy"]), _pct(chance["topk_accuracy"]),
                 _pct(chance["lift_captured"], 0)])
    L += _table(rows, markdown) + [""]
    for name, h in result["head_to_head"].items():
        if h["diff"] is None:
            continue
        ci = f" [{h['ci'][0] * 100:+.1f}, {h['ci'][1] * 100:+.1f}]" if h["ci"] else ""
        L.append(bullet + f"{primary} vs {name}: {h['diff'] * 100:+.1f} pts winner accuracy"
                          f"{ci}, {_p(h['p'])} (better on {h['wins']:,} tests, "
                          f"worse on {h['losses']:,})")
    if result["head_to_head"]:
        L.append("")

    notes = [
        "Calls the winner: the top-scored message had the highest "
        f"{meta.get('metric', 'response rate')}. A test is judged only when the best "
        "result beat the runner-up in a two-proportion test"
        f" (p < {result['alpha']:g}) and neither the top score nor the top result is tied.",
        "Rank correlation: Spearman, ranks centred within each test and pooled across "
        "tests" + _band(s["rank_correlation"]["value"]) + ".",
        "Brackets are 95% bootstrap confidence intervals over tests.",
        f"Top-{k} uses the {s['n_topk']:,} test{'' if s['n_topk'] == 1 else 's'} with more "
        f"than {k} messages. Lift captured: "
        "share of the gap between picking at random and always picking the winner.",
        "Random baseline: what guessing scores on these exact tests (below 50% when tests "
        "have more than two messages).",
    ]
    if not result["counts_available"]:
        notes.insert(1, "A rate without counts is a weaker test. With no clicks and "
                        "deliveries behind it, the two-proportion test cannot run, so "
                        "every test whose best result was untied has been judged — "
                        "including differences that are noise. Treat the headline as an "
                        "upper bound and export counts to get the p < "
                        f"{result['alpha']:g} gate.")
    lift = s["lift_vs_average"]["value"]
    if lift is not None:
        notes.insert(0, f"Sending {primary}'s top pick instead of an average message: "
                        f"{lift * 100:+.1f}% {meta.get('metric', 'response rate')}.")
    if s["judged"] < 30:
        notes.append(f"Only {s['judged']:,} tests could be judged. Read the interval rather "
                     "than the point estimate; about 50 A/B tests is a good starting set.")
    L.append("## Notes" if markdown else "NOTES")
    L += [bullet + n for n in notes]

    aside = dict(meta.get("set_aside") or {})
    aside.update(result.get("skipped") or {})
    if aside:
        L += ["", "## Set aside" if markdown else "SET ASIDE (not scored)"]
        L += [bullet + f"{n:,} × {reason}"
              for reason, n in sorted(aside.items(), key=lambda x: -x[1])]
    if meta.get("failures"):
        L += ["", "## Scorer errors" if markdown else "SCORER ERRORS"]
        L += [bullet + f"{name}: {n:,} tests failed (e.g. {eg})"
              for name, (n, eg) in meta["failures"].items()]
    return "\n".join(L) + "\n"
