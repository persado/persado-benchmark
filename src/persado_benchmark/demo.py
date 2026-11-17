"""Synthetic A/B history so the harness can be tried with no data and no API key.

Everything here is simulated. The two demo scorers read a hidden "true quality"
with different amounts of noise; they stand in for "a model with signal" and
"a model with little signal". They say nothing about Persado or any real model.
"""
from __future__ import annotations

import csv
import math
import random
from pathlib import Path
from typing import Dict

from .scorers import Scorer

OPENERS = ["Last chance", "Just for you", "Don't miss out", "It's here", "Ends tonight",
           "You're invited", "A little thank-you", "Back in stock", "Heads up",
           "Members only", "New this week", "We saved you a spot"]
OFFERS = ["20% off everything", "free shipping on your next order", "early access to the sale",
          "double points this weekend", "a gift with any purchase", "your spring picks",
          "2 for 1 on bestsellers", "an extra 10% off clearance"]
CLOSERS = ["", " - today only", " (48 hours left)", ". Tap to claim", " before it's gone",
           ". See what's new", " - no code needed"]


def _binomial(rng: random.Random, n: int, p: float) -> int:
    mean, sd = n * p, math.sqrt(n * p * (1 - p))
    return int(min(n, max(0, round(rng.gauss(mean, sd)))))


def generate(path, n_tests: int = 50, seed: int = 11) -> Dict[str, float]:
    """Write a Klaviyo-style export and return the hidden quality of each subject line."""
    rng = random.Random(seed)
    quality: Dict[str, float] = {}
    rows = []
    for t in range(1, n_tests + 1):
        n_variants = rng.choices([2, 3, 4, 5], weights=[55, 25, 12, 8])[0]
        base = rng.uniform(0.012, 0.05)
        delivered = rng.choice([4000, 8000, 15000, 30000, 60000])
        campaign = f"{rng.choice(['Spring', 'Summer', 'Loyalty', 'Winback', 'Launch'])} " \
                   f"campaign {t:04d}"
        seen = set()
        while len(seen) < n_variants:
            seen.add(f"{rng.choice(OPENERS)}: {rng.choice(OFFERS)}{rng.choice(CLOSERS)}")
        for i, subject in enumerate(sorted(seen)):
            q = rng.gauss(0, 0.18)
            quality[f"{campaign}|{subject}"] = q
            clicks = _binomial(rng, delivered, base * math.exp(q))
            rows.append({"Campaign Name": campaign, "Variant Name": f"Variation {chr(65 + i)}",
                         "Subject": subject, "Total Recipients": int(delivered * 1.02),
                         "Successful Deliveries": delivered, "Unique Clicks": clicks,
                         "Click Rate": f"{clicks / delivered:.2%}"})
        if t % 9 == 0:  # ordinary single-send campaigns are part of every real export
            rows.append({"Campaign Name": f"Newsletter {t:04d}", "Variant Name": "",
                         "Subject": f"{rng.choice(OPENERS)}: {rng.choice(OFFERS)}",
                         "Total Recipients": 20400, "Successful Deliveries": 20000,
                         "Unique Clicks": _binomial(rng, 20000, base),
                         "Click Rate": ""})
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return quality


class SimulatedScorer(Scorer):
    def __init__(self, name: str, quality: Dict[str, float], noise: float, seed: int):
        self.name, self.quality, self.noise, self.seed = name, quality, noise, seed

    def score(self, exp, run=0):
        rng = random.Random(f"{self.seed}|{exp.id}")
        return [self.quality[f"{exp.id}|{v.text}"] + rng.gauss(0, self.noise)
                for v in exp.variants]
