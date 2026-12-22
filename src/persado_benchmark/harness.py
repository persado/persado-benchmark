"""The blind protocol: score content, lock predictions, only then look at outcomes."""
from __future__ import annotations

import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__, metrics
from .data import BlindExperiment, Outcome, content_hash, outcomes_hash
from .scorers import QuotaExhausted, Scorer, ScorerError


class ProtocolError(Exception):
    pass


class SealedOutcomes:
    """Holds observed results and refuses to release them before a prediction lock exists.

    In a single `run` this is a guard rail against accidental leakage: scorers are
    only ever handed BlindExperiment objects. For a hard guarantee use
    `predict` on a file with the outcome columns deleted, then `evaluate`.
    """

    def __init__(self, outcomes: Dict[str, Dict[str, Outcome]]):
        self._outcomes = outcomes
        self.sha256 = outcomes_hash(outcomes)

    def reveal(self, lock: dict) -> Dict[str, Dict[str, Outcome]]:
        if not lock.get("predictions_sha256"):
            raise ProtocolError("Outcomes can only be revealed after predictions are locked.")
        return self._outcomes


def score_all(experiments: List[BlindExperiment], scorers: List[Scorer], runs: int = 1,
              concurrency: int = 1, quiet: bool = False,
              workers_used: Optional[Dict[str, int]] = None):
    """Returns (predictions, failures). predictions[scorer][experiment_id] = [run scores].

    ``workers_used``, if given, is filled with the threads each scorer actually
    ran on: a scorer that makes no network calls is always run one at a time,
    whatever ``concurrency`` asks for.
    """
    preds: Dict[str, Dict[str, list]] = {}
    failures: Dict[str, Dict[str, str]] = {}
    for scorer in scorers:
        n_runs = runs if scorer.repeat else 1
        done = {"ok": 0, "bad": 0}
        preds[scorer.name], failures[scorer.name] = {}, {}

        def work(exp, scorer=scorer, n_runs=n_runs):
            try:
                return exp, [scorer.score(exp, r) for r in range(n_runs)], None, False
            except QuotaExhausted as e:
                return exp, None, str(e), True
            except ScorerError as e:
                return exp, None, str(e), False

        workers = max(1, concurrency) if getattr(scorer, "inner", scorer).cacheable else 1
        if workers_used is not None:
            workers_used[scorer.name] = workers
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for exp, result, err, fatal in pool.map(work, experiments):
                if fatal:
                    # Nothing left to try: every further call would be refused the
                    # same way. What did come back is in the cache for a rerun.
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise QuotaExhausted(f"{scorer.name}: {err}")
                if err:
                    failures[scorer.name][exp.id] = err
                    done["bad"] += 1
                    if done["bad"] >= 5 and done["ok"] == 0:
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise ScorerError(f"{scorer.name} failed on the first experiments: {err}")
                else:
                    preds[scorer.name][exp.id] = result
                    done["ok"] += 1
                if not quiet and sys.stderr.isatty():
                    total = done["ok"] + done["bad"]
                    print(f"\r  {scorer.name}: {total}/{len(experiments)} experiments",
                          end="", file=sys.stderr)
        if not quiet and sys.stderr.isatty():
            print(file=sys.stderr)
    return preds, failures


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_predictions(out_dir, experiments: List[BlindExperiment], preds: dict,
                      extra: Optional[dict] = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    by_id = {e.id: e for e in experiments}
    with (out / "predictions.jsonl").open("w", encoding="utf-8") as f:
        for scorer, per_exp in preds.items():
            for eid, runs in per_exp.items():
                f.write(json.dumps({"scorer": scorer, "experiment": eid,
                                    "variants": [v.id for v in by_id[eid].variants],
                                    "runs": runs}, ensure_ascii=False) + "\n")
    lock = {
        "tool": f"persado-benchmark {__version__}",
        "locked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "predictions_sha256": _sha(out / "predictions.jsonl"),
        "content_sha256": content_hash(experiments),
        "experiments": len(experiments),
        "scorers": list(preds),
    }
    lock.update(extra or {})
    (out / "lock.json").write_text(json.dumps(lock, indent=2))
    return lock


def read_predictions(run_dir):
    run = Path(run_dir)
    lock_file, pred_file = run / "lock.json", run / "predictions.jsonl"
    if not lock_file.exists() or not pred_file.exists():
        raise ProtocolError(f"{run} does not contain predictions.jsonl and lock.json.")
    lock = json.loads(lock_file.read_text())
    if _sha(pred_file) != lock.get("predictions_sha256"):
        raise ProtocolError("predictions.jsonl does not match lock.json - the predictions "
                            "were modified after they were locked.")
    preds: Dict[str, Dict[str, list]] = {}
    variant_ids: Dict[str, List[str]] = {}
    for line in pred_file.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        preds.setdefault(rec["scorer"], {})[rec["experiment"]] = rec["runs"]
        variant_ids[rec["experiment"]] = rec["variants"]
    return lock, preds, variant_ids


def evaluate(variant_ids: Dict[str, List[str]], outcomes: Dict[str, Dict[str, Outcome]],
             preds: dict, k: int = 2, alpha: float = 0.05, n_boot: int = 1000,
             seed: int = 7) -> dict:
    """Join locked predictions with outcomes and compute every metric."""
    scorers = list(preds)
    skipped = {"no outcome for a predicted experiment": 0,
               "variants differ from the ones predicted": 0,
               "no scorer returned a prediction": 0}
    common = []
    for eid, vids in variant_ids.items():
        if eid not in outcomes:
            skipped["no outcome for a predicted experiment"] += 1
        elif set(vids) != set(outcomes[eid]):
            skipped["variants differ from the ones predicted"] += 1
        elif all(eid not in preds[s] for s in scorers):
            skipped["no scorer returned a prediction"] += 1
        else:
            common.append(eid)

    # A scorer that failed on a test is not judged on it, as the workbook
    # leaves a model's blank cells out of that model's figures only. Dropping
    # the test for every scorer instead let one scorer's failures decide the
    # campaigns the others are marked on.
    recs = {s: [] for s in scorers}
    for eid in common:
        outs = [outcomes[eid][v] for v in variant_ids[eid]]
        rates = [o.rate for o in outs]
        counts = [(o.successes, o.trials) if o.trials else None for o in outs]
        for s in scorers:
            recs[s].append(metrics.score_experiment(rates, preds[s].get(eid, []),
                                                    counts, k, alpha))

    first = recs[scorers[0]]
    return {
        "experiments": len(common),
        "variants": sum(r["n"] for r in first),
        "primary": scorers[0],
        "top_k": k,
        "alpha": alpha,
        "counts_available": all(r["has_counts"] for r in first),
        "skipped": {r: n for r, n in skipped.items() if n},
        "chance": metrics.chance(first),
        "scorers": {s: metrics.summarize(recs[s], n_boot, seed) for s in scorers},
        "head_to_head": {s: metrics.head_to_head(first, recs[s], n_boot, seed)
                         for s in scorers[1:]},
    }
