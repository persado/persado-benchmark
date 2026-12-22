"""Command line: persado-benchmark run | predict | evaluate | inspect | prompt | template | sources | demo"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Optional

from . import __version__, harness, output, report, scorers as sc
from .data import METRICS, SOURCES, DataError, Dataset, load


def _data_args(p):
    p.add_argument("file", help="your A/B tests: .csv, .tsv, .json, .jsonl, or the "
                                "Persado model-evaluation workbook (.xlsx)")
    p.add_argument("--source", default="generic", choices=list(SOURCES),
                   help="optional: column names of a specific platform's export. "
                        "The default reads a file from any tool")
    p.add_argument("--sheet", help="sheet to read from an .xlsx file")
    p.add_argument("--metric", default="click", choices=list(METRICS),
                   help="outcome that defines the winner (default: click)")
    p.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN",
                   help="override a column, e.g. --map experiment=\"Test Name\"")
    p.add_argument("--min-trials", type=float, default=0, metavar="N",
                   help="set aside tests where a variant had fewer than N deliveries")
    p.add_argument("--channel", help="channel for all rows if the file has no channel column")
    p.add_argument("--industry",
                   help="industry for all rows if the file has no such column. It changes "
                        "Persado's score, so give the industry the copy was written for")
    p.add_argument("--account", metavar="BRAND",
                   help="brand name for all rows if the file has no account column; "
                        "Persado's API requires one. It changes the score only for a "
                        "brand Persado already works with, so use the real name")
    p.add_argument("--country", metavar="CODE",
                   help="country the copy ran in, as a two-letter code, for all rows if "
                        "the file has no country column (default: US)")
    p.add_argument("--language", metavar="CODE",
                   help="language of the copy, as a two-letter code, for all rows if the "
                        "file has no language column (default: en for US; for another "
                        "country, Persado uses that country's language)")
    p.add_argument("--limit", type=int, help="only use the first N experiments")


def _score_args(p):
    p.add_argument("--scorer", default="persado", metavar="SPEC",
                   help="model under test (default: persado). Specs: persado, "
                        "column:<header>, py:<module-or-file>:<func>, cmd:<command>, "
                        "llm:[openai:|anthropic:]<model>, reply:<file>, workbook[:<model>], length, random")
    p.add_argument("--baseline", action="append", default=[], metavar="NAME=SPEC",
                   help="model to compare against, e.g. --baseline internal=column:model_score. "
                        "'default' runs the workbook's two LLMs: "
                        + " and ".join(f"{n} ({s})" for n, s in sc.DEFAULT_BASELINES))
    p.add_argument("--runs", type=int, default=5,
                   help="score each test N times, to see whether a scorer agrees with itself "
                        "(default: 5)")
    p.add_argument("--llm-prompt", metavar="FILE",
                   help="use your own prompt template for llm: baselines")
    p.add_argument("--llm-temperature", type=float, metavar="T",
                   help="sampling temperature for llm: baselines, e.g. 0 (default: "
                        "not sent, the provider's own; some models refuse it)")
    p.add_argument("--concurrency", type=int, default=1,
                   help="calls to Persado in flight at once (default: 1); the "
                        "key's rate limit sets the pace, so more rarely helps")
    p.add_argument("--cache-dir", default=".persado-benchmark/cache")
    p.add_argument("--no-cache", action="store_true")


def _eval_args(p):
    p.add_argument("--top-k", type=int, default=2)
    p.add_argument("--alpha", type=float, default=0.05,
                   help="significance level for the 'decisive tests' subset")
    p.add_argument("--bootstrap", type=int, default=1000, help="bootstrap resamples")
    p.add_argument("--seed", type=int, default=7)


def _out_arg(p):
    p.add_argument("--out", help="output directory (default: runs/<timestamp>)")


def _out_dir(args) -> Path:
    return Path(args.out or Path("runs") / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))


def _load(args, need_outcomes=True) -> Dataset:
    overrides = {}
    for item in args.map:
        f, sep, col = item.partition("=")
        if not sep:
            raise DataError(f"--map expects FIELD=COLUMN, got '{item}'")
        overrides[f.strip()] = col.strip()
    return load(args.file, args.source, args.metric, overrides, args.min_trials,
                need_outcomes, args.channel, args.industry,
                getattr(args, "account", None), args.limit, args.sheet,
                default_country=getattr(args, "country", None),
                default_language=getattr(args, "language", None))


def _no_experiments(ds: Dataset):
    lines = [f"No usable A/B tests found in {ds.rows_read:,} rows."]
    lines += [f"  {n:,} × {reason}" for reason, n in ds.set_aside.items()]
    lines.append("Run `persado-benchmark inspect <file>` to see how columns were matched.")
    raise DataError("\n".join(lines))


def _build_scorers(args, ds: Dataset):
    cache = None if args.no_cache else args.cache_dir
    template = Path(args.llm_prompt).read_text(encoding="utf-8") if args.llm_prompt else None
    kw = dict(channel=args.channel, industry=args.industry, account=args.account,
              country=args.country, language=args.language,
              cache_dir=cache, seed=args.seed, llm_prompt=template,
              llm_temperature=getattr(args, "llm_temperature", None))
    out = [sc.build(args.scorer, ds, **kw)]
    for item in args.baseline:
        if item.strip().lower() == "default":
            for name, spec in sc.DEFAULT_BASELINES:
                try:
                    out.append(sc.build(spec, ds, name=name, **kw))
                except sc.ScorerError as e:
                    raise sc.ScorerError(
                        "--baseline default runs " + " and ".join(
                            f"{n} ({s})" for n, s in sc.DEFAULT_BASELINES)
                        + f": {e} Set it, or name the LLMs yourself with "
                          "--baseline NAME=llm:<provider>:<model>.") from None
            continue
        name, sep, spec = item.partition("=")
        if not sep or ":" in name:
            name, spec = None, item
        out.append(sc.build(spec, ds, name=name, **kw))
    out += _models_in_file(args, ds, out)
    names = [s.name for s in out]
    if len(set(names)) != len(names):
        raise sc.ScorerError(f"Scorer names must be unique: {names}. Use NAME=SPEC.")
    _require_brand(ds, out)
    return out


def _models_in_file(args, ds: Dataset, chosen) -> list:
    """With --scorer workbook, the file's other models come along.

    A model-evaluation workbook that came back scored carries three models,
    and its headline compares all three: reading only Persado's runs would
    report on a third of what the reader is looking at. Each other model
    with scores becomes a `workbook:<name>` scorer, unless a baseline of the
    same name is already scoring it afresh.
    """
    if args.scorer.strip().lower() != "workbook":
        return []
    taken = {s.name for s in chosen}
    extra = [sc.WorkbookScorer(ds, m) for m in sc.workbook_models(ds)[1:] if m not in taken]
    if extra:
        print("Also read from the file: " + ", ".join(s.name for s in extra)
              + " (their runs are already in it)", file=sys.stderr)
    return extra


def _blocks(ds: Dataset, scorer_list) -> Optional[list]:
    """Which scorer's runs go into each model block of a workbook, in order.

    The primary scorer fills the first block, Persado's. The baselines fill
    the next free blocks in order, so `--baseline default` lands in the Opus
    and Astra blocks it is named after, and any other LLM takes the next one.
    A scorer that read its runs from a block keeps that block and writes
    nothing. Baselines beyond the blocks go on a sheet of their own.
    """
    models = ds.rows and next(iter(ds.rows.values())).get("__models")
    if not models:
        return None
    blocks: list = [None] * len(models)
    rest = []
    for i, s in enumerate(scorer_list):
        inner = getattr(s, "inner", s)
        if isinstance(inner, sc.WorkbookScorer):
            if inner.model in models:
                blocks[models.index(inner.model)] = (s.name, False)
            continue
        if i == 0:
            blocks[0] = (s.name, True)
        else:
            rest.append(s.name)
    for name in rest:
        free = next((j for j in range(1, len(blocks)) if blocks[j] is None), None)
        if free is None:
            break
        blocks[free] = (name, True)
    return [b[0] if b and b[1] else None for b in blocks]


def _concurrency(args) -> Optional[int]:
    """Calls in flight at once, as the run actually paced them.

    Only scorers that go over the network are paced, so a run with none
    records nothing: there was no pacing to describe. A networked run records
    its pacing even at one call at a time, which it used to leave out. When a
    rate limit is what failed a run, this is the first thing to look at.
    """
    used = getattr(args, "workers_used", {})
    return max(used.values()) if getattr(args, "network", False) and used else None


def _meta(ds: Dataset, lock, failures, runs, args=None, **extra) -> dict:
    meta = {"source": SOURCES[ds.source]["label"], "metric": METRICS[ds.metric][0],
            "accounts": ds.accounts,
            "lock": lock, "set_aside": dict(ds.set_aside), "runs": runs if runs > 1 else None,
            "concurrency": _concurrency(args) if args is not None else None,
            "rate_limited": _rate_limited(args) if args is not None else None,
            "failures": {n: (len(f), next(iter(f.values()))[:300])
                         for n, f in failures.items() if f}}
    meta.update(extra)
    return meta


def _finish(result, meta, out: Path):
    text = report.render(result, meta)
    (out / "results.json").write_text(json.dumps({"meta": meta, "result": result}, indent=2))
    (out / "report.md").write_text(report.render(result, meta, markdown=True))
    print(text)
    print(f"Saved: {out}/report.md, results.json, predictions.jsonl, lock.json")


def _require_brand(ds: Dataset, scorer_list):
    """Refuse, before any call, a Persado run with tests that have no brand.

    The API needs account.name for every request. Left to the scorer, each such
    test failed on its own: a small file ran to an empty report and exit 0,
    and a file with some blank account cells quietly lost those tests from the
    headline, mentioned only under scorer errors. A missing brand is a problem
    with the input, so it is reported as one, up front, with the tests named.
    """
    for s in scorer_list:
        inner = getattr(s, "inner", s)
        if not isinstance(inner, sc.PersadoScorer) or inner.account:
            continue
        missing = [e.id for e in ds.experiments if not e.account]
        if not missing:
            continue
        shown = ", ".join(missing[:5]) + (" …" if len(missing) > 5 else "")
        where = ("their account cell is blank" if "account" in ds.mapping
                 else "the file has no account column")
        raise DataError(
            f"{len(missing):,} of {len(ds.experiments):,} tests have no brand "
            f"({where}): {shown}\n"
            f"Persado's API refuses a request without account.name. Pass --account "
            f"\"Brand\" for the whole file (it fills blank cells too), or fill the "
            f"account column.")


def _rate_limited(args) -> Optional[dict]:
    """How often the API said rate_limited during scoring, and the time it cost.

    Recorded beside the concurrency because the two answer one question: was
    the run paced right for the key? A run with no network scorer has no
    pacing, and records nothing.
    """
    return getattr(args, "rate_limited", None) if getattr(args, "network", False) else None


def _score_and_lock(ds: Dataset, scorer_list, args, out: Path, extra: dict):
    args.workers_used = {}
    args.network = any(getattr(s, "inner", s).cacheable for s in scorer_list)
    sc.RATE_LIMIT.reset()
    try:
        preds, failures = harness.score_all(ds.experiments, scorer_list, args.runs,
                                            args.concurrency,
                                            workers_used=args.workers_used)
    except sc.QuotaExhausted as e:
        cached = not getattr(args, "no_cache", True)
        tail = ("Scores already received are cached, so a rerun with a key that has "
                "run units left does not pay for them again." if cached else
                "Nothing was cached (--no-cache), so a rerun pays for every test again.")
        raise sc.QuotaExhausted(f"{e} {tail}") from None
    finally:
        # Printed even when scoring fails: a run stopped by the quota or the
        # rate limit is exactly the one whose pacing needs explaining.
        args.rate_limited = sc.RATE_LIMIT.stats()
        if args.rate_limited["responses"]:
            print(f"Rate limited {report.times(args.rate_limited['responses'])}; "
                  f"the run paused {args.rate_limited['paused_seconds']:g}s in all "
                  f"at {report.calls_at_a_time(args.concurrency)}.", file=sys.stderr)
    scored_as = {s.name: s.scored_as(ds.experiments) for s in scorer_list}
    scored_as = {n: c for n, c in scored_as.items() if c}
    if scored_as:
        extra = {**extra, "scored_as": scored_as}
    temps = {getattr(s, "inner", s).temperature for s in scorer_list
             if isinstance(getattr(s, "inner", s), sc.LLMScorer)} - {None}
    if temps:
        extra = {**extra, "llm_temperature": temps.pop()}
    lock = harness.write_predictions(out, ds.experiments, preds, extra)
    from_file = {s.name for s in scorer_list
                 if isinstance(getattr(s, "inner", s), (sc.ColumnScorer, sc.WorkbookScorer))}
    _write_scored(ds, {n: p for n, p in preds.items() if n not in from_file}, out,
                  _blocks(ds, scorer_list))
    return preds, failures, lock


def _write_scored(ds: Dataset, preds, out: Path, blocks: Optional[list] = None):
    """The input file again, with each scorer's score beside each message.

    Written after the lock, and a convenience only: a copy that cannot be
    written is reported, and the locked predictions stand. Scores that came
    from the file itself are not written back, so a run with only those
    writes no copy.
    """
    if not preds:
        return
    try:
        path, what = output.write_scored(ds, preds, out, blocks)
    except Exception as e:  # a convenience copy must not sink a locked run
        print(f"warning: could not write the scored copy of {ds.path.name}: {e}",
              file=sys.stderr)
        return
    print(f"Scored copy: {path} ({what})", file=sys.stderr)


def _evaluate(ds_ids, outcomes, preds, args):
    return harness.evaluate(ds_ids, outcomes, preds, args.top_k, args.alpha,
                            args.bootstrap, args.seed)


def cmd_run(args):
    ds = _load(args)
    if not ds.experiments:
        _no_experiments(ds)
    sealed = harness.SealedOutcomes(ds.outcomes)
    ds.outcomes = {}  # from here on, results exist only inside `sealed`
    scorer_list = _build_scorers(args, ds)
    out = _out_dir(args)
    print(f"Scoring {len(ds.experiments):,} experiments blind "
          f"({ds.n_variants:,} variants)…", file=sys.stderr)
    preds, failures, lock = _score_and_lock(
        ds, scorer_list, args, out, {"mode": "run", "outcomes_sha256": sealed.sha256})
    outcomes = sealed.reveal(lock)
    result = _evaluate({e.id: [v.id for v in e.variants] for e in ds.experiments},
                       outcomes, preds, args)
    _finish(result, _meta(ds, lock, failures, args.runs, args), out)


def cmd_predict(args):
    ds = _load(args, need_outcomes=False)
    if not ds.experiments:
        _no_experiments(ds)
    leaked = [ds.mapping[f] for f in ("successes", "rate") if f in ds.mapping]
    if leaked:
        print(f"note: this file still has outcome columns ({', '.join(leaked)}). They are "
              f"never sent to a scorer, but for a strict blind test delete them first.",
              file=sys.stderr)
    scorer_list = _build_scorers(args, ds)
    out = _out_dir(args)
    preds, failures, lock = _score_and_lock(ds, scorer_list, args, out, {"mode": "predict"})
    for name, f in failures.items():
        if f:
            print(f"warning: {name} failed on {len(f):,} experiments", file=sys.stderr)
    print(f"Locked predictions for {len(ds.experiments):,} experiments "
          f"(sha256 {lock['predictions_sha256'][:12]}…) in {out}")
    print(f"Next: persado-benchmark evaluate {out} <file-with-outcomes>")


def cmd_evaluate(args):
    lock, preds, variant_ids = harness.read_predictions(args.run_dir)
    ds = _load(args)
    result = _evaluate(variant_ids, ds.outcomes, preds, args)
    if result["experiments"] == 0:
        raise DataError("None of the predicted experiments could be matched to outcomes. "
                        "Use the same --source / --map options as for `predict`.")
    _finish(result, _meta(ds, lock, {}, 1), Path(args.run_dir))


def cmd_inspect(args):
    ds = _load(args, need_outcomes=False)
    print(f"File:    {args.file}  ({ds.rows_read:,} rows, {ds.layout} layout)")
    print(f"Source:  {SOURCES[ds.source]['label']}")
    print("Columns matched:")
    for f, col in ds.mapping.items():
        shown = {"__row": "(row number)", "__variant": "(column suffix)"}.get(
            col, col.replace("__", "wide: "))
        print(f"  {f:<11} ← {shown}")
    has = "successes" in ds.mapping and ("delivered" in ds.mapping or "sent" in ds.mapping)
    if has:
        print(f"Outcome: {METRICS[ds.metric][0]} from counts (significance test available)")
    elif "rate" in ds.mapping:
        print(f"Outcome: {METRICS[ds.metric][0]} from a rate column (no counts, so no "
              f"'decisive tests' subset)")
    else:
        print("Outcome: none found - fine for `predict`, required for `run` and `evaluate`")
    print(f"A/B tests found: {len(ds.experiments):,} ({ds.n_variants:,} variants) "
          f"out of {ds.groups_seen:,} groups")
    for reason, n in ds.set_aside.items():
        print(f"  set aside: {n:,} × {reason}")
    if has or "rate" in ds.mapping:
        full = _load(args)
        print(f"With outcomes applied: {len(full.experiments):,} qualifying tests")
        for reason, n in full.set_aside.items():
            if reason not in ds.set_aside:
                print(f"  set aside: {n:,} × {reason}")
    for e in ds.experiments[:2]:
        print(f"\nExample - what a scorer sees for '{e.id}':")
        for v in e.variants:
            print(f"  [{v.id}] {v.text[:90]}")


def cmd_sources(args):
    for key, s in SOURCES.items():
        print(f"{key:<11} {s['label']}\n{'':<11} {s['export']}\n")
    print("The platform presets are conveniences. Messages from any tool work with the "
          "default,\nand --map FIELD=COLUMN handles any other column names.")


TEMPLATE_ROWS = [
    ["campaign", "message", "unique_clicks", "delivered"],
    ["Spring sale reminder", "Your spring picks are 20% off until Sunday", "", ""],
    ["Spring sale reminder", "Last call: 20% off ends Sunday", "", ""],
    ["Welcome email", "Welcome! Here is what to do first", "", ""],
    ["Welcome email", "You're in. Start with these three things", "", ""],
]


def cmd_template(args):
    import csv
    path = Path(args.out or "ab_tests.csv")
    if path.exists():
        raise DataError(f"{path} already exists.")
    with path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(TEMPLATE_ROWS)
    print(f"Wrote {path}. Replace the example rows with your own A/B tests:\n"
          "  campaign       same name on every message of one test\n"
          "  message        the text that was sent\n"
          "  unique_clicks  result per message (or conversions with --metric conversion)\n"
          "  delivered      messages delivered, or impressions\n"
          "About 50 tests is a good starting set. Then: persado-benchmark run " + str(path))


def cmd_prompt(args):
    from . import prompts
    ds = _load(args, need_outcomes=False)
    if not ds.experiments:
        _no_experiments(ds)
    template = (Path(args.llm_prompt).read_text(encoding="utf-8")
                if args.llm_prompt else prompts.TEMPLATE)
    out = Path(args.out or "llm_prompts")
    out.mkdir(parents=True, exist_ok=True)
    batches = [ds.experiments[i:i + args.batch]
               for i in range(0, len(ds.experiments), args.batch)]
    for i, batch in enumerate(batches, 1):
        (out / f"prompt_{i:02d}.txt").write_text(
            prompts.render_batch(batch, ds.metric, template), encoding="utf-8")
    print(f"Wrote {len(batches)} prompt file(s) to {out}/ covering "
          f"{len(ds.experiments):,} tests. They contain messages only, no results.\n"
          f"1. Paste each prompt into a new chat with the assistant you want to compare.\n"
          f"2. Save all replies into one text file, e.g. {out}/replies.txt\n"
          f"3. persado-benchmark run {args.file} --baseline LLM=reply:{out}/replies.txt\n"
          f"To see whether the LLM agrees with itself, repeat steps 1-2 in fresh chats and pass the files "
          f"comma separated.")


WORKED_EXAMPLE = "worked_example.csv"   # shipped inside the package
DEMO_BANNER = (
    "The workbook's worked example. Its campaigns, messages and volumes are invented;\n"
    "each model's scores are set so that it calls the winner as often as it did across\n"
    "real A/B tests from Persado accounts, and, for Persado, so that this changes with\n"
    "the score gap as it did there. Those rates were projected onto two-message tests,\n"
    "so read them as what was measured, replayed, not as a fresh measurement.")


def cmd_demo(args):
    """The worked example, run end to end: the numbers Excel shows on the
    workbook's Worked Example sheet, produced here by the same rules."""
    out = _out_dir(args)
    out.mkdir(parents=True, exist_ok=True)
    src = resources.files(__package__).joinpath(WORKED_EXAMPLE)
    csv_path = out / WORKED_EXAMPLE
    csv_path.write_bytes(src.read_bytes())
    ds = load(csv_path)
    sealed = harness.SealedOutcomes(ds.outcomes)
    ds.outcomes = {}
    scorer_list = [sc.WorkbookScorer(ds, m) for m in sc.workbook_models(ds)]
    args.runs, args.concurrency = 5, 1          # five runs, as the workbook asks for
    preds, failures, lock = _score_and_lock(
        ds, scorer_list, args, out, {"mode": "demo", "outcomes_sha256": sealed.sha256})
    result = _evaluate({e.id: [v.id for v in e.variants] for e in ds.experiments},
                       sealed.reveal(lock), preds, args)
    _finish(result, _meta(ds, lock, failures, args.runs, args,
                          title="BENCHMARK DEMO (THE WORKBOOK'S WORKED EXAMPLE)",
                          banner=DEMO_BANNER), out)
    print(f"The worked example, to copy the format from: {csv_path}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="persado-benchmark",
        description="Test a marketing-performance predictor on your own A/B tests, blind.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="score blind, lock, reveal outcomes, report")
    _data_args(p); _score_args(p); _eval_args(p); _out_arg(p)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("predict", help="step 1 of 2: score a file that has no outcomes in it")
    _data_args(p); _score_args(p); _out_arg(p)
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(fn=cmd_predict)

    p = sub.add_parser("evaluate", help="step 2 of 2: compare locked predictions to outcomes")
    p.add_argument("run_dir", help="directory written by `predict`")
    _data_args(p); _eval_args(p)
    p.set_defaults(fn=cmd_evaluate)

    p = sub.add_parser("inspect", help="show how a file is read; calls no API")
    _data_args(p)
    p.set_defaults(fn=cmd_inspect)

    p = sub.add_parser("prompt", help="write paste-ready prompts to test a chat LLM, no API")
    _data_args(p)
    p.add_argument("--batch", type=int, default=10, help="tests per prompt (default: 10)")
    p.add_argument("--llm-prompt", metavar="FILE", help="use your own prompt template")
    p.add_argument("--out", help="output directory (default: llm_prompts)")
    p.set_defaults(fn=cmd_prompt)

    p = sub.add_parser("template", help="write a blank CSV to fill in from any tool")
    p.add_argument("--out", help="file to write (default: ab_tests.csv)")
    p.set_defaults(fn=cmd_template)

    p = sub.add_parser("sources", help="list optional platform presets")
    p.set_defaults(fn=cmd_sources)

    p = sub.add_parser("demo", help="run on the workbook's worked example, no API key needed")
    _eval_args(p); _out_arg(p)
    p.set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except (DataError, sc.ScorerError, harness.ProtocolError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
